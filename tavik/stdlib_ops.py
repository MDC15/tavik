"""Shared pure-Python semantics for the builtin std::string and std::math ops.

The interpreter and optional stack VM use these helpers so scalar strings and
math functions agree with the native LLVM lowering over normal inputs.
"""
from __future__ import annotations

import math
from typing import Any


def utf8_len(value: str) -> int:
    return len(value.encode("utf-8"))


def call_string(operation: str, args: list[Any]) -> Any:
    if operation == "len":
        return utf8_len(args[0])
    if operation == "contains":
        return args[1] in args[0]
    if operation == "starts_with":
        return args[0].startswith(args[1])
    if operation == "ends_with":
        return args[0].endswith(args[1])
    if operation == "concat":
        return args[0] + args[1]
    raise ValueError(f"unknown std::string operation '{operation}'")


def _integral_math(operation: str, value: float) -> int:
    if not math.isfinite(value):
        raise ValueError(f"math::{operation} requires a finite Float")
    return int(math.floor(value) if operation == "floor" else math.ceil(value))


def call_math(operation: str, args: list[Any]) -> Any:
    if operation == "floor":
        return _integral_math("floor", float(args[0]))
    if operation == "ceil":
        return _integral_math("ceil", float(args[0]))
    if operation == "sqrt":
        value = float(args[0])
        if math.isnan(value) or value < 0.0:
            return float("nan")
        return math.sqrt(value)
    if operation == "pow":
        base = float(args[0])
        exponent = float(args[1])
        try:
            return math.pow(base, exponent)
        except OverflowError:
            negative = base < 0 and math.isfinite(exponent) and exponent == int(exponent) and int(exponent) % 2 != 0
            return float("-inf") if negative else float("inf")
        except ValueError:
            if base == 0.0 and exponent < 0:
                return float("inf")
            return float("nan")
    if operation in {"sin", "cos"}:
        value = float(args[0])
        try:
            return math.sin(value) if operation == "sin" else math.cos(value)
        except ValueError:
            return float("nan")
    if operation == "log":
        value = float(args[0])
        if math.isnan(value) or value < 0.0:
            return float("nan")
        if value == 0.0:
            return float("-inf")
        return math.log(value)
    if operation == "exp":
        value = float(args[0])
        try:
            return math.exp(value)
        except OverflowError:
            return float("inf")
    raise ValueError(f"unknown std::math operation '{operation}'")
