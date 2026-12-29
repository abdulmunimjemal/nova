"""Nova's own memory, and which piece of work made it jump.

    now_mb()            physical footprint in MB (what Activity Monitor shows as Memory)
    peak_mb()           the highest it has been since Nova started
    with watch("job keep warm"): ...
                        one log line when the work raised memory, or the peak, by JUMP_MB or more

Read through proc_pid_rusage: microseconds, no subprocess. None where it cannot be read.
"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import os

from novakit.core.log import log

JUMP_MB = 300
_RUSAGE_INFO_V4 = 4
_MB = 1024 * 1024
_libproc = None
_U64 = ctypes.c_uint64


class _RUsageV4(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, _U64) for n in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size",
        "resident_size", "phys_footprint", "proc_start_abstime", "proc_exit_abstime",
        "child_user_time", "child_system_time", "child_pkg_idle_wkups", "child_interrupt_wkups",
        "child_pageins", "child_elapsed_abstime", "diskio_bytesread", "diskio_byteswritten",
        "cpu_time_qos_default", "cpu_time_qos_maintenance", "cpu_time_qos_background", "cpu_time_qos_utility",
        "cpu_time_qos_legacy", "cpu_time_qos_user_initiated", "cpu_time_qos_user_interactive",
        "billed_system_time", "serviced_system_time", "logical_writes", "lifetime_max_phys_footprint",
        "instructions", "cycles", "billed_energy", "serviced_energy", "interval_max_phys_footprint",
        "runnable_time")]


def _usage() -> _RUsageV4 | None:
    global _libproc
    try:
        if _libproc is None:
            _libproc = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
        info = _RUsageV4()
        if _libproc.proc_pid_rusage(os.getpid(), _RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
            return None
        return info
    except (OSError, AttributeError):
        return None


def now_mb() -> int | None:
    u = _usage()
    return None if u is None else int(u.phys_footprint // _MB)


def peak_mb() -> int | None:
    u = _usage()
    return None if u is None else int(u.lifetime_max_phys_footprint // _MB)


@contextlib.contextmanager
def watch(what: str, say=log):
    """Around one piece of work: says when it raised Nova's memory, or its peak, by JUMP_MB or more."""
    before = _usage()
    try:
        yield
    finally:
        after = _usage()
        if before is not None and after is not None:
            grew = (after.phys_footprint - before.phys_footprint) // _MB
            peak = (after.lifetime_max_phys_footprint - before.lifetime_max_phys_footprint) // _MB
            if grew >= JUMP_MB or peak >= JUMP_MB:
                try:
                    say(f"  (memory: {what} raised Nova from {before.phys_footprint // _MB} to "
                        f"{after.phys_footprint // _MB} MB, peak {after.lifetime_max_phys_footprint // _MB} MB)")
                except Exception:
                    pass
