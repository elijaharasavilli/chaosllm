"""Score badge: a small SVG (or a shields.io endpoint JSON) showing the resilience score."""

from __future__ import annotations

import html
import json

from .runner import Report

_COLORS = {"A": "#4c9a2a", "B": "#97c40f", "C": "#dfb317", "D": "#fe7d37", "F": "#e05d44", "-": "#9f9f9f"}
_NAMES = {"A": "brightgreen", "B": "green", "C": "yellow", "D": "orange", "F": "red", "-": "lightgrey"}


def _width(text: str) -> int:
    """Rough text width in px for 11px Verdana (good enough for a badge)."""
    return int(sum(7.4 if c.isupper() or c.isdigit() else 6.2 for c in text)) + 10


def message(rep: Report) -> str:
    return "failed to start" if rep.aborted else f"{rep.score:g}/100 ({rep.grade})"


def to_svg(rep: Report, label: str = "chaos score") -> str:
    msg = message(rep)
    color = _COLORS[rep.grade]
    lw, mw = _width(label), _width(msg)
    w = lw + mw
    e = html.escape
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" '
        f'aria-label="{e(label)}: {e(msg)}"><title>{e(label)}: {e(msg)}</title>'
        '<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        '<stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{mw}" height="20" fill="{color}"/>'
        f'<rect width="{w}" height="20" fill="url(#s)"/></g>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        'text-rendering="geometricPrecision" font-size="11">'
        f'<text x="{lw / 2}" y="14">{e(label)}</text><text x="{lw + mw / 2}" y="14">{e(msg)}</text></g></svg>\n'
    )


def to_shields_json(rep: Report, label: str = "chaos score") -> str:
    """Endpoint format for https://img.shields.io/endpoint?url=..."""
    return json.dumps({"schemaVersion": 1, "label": label, "message": message(rep),
                       "color": _NAMES[rep.grade]}, indent=2) + "\n"


def write(rep: Report, path: str) -> None:
    lower = path.lower()
    if lower.endswith(".svg"):
        text = to_svg(rep)
    elif lower.endswith(".json"):
        text = to_shields_json(rep)
    else:
        raise ValueError("badge path must end with .svg or .json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
