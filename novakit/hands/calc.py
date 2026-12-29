"""Exact arithmetic for the model, at once and without any app: the calculate tool.

The model writes the expression ("(1250 * 0.15) + 40", "sqrt(2) * 3", "17 % 5"); this reads it as Python syntax and
works out only numbers, the operators below and a few math functions. No names, attributes, calls to anything
else or code: an expression that is not plain math is refused, never run.
"""
from __future__ import annotations

import ast
import math
import operator

TOOL = {
    "name": "calculate",
    "description": "Exact math at once, nothing opens: + - * / // % ** and parentheses, and the functions sqrt, abs, round, "
                   "floor, ceil, log, log10, exp, sin, cos, tan, min, max, and pi, e. Write the expression yourself (25% of 80 "
                   "is 0.25 * 80). Use it for any sum you would otherwise work out in your head, instead of opening Calculator.",
    "strict": True,
    "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"],
                     "additionalProperties": False},
}

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil, "log": math.log,
          "log10": math.log10, "exp": math.exp, "sin": math.sin, "cos": math.cos, "tan": math.tan, "min": min, "max": max}
_CONSTS = {"pi": math.pi, "e": math.e}
MAX_DIGITS = 10_000         # a power with a longer result (9 ** 9 ** 9) would never finish
MAX_CHARS = 500


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(left) > 1 and abs(right) * math.log10(abs(left)) > MAX_DIGITS:
            raise ValueError("the result is too large")
        return _BINARY[type(node.op)](left, right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
            and not node.keywords):
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("only numbers, + - * / // % ** and the listed functions")


def _say(v) -> str:
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.10g}"
    return str(v)


def run(expression: str) -> str:
    text = str(expression or "").strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    if not text:
        return "Nothing to work out: give the expression."
    if len(text) > MAX_CHARS:
        return "Not worked out: the expression is too long."
    try:
        return f"{text} = {_say(_eval(ast.parse(text, mode='eval')))}"
    except ZeroDivisionError:
        return f"Not worked out: {text} divides by zero."
    except (SyntaxError, ValueError, TypeError, OverflowError) as e:
        return f"Not worked out ({e or type(e).__name__}): {text}"
