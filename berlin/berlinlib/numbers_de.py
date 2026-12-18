"""Layer 0: numbers in German notation, for everything a reader sees.

German writes a thousands separator as a full stop and a decimal comma, which is the opposite of
Python's defaults. Every use case needs the same two or three forms, so they live here rather
than as a `replace(",", ".")` in each report -- a blanket replace over a whole sentence would
also turn its commas into full stops, which is exactly the bug this module prevents.
"""
from __future__ import annotations


def thousands(value: float) -> str:
    """A whole number with full stops between the thousands: 1.062.621."""
    return f"{round(value):,}".replace(",", ".")


def decimal(value: float, digits: int = 1) -> str:
    """A number with a decimal comma: 12,8."""
    return f"{value:,.{digits}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def euro(value: float) -> str:
    """A sum of money in whole euro: 8.100 EUR."""
    return f"{thousands(value)} EUR"
