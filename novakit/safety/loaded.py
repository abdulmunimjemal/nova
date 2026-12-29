"""Whether Nova's safety gate loaded, and its parts: callers write `from novakit.safety import loaded as safety`,
check `safety.ok` and call `safety.gate.gate(...)`, `safety.approvals.Approvals()` and so on.

One flag for every caller. Before, each module had its own try/except over six safety modules and guarded
on one of them, so a check could pass while the part it called was missing, and a test that turned the gate
off for one module left the others on. When the gate cannot load (never expected), Nova still starts: every
action then asks, and nothing is opened."""

try:
    from novakit.safety import approvals, drawing, frames, gate, opening, remembered, rules, rules_elements, shellcheck
    ok = True
except Exception:
    approvals = drawing = frames = gate = opening = remembered = rules = rules_elements = shellcheck = None
    ok = False
