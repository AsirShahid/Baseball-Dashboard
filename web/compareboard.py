"""The Compare page's board: one column per player or team picked, one stat per row.

The same file runs on the basketball and baseball sites. A view hands over

  entries  up to four of {"name", "href", "remove", "photo" or "logo" (image URLs), "meta",
           "team" ({"text", "logo", "href"}, optional),
           "hof" ({"text", "short", "title"} from web/honors.py, optional)}
  rows     [{"head", "name", "better", "values": [number or None], "texts": [as shown]}]
           and, between them, {"section": "Career honors"} to head the rows that follow

and build() returns what templates/_compare_board.html draws: each cell's text, whether it is
the best of its row, and where its bar sits. card() is the same board as an SVG, which the
Share button (static/compare.js, static/chartimage.js) turns into a PNG.
"""

from __future__ import annotations

import re

from markupsafe import Markup, escape

COLORS = ["#f97316", "#38bdf8", "#a3e635", "#e879f9"]   # as --c1..--c4 in static/compare.css
# The page's colours (static/app.css :root): the card is drawn outside the page's CSS.
TEXT, DIM, MUTED, GOOD, RAISED, TRACK = "#e8edf5", "#aab3c5", "#717c91", "#3ecf8e", "#171e2c", "#232c3c"
GOLD = "#e3b341"                                          # the Hall of Fame marker, as --gold in static/honors.css


def initials(name: str) -> str:
    words = [word for word in re.split(r"[\s.]+", name or "") if word]
    if not words:
        return ""
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


def _best(values, texts, better) -> set:
    """The cells that read as the row's best. Compared as shown: 36.34 and 36.33 both read
    36.3 and both win; a row where everyone reads the same has no winner."""
    shown = [(value, text) for value, text in zip(values, texts) if value is not None]
    if len(shown) < 2 or len({text for _, text in shown}) < 2:
        return set()
    top = max(value for value, _ in shown) if better else min(value for value, _ in shown)
    top_text = next(text for value, text in shown if value == top)
    return {index for index, (value, text) in enumerate(zip(values, texts))
            if value is not None and text == top_text}


def _bars(values) -> list:
    """(left, width) of each value's bar in percent of a track that runs from the row's lowest
    value (or zero) to its highest (or zero), so a negative +/- grows leftwards from zero."""
    present = [value for value in values if value is not None]
    low, high = min([0.0] + present), max([0.0] + present)
    span = high - low
    out = []
    for value in values:
        if value is None or not span:
            out.append((0.0, 0.0))
            continue
        start, end = sorted(((0.0 - low) / span, (value - low) / span))
        out.append((round(start * 100, 1), round((end - start) * 100, 1)))
    return out


def build(entries, rows, sub: str = "", note: str = "", source: str = "") -> dict:
    people = [dict(entry, color=COLORS[index], initials=initials(entry["name"]))
              for index, entry in enumerate(entries[:len(COLORS)])]
    lines = []
    for row in rows:
        if row.get("section"):
            lines.append({"section": row["section"]})
            continue
        values, texts = row["values"][:len(people)], row["texts"][:len(people)]
        best, bars = _best(values, texts, row.get("better", True)), _bars(values)
        lines.append({"head": row["head"], "name": row.get("name") or "", "cells": [
            None if value is None else {"text": texts[index], "best": index in best,
                                        "left": bars[index][0], "width": bars[index][1]}
            for index, value in enumerate(values)]})
    board = {"entries": people, "rows": lines, "n": len(people), "sub": sub, "note": note,
             "source": source, "title": " vs ".join(person["name"] for person in people)}
    board["card"] = card(board)
    return board


# ------------------------------------------------------------------ the image

def _lines(name: str, limit: int) -> list:
    """A name on one line, or two broken at a space or after a hyphen."""
    if len(name) <= limit:
        return [name]
    first, rest = "", name
    for piece in re.findall(r"[^ -]+[ -]?", name):
        if first and len((first + piece).rstrip()) > limit:
            break
        first, rest = first + piece, rest[len(piece):]
    if not first or not rest:
        first, rest = name[:limit], name[limit:]
    rest = rest.strip()
    if len(rest) > limit + 1:
        rest = rest[:limit].rstrip() + "\u2026"
    return [first.rstrip(), rest]


def card(board) -> Markup:
    """The board as an SVG: a photo or logo and a name over each column, then every row's
    numbers over bars in that column's colour. Explicit colours and sizes only, because the
    image is drawn from a copy that carries no page CSS."""
    people, rows = board["entries"], board["rows"]
    count = len(people)
    if not count:
        return Markup("")
    edge, label = 18, 100
    column = {1: 250, 2: 215, 3: 178, 4: 152}[count]
    radius = 34 if count <= 2 else 28
    size = 15 if count <= 2 else 13.5
    names = [_lines(person["name"], int((column - 14) / (size * 0.56))) for person in people]
    top = 8
    name_y = top + 2 * radius + 28
    meta_y = name_y + (max(len(lines) for lines in names) - 1) * (size + 3) + 17
    hall_y = meta_y + 16                       # the Hall of Fame line, when a pick has one
    rows_y = (hall_y if any(person.get("hof") for person in people) else meta_y) + 16
    step, head = 31, 30                        # a row, and a section heading
    width = edge * 2 + label + column * count
    height = rows_y + sum(head if row.get("section") else step for row in rows) + 6
    track = min(column - 44, 150)
    parts = [f'<svg id="cmp-card" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
             f'width="{width}" height="{height}" role="img">', "<defs>"]
    centres = [edge + label + column * index + column / 2 for index in range(count)]
    for index, centre in enumerate(centres):
        parts.append(f'<clipPath id="cmp-clip-{index}"><circle cx="{centre:.1f}" cy="{top + radius + 3}" r="{radius}"/></clipPath>')
    parts.append("</defs>")
    for index, person in enumerate(people):
        centre, middle = centres[index], top + radius + 3
        parts.append(f'<circle cx="{centre:.1f}" cy="{middle}" r="{radius}" fill="{RAISED}"/>')
        if person.get("photo"):
            parts.append(f'<image href="{escape(person["photo"])}" x="{centre - radius:.1f}" y="{middle - radius}" '
                         f'width="{2 * radius}" height="{2 * radius}" preserveAspectRatio="xMidYMin slice" '
                         f'clip-path="url(#cmp-clip-{index})"/>')
        elif person.get("logo"):
            inner = radius * 1.3
            parts.append(f'<image href="{escape(person["logo"])}" x="{centre - inner / 2:.1f}" y="{middle - inner / 2:.1f}" '
                         f'width="{inner:.1f}" height="{inner:.1f}" preserveAspectRatio="xMidYMid meet"/>')
        else:
            parts.append(f'<text x="{centre:.1f}" y="{middle + radius * 0.22:.1f}" text-anchor="middle" font-size="{radius * 0.62:.1f}" '
                         f'font-weight="650" fill="{DIM}">{escape(person["initials"])}</text>')
        parts.append(f'<circle cx="{centre:.1f}" cy="{middle}" r="{radius + 2.5}" fill="none" stroke="{person["color"]}" stroke-width="2.5"/>')
        for line, text in enumerate(names[index]):
            parts.append(f'<text x="{centre:.1f}" y="{name_y + line * (size + 3):.1f}" text-anchor="middle" font-size="{size}" '
                         f'font-weight="650" fill="{TEXT}">{escape(text)}</text>')
        meta = " \u00b7 ".join(text for text in ((person.get("team") or {}).get("text"), person.get("meta")) if text)
        if meta:
            parts.append(f'<text x="{centre:.1f}" y="{meta_y:.1f}" text-anchor="middle" font-size="11" fill="{MUTED}">{escape(meta)}</text>')
        if person.get("hof"):
            hall = person["hof"]["text"] if column >= 178 else person["hof"]["short"]
            parts.append(f'<text x="{centre:.1f}" y="{hall_y:.1f}" text-anchor="middle" font-size="11" font-weight="650" '
                         f'fill="{GOLD}">{escape(hall)}</text>')
    y = rows_y - step
    for row in rows:
        y += step
        parts.append(f'<line x1="{edge}" x2="{width - edge}" y1="{y}" y2="{y}" stroke="{TRACK}" stroke-width="1"/>')
        if row.get("section"):
            parts.append(f'<text x="{edge}" y="{y + 20}" font-size="10.5" font-weight="700" letter-spacing="0.8" '
                         f'fill="{MUTED}">{escape(row["section"].upper())}</text>')
            y += head - step                   # the next row starts a heading's height lower
            continue
        parts.append(f'<text x="{edge}" y="{y + 20}" font-size="12" font-weight="650" fill="{DIM}">{escape(row["head"])}</text>')
        for index, cell in enumerate(row["cells"]):
            centre = centres[index]
            if cell is None:
                parts.append(f'<text x="{centre:.1f}" y="{y + 20}" text-anchor="middle" font-size="13" fill="{MUTED}">\u2013</text>')
                continue
            fill, weight = (GOOD, 700) if cell["best"] else (TEXT, 550)
            parts.append(f'<text x="{centre:.1f}" y="{y + 15}" text-anchor="middle" font-size="13.5" font-weight="{weight}" '
                         f'fill="{fill}">{escape(cell["text"])}</text>')
            left = centre - track / 2
            parts.append(f'<rect x="{left:.1f}" y="{y + 21}" width="{track}" height="4" rx="2" fill="{TRACK}"/>')
            if cell["width"]:
                parts.append(f'<rect x="{left + track * cell["left"] / 100:.1f}" y="{y + 21}" '
                             f'width="{max(track * cell["width"] / 100, 2):.1f}" height="4" rx="2" fill="{people[index]["color"]}"/>')
    parts.append("</svg>")
    return Markup("".join(parts))
