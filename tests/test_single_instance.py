"""One Nova at a time (novakit/app/single.py)."""
import fcntl
import signal

from novakit.app import single


def test_takes_a_free_lock_and_writes_its_pid(tmp_path):
    f = single.take_lock(tmp_path / "nova.lock")
    assert (tmp_path / "nova.lock").read_text().strip().isdigit()
    f.close()


def test_stops_an_older_nova_holding_the_lock(tmp_path):
    path = tmp_path / "nova.lock"
    holder = open(path, "a+")
    fcntl.flock(holder, fcntl.LOCK_EX)
    holder.write("424242")
    holder.flush()
    sent = []

    def kill(pid, sig):
        sent.append((pid, sig))
        holder.close()                      # the old Nova exits and its lock goes away

    f = single.take_lock(path, wait_s=1, kill=kill, command=lambda pid: "python -u /x/nova.py", sleep=lambda s: None)
    assert sent == [(424242, signal.SIGTERM)]
    assert path.read_text().strip() != "424242"
    f.close()


def test_never_signals_a_process_that_is_not_nova(tmp_path):
    path = tmp_path / "nova.lock"
    holder = open(path, "a+")
    fcntl.flock(holder, fcntl.LOCK_EX)
    holder.write("1234")
    holder.flush()
    sent = []
    import threading
    threading.Timer(0.3, holder.close).start()          # it lets go by itself; we only wait
    f = single.take_lock(path, wait_s=0.1, kill=lambda p, s: sent.append(p), command=lambda pid: "/usr/bin/vim")
    assert sent == []
    f.close()


def test_parent_watch_only_under_nova_app_and_stops_when_it_is_gone():
    assert single.watch_parent(getppid=lambda: 77, command=lambda pid: "-zsh") is None
    ppids = iter([77, 77, 1])
    stopped = []
    t = single.watch_parent(getppid=lambda: next(ppids), command=lambda pid: "/Users/x/Applications/Nova.app/Contents/MacOS/Nova",
                            on_orphan=lambda: stopped.append(True), sleep=lambda s: None)
    t.join(2)
    assert stopped == [True]
