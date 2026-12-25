#!/usr/bin/env python3
"""Pure-stdlib ENDF-6 MF6/MT5 reader for Kalbach-Mann (LAW=1, LANG=2) tables.

Only what this recipe needs:

* ENDF 11-character floats without an 'E' ('3.068646-1', '1.000000-19',
  '-1.2345-5'), a space inside the exponent ('1.26000+ 2'), plain decimals,
  explicit 'E'/'e' and Fortran 'D' exponents, and blank fields (ENDF
  convention: blank numeric field = 0, counted).
* MF6/MT5 layout (ENDF-102, chapter 6):

    HEAD  [MAT,6,5/ ZA, AWR, JP, LCT, NK, 0]
    NK x subsection:
      TAB1 [ZAP, AWP, LIP, LAW, NR, NP / interp / (E, yield) x NP]
      LAW=1:  TAB2 [0, 0, LANG, LEP, NR, NE / interp]
              NE x LIST [0, E, ND, NA, NW, NEP / (E', b0, b1..bNA) x NEP],
                        NW = NEP*(NA+2)
      LAW=2:  TAB2 [0, 0, 0, 0, NR, NE / interp], NE x LIST [0, E, LANG, 0, NW, NL]
      LAW=5:  TAB2 [SPI, 0, LIDP, 0, NR, NE / interp], NE x LIST [0, E, LTP, 0, NW, NL]
      LAW=6:  CONT [APSX, 0, 0, 0, 0, NPSX]
      LAW=7:  TAB2 [0, 0, 0, 0, NR, NE / interp]
              NE x ( TAB2 [0, E, 0, 0, NRM, NMU / interp]
                     NMU x TAB1 [0, mu, 0, 0, NRP, NEP / interp / (E', f) x NEP] )
      LAW=0, 3, 4: no body
    SEND  [MAT,6,0]

`read_mf6_mt5` walks every subsection exactly and returns, for LAW=1 LANG=2
subsections only, the continuum tuples' b0 (tuple[1], 1/eV) and r
(tuple[2], dimensionless) in stored order (subsection, incident energy, E').
The first ND tuples of a LIST (discrete lines) are skipped and counted.
"""
from __future__ import annotations

import io
import math
import re
from typing import Iterable, Iterator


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


def fields(line: str) -> list[str]:
    line = line.rstrip("\r\n").ljust(80)
    return [line[i * 11:(i + 1) * 11] for i in range(6)]


def mat_mf_mt(line: str) -> tuple[int, int, int]:
    """MAT/MF/MT control fields; (-1,-1,-1) for free-form lines such as tape IDs."""
    line = line.rstrip("\r\n").ljust(80)
    try:
        return endf_int(line[66:70]), endf_int(line[70:72]), endf_int(line[72:75])
    except EndfError:
        return -1, -1, -1


class _SectionLines:
    """Iterator over the 80-column lines of one MF/MT section (SEND excluded)."""

    def __init__(self, lines: Iterable[str], mf: int, mt: int):
        self._it = iter(lines)
        self.mf, self.mt = mf, mt
        self.mat = None
        self.first = None
        self.header_text: list[str] = []
        for line in self._it:
            mat, lmf, lmt = mat_mf_mt(line)
            if lmf == 1 and lmt == 451 and len(self.header_text) < 12:
                self.header_text.append(line.rstrip("\r\n")[:66])
            if lmf == mf and lmt == mt:
                self.mat = mat
                self.first = line
                break
        self._pending = self.first

    @property
    def found(self) -> bool:
        return self.first is not None

    def next(self) -> str:
        if self._pending is not None:
            line, self._pending = self._pending, None
            return line
        for line in self._it:
            mat, mf, mt = mat_mf_mt(line)
            if mf != self.mf or mt != self.mt or mat != self.mat:
                raise EndfError(f"MF{self.mf}/MT{self.mt} section ended early (MAT/MF/MT {mat}/{mf}/{mt})")
            return line
        raise EndfError(f"unexpected end of file inside MF{self.mf}/MT{self.mt}")

    def at_send(self) -> bool:
        """True if the next line closes the section (MT=0 on the same MAT/MF)."""
        for line in self._it:
            mat, mf, mt = mat_mf_mt(line)
            return mat == self.mat and mf == self.mf and mt == 0
        return False

    def cont(self) -> list[str]:
        return fields(self.next())

    def ints(self, n: int) -> list[int]:
        out: list[int] = []
        while len(out) < n:
            f = self.cont()
            out.extend(endf_int(x) for x in f[: min(6, n - len(out))])
        return out

    def floats(self, n: int, counters: dict) -> list[float]:
        out: list[float] = []
        while len(out) < n:
            f = self.cont()
            out.extend(endf_float(x, counters) for x in f[: min(6, n - len(out))])
        return out

    def skip_values(self, n: int) -> None:
        for _ in range((n + 5) // 6):
            self.next()


def _check_count(name: str, n: int, limit: int = 50_000_000) -> int:
    if n < 0 or n > limit:
        raise EndfError(f"implausible {name}={n}")
    return n


def read_mf6_mt5(lines: Iterable[str]) -> dict:
    """Walk MF6/MT5 and return the LAW=1 LANG=2 continuum b0 and r values."""
    rd = _SectionLines(lines, 6, 5)
    if not rd.found:
        return {"has_mf6_mt5": False, "header_text": rd.header_text}
    counters: dict = {"blank_fields": 0}
    head = rd.cont()
    za = endf_float(head[0])
    awr = endf_float(head[1])
    lct = endf_int(head[3])
    nk = _check_count("NK", endf_int(head[4]), 100_000)
    b0: list[float] = []
    r: list[float] = []
    law_counts: dict[str, int] = {}
    lang1_subsections = 0
    lang2 = []  # per LANG=2 subsection: (ZAP, LIP, NE, tuples)
    discrete_skipped = 0
    for k in range(nk):
        c = rd.cont()
        zap = endf_float(c[0])
        lip = endf_int(c[2])
        law = endf_int(c[3])
        nr = _check_count("NR", endf_int(c[4]))
        np_ = _check_count("NP", endf_int(c[5]))
        rd.ints(2 * nr)
        rd.skip_values(2 * np_)
        law_counts[str(law)] = law_counts.get(str(law), 0) + 1
        if law == 1:
            t = rd.cont()
            lang = endf_int(t[2])
            nr2 = _check_count("NR", endf_int(t[4]))
            ne = _check_count("NE", endf_int(t[5]))
            rd.ints(2 * nr2)
            if lang == 2:
                ntup = 0
                for ie in range(ne):
                    l = rd.cont()
                    nd = endf_int(l[2])
                    na = endf_int(l[3])
                    nw = _check_count("NW", endf_int(l[4]))
                    nep = _check_count("NEP", endf_int(l[5]))
                    if na < 1 or na > 2:
                        raise EndfError(f"subsection {k} ZAP={zap}: LANG=2 with NA={na}")
                    if nw != nep * (na + 2):
                        raise EndfError(f"subsection {k}: NW={nw} != NEP*(NA+2)={nep * (na + 2)}")
                    if nd < 0 or nd > nep:
                        raise EndfError(f"subsection {k}: ND={nd} outside 0..NEP={nep}")
                    v = rd.floats(nw, counters)
                    w = na + 2
                    ep = v[0::w]
                    for i in range(nd + 1, nep):
                        if ep[i] < ep[i - 1]:
                            raise EndfError(f"subsection {k} E index {ie}: E' decreases ({ep[i - 1]} -> {ep[i]})")
                    for j in range(nd, nep):
                        bb = v[j * w + 1]
                        rr = v[j * w + 2]
                        if bb < 0.0:
                            raise EndfError(f"subsection {k} E index {ie}: negative b0 {bb}")
                        if not 0.0 <= rr <= 1.0:
                            raise EndfError(f"subsection {k} E index {ie}: r={rr} outside [0,1]")
                        b0.append(bb)
                        r.append(rr)
                    discrete_skipped += nd
                    ntup += nep - nd
                lang2.append([int(zap), lip, ne, ntup])
            else:
                lang1_subsections += 1
                for _ in range(ne):
                    l = rd.cont()
                    rd.skip_values(_check_count("NW", endf_int(l[4])))
        elif law in (2, 5):
            t = rd.cont()
            nr2 = _check_count("NR", endf_int(t[4]))
            ne = _check_count("NE", endf_int(t[5]))
            rd.ints(2 * nr2)
            for _ in range(ne):
                l = rd.cont()
                rd.skip_values(_check_count("NW", endf_int(l[4])))
        elif law == 6:
            rd.cont()
        elif law == 7:
            t = rd.cont()
            nr2 = _check_count("NR", endf_int(t[4]))
            ne = _check_count("NE", endf_int(t[5]))
            rd.ints(2 * nr2)
            for _ in range(ne):
                t2 = rd.cont()
                nrm = _check_count("NRM", endf_int(t2[4]))
                nmu = _check_count("NMU", endf_int(t2[5]))
                rd.ints(2 * nrm)
                for _ in range(nmu):
                    t3 = rd.cont()
                    nrp = _check_count("NRP", endf_int(t3[4]))
                    nep = _check_count("NEP", endf_int(t3[5]))
                    rd.ints(2 * nrp)
                    rd.skip_values(2 * nep)
        elif law in (0, 3, 4):
            pass
        else:
            raise EndfError(f"subsection {k}: unsupported LAW={law}")
    if not rd.at_send():
        raise EndfError("MF6/MT5 has data after the NK subsections (structure misread)")
    return {
        "has_mf6_mt5": True,
        "header_text": rd.header_text,
        "mat": rd.mat,
        "za": za,
        "awr": awr,
        "lct": lct,
        "nk": nk,
        "law_counts": law_counts,
        "lang1_subsections": lang1_subsections,
        "lang2_subsections": lang2,
        "discrete_skipped": discrete_skipped,
        "blank_fields": counters["blank_fields"],
        "b0": b0,
        "r": r,
    }


def iter_text_lines(binary_stream) -> Iterator[str]:
    return io.TextIOWrapper(binary_stream, encoding="latin-1", newline=None)  # byte-transparent; MF1 comments may hold non-ASCII, numeric fields are still parsed strictly
