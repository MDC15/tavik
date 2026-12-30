"""Runtime dimensional values and small helpers."""
from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class Quantity:
    dimension: str
    base_value: float
    display_unit: str

    def __str__(self) -> str:
        scales = {
            "Duration": {"ns": 1, "us": 1_000, "ms": 1_000_000, "s": 1_000_000_000},
            "Bytes": {"b": 1, "kb": 1_000, "mb": 1_000_000, "gb": 1_000_000_000},
            "Length": {"px": 1}, "Frequency": {"hz": 1, "fps": 1}, "Percent": {"%": 1},
        }
        n = self.base_value / scales[self.dimension][self.display_unit]
        return f"{n:g}{self.display_unit}"


def quantity_from_literal(value: int | float, suffix: str) -> tuple[Quantity, str]:
    dims = {
        "ns": ("Duration", 1), "us": ("Duration", 1_000), "ms": ("Duration", 1_000_000), "s": ("Duration", 1_000_000_000),
        "b": ("Bytes", 1), "kb": ("Bytes", 1_000), "mb": ("Bytes", 1_000_000), "gb": ("Bytes", 1_000_000_000),
        "px": ("Length", 1), "hz": ("Frequency", 1), "fps": ("Frequency", 1), "%": ("Percent", 1),
    }
    dim, scale = dims[suffix]
    return Quantity(dim, float(value) * scale, suffix), dim
