#!/usr/bin/env python3
"""Pure-stdlib ENDF-6 File 33 (neutron cross-section covariance) reader.

Only what this recipe needs (ENDF-102 formats manual, chapter 33):

    per MT section:
      HEAD [MAT,33,MT/ ZA, AWR, 0, MTL, 0, NL]
      NL x subsection:
        CONT [MAT,33,MT/ XMF1, XLFS1, MAT1, MT1, NC, NI]
        NC x  CONT [MAT,33,MT/ 0.0, 0.0, 0, LTY, 0, 0]
              LIST [... / LTY=0: E1,E2,0,0,NCI2,NCI / C_i, MT_i ...]
                   [... / LTY=1-3: E1,E2,MATS,MTS,2*NEI+2,NEI / XMFS,XLFSS,{E_i,V_i}]
        NI x  LIST [MAT,33,MT/ 0.0, 0.0, LT(LS), LB, NT, NE(NP/NER) / data]
      SEND [MAT,33,0]

Kept (relative covariance / relative variance elements only, in file order):

* LB=1     : NT = 2*NP pairs (E_k, F_k); F_1..F_{NP-1} kept (relative
             variances of the diagonal intervals).  F_NP belongs to the upper
             boundary E_NP of the last interval and is a placeholder (normally
             0), so it is dropped and its value counted.
* LB=5     : LS=1 (symmetric): NT = NE*(NE+1)/2, NE energies then the
             NE*(NE-1)/2 upper-triangle values (row-wise), all kept.
             LS=0 (asymmetric): NT = NE*(NE-1)+1, NE energies then (NE-1)^2 values.
* LB=6     : NT = 1 + NER*NEC, NER row energies, NEC column energies, then
             (NER-1)*(NEC-1) values, all kept.

Skipped but structurally consumed (and counted): LB=0 and LB=8 (absolute),
LB=2 (fractional standard-deviation components F_k with relative
Cov = sum_k sum_k' P P F_k F_k', i.e. not covariance elements; ENDF-102),
LB=3 and LB=4 (two-grid relative forms), and every NC-type sub-subsection.

For every kept NI LIST record, `blocks` holds (kept-value count, sha256 of the
kept values packed as '<d'); build.py uses it for near-duplicate selection.
Any other LB, any count inconsistency, any non-monotone energy grid, or a
section whose lines are not consumed exactly raises EndfError: the whole file
fails loudly instead of leaking energies into the stream.  Magnitude is NOT a
reliable leak signal: real evaluations store relative variances up to ~1e9
just above reaction thresholds (e.g. JEFF-4.0 Mn-55 MT856), so values with
|value| >= 1e5 are only counted (abs_ge_1e5_values), never fatal.
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import struct
from typing import Iterable, Iterator

LARGE_VALUE_REPORT = 1.0e5


class EndfError(ValueError):
    pass


_EXP_SPLIT = re.compile(r"^([+-]?[0-9]*\.?[0-9]*)([+-][0-9]+)$")


def endf_float(field: str, counters: dict | None = None) -> float:
    """Parse one 11-character ENDF numeric field exactly as float(decimal text)."""
    text = field.strip()
    if not text:
        if counters is not None:
            counters["blank_fields"] = counters.get("blank_fields", 0) + 1
        return 0.0
    text = text.replace(" ", "")
    try:
        value = float(text)
    except ValueError:
        t = text.replace("D", "e").replace("d", "e")
        try:
            value = float(t)
        except ValueError:
            m = _EXP_SPLIT.match(t)
            if not m or not any(ch.isdigit() for ch in m.group(1)):
                raise EndfError(f"unparseable ENDF float field {field!r}")
            value = float(m.group(1) + "e" + m.group(2))
    if not math.isfinite(value):
        raise EndfError(f"non-finite ENDF float field {field!r}")
    return value


def endf_int(field: str) -> int:
    text = field.strip()
    if not text:
        return 0
    try:
        return int(text)
    except ValueError as exc:
        raise EndfError(f"unparseable ENDF integer field {field!r}") from exc


def control(line: str) -> tuple[int, int, int]:
    """MAT/MF/MT; (-1,-1,-1) for free-form lines (e.g. some tape-ID lines)."""
    s = line.rstrip("\r\n").ljust(80)
    try:
        return endf_int(s[66:70]), endf_int(s[70:72]), endf_int(s[72:75])
    except EndfError:
        return -1, -1, -1


def fields(line: str) -> list[str]:
    s = line.rstrip("\r\n").ljust(80)
    return [s[i * 11:(i + 1) * 11] for i in range(6)]


def iter_mf33_sections(lines: Iterable[str]) -> Iterator[tuple[int, int, list[str]]]:
    """Yield (MAT, MT, data lines) for every MF33 section, SEND lines excluded."""
    cur_key = None
    cur: list[str] = []
    seen: set[int] = set()
    for line in lines:
        mat, mf, mt = control(line)
        key = (mat, mt) if (mf == 33 and mt > 0) else None
        if key != cur_key:
            if cur_key is not None:
                yield cur_key[0], cur_key[1], cur
            cur_key, cur = key, []
            if key is not None:
                if mt in seen:
                    raise EndfError(f"MF33/MT{mt} appears twice")
                seen.add(mt)
        if key is not None:
            cur.append(line)
    if cur_key is not None:
        yield cur_key[0], cur_key[1], cur


class _Section:
    def __init__(self, mt: int, lines: list[str], counters: dict):
        self.mt = mt
        self.lines = lines
        self.pos = 0
        self.counters = counters

    def cont(self) -> list[str]:
        if self.pos >= len(self.lines):
            raise EndfError(f"MF33/MT{self.mt}: section ended early at line {self.pos}")
        f = fields(self.lines[self.pos])
        self.pos += 1
        return f

    def floats(self, n: int) -> list[float]:
        nlines = (n + 5) // 6
        if self.pos + nlines > len(self.lines):
            raise EndfError(f"MF33/MT{self.mt}: LIST of {n} items overruns the section")
        out: list[float] = []
        for k in range(nlines):
            f = fields(self.lines[self.pos + k])
            take = min(6, n - 6 * k)
            out.extend(endf_float(x, self.counters) for x in f[:take])
            for p in f[take:]:
                if p.strip() and endf_float(p) != 0.0:
                    raise EndfError(f"MF33/MT{self.mt}: non-zero padding after LIST end ({p!r})")
        self.pos += nlines
        return out

    def skip(self, n: int) -> None:
        nlines = (n + 5) // 6
        if self.pos + nlines > len(self.lines):
            raise EndfError(f"MF33/MT{self.mt}: skipped LIST of {n} items overruns the section")
        self.pos += nlines


def _nondecreasing(xs: list[float]) -> bool:
    return all(xs[i + 1] >= xs[i] for i in range(len(xs) - 1))


def _check_energies(mt: int, what: str, es: list[float]) -> None:
    if not es or not _nondecreasing(es) or es[0] < 0.0 or es[-1] > 1.0e10:
        raise EndfError(f"MF33/MT{mt}: {what} energy grid not a non-decreasing eV grid "
                        f"(first={es[:3]} last={es[-3:]})")


def read_mf33(lines: Iterable[str]) -> dict:
    """Parse all MF33 sections; return kept relative values (file order) and counters."""
    counters: dict = {
        "blank_fields": 0,
        "sections": 0,
        "subsections": 0,
        "subsections_cross_material": 0,
        "nc_subsubsections": 0,
        "ni_by_lb": {},
        "values_by_lb": {},
        "lb5_ls0": 0,
        "lb5_ls1": 0,
        "values_cross_material": 0,
        "placeholder_nonzero": 0,
        "lumped_mtl_sections": 0,
        "abs_ge_1e5_values": 0,
        "abs_ge_1e5_mts": set(),
    }
    values: list[float] = []
    blocks: list[tuple[int, str]] = []
    mats: set[int] = set()
    mts: list[int] = []
    za = awr = None
    for mat, mt, sec_lines in iter_mf33_sections(lines):
        mats.add(mat)
        mts.append(mt)
        counters["sections"] += 1
        rd = _Section(mt, sec_lines, counters)
        head = rd.cont()
        za, awr = endf_float(head[0]), endf_float(head[1])
        mtl, nl = endf_int(head[3]), endf_int(head[5])
        if mtl != 0:
            counters["lumped_mtl_sections"] += 1
        if nl < 0 or nl > 10000:
            raise EndfError(f"MF33/MT{mt}: implausible NL={nl}")
        for _ in range(nl):
            c = rd.cont()
            mat1, mt1, nc, ni = endf_int(c[2]), endf_int(c[3]), endf_int(c[4]), endf_int(c[5])
            if nc < 0 or ni < 0:
                raise EndfError(f"MF33/MT{mt}: negative NC/NI")
            counters["subsections"] += 1
            cross = mat1 != 0
            if cross:
                counters["subsections_cross_material"] += 1
            for _ in range(nc):
                cc = rd.cont()
                lty = endf_int(cc[3])
                lh = rd.cont()
                npl, n2 = endf_int(lh[4]), endf_int(lh[5])
                if lty == 0:
                    ok = npl == 2 * n2
                elif lty in (1, 2, 3):
                    ok = npl == 2 * n2 + 2
                else:
                    ok = False
                if not ok:
                    raise EndfError(f"MF33/MT{mt}: NC sub-subsection LTY={lty} NPL={npl} N2={n2} inconsistent")
                rd.skip(npl)
                counters["nc_subsubsections"] += 1
            for _ in range(ni):
                lh = rd.cont()
                lt, lb, nt, ne = endf_int(lh[2]), endf_int(lh[3]), endf_int(lh[4]), endf_int(lh[5])
                if nt < 0 or ne < 0:
                    raise EndfError(f"MF33/MT{mt}: negative NT/NE")
                key = str(lb)
                counters["ni_by_lb"][key] = counters["ni_by_lb"].get(key, 0) + 1
                if lb in (0, 1, 2, 8):
                    if nt != 2 * ne:
                        raise EndfError(f"MF33/MT{mt}: LB={lb} NT={nt} != 2*NP={2 * ne}")
                    if lb in (0, 2, 8):
                        rd.skip(nt)
                        continue
                    data = rd.floats(nt)
                    _check_energies(mt, f"LB={lb}", data[0::2])
                    fk = data[1::2]
                    if fk and fk[-1] != 0.0:
                        counters["placeholder_nonzero"] += 1
                    kept = fk[:-1]
                elif lb in (3, 4):
                    if nt != 2 * ne:
                        raise EndfError(f"MF33/MT{mt}: LB={lb} NT={nt} != 2*NP={2 * ne}")
                    rd.skip(nt)
                    continue
                elif lb == 5:
                    if lt == 1:
                        if nt != ne * (ne + 1) // 2:
                            raise EndfError(f"MF33/MT{mt}: LB=5 LS=1 NT={nt} != NE(NE+1)/2 (NE={ne})")
                        counters["lb5_ls1"] += 1
                    elif lt == 0:
                        if nt != ne * (ne - 1) + 1:
                            raise EndfError(f"MF33/MT{mt}: LB=5 LS=0 NT={nt} != NE(NE-1)+1 (NE={ne})")
                        counters["lb5_ls0"] += 1
                    else:
                        raise EndfError(f"MF33/MT{mt}: LB=5 with LS={lt}")
                    data = rd.floats(nt)
                    _check_energies(mt, "LB=5", data[:ne])
                    kept = data[ne:]
                elif lb == 6:
                    ner = ne
                    if ner < 1 or nt < 1 or (nt - 1) % ner != 0:
                        raise EndfError(f"MF33/MT{mt}: LB=6 NT={nt} NER={ner} inconsistent")
                    nec = (nt - 1) // ner
                    data = rd.floats(nt)
                    _check_energies(mt, "LB=6 row", data[:ner])
                    _check_energies(mt, "LB=6 column", data[ner:ner + nec])
                    kept = data[ner + nec:]
                    if len(kept) != (ner - 1) * (nec - 1):
                        raise EndfError(f"MF33/MT{mt}: LB=6 value count mismatch")
                else:
                    raise EndfError(f"MF33/MT{mt}: unsupported LB={lb}")
                nbig = sum(1 for v in kept if abs(v) >= LARGE_VALUE_REPORT)
                if nbig:
                    counters["abs_ge_1e5_values"] += nbig
                    counters["abs_ge_1e5_mts"].add(mt)
                values.extend(kept)
                blocks.append((len(kept), hashlib.sha256(struct.pack(f"<{len(kept)}d", *kept)).hexdigest()))
                counters["values_by_lb"][key] = counters["values_by_lb"].get(key, 0) + len(kept)
                if cross:
                    counters["values_cross_material"] += len(kept)
        if rd.pos != len(sec_lines):
            raise EndfError(f"MF33/MT{mt}: parse consumed {rd.pos} of {len(sec_lines)} lines")
    if len(mats) > 1:
        raise EndfError(f"MF33 sections from several MATs: {sorted(mats)}")
    counters["abs_ge_1e5_mts"] = sorted(counters["abs_ge_1e5_mts"])
    return {
        "has_mf33": bool(mts),
        "mat": next(iter(mats)) if mats else None,
        "za": za,
        "awr": awr,
        "mts": mts,
        "values": values,
        "blocks": blocks,
        **counters,
    }


def iter_text_lines(binary_stream) -> Iterator[str]:
    return io.TextIOWrapper(binary_stream, encoding="latin-1", newline=None)
