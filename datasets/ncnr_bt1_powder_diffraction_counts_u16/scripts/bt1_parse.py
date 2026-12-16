#!/usr/bin/env python3
"""Parser for NCNR BT-1 ICP raw step-scan files (*.bt1), pure stdlib.

Layout (ICP 'RAW' neutron file, verified 1994-2021):

  line 1  'name' 'date' ... Mon Prf 'NEUT' #pts 'RAW'
  line 2  column captions
  line 3  free-text sample description
  line 4  numeric parameters; token 7 = wavelength (A), token 11 = #Det
  line 5  captions
  ...     collimation / motor lines, 'Mot:' caption, detector efficiency
          floats, 'Detector Relative Scalefactors  <MONO>' + floats,
          'Detector Relative Zero Angles  <MONO>' (+ floats in some files),
          'Data in 'N' Detector Blocks with N = #scl'
  body    either
          (block layout)  per step: '$ M4= <angle> ...' line, then (from
                          late 1997 on) one '$' line of auxiliary numbers
                          (NOT counts; present for all steps or none), then
                          exactly #Det comma-separated counts wrapped over
                          one or more lines (1996-97 files end each line
                          with a trailing comma). ICP message lines that
                          contain letters ('$ Stat Fail: ...', '$Rocking
                          motor ...', final '$ <timestamp>') may stand
                          between steps and are skipped;
          (stream layout) 1994-96 files: no '$' lines; step-major counts
                          (#Det per step) wrapped over lines; total must be
                          a multiple of #Det.
          In both layouts the number of steps may be below header #pts
          (scan stopped early) but never above it.

parse() returns the header fields (including the 'NEUT'/'TIME' preset tag
and the 'RAW' type, which callers filter on) and the count matrix as a list
of steps, each a list of #Det ints. Any structural irregularity raises
BT1Error.
"""
from __future__ import annotations

import re

LINE1_RE = re.compile(
    r"^'(?P<name>[^']*)'\s+'(?P<date>[^']*)'\s+(?P<mid>.*?)\s+(?P<mon>[0-9.Ee+-]+)\s+"
    r"(?P<prf>-?\d+)\s+'(?P<tag>[A-Za-z]+)'\s+(?P<npts>\d+)\s+'(?P<type>[A-Za-z]+)'\s*$"
)
COUNT_LINE_RE = re.compile(r"^[0-9, ]+$")
AUX_LINE_RE = re.compile(r"^\$[0-9 .+-]*$")
MSG_LINE_RE = re.compile(r"^\$.*[A-Za-z]")
NON_ANGLE_STEP_RE = re.compile(r"^\$\s*[A-Z][A-Za-z0-9]*=\s*-?[0-9.]")
U16_MAX = 65535


class BT1Error(ValueError):
    pass


class BT1NotAngleScan(BT1Error):
    """Step lines carry no 'M4=' 2-theta position (e.g. '$  T= ...' temperature
    scans or '$  C= ...' fixed-position time scans): not a diffraction step scan."""


def parse(text: str) -> dict:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and lines[-1].strip() == "":
        lines.pop()
    if len(lines) < 12:
        raise BT1Error("too few lines")
    m = LINE1_RE.match(lines[0].strip())
    if not m:
        raise BT1Error("line 1 does not match the ICP header pattern")
    npts = int(m.group("npts"))
    try:
        mon = float(m.group("mon"))
    except ValueError as exc:
        raise BT1Error("bad monitor field") from exc
    prf = int(m.group("prf"))
    p4 = lines[3].split()
    if len(p4) < 12:
        raise BT1Error("line 4 has fewer than 12 tokens")
    try:
        wavelength = float(p4[7])
        ndet = int(p4[11])
    except ValueError as exc:
        raise BT1Error("line 4 wavelength/#Det not numeric") from exc
    if ndet < 1 or ndet > 64:
        raise BT1Error(f"implausible #Det {ndet}")

    mono = ""
    data_start = None
    for i, line in enumerate(lines[:80]):
        s = line.strip()
        if s.startswith("Detector Relative Scalefactors"):
            rest = s[len("Detector Relative Scalefactors"):].split()
            mono = rest[-1].upper() if rest else ""
        if s.startswith("Data in"):
            data_start = i + 1
            break
    if data_start is None:
        raise BT1Error("no 'Data in' line")

    body = lines[data_start:]
    steps: list[list[int]] = []
    angles: list[float] = []
    n_messages = 0
    block_layout = any(ln.startswith("$ M4=") or ln.startswith("$M4=") for ln in body)
    if not block_layout and any(NON_ANGLE_STEP_RE.match(ln) for ln in body):
        raise BT1NotAngleScan("step lines without an M4= angle (temperature/fixed-position scan)")
    if block_layout:
        aux_flags = set()
        i = 0
        n = len(body)
        while i < n:
            ln = body[i]
            if ln.startswith("$") and "M4=" in ln[:6]:
                try:
                    angles.append(float(ln.split("M4=", 1)[1].split()[0]))
                except (ValueError, IndexError) as exc:
                    raise BT1Error(f"bad M4 line {ln!r}") from exc
                i += 1
                # zero or one auxiliary '$' line of numbers (not counts);
                # presence must be consistent within the file
                has_aux = i < n and bool(AUX_LINE_RE.match(body[i]))
                aux_flags.add(has_aux)
                if has_aux:
                    i += 1
                vals: list[int] = []
                while i < n and not body[i].startswith("$"):
                    s = body[i].strip()
                    if s:
                        if not COUNT_LINE_RE.match(s):
                            raise BT1Error(f"non-count line in step block: {s[:60]!r}")
                        vals.extend(int(t) for t in s.split(",") if t.strip())
                    i += 1
                if len(vals) != ndet:
                    raise BT1Error(f"step {len(steps)} has {len(vals)} counts, expected {ndet}")
                steps.append(vals)
            elif ln.startswith("$") and MSG_LINE_RE.match(ln):
                # ICP message between steps ('$ Stat Fail: ...', '$Rocking
                # motor ...', final '$ <timestamp>'): not counts, skipped
                n_messages += 1
                i += 1
            else:
                if ln.strip():
                    raise BT1Error(f"unexpected line outside a step block: {ln[:60]!r}")
                i += 1
        if len(aux_flags) > 1:
            raise BT1Error("auxiliary '$' line present for some steps only")
    else:
        vals = []
        for ln in body:
            s = ln.strip()
            if not s:
                continue
            if not COUNT_LINE_RE.match(s):
                raise BT1Error(f"non-count line in stream body: {s[:60]!r}")
            vals.extend(int(t) for t in s.split(",") if t.strip())
        if len(vals) % ndet:
            raise BT1Error(f"stream has {len(vals)} counts, not a multiple of #Det {ndet}")
        steps = [vals[k:k + ndet] for k in range(0, len(vals), ndet)]
    if not steps:
        raise BT1Error("no steps")
    if len(steps) > npts:
        raise BT1Error(f"{len(steps)} steps exceed header #pts {npts}")
    return {
        "name": m.group("name"),
        "tag": m.group("tag"),
        "type": m.group("type"),
        "date": m.group("date"),
        "monitor": mon,
        "prefactor": prf,
        "npts_header": npts,
        "ndet": ndet,
        "wavelength": wavelength,
        "mono": mono,
        "layout": "block" if block_layout else "stream",
        "angles": angles,
        "n_messages": n_messages,
        "steps": steps,
    }


def detector_major(steps: list[list[int]]) -> list[int]:
    """Transpose step-major counts to detector-major (detector 1 sweep first)."""
    ndet = len(steps[0])
    return [steps[s][d] for d in range(ndet) for s in range(len(steps))]
