"""Pointer lane, Dexter side: the server URL rules, what a run reports, and the session that streams frames to a dexter-server and runs the command lines it answers with."""
from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Callable
from urllib.parse import urlsplit
from novakit.brain.providers.http import is_loopback
from novakit.hands.pointer_wire import Actions, PROTOCOL_VERSION, PointerError, Rect, WireError, decode, pack
from novakit.hands.pointer_lane import Lane, PRESSES, classify, presses_twice, to_px
from novakit.hands.pointer_frames import Frame, QuartzImages


WARMUP_TIMEOUT_S = 240.0   # the first MLX forward pass compiles kernels
STEP_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 10.0
MAX_SECONDS = 20.0
MAX_PRESSES = 2
MAX_SCROLLS = 10


# ------------------------------------------------------------------ URLs and the privacy guard
def check_url(url: str) -> str:
    """Validate a dexter-server URL. Errors never echo the URL: it may hold a secret."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise PointerError("dexter url is not a valid URL") from None
    if "@" in parts.netloc:
        raise PointerError("dexter url must not carry a user or password; set NOVA_DEXTER_KEY instead")
    if parts.scheme not in ("ws", "wss") or not parts.hostname:
        raise PointerError(f"dexter url must be ws:// or wss://host:port/ws (got scheme {parts.scheme or 'none'!r})")
    if parts.path != "/ws" or parts.query or parts.fragment:
        raise PointerError("dexter-server speaks on the /ws path only")
    return url


def cleartext_remote(url: str) -> bool:
    """ws:// to a host other than this Mac: frames would cross the network unencrypted."""
    parts = urlsplit(url)
    return parts.scheme == "ws" and not is_loopback(parts.hostname)


def pointer_url(url: str, allow_cleartext: bool = False) -> str:
    if not url:
        raise PointerError("the dexter pointer needs pointer.url (for example ws://127.0.0.1:8770/ws)")
    check_url(url)
    if cleartext_remote(url) and not allow_cleartext:
        raise PointerError("that dexter url would send screen frames to another host unencrypted. Use wss:// or an "
                           "SSH tunnel to a 127.0.0.1 port, or turn on pointer.allow_cleartext on a network you trust")
    return url


# ------------------------------------------------------------------ results
def _median(values) -> float:
    return sorted(values)[len(values) // 2]


@dataclass
class PointResult:
    status: str   # done | pressed (dry run) | impossible | timeout | stopped | error | not found
    detail: str = ""
    steps: int = 0
    step_ms: list = field(default_factory=list)
    inference_ms: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    setup_ms: float = 0.0
    first_press_ms: float | None = None
    capture: Rect | None = None

    def summary(self) -> str:
        s = f"pointer {self.status}"
        if self.detail:
            s += f" ({self.detail})"
        if self.step_ms:
            s += f", {self.steps} steps, step median {_median(self.step_ms):.0f} ms, max {max(self.step_ms):.0f} ms"
        if self.inference_ms:
            s += f", inference median {_median(self.inference_ms):.0f} ms"
        s += f", setup {self.setup_ms:.0f} ms"
        if self.first_press_ms is not None:
            s += f", first press {self.first_press_ms:.0f} ms"
        return s


# ------------------------------------------------------------------ Dexter (threads instead of asyncio)
@dataclass
class _Steps:
    """Request pacing, ported from Dexter's step player."""
    stride: int
    last_request: int | None = None
    awaiting: bool = False
    request_after: int = 0
    steps_end: int = 0
    rows: deque = field(default_factory=deque)

    def due(self, frame: int) -> bool:
        if self.last_request is None:
            return True
        return not self.awaiting and frame >= self.request_after and frame - self.last_request >= self.stride

    def requested(self, frame: int) -> None:
        self.last_request = frame
        self.awaiting = True

    def take(self, actions: Actions, frame: int) -> None:
        start = max(frame, self.steps_end)
        end = start + len(actions.rows)
        self.steps_end = end
        self.awaiting = False
        offset = actions.first_frame_id - actions.read_frame_id
        self.request_after = end if presses_twice(actions.rows) else start + max(1, len(actions.rows) - offset)
        self.rows.extend((start + i, row) for i, row in enumerate(actions.rows))


class _WS:
    """websocket-client connection with the timeouts Dexter needs. recv returns bytes."""

    def __init__(self, url: str, key: str | None):
        import websocket
        headers = [f"Authorization: Bearer {key}"] if key else []
        # Loopback dexter servers never go through a proxy (keys and frames stay on this Mac).
        self.ws = websocket.create_connection(url, header=headers, timeout=OPEN_TIMEOUT_S, enable_multithread=True,
                                              http_no_proxy=["localhost", "127.0.0.1", "::1"])

    def send(self, data: bytes) -> None:
        self.ws.send_binary(data)

    def recv(self, timeout: float | None = None):
        self.ws.settimeout(timeout)
        try:
            return self.ws.recv()
        except Exception as exc:
            if type(exc).__name__ in ("WebSocketTimeoutException", "TimeoutError", "timeout"):
                raise TimeoutError from None
            raise

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class DexterPointer:
    name = "dexter"

    def __init__(self, url: str, *, key: str | None = None, max_seconds: float = MAX_SECONDS,
                 max_presses: int = MAX_PRESSES, guard=None, connect: Callable | None = None, images=None):
        self.url = check_url(url)
        self.key = key
        self.max_seconds = max_seconds
        self.max_presses = max_presses
        self.guard = guard
        self.connect = connect or (lambda u: _WS(u, self.key))
        self.images = images or QuartzImages()

    def _source(self, frame: Frame):
        """The decoded frame, once the guard box let it through (every frame, before it leaves Nova)."""
        if self.guard is not None:
            self.guard(frame.jpeg)
        return self.images.decode(frame.jpeg)

    @staticmethod
    def _expect(ws, kinds: set, timeout: float):
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise PointerError(f"no {'/'.join(sorted(kinds))} from dexter-server in {timeout:.0f} s")
            try:
                raw = ws.recv(left)
            except TimeoutError:
                continue
            kind, value = decode(raw)
            if kind in kinds:
                return kind, value
            if kind not in ("obs_ack", "keepalive", "actions"):
                raise PointerError(f"unexpected {kind} from dexter-server")

    def point(self, instruction: str, *, frames, dispatch: Callable[[str], bool],
              should_stop: Callable[[], bool] = lambda: False, stop_after_press: bool = False,
              how: str = "click") -> PointResult:
        """Run one instruction to done, impossible, timeout or a stop. `how` is unused: Dexter reads how to press
        from the words. stop_after_press: end with "pressed" once the first press line ran (a dry run changes
        nothing on screen, so Dexter would never see done)."""
        if not instruction.strip():
            return PointResult("error", "empty instruction")
        t_start = time.perf_counter()
        frame = frames.newest()
        if frame is None:
            return PointResult("error", "no frame")
        try:
            img = self._source(frame)
        except Exception as exc:
            return PointResult("error", f"frame guard: {exc}")
        try:
            ws = self.connect(self.url)
        except Exception as exc:
            return PointResult("error", f"cannot reach the dexter-server: {type(exc).__name__}")
        try:
            return self._session(ws, instruction, frames, frame, img, dispatch, should_stop, stop_after_press, t_start)
        except (PointerError, WireError) as exc:
            return PointResult("error", str(exc)[:300])
        except (OSError, TimeoutError) as exc:
            return PointResult("error", f"dexter-server connection: {type(exc).__name__}")
        except Exception as exc:
            return PointResult("error", f"dexter-server: {type(exc).__name__}: {str(exc)[:200]}")
        finally:
            ws.close()

    def _session(self, ws, instruction, frames, frame, img, dispatch, should_stop, stop_after_press,
                 t_start) -> PointResult:
        """Handshake, view, warm-up and session around one _play."""
        ws.send(pack("config", protocol_version=PROTOCOL_VERSION, package_version="nova", platform="macos",
                     features=[]))
        _, cfg = self._expect(ws, {"server_config"}, OPEN_TIMEOUT_S)
        if not cfg.image_on_every_capture or cfg.combine != "play_steps":
            raise PointerError("this dexter-server does not serve a step model")
        display = Rect(0, 0, frame.width, frame.height)
        box = self.images.lit_bbox(img)
        wanted = Rect(box[0], box[1], box[2] - box[0], box[3] - box[1]) if box else display
        ws.send(pack("view", display=asdict(display), wanted=asdict(wanted)))
        kind, capture = self._expect(ws, {"view_set", "view_refused"}, OPEN_TIMEOUT_S)
        if kind == "view_refused" and wanted != display:
            ws.send(pack("view", display=asdict(display), wanted=asdict(display)))
            kind, capture = self._expect(ws, {"view_set", "view_refused"}, OPEN_TIMEOUT_S)
        if kind == "view_refused":
            raise PointerError(f"dexter-server refused the {display.w}x{display.h} frame: {capture}")
        if capture.x < 0 or capture.y < 0 or capture.x + capture.w > display.w or capture.y + capture.h > display.h:
            raise PointerError(f"dexter-server set a view {capture} outside the {display.w}x{display.h} frame")
        lane = Lane(capture, cursor=(capture.x + capture.w // 2, capture.y + capture.h // 2))
        ws.send(pack("warmup", frame=self.images.encode(img, capture, lane.cursor)))
        self._expect(ws, {"warmup_done"}, WARMUP_TIMEOUT_S)
        sid = "nv_" + uuid.uuid4().hex[:20]
        ws.send(pack("session_begin", session_id=sid))
        self._expect(ws, {"session_ready"}, OPEN_TIMEOUT_S)
        result = PointResult("timeout", capture=capture, setup_ms=(time.perf_counter() - t_start) * 1000)
        try:
            self._play(ws, sid, cfg, instruction, frames, frame, img, lane, dispatch, should_stop, stop_after_press,
                       result)
        finally:
            result.lines = list(lane.sent)
            try:
                ws.send(pack("session_end", session_id=sid))
                self._expect(ws, {"session_ended"}, 2.0)
            except Exception:
                pass
        return result

    def _play(self, ws, sid, cfg, instruction, frames, frame, img, lane, dispatch, should_stop, stop_after_press,
              result) -> None:
        """Stream frames at the server's control rate until the run ends. A receiver thread turns the server's
        actions into command lines and a sender thread runs them through dispatch, so a slow gate never
        stalls the frames. Sets result.status and result.detail."""
        hz = cfg.control_hz
        run = _PlayRun(ws, sid, cfg, lane, dispatch, result, stop_after_press, self.max_presses)
        ws.send(pack("instruction", session_id=sid, text=instruction, frame_id=0))
        run.start()
        cx, cy = lane.cursor
        state = [(cx - lane.capture.x) / lane.capture.w, (cy - lane.capture.y) / lane.capture.h, 0.0, 0.0, 0.0]
        seq, cached, last_fid = frame.seq, (None, b""), -1
        end: tuple[str, str] | None = None
        try:
            while True:
                end = run.ended(should_stop, self.max_seconds)
                if end:
                    break
                fid = run.frame_now()
                if fid <= last_fid:
                    time.sleep(max(0.0, (last_fid + 1) / hz - (time.perf_counter() - run.t0)))
                    continue
                last_fid = fid
                newest = frames.newest()
                if newest is not None and newest.seq != seq:
                    if (newest.width, newest.height) != (frame.width, frame.height):
                        run.drop("frame size changed")
                        continue
                    try:
                        img = self._source(newest)
                    except Exception as exc:
                        run.drop(f"frame guard refused a frame mid-run: {str(exc)[:200]}")
                        continue
                    seq = newest.seq
                request = run.take_rows(fid, state)
                key = (seq, to_px(state[0], state[1], lane.capture))
                if key != cached[0]:
                    cached = (key, self.images.encode(img, lane.capture, key[1]))
                ws.send(pack("obs", session_id=sid, frame=cached[1], state=[float(v) for v in state], frame_id=fid,
                             t=fid / hz, request=request))
                state[4] = 0.0   # a scroll is reported once
        finally:
            run.stop()
        status, detail = end
        if run.send_t.is_alive() and status == "done":
            status, detail = "timeout", "waiting for command acknowledgement"
        if run.failed and status not in ("stopped", "error"):
            status, detail = "stopped", f"command not run: {run.failed[0]}"
        result.status, result.detail = status, detail


class _PlayRun:
    """The threads and flags of one session: a receiver turns the server's actions into command lines and a
    sender runs them, so a slow gate never stalls the frames."""

    def __init__(self, ws, sid, cfg, lane, dispatch, result, stop_after_press, max_presses):
        self.ws, self.sid, self.cfg, self.lane = ws, sid, cfg, lane
        self.dispatch, self.result = dispatch, result
        self.stop_after_press, self.max_presses = stop_after_press, max_presses
        self.t0 = time.perf_counter()
        self.steps = _Steps(cfg.request_stride)
        self.lines_q: queue.Queue = queue.Queue()
        self.lock, self.quit_flag = threading.Lock(), threading.Event()
        self.requested_at: dict[int, float] = {}
        self.failed: list[str] = []          # the line the gate refused (the sender then ends)
        self.ending: list[str] = []          # done | impossible | stopped (press limit) | pressed (dry run)
        self.dropped: list[str] = []         # why the frames cannot go on
        self.recv_error: list[BaseException] = []
        self.used = {"press": 0, "scroll": 0}
        self.send_t = threading.Thread(target=self._sender, daemon=True, name="pointer-send")
        self.recv_t = threading.Thread(target=self._receiver, daemon=True, name="pointer-recv")

    def start(self) -> None:
        self.send_t.start()
        self.recv_t.start()

    def stop(self) -> None:
        self.quit_flag.set()
        self.lines_q.put_nowait(None)
        self.recv_t.join(1.0)
        self.send_t.join(STEP_TIMEOUT_S)    # let lines already decided finish: they are short and gated

    def frame_now(self) -> int:
        return int((time.perf_counter() - self.t0) * self.cfg.control_hz)

    def drop(self, reason: str) -> None:
        self.dropped.append(reason)
        while not self.lines_q.empty():
            self.lines_q.get_nowait()

    def ended(self, should_stop, max_seconds: float) -> tuple[str, str] | None:
        """Why the run is over (status, detail), or None while it goes on."""
        if self.recv_error:
            raise self.recv_error[0]
        if self.failed:
            return "stopped", f"command not run: {self.failed[0]}"
        if self.ending:
            return self.ending[0], self.result.detail if self.ending[0] == "stopped" else ""
        if self.dropped:
            return "error", self.dropped[0]
        if should_stop():
            return "stopped", "interrupted"
        if time.perf_counter() - self.t0 > max_seconds:
            return "timeout", f"no done after {max_seconds:.0f} s"
        return None

    def take_rows(self, fid: int, state: list) -> bool:
        """Apply the server's rows that are due at frame fid to state; whether to ask for more."""
        cfg = self.cfg
        with self.lock:
            while self.steps.rows and self.steps.rows[0][0] <= fid:
                _, row = self.steps.rows.popleft()
                state[:] = [row[0], row[1], float(row[2] > cfg.button_threshold),
                            float(row[3] > cfg.button_threshold),
                            row[4] if abs(row[4]) >= cfg.scroll_threshold else 0.0]
            request = self.steps.due(fid)
            if request:
                self.steps.requested(fid)
                self.requested_at[fid] = time.perf_counter()
        return request

    def _sender(self) -> None:
        while (line := self.lines_q.get()) is not None and not self.dropped:
            try:
                ok = self.dispatch(line)
            except Exception as exc:
                ok, line = False, f"{line}: {type(exc).__name__}"
            if not ok:
                self.failed.append(line)
                return
            if self.result.first_press_ms is None and line.split()[0] in PRESSES:
                self.result.first_press_ms = (time.perf_counter() - self.t0) * 1000
                if self.stop_after_press:
                    self.ending.append("pressed")
                    return

    def _receiver(self) -> None:
        try:
            while not self.quit_flag.is_set():
                try:
                    raw = self.ws.recv(0.2)
                except TimeoutError:
                    continue
                kind, value = decode(raw)
                if kind in ("obs_ack", "keepalive"):
                    continue
                if kind != "actions":
                    raise PointerError(f"unexpected {kind} during a session")
                if value.session_id != self.sid:
                    raise PointerError("actions for another session")
                if not self._take_actions(value):
                    return
        except BaseException as exc:   # noqa: BLE001 - surfaced to the main loop
            self.recv_error.append(exc)

    def _take_actions(self, value) -> bool:
        """Count one answer and queue its command lines; False when the run is over (done, impossible, limit)."""
        cfg, result = self.cfg, self.result
        with self.lock:
            sent = self.requested_at.pop(value.read_frame_id, None)
            if sent is not None:
                result.step_ms.append((time.perf_counter() - sent) * 1000)
            result.inference_ms.append(value.inference_ms)
            result.steps += 1
            self.steps.take(value, self.frame_now())
        if value.step_status in ("complete", "impossible"):
            self.ending.append("done" if value.step_status == "complete" else "impossible")
            return False
        g = classify(value.rows, self.lane.held, cfg.button_threshold, cfg.scroll_threshold, cfg.scroll_gain)
        for line in self.lane.lines(g):
            verb = line.split()[0]
            if verb in PRESSES:
                self.used["scroll" if verb == "scroll" else "press"] += 1
            if self.used["press"] > self.max_presses or self.used["scroll"] > MAX_SCROLLS:
                # The screen did not show what Dexter wanted, so it presses again: never without limit.
                result.detail = f"press limit ({self.max_presses} clicks, {MAX_SCROLLS} scrolls) reached"
                self.ending.append("stopped")
                return False
            self.lines_q.put_nowait(line)
        return True
