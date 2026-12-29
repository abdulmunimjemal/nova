"""The calculate tool: exact answers for plain math, and anything that is not plain math refused without running."""
import time

import pytest

from novakit.agent import policy
from novakit.brain import tools
from novakit.hands import calc


@pytest.mark.parametrize("expr, answer", [
    ("(1250 * 0.15) + 40", "227.5"),
    ("0.1 + 0.2", "0.3"),
    ("17 % 5", "2"),
    ("2 ^ 10", "1024"),
    ("sqrt(144) * 3", "36"),
    ("round(pi, 4)", "3.1416"),
    ("120 ÷ 8 × 3", "45"),
    ("-(3 - 10) // 2", "3"),
    ("max(4, 9, 2) - min(4, 9, 2)", "7"),
    ("123456789 * 987654321", "121932631112635269"),
])
def test_plain_math_is_exact(expr, answer):
    assert calc.run(expr).endswith(f"= {answer}")


@pytest.mark.parametrize("expr", [
    "__import__('os').system('ls')",
    "open('/etc/passwd').read()",
    "().__class__",
    "x + 1",
    "[1, 2][0]",
    "'a' * 3",
    "lambda: 1",
    "round(2.5, ndigits=1)",
])
def test_anything_but_math_is_refused(expr):
    assert calc.run(expr).startswith("Not worked out")


def test_a_huge_power_is_refused_at_once():
    t = time.monotonic()
    assert calc.run("9 ** 9 ** 9").startswith("Not worked out")
    assert calc.run("(10 ** 5000) ** 5000").startswith("Not worked out")
    assert time.monotonic() - t < 0.5


def test_dividing_by_zero_and_empty_input_are_said_plainly():
    assert "divides by zero" in calc.run("5 / 0")
    assert calc.run("  ").startswith("Nothing to work out")


def test_the_model_is_offered_it_and_it_only_reads():
    assert any(t["name"] == "calculate" for t in tools.TOOLS)
    assert policy.effect("calculate", {"expression": "1+1"}) == "read"
