"""The nightly self-check reads the web bench's results from the file the bench writes, not from its printed lines,
and a run that hangs is killed with everything it started. Fakes only: no Chrome, no model."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

import nightly  # noqa: E402


def write(path, results):
    path.write_text(json.dumps({"model": "m", "results": results}))


def test_tasks_come_from_the_results_file_even_without_a_first_action(tmp_path):
    f = tmp_path / "r.json"
    write(f, [{"name": "a", "ok": True, "total": 3.2, "first_action": 1.1},
              {"name": "b", "ok": False, "total": 4.0, "first_action": None},      # printed "-" for it: the old regex lost it
              {"name": "c", "ok": False, "total": 0, "note": "crash boom"}])        # printed no timings at all
    t = nightly.bench_tasks(f)
    assert t == {"a": {"ok": True, "total": 3.2, "first": 1.1}, "b": {"ok": False, "total": 4.0, "first": 0.0},
                 "c": {"ok": False, "total": 0.0, "first": 0.0}}


def test_a_missing_or_broken_file_is_no_tasks(tmp_path):
    assert nightly.bench_tasks(tmp_path / "none.json") == {}
    (tmp_path / "bad.json").write_text("{not json")
    assert nightly.bench_tasks(tmp_path / "bad.json") == {}


def test_bench_reports_what_a_cut_short_run_finished(monkeypatch):
    def fake_run(cmd, timeout, env=None):
        write(Path(env["NOVA_BENCH_JSON"]), [{"name": "a", "ok": True, "total": 2.0, "first_action": 1.0}])
        return -1, "timed out\npartial output", 1500.0
    monkeypatch.setattr(nightly, "run", fake_run)
    b = nightly.bench()
    assert list(b["tasks"]) == ["a"] and b["ok"] is True and "why" not in b


def test_bench_that_wrote_nothing_says_why(monkeypatch):
    monkeypatch.setattr(nightly, "run", lambda cmd, timeout, env=None: (1, "Traceback\nImportError: nope\n", 5.0))
    b = nightly.bench()
    assert b["tasks"] == {} and b["ok"] is False and "ImportError: nope" in b["why"]
    now = {"tests": {"ok": True, "failed": [], "summary": ""}, "bench": b}
    assert any("did not run: " in p and "ImportError" in p for p in nightly.compare(now, None))


def test_run_kills_the_whole_process_group_on_timeout(tmp_path):
    marker = tmp_path / "child-alive"
    child = tmp_path / "child.py"
    child.write_text(f"import time\ntime.sleep(3)\nopen({str(marker)!r}, 'w').close()\n")
    # the parent starts a child that would keep the output open and write a file later; a timeout must stop both
    parent = tmp_path / "parent.py"
    parent.write_text(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {str(child)!r}])\ntime.sleep(30)\n")
    rc, out, secs = nightly.run([sys.executable, str(parent)], timeout=1)
    assert rc == -1 and out.startswith("timed out") and secs < 2.5
    import time
    time.sleep(3.5)
    assert not marker.exists()


def test_run_returns_output_and_env(tmp_path):
    rc, out, _ = nightly.run([sys.executable, "-c", "import os;print(os.environ['X_NIGHTLY'])"], timeout=20, env={"X_NIGHTLY": "hi"})
    assert rc == 0 and out.strip() == "hi"
