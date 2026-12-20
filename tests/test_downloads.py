"""Model downloads over a real local HTTP server: pieces over several keep-alive connections, resume from the
list and from an older .part, a server without ranges, drops and busy answers tried again, the internet gone
and back, Cancel, signed addresses that run out, and the progress numbers. Offline: 127.0.0.1 only."""
import hashlib
import json
import random
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from novakit.voice.listen import downloads as md

KB = 1024
DATA = random.Random(7).randbytes(1 * 1024 * KB + 12345)      # 16 pieces of 64 KB and a short last one


@pytest.fixture(autouse=True)
def small_pieces(monkeypatch):
    monkeypatch.setattr(md, "PIECE", 64 * KB)
    monkeypatch.setattr(md, "SMALL_FILE", 128 * KB)
    monkeypatch.setattr(md, "CHUNK", 8 * KB)
    monkeypatch.setattr(md, "RETRY_FIRST", 0.01)
    monkeypatch.setattr(md, "RETRY_MAX", 0.05)
    monkeypatch.setattr(md, "TIMEOUT_S", 5)


class Server:
    """Serves DATA at /resolve/m.bin, which redirects to a signed /cdn/<token>/m.bin, like Hugging Face.

    ranges   False: every answer is the whole file with 200
    fail     the first n requests get 503
    drop     the first n ranged answers stop half way and the connection closes
    expire   after n data answers the token changes, so the old address gets 403
    deny     every data answer is 403
    delay    seconds each data answer waits before its body (so pieces overlap)
    rate     bytes a second each answer sends (0: as fast as it can), so pieces take time
    """

    def __init__(self, data=DATA, *, ranges=True, fail=0, drop=0, expire=None, deny=False, delay=0.0, rate=0,
                 port=0):
        self.data, self.ranges, self.fail, self.drop = data, ranges, fail, drop
        self.expire, self.deny, self.delay, self.rate = expire, deny, delay, rate
        self.token, self.resolves, self.served, self.failed, self.dropped = 1, 0, 0, 0, 0
        self.ranges_asked: list[tuple[int, int]] = []
        self.connections, self.inflight, self.max_inflight = 0, 0, 0
        self.socks: list = []
        self.lock = threading.Lock()
        srv = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                with srv.lock:
                    srv.connections += 1
                    srv.socks.append(self.connection)

            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", headers=()):
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with srv.lock:
                    busy = srv.failed < srv.fail
                    if busy:
                        srv.failed += 1
                if busy:
                    return self._send(503, b"busy")
                if self.path == "/resolve/m.bin":
                    with srv.lock:
                        srv.resolves += 1
                        tok = srv.token
                    return self._send(302, headers=[("Location", f"/cdn/{tok}/m.bin")])
                parts = self.path.split("/")
                if len(parts) != 4 or parts[1] != "cdn" or parts[3] != "m.bin":
                    return self._send(404, b"no")
                with srv.lock:
                    ok = not srv.deny and parts[2] == str(srv.token)
                if not ok:
                    return self._send(403, b"expired")
                with srv.lock:
                    srv.inflight += 1
                    srv.max_inflight = max(srv.max_inflight, srv.inflight)
                try:
                    self._data()
                finally:
                    with srv.lock:
                        srv.inflight -= 1
                        srv.served += 1
                        if srv.expire is not None and srv.served % srv.expire == 0:
                            srv.token += 1

            def _data(self):
                if srv.delay:
                    time.sleep(srv.delay)
                d, rng = srv.data, self.headers.get("Range")
                if not srv.ranges or not rng:
                    return self._send(200, d)
                a, _, b = rng.split("=", 1)[1].partition("-")
                a, b = int(a), min(int(b) if b else len(d) - 1, len(d) - 1)
                with srv.lock:
                    if b > a:                               # not the 1-byte probe of the resolve
                        srv.ranges_asked.append((a, b + 1))
                    cut = srv.dropped < srv.drop and b - a > 1
                    if cut:
                        srv.dropped += 1
                body = d[a:b + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {a}-{b}/{len(d)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if cut:
                    self.wfile.write(body[:len(body) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self._body(body)

            def _body(self, body):
                try:
                    step = 4 * KB
                    for i in range(0, len(body), step):
                        if srv.rate:
                            time.sleep(step / srv.rate)
                        self.wfile.write(body[i:i + step])
                        self.wfile.flush()
                except OSError:                     # the client went away (Cancel): fine
                    self.close_connection = True

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/resolve/m.bin"

    def close(self):
        """Stop listening and cut every open connection, as when the internet goes."""
        self.httpd.shutdown()
        self.httpd.server_close()
        for sk in list(self.socks):
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


@pytest.fixture
def server():
    made = []

    def make(**kw):
        s = Server(**kw)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


def _file(srv, data=DATA, name="m.bin"):
    return md.File(name, srv.url, len(data), hashlib.sha256(data).hexdigest())


def _sidecar(dest, data, done):
    (dest / "m.bin.part.json").write_text(json.dumps({"size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                                                      "piece": md.PIECE, "done": done}))


def _inside(ranges, a, b):
    return [r for r in ranges if r[0] < b and r[1] > a]


# ------------------------------------------------------------------------------------------ pieces
def test_parallel_download_is_exact_and_keeps_its_connections(server, tmp_path):
    srv = server(delay=0.02)
    got = []
    p = md.fetch_file(_file(srv), tmp_path, connections=8, on_bytes=got.append)
    assert p.read_bytes() == DATA and sum(got) == len(DATA)
    assert not (tmp_path / "m.bin.part").exists() and not (tmp_path / "m.bin.part.json").exists()
    pieces = md.pieces([(0, len(DATA))], md.PIECE)
    assert sorted(set(srv.ranges_asked)) == pieces
    assert len(srv.ranges_asked) <= len(pieces) + 1                  # each once; a busy Mac may drop one request, which is asked again
    assert srv.max_inflight >= 4                                     # pieces really ran side by side
    assert srv.connections <= 8 + 2                                  # keep-alive: one per worker, plus the resolve (2 hops)
    assert srv.resolves == 1


def test_connections_setting_and_small_files_use_one(server, tmp_path):
    srv = server(delay=0.01)
    md.fetch_file(_file(srv), tmp_path / "a", connections=1)
    assert srv.max_inflight == 1 and srv.connections <= 1 + 2
    small = DATA[:100 * KB]
    srv2 = server(data=small, delay=0.01)
    md.fetch_file(_file(srv2, small), tmp_path / "b", connections=8)
    assert srv2.max_inflight == 1 and (tmp_path / "b" / "m.bin").read_bytes() == small


# ------------------------------------------------------------------------------------------ resume
def test_resume_from_the_list_fetches_only_missing_pieces(server, tmp_path):
    srv = server()
    P = md.PIECE
    done = [[0, 2 * P], [5 * P, 6 * P]]
    part = bytearray(b"\0" * len(DATA))
    for a, b in done:
        part[a:b] = DATA[a:b]
    (tmp_path / "m.bin.part").write_bytes(bytes(part))
    _sidecar(tmp_path, DATA, done)
    item = md.Item("x", "X", "", tmp_path, [_file(srv)])
    assert item.have_bytes() == 3 * P and item.view()["resumable"]
    got = []
    md.fetch_file(_file(srv), tmp_path, on_bytes=got.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(got) == len(DATA) - 3 * P
    assert not _inside(srv.ranges_asked, 0, 2 * P) and not _inside(srv.ranges_asked, 5 * P, 6 * P)


def test_resume_from_an_older_part_without_a_list(server, tmp_path):
    srv = server()
    P = md.PIECE
    (tmp_path / "m.bin.part").write_bytes(DATA[:2 * P + P // 2])     # front to back, two and a half pieces
    item = md.Item("x", "X", "", tmp_path, [_file(srv)])
    assert item.have_bytes() == 2 * P                                # the half piece starts again
    got = []
    md.fetch_file(_file(srv), tmp_path, on_bytes=got.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(got) == len(DATA) - 2 * P
    assert min(a for a, _ in srv.ranges_asked) == 2 * P


def test_a_list_for_another_file_starts_again(server, tmp_path):
    srv = server()
    (tmp_path / "m.bin.part").write_bytes(b"x" * len(DATA))
    (tmp_path / "m.bin.part.json").write_text(json.dumps({"size": 5, "sha256": "0", "done": [[0, 5]]}))
    md.fetch_file(_file(srv), tmp_path)
    assert (tmp_path / "m.bin").read_bytes() == DATA


def test_server_without_ranges_streams_the_whole_file(server, tmp_path):
    srv = server(ranges=False)
    P = md.PIECE
    (tmp_path / "m.bin.part").write_bytes(DATA[:3 * P])
    got = []
    md.fetch_file(_file(srv), tmp_path, on_bytes=got.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA
    assert sum(got) == len(DATA) - 3 * P                             # what it had was given back, then all of it
    assert srv.served == 2                                           # the resolve's probe, then one plain stream


def test_cancel_leaves_a_state_that_resumes(server, tmp_path):
    srv = server(delay=0.01)
    ev, got = threading.Event(), []

    def count(n):
        got.append(n)
        if sum(got) >= len(DATA) * 0.4:
            ev.set()
    with pytest.raises(md.DownloadError, match="paused"):
        md.fetch_file(_file(srv), tmp_path, cancel=ev, on_bytes=count)
    side = json.loads((tmp_path / "m.bin.part.json").read_text())
    have = md.covered(side["done"])
    assert 0 < have < len(DATA) and (tmp_path / "m.bin.part").stat().st_size == len(DATA)
    assert sum(got) == have                                          # half pieces were given back
    assert md.Item("x", "X", "", tmp_path, [_file(srv)]).have_bytes() == have
    asked = len(srv.ranges_asked)
    again = []
    md.fetch_file(_file(srv), tmp_path, on_bytes=again.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(again) == len(DATA) - have
    assert all(not _inside(srv.ranges_asked[asked:], a, b) for a, b in side["done"])


def test_checksum_mismatch_throws_the_part_and_list_away(server, tmp_path):
    srv = server()
    bad = md.File("m.bin", srv.url, len(DATA), "0" * 64)
    with pytest.raises(md.DownloadError, match="checksum"):
        md.fetch_file(bad, tmp_path)
    assert not list(tmp_path.iterdir())


# ------------------------------------------------------------------------------------------ the network
def test_busy_answers_and_drops_are_tried_again(server, tmp_path):
    srv = server(fail=2, drop=3)
    waits = []
    md.fetch_file(_file(srv), tmp_path, on_wait=waits.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA
    assert srv.failed == 2 and srv.dropped == 3
    assert waits[:1] == [True] and waits[-1] is False                # the 503s on the resolve: waiting, then on


def test_drops_mid_piece_go_on_from_where_they_stopped(server, tmp_path):
    srv = server(drop=4)
    got = []
    md.fetch_file(_file(srv), tmp_path, connections=2, on_bytes=got.append)
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(got) == len(DATA)


def test_internet_gone_then_back_carries_on_by_itself(server, tmp_path):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()                                                    # nothing listens there: refused
    f = md.File("m.bin", f"http://127.0.0.1:{port}/resolve/m.bin", len(DATA), hashlib.sha256(DATA).hexdigest())
    job = md.Job([md.Item("x", "X", "", tmp_path, [f])]).start()
    deadline = time.time() + 5
    while job.progress()["state"] != "waiting" and time.time() < deadline:
        time.sleep(0.01)
    p = job.progress()
    assert p["state"] == "waiting" and p["message"] == md.WAITING and p["speed_text"] == ""
    time.sleep(0.2)
    assert job.thread.is_alive()                                     # never gives up
    server(port=port)
    job.thread.join(10)
    assert job.state == "done" and (tmp_path / "m.bin").read_bytes() == DATA


def test_internet_gone_mid_download_waits_then_finishes(server, tmp_path):
    srv = server(delay=0.02)
    port = srv.port
    item = md.Item("x", "X", "", tmp_path, [_file(srv)])
    job = md.Job([item], connections=4).start()
    deadline = time.time() + 5
    while job.progress()["done"] < len(DATA) * 0.3 and time.time() < deadline:
        time.sleep(0.005)
    srv.close()                                                      # the Mac slept or the line went down
    states = set()
    deadline = time.time() + 5
    while "waiting" not in states and time.time() < deadline:
        states.add(job.progress()["state"])
        time.sleep(0.005)
    assert "waiting" in states and job.thread.is_alive()
    server(port=port)                                                # back
    job.thread.join(10)
    assert job.state == "done" and (tmp_path / "m.bin").read_bytes() == DATA
    assert job.progress()["done"] == len(DATA)


def test_expired_address_is_resolved_again(server, tmp_path):
    srv = server(expire=3)
    md.fetch_file(_file(srv), tmp_path, connections=4)
    assert (tmp_path / "m.bin").read_bytes() == DATA and srv.resolves >= 2


def test_refused_for_real_stops_with_a_sentence(server, tmp_path):
    srv = server(deny=True)
    with pytest.raises(md.DownloadError, match=r"refused .*HTTP 403"):
        md.fetch_file(_file(srv), tmp_path)
    srv2 = server()
    missing = md.File("m.bin", srv2.url.replace("resolve", "nope"), len(DATA), "0" * 64)
    with pytest.raises(md.DownloadError, match="HTTP 404"):
        md.fetch_file(missing, tmp_path)


def test_cancel_while_waiting_pauses(tmp_path):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    f = md.File("m.bin", f"http://127.0.0.1:{port}/m.bin", len(DATA), "0" * 64)
    job = md.Job([md.Item("x", "X", "", tmp_path, [f])]).start()
    time.sleep(0.1)
    job.stop()
    job.thread.join(5)
    assert job.state == "paused" and "carry on" in job.message


# ------------------------------------------------------------------------------------------ progress
def test_progress_done_is_right_after_resume(server, tmp_path):
    srv = server(delay=0.01)
    item = md.Item("x", "X", "", tmp_path, [_file(srv)])
    job = md.Job([item], connections=4)
    stop_at = len(DATA) // 2
    orig = job._add

    def add(n):
        orig(n)
        if job.done >= stop_at:
            job.stop()
    job._add = add
    job.run()
    assert job.state == "paused"
    first = job.progress()["done"]
    assert first == item.have_bytes() and 0 < first < len(DATA)      # what it shows is what is kept
    job2 = md.Job([item], connections=4)
    assert job2.progress()["done"] == first
    job2.run()
    p = job2.progress()
    assert job2.state == "done" and p["done"] == p["total"] == len(DATA) and p["fraction"] == 1.0


def test_speed_is_smoothed_over_the_last_seconds(tmp_path):
    t = [100.0]
    item = md.Item("x", "X", "", tmp_path, [md.File("m.bin", "u", 10**9, "0" * 64)])
    job = md.Job([item], clock=lambda: t[0])
    job.state = "running"
    for _ in range(50):                    # 5 s at 10 MB/s
        t[0] += 0.1
        job._add(10**6)
    assert abs(job.speed() - 10**7) < 0.5 * 10**6
    for _ in range(40):                    # then 4 s at 1 MB/s: the window forgets the fast part
        t[0] += 0.1
        job._add(10**5)
    assert abs(job.speed() - 10**6) < 0.2 * 10**6
    t[0] += 4                              # nothing for 4 s
    assert job.speed() == 0.0 and job.progress()["speed_text"] == ""


# ------------------------------------------------------------------------------------------ half-done pieces
SLOW = 64 * KB                              # bytes a second per connection: one 64 KB piece takes a second


def test_stop_mid_piece_resumes_from_the_recorded_offsets(server, tmp_path):
    srv = server(rate=SLOW)
    ev, got = threading.Event(), []
    t = threading.Thread(target=lambda: pytest.raises(md.DownloadError, md.fetch_file, _file(srv), tmp_path,
                                                      connections=4, cancel=ev, on_bytes=got.append))
    t.start()
    time.sleep(0.6)                         # every piece is about half done
    ev.set()
    t.join(5)
    side = json.loads((tmp_path / "m.bin.part.json").read_text())
    kept = md.covered(side["done"])
    assert kept == sum(got) and kept > 0                             # nothing that arrived was given back
    ends = [b for _, b in side["done"] if b % md.PIECE and b < len(DATA)]
    assert len(ends) >= 2                                            # half pieces are in the list
    srv.rate = 0
    asked = len(srv.ranges_asked)
    again = []
    md.fetch_file(_file(srv), tmp_path, connections=4, on_bytes=again.append)
    new = srv.ranges_asked[asked:]
    assert (tmp_path / "m.bin").read_bytes() == DATA and sum(again) == len(DATA) - kept
    assert all(any(a == e for a, _ in new) for e in ends)            # each half piece goes on from its byte
    assert all(not _inside(new, a, b) for a, b in side["done"])


def test_a_crash_loses_at_most_the_last_save_per_connection(server, tmp_path, monkeypatch):
    monkeypatch.setattr(md, "SAVE_EVERY_S", 0.2)
    srv = server(rate=SLOW)
    live, crashed = tmp_path / "live", tmp_path / "crashed"
    live.mkdir()
    crashed.mkdir()
    ev, got = threading.Event(), []
    t = threading.Thread(target=lambda: pytest.raises(md.DownloadError, md.fetch_file, _file(srv), live,
                                                      connections=4, cancel=ev, on_bytes=got.append))
    t.start()
    end = time.monotonic() + 30             # until the second round of pieces is about half done
    while sum(got) < 6 * md.PIECE and time.monotonic() < end:
        time.sleep(0.02)
    arrived = sum(got)
    # what a crash leaves: the list as last written, and the data (copied after it, so it holds at least that)
    (crashed / "m.bin.part.json").write_bytes((live / "m.bin.part.json").read_bytes())
    (crashed / "m.bin.part").write_bytes((live / "m.bin.part").read_bytes())
    ev.set()
    t.join(5)
    item = md.Item("x", "X", "", crashed, [_file(srv)])
    kept = item.have_bytes()
    lost = arrived - kept
    assert arrived > 3 * md.PIECE and lost <= 4 * SLOW * (md.SAVE_EVERY_S + 0.15)
    side = json.loads((crashed / "m.bin.part.json").read_text())
    assert any(b % md.PIECE for _, b in side["done"])                # half pieces were written down too
    srv.rate = 0
    job = md.Job([item], connections=4)
    assert job.progress()["done"] == kept
    job.run()
    assert job.state == "done" and (crashed / "m.bin").read_bytes() == DATA


def test_progress_is_live_and_never_goes_back(server, tmp_path):
    srv = server(rate=SLOW)
    item = md.Item("x", "X", "", tmp_path, [_file(srv)])
    job = md.Job([item], connections=4).start()
    seen = []
    for _ in range(12):
        time.sleep(0.05)
        seen.append(job.progress()["done"])
    assert seen[-1] > 0 and seen[-1] < 4 * md.PIECE                  # bytes show before any piece is done
    assert len(set(seen)) > 3 and seen == sorted(seen)
    job.stop()
    job.thread.join(5)
    last = job.progress()["done"]
    assert job.state == "paused" and last >= seen[-1] and last == item.have_bytes()
    srv.rate = 0
    job2 = md.Job([item], connections=4)
    assert job2.progress()["done"] == last                           # the resume starts where it stopped
    job2.start()
    after = []
    while job2.thread.is_alive():
        after.append(job2.progress()["done"])
        time.sleep(0.002)
    after.append(job2.progress()["done"])
    assert after == sorted(after) and after[0] >= last and after[-1] == len(DATA) and job2.state == "done"
