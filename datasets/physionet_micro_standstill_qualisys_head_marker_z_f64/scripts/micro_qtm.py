"""Parser for the Qualisys Track Manager (QTM) 3D TSV exports of the MICRO
standstill releases (used by download_check and build; verify has its own
independent parser).

Layout (both years): 10 'KEY<TAB>value...' header lines (NO_OF_FRAMES ...
MARKER_NAMES), one column-name row '<marker> X<TAB><marker> Y<TAB><marker> Z
...<TAB>' (trailing tab), then NO_OF_FRAMES data rows of 3 * NO_OF_MARKERS
tab-separated decimals with exactly 3 fractional digits, CRLF line endings.
Columns are mapped by name, never by position.
"""
from __future__ import annotations

import re

import micro_pins as P

TOKEN_RE = re.compile(r"-?[0-9]+\.[0-9]{3}")
AXES = ("X", "Y", "Z")


def split_lines(text: str) -> list[str]:
    lines = text.split("\n")
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def parse_header(lines: list[str], pin: dict) -> tuple[dict, list[str], int]:
    """Return (header dict, marker names, index of first data line)."""
    header: dict[str, list[str]] = {}
    keys: list[str] = []
    i = 0
    while i < len(lines):
        f = lines[i].split("\t")
        if f[0] not in P.HEADER_KEYS:
            break
        if f[0] in header:
            raise ValueError(f"{pin['file']}: duplicate header key {f[0]}")
        header[f[0]] = f[1:]
        keys.append(f[0])
        i += 1
    if keys != P.HEADER_KEYS:
        raise ValueError(f"{pin['file']}: header keys {keys} != expected {P.HEADER_KEYS}")
    frames = int(header["NO_OF_FRAMES"][0])
    n_markers = int(header["NO_OF_MARKERS"][0])
    markers = [m for m in header["MARKER_NAMES"] if m != ""]
    if frames != pin["frames"]:
        raise ValueError(f"{pin['file']}: NO_OF_FRAMES {frames} != pinned {pin['frames']}")
    if markers != pin["markers"] or len(markers) != n_markers:
        raise ValueError(f"{pin['file']}: MARKER_NAMES {markers} (NO_OF_MARKERS {n_markers}) != pinned {pin['markers']}")
    if header["FREQUENCY"][0] != P.FREQUENCY_VALUES[pin["year"]]:
        raise ValueError(f"{pin['file']}: FREQUENCY {header['FREQUENCY']}")
    if header["DATA_INCLUDED"][0] != "3D" or header["NO_OF_ANALOG"][0] != "0":
        raise ValueError(f"{pin['file']}: unexpected DATA_INCLUDED/NO_OF_ANALOG")
    if len(set(markers)) != len(markers):
        raise ValueError(f"{pin['file']}: duplicate marker names")
    if i >= len(lines):
        raise ValueError(f"{pin['file']}: no column-name row")
    cols = lines[i].split("\t")
    if cols and cols[-1] == "":
        cols = cols[:-1]
    expected = [f"{m} {a}" for m in markers for a in AXES]
    if cols != expected:
        raise ValueError(f"{pin['file']}: column-name row does not match MARKER_NAMES x XYZ")
    return header, markers, i + 1


def parse_tsv(text: str, pin: dict, want_markers: list[str] | None = None) -> dict:
    """Parse one QTM TSV. Returns {'markers', 'frames', 'z': {marker: [float]},
    'triple_zero': {marker: count}} for the requested markers (default: all
    participant markers). Every token of every row is validated."""
    lines = split_lines(text)
    _, markers, start = parse_header(lines, pin)
    if want_markers is None:
        want_markers = P.participant_markers(markers)
    col_names = [f"{m} {a}" for m in markers for a in AXES]
    pos = {name: k for k, name in enumerate(col_names)}
    ncols = len(col_names)
    zcol = {m: pos[f"{m} Z"] for m in want_markers}
    xcol = {m: pos[f"{m} X"] for m in want_markers}
    ycol = {m: pos[f"{m} Y"] for m in want_markers}
    z = {m: [] for m in want_markers}
    triple_zero = {m: 0 for m in want_markers}
    data = lines[start:]
    if len(data) != pin["frames"]:
        raise ValueError(f"{pin['file']}: {len(data)} data rows != NO_OF_FRAMES {pin['frames']}")
    fullmatch = TOKEN_RE.fullmatch
    for r, line in enumerate(data):
        f = line.split("\t")
        if f and f[-1] == "":
            f.pop()
        if len(f) != ncols:
            raise ValueError(f"{pin['file']}: data row {r + 1} has {len(f)} fields, expected {ncols}")
        for tok in f:
            if fullmatch(tok) is None:
                raise ValueError(f"{pin['file']}: data row {r + 1} bad token {tok!r}")
        for m in want_markers:
            zv = float(f[zcol[m]])
            z[m].append(zv)
            if zv == 0.0 and float(f[xcol[m]]) == 0.0 and float(f[ycol[m]]) == 0.0:
                triple_zero[m] += 1
    return {"markers": markers, "frames": len(data), "z": z, "triple_zero": triple_zero}
