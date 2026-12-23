#!/usr/bin/env python3
"""Pure-stdlib ENDF-6 MF7/MT4 (thermal scattering law, incoherent inelastic) reader.

Only what this recipe needs:

* ENDF 11-character floats without an 'E' ('1.904543+0', '1.12329-11',
  '1.0-300', '-1.2+3'), plain decimals ('2.01963312'), Fortran 'D'/'E'
  exponents, and blank fields (ENDF convention: blank numeric field = 0).
* MF7/MT4 layout (ENDF-102, section 7.4):

    HEAD  [MAT,7,4/ ZA, AWR, 0, LAT, LASYM, 0]
    LIST  [MAT,7,4/ 0, 0, LLN, 0, NI, NS / B(1..NI)]
    TAB2  [MAT,7,4/ 0, 0, 0, 0, NR, NB / beta interpolation]
    for each beta (NB times):
      TAB1 [MAT,7,4/ T0, beta, LT, 0, NR, NP / alpha interp / (alpha_i, S_i) x NP]
      LIST [MAT,7,4/ T_k, beta, LI, 0, NP, 0 / S(alpha_i, beta, T_k)]  x LT
    (then the effective-temperature TAB1 records, which are not read)

`read_mt4_first_temperature` returns only the S values of the first tabulated
temperature (T0), beta-major (file order) with alpha ascending inside each
beta, plus metadata.  Nothing is interpolated, rescaled or exponentiated.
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
            if not m or not m.group(1) or m.group(1) in "+-." or not any(ch.isdigit() for ch in m.group(1)):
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
    """MAT/MF/MT control fields; (-1,-1,-1) for free-form lines such as some tape IDs."""
    line = line.rstrip("\r\n").ljust(80)
    try:
        return endf_int(line[66:70]), endf_int(line[70:72]), endf_int(line[72:75])
    except EndfError:
        return -1, -1, -1


class _Mt4Lines:
    """Iterator over the 80-column lines of the MF7/MT4 section only."""

    def __init__(self, lines: Iterable[str]):
        self._it = iter(lines)
        self.mat = None
        self.first = None
        for line in self._it:
            mat, mf, mt = mat_mf_mt(line)
            if mf == 7 and mt == 4:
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
            if mf != 7 or mt != 4 or mat != self.mat:
                raise EndfError(f"MF7/MT4 section ended early (MAT/MF/MT {mat}/{mf}/{mt})")
            return line
        raise EndfError("unexpected end of file inside MF7/MT4")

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


def read_mt4_first_temperature(lines: Iterable[str]) -> dict:
    """Return dict(values=[S...], meta...) for the first temperature of MF7/MT4."""
    rd = _Mt4Lines(lines)
    if not rd.found:
        return {"has_mt4": False}
    counters: dict = {"blank_fields": 0}
    head = rd.cont()
    za = endf_float(head[0])
    awr = endf_float(head[1])
    lat = endf_int(head[3])
    lasym = endf_int(head[4])
    blist = rd.cont()
    lln = endf_int(blist[2])
    ni = endf_int(blist[4])
    ns = endf_int(blist[5])
    if ni <= 0 or ni > 6 * 50:
        raise EndfError(f"implausible B(n) count NI={ni}")
    bvals = rd.floats(ni, counters)
    tab2 = rd.cont()
    nr_b = endf_int(tab2[4])
    nb = endf_int(tab2[5])
    if nb <= 0 or nr_b <= 0:
        raise EndfError(f"bad beta TAB2 NR={nr_b} NB={nb}")
    rd.ints(2 * nr_b)
    values: list[float] = []
    t0 = None
    lt0 = None
    np_set = set()
    alpha_ascending = True
    beta_prev = None
    beta_ascending = True
    temps_other: list[float] | None = None
    for ib in range(nb):
        h = rd.cont()
        temp = endf_float(h[0])
        beta = endf_float(h[1])
        lt = endf_int(h[2])
        nr = endf_int(h[4])
        np_ = endf_int(h[5])
        if np_ <= 0 or nr <= 0:
            raise EndfError(f"bad TAB1 at beta index {ib}: NR={nr} NP={np_}")
        if t0 is None:
            t0, lt0 = temp, lt
        elif temp != t0 or lt != lt0:
            raise EndfError(f"inconsistent T0/LT at beta index {ib}: {temp}/{lt} vs {t0}/{lt0}")
        if beta_prev is not None and not beta > beta_prev:
            beta_ascending = False
        beta_prev = beta
        rd.ints(2 * nr)
        pairs = rd.floats(2 * np_, counters)
        alphas = pairs[0::2]
        if any(not alphas[i + 1] > alphas[i] for i in range(len(alphas) - 1)):
            alpha_ascending = False
        values.extend(pairs[1::2])
        np_set.add(np_)
        these_temps = []
        for _ in range(lt):
            lh = rd.cont()
            these_temps.append(endf_float(lh[0]))
            npl = endf_int(lh[4])
            if npl != np_:
                raise EndfError(f"LIST NP {npl} != TAB1 NP {np_} at beta index {ib}")
            rd.skip_values(npl)
        if temps_other is None:
            temps_other = these_temps
    return {
        "has_mt4": True,
        "mat": rd.mat,
        "za": za,
        "awr": awr,
        "lat": lat,
        "lasym": lasym,
        "lln": lln,
        "ni": ni,
        "ns": ns,
        "b": bvals,
        "n_beta": nb,
        "n_alpha": sorted(np_set),
        "lt": lt0,
        "temperature_k": t0,
        "other_temperatures_k": temps_other or [],
        "alpha_strictly_ascending": alpha_ascending,
        "beta_strictly_ascending": beta_ascending,
        "blank_fields": counters["blank_fields"],
        "values": values,
    }


def iter_text_lines(binary_stream) -> Iterator[str]:
    return io.TextIOWrapper(binary_stream, encoding="ascii", errors="strict", newline=None)
