#!/usr/bin/env python3
"""NHC ATCF a-deck forecast-aid VMAX (knots) -> raw uint8, one sample per storm file.

Pure standard library. Subcommands:
  selftest                      parser / dedup / exclusion self-test on synthetic a-decks
  check <file.dat.gz> --name N  semantic check of one downloaded a-deck (used by download.sh)
  build  --data-dir D --recipe-dir R
  verify --data-dir D --recipe-dir R

Extraction rule (build and verify agree; verify re-derives with an independent text-based parser):
  * gunzip the storm file, split on b"\\n", drop a trailing b"\\r", skip blank lines
  * fields = comma-split, whitespace-stripped; lines with < 9 fields are skipped (counted)
  * TECH = field 5 (index 4); aids matching EXCLUSION_PATTERNS are dropped (counted per family)
  * TAU = int(field 6), VMAX = int(field 9); a non-integer TAU or VMAX skips the line (counted)
  * DTG = field 3 (10 digits YYYYMMDDHH, otherwise the line is skipped and counted)
  * keep the FIRST line of each (DTG, TECH, TAU) key in stored file order; later lines with
    the same key (RAD 50/64 wind-radii repeats, re-issued blocks) are dropped (counted; a
    differing VMAX on a repeat is counted as a conflict, the first value is kept)
  * VMAX outside 0..255 (physically impossible; e.g. COAL 279 kt in aal042006, COAL 371..860 kt in
    aal082006) is NOT clipped: the line is skipped like a non-integer VMAX (before exclusion and
    dedup, so it never claims a key), counted per TECH, and its text recorded.
  * unreliable aid-in-storm: if more than UNRELIABLE_AID_FRAC of one TECH's (structurally valid) lines
    in a storm file are out of range, ALL of that TECH's lines in that file are dropped (its in-range
    values are not trusted either), counted and recorded. Real case: COAL in aal082006 (103/160).
  * the download check does not judge VMAX range (integrity only); the build is fatal when the
    out-of-range lines exceed OOR_TOTAL_FRAC of all lines in the whole build.
  * output = kept VMAX values in stored order as raw uint8
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8"
SERIES_ID = "adeck_forecast_vmax_kt_u8"
NAME_RE = re.compile(r"^a(al|ep)([0-4][0-9])(\d{4})\.dat\.gz$")
DTG_RE = re.compile(rb"^\d{10}$")
UNRELIABLE_AID_FRAC = 0.05  # > 5 % out-of-range lines for one TECH in one storm file -> drop that aid there
OOR_TOTAL_FRAC = 0.0005     # whole-build tolerance: out-of-range lines / all lines (fatal beyond 0.05 %)

# Rights hygiene: aids that are the direct (tracker) output of a non-US centre's model or of a
# foreign/private AI weather model. Full-match regexes on TECH. Families and code meanings are
# from https://ftp.nhc.noaa.gov/atcf/docs/nhc_techlist.dat (+ .deprecated); EAI*/GDM*/GEN[CI2]/
# GRP* are not in that list and are excluded as a precaution (AIFS / Google DeepMind / GraphCast).
# Deliberately NOT excluded: US-run models and NHC/CIRA statistical or consensus aids that use
# foreign fields as inputs (SHPE, DSPE, LGME, TBDE/TBME/TBSE, HWFE, GFDE, TVCN, GFEX, ...).
EXCLUSION_PATTERNS = [
    # Codes marked (inferred) are absent from nhc_techlist.dat(.deprecated); they were found in
    # the kept-aid inventory of the full build and are excluded as a precaution:
    # ECMF (WMO centre id of ECMWF), ECF[I2] (2008), EMY (2022-24), ECS[15] (JTWC 2014,
    # EC-driven intensity pair), EGGR (2007), EGM[NI2] (2025), JUK[MI2] (JTWC tracker of UKMET),
    # JJGS / JGS[15] (JMA GSM), RJTD (WMO centre id of JMA Tokyo), JEN[SI2] (JTWC, unknown ensemble).
    ("ecmwf_deterministic", r"EC(M|MI|M2|MO|OI|O2|MF|FI|F2|S1|S5)|EMX[I2]?|EMH[I2]?|EHH[I2]|EMY"),
    ("ecmwf_ensemble", r"EEMN|EMN[I234]|EC00|ECME|EN\d\d|EP\d\d|EE\d\d"),
    ("ecmwf_aifs", r"EAI[A-Z0-9]"),
    ("ukmo", r"UKM[I2]?|UKX[I2]?|EGR[RI2]|KEG[RI2]|UE\d\d|UEM[NI2]|A9UK|P9UK|GFDU|GFUI|EGGR|EGM[NI2]|JUK[MI2]"),
    ("cmc", r"CMC[I2]?|CEM[NI2]|CC\d\d|CP\d\d"),
    ("jma", r"JGS[MI215]|JJGS|RJTD|JEN[SI2]"),
    ("google_deepmind_graphcast", r"GDM[A-Z0-9]?|GEN[CI2]|GRP[HI2]"),
]
_EXCL = [(fam, re.compile(rf"(?:{pat})")) for fam, pat in EXCLUSION_PATTERNS]

# US / NHC aids sharing a leading letter with an excluded family; must never be excluded.
US_GUARD = [
    "CARQ", "CLIP", "CLP5", "CONU", "CONE", "CCON", "CHIP", "CHPI", "CHP2", "CHCI", "CHC2",
    "COTC", "COTI", "COT2", "CTCX", "CTCI", "CTC2", "COAL", "COCE", "CEMX", "GENA", "GFDL",
    "GFDI", "GFDN", "GFSO", "GFEX", "GUNA", "GUNS", "ETA", "ETAI", "UWN8", "UWNI", "UW4I",
    "AEMN", "AEMI", "AEM2", "AP01", "AC00", "KBMD", "KCLP", "KSHP",
    "SHPE", "DSPE", "LGME", "TBDE", "TBME", "TBSE", "HWFE", "HWEI", "GFDE", "TVCN", "TVCE",
    "IVCN", "HCCA", "FSSE", "ICON", "NNIB", "NNIC", "RYOC", "JTWC", "JTWI", "OFCL", "OFCI",
    "HWRF", "HMON", "HAFA", "HFSA", "HFAI", "AVNO", "AVNI", "NVGM", "NGX", "NAM", "LGEM",
    "DSHP", "SHIP", "XTRP", "DRCL", "TCLP", "JAVN", "JAVI", "JNGP", "JNGI", "JNVG", "NEMN",
    "NC00", "NP01", "CMES", "CMSD", "AVS1", "NVS1", "GFS1", "WBS1",
]


def excluded_family(tech: str) -> str | None:
    for fam, rx in _EXCL:
        if rx.fullmatch(tech):
            return fam
    return None


def unreliable_techs(n_by_tech: dict, oor_by_tech: dict) -> set:
    # integer form of k > UNRELIABLE_AID_FRAC * n (UNRELIABLE_AID_FRAC = 1/20)
    return {t for t, k in oor_by_tech.items() if k * 20 > n_by_tech[t]}


def parse_adeck(raw: bytes) -> tuple[bytearray, dict]:
    """Primary parser (bytes split, two passes). Returns (uint8 values, stats)."""
    out = bytearray()
    seen: dict[tuple[bytes, bytes, int], int] = {}
    st = collections.Counter()
    excl_pts: dict[str, set] = collections.defaultdict(set)
    excl_codes: dict[str, set] = collections.defaultdict(set)
    techs = collections.Counter()
    basins = collections.Counter()
    oor_lines: list[str] = []
    n_by_tech = collections.Counter()
    oor_by_tech = collections.Counter()
    recs = []
    for line in raw.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip():
            st["blank_lines"] += 1
            continue
        st["lines"] += 1
        f = [x.strip() for x in line.split(b",")]
        if len(f) < 9:
            st["skip_short"] += 1
            continue
        dtg = f[2]
        if not DTG_RE.match(dtg):
            st["skip_bad_dtg"] += 1
            continue
        try:
            tau = int(f[5])
        except ValueError:
            st["skip_nonint_tau"] += 1
            continue
        try:
            vmax = int(f[8])
        except ValueError:
            st["skip_nonint_vmax"] += 1
            continue
        n_by_tech[f[4]] += 1
        if vmax < 0 or vmax > 255:
            st["skip_out_of_range"] += 1
            oor_by_tech[f[4]] += 1
            oor_lines.append(line[:100].decode("latin-1"))
            continue
        recs.append((f[0], dtg, f[4], tau, vmax))
    bad = unreliable_techs(n_by_tech, oor_by_tech)
    unreliable = collections.Counter()
    for basin, dtg, tech_b, tau, vmax in recs:
        tech = tech_b.decode("ascii", "replace")
        fam = excluded_family(tech)
        if fam is not None:
            excl_pts[fam].add((dtg, tech_b, tau))
            excl_codes[fam].add(tech)
            st["excluded_lines"] += 1
            continue
        if tech_b in bad:
            st["unreliable_aid_lines"] += 1
            unreliable[tech] += 1
            continue
        key = (dtg, tech_b, tau)
        if key in seen:
            st["dup_lines"] += 1
            if seen[key] != vmax:
                st["dup_conflicts"] += 1
            continue
        seen[key] = vmax
        out.append(vmax)
        techs[tech] += 1
        basins[basin.decode("ascii", "replace")] += 1
        if tau < 0:
            st["negative_tau_points"] += 1
    stats = dict(st)
    stats["out_of_range_lines"] = oor_lines
    stats["out_of_range_by_tech"] = {t.decode("ascii", "replace"): k for t, k in sorted(oor_by_tech.items())}
    stats["unreliable_aids"] = {t.decode("ascii", "replace"): {"lines": n_by_tech[t], "out_of_range": oor_by_tech[t],
                                                               "in_range_lines_dropped": unreliable[t.decode("ascii", "replace")]}
                                for t in sorted(bad)}
    stats["excluded_points"] = {fam: len(v) for fam, v in sorted(excl_pts.items())}
    stats["excluded_codes"] = {fam: sorted(v) for fam, v in sorted(excl_codes.items())}
    stats["kept_techs"] = dict(sorted(techs.items()))
    stats["basin_field_counts"] = dict(sorted(basins.items()))
    return out, stats


def parse_adeck_independent(raw: bytes) -> tuple[bytes, int, int, int]:
    """Independent re-derivation for verify: latin-1 text split, regex integer validation, set-based dedup.
    Returns (values, n_lines, n_out_of_range, n_unreliable_aid_lines_dropped)."""
    rows = []
    n_lines = 0
    tot = collections.defaultdict(lambda: [0, 0])  # tech -> [valid lines, out-of-range lines]
    for line in raw.decode("latin-1").split("\n"):
        line = line.removesuffix("\r")
        if line.strip() == "":
            continue
        n_lines += 1
        parts = line.split(",")
        if len(parts) < 9:
            continue
        cols = [p.strip() for p in parts[:9]]
        dtg, tech, tau_s, vmax_s = cols[2], cols[4], cols[5], cols[8]
        if not (len(dtg) == 10 and dtg.isdigit()):
            continue
        if not re.fullmatch(r"[+-]?\d+", tau_s) or not re.fullmatch(r"[+-]?\d+", vmax_s):
            continue
        v = int(vmax_s)
        tot[tech][0] += 1
        if not 0 <= v <= 255:
            tot[tech][1] += 1
            continue
        rows.append((dtg, tech, int(tau_s), v))
    bad = {t for t, (n, k) in tot.items() if k * 20 > n}  # > 5 %
    keep = []
    seen = set()
    n_unrel = 0
    for dtg, tech, tau, v in rows:
        if any(rx.fullmatch(tech) for _, rx in _EXCL):
            continue
        if tech in bad:
            n_unrel += 1
            continue
        if (dtg, tech, tau) in seen:
            continue
        seen.add((dtg, tech, tau))
        keep.append(v)
    return bytes(keep), n_lines, sum(k for _, k in tot.values()), n_unrel


def check_file(path: Path, name: str) -> dict:
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"unexpected file name {name}")
    basin, num, year = m.group(1).upper(), m.group(2), int(m.group(3))
    data = path.read_bytes()
    if len(data) < 20 or data[:2] != b"\x1f\x8b":
        raise ValueError(f"{name}: not a gzip payload ({len(data)} bytes)")
    raw = gzip.decompress(data)
    if not raw.strip():
        raise ValueError(f"{name}: empty a-deck")
    first = None
    for line in raw.split(b"\n"):
        if line.strip():
            first = [x.strip() for x in line.split(b",")]
            break
    if first is None or len(first) < 9:
        raise ValueError(f"{name}: first record has < 9 fields")
    if first[0].decode("ascii", "replace") != basin or first[1].decode("ascii", "replace") != num:
        raise ValueError(f"{name}: first record basin/number {first[0]!r},{first[1]!r} != {basin},{num}")
    if not DTG_RE.match(first[2]) or int(first[2][:4]) not in (year - 1, year, year + 1):
        raise ValueError(f"{name}: first record DTG {first[2]!r} not in season {year}")
    vals, st = parse_adeck(raw)
    # integrity only: out-of-range VMAX lines are structurally valid records; range is judged by the build
    good = st.get("lines", 0) - st.get("skip_short", 0) - st.get("skip_nonint_vmax", 0) - st.get("skip_bad_dtg", 0) - st.get("skip_nonint_tau", 0)
    if good <= 0 or good < 0.9 * st.get("lines", 0):
        raise ValueError(f"{name}: only {good} of {st.get('lines', 0)} lines parse as a-deck records")
    return {"name": name, "lines": st.get("lines", 0), "points": len(vals),
            "out_of_range_lines": len(st["out_of_range_lines"]), "unreliable_aids": st["unreliable_aids"]}


# ----------------------------------------------------------------------------- self-test

def _line(basin, num, dtg, tech, tau, vmax, rad="34", extra=True):
    base = f"{basin}, {num}, {dtg}, 03, {tech:<4}, {tau:>3}, 250N,  700W, {vmax:>3},  990, TS"
    if extra:
        base += f",  {rad}, NEQ,   50,   40,   30,   40,    0,    0,   0,   0,   0,   L,   0,   X, 270,  10,  TEST, "
    return base


def selftest() -> None:
    lines = [
        _line("AL", "12", "2018092100", "CARQ", -24, 15),
        _line("AL", "12", "2018092100", "CARQ", -12, 20),
        _line("AL", "12", "2018092100", "CARQ", 0, 25),
        _line("AL", "12", "2018092100", "CARQ", 0, 25, rad="50"),  # RAD 50 repeat -> dropped
        _line("AL", "12", "2018092100", "AVNO", 0, 30),
        _line("AL", "12", "2018092100", "AVNO", 12, 35),
        _line("AL", "12", "2018092100", "AVNO", 12, 99, rad="64"),  # conflicting repeat -> dropped, counted
        _line("AL", "12", "2018092100", "EMX", 0, 40),  # ECMWF -> excluded
        _line("AL", "12", "2018092100", "EE07", 12, 41),  # ECMWF ens -> excluded
        _line("AL", "12", "2018092100", "EP25", 12, 42),  # ECMWF ens +50 -> excluded
        _line("AL", "12", "2018092100", "UE12", 12, 43),  # MOGREPS -> excluded
        _line("AL", "12", "2018092100", "CC00", 12, 44),  # CMC ens -> excluded
        _line("AL", "12", "2018092100", "CCON", 12, 45),  # US consensus -> kept
        _line("AL", "12", "2018092100", "GENA", 12, 46),  # US consensus -> kept
        _line("AL", "12", "2018092100", "CHCI", 12, 47),  # NRL COAMPS-TC -> kept
        "AL, 12, 2018092100, 03, BAMM,  12, 250N,  700W",  # 8 fields -> short
        _line("AL", "12", "2018092100", "TCLP", 24, 0).replace(",   0,  990", ",    ,  990"),  # blank VMAX
        "",
        _line("AL", "12", "2018092106", "LGEM", 0, 0, extra=False),
        _line("AL", "12", "2018092106", "LGEM", 120, 185, extra=False),
        _line("AL", "12", "2018092100", "CARQ", -24, 15),  # non-adjacent repeat of first key -> dropped
        _line("AL", "12", "2018092106", "LGEM", 6, 7) + "\r",
    ]
    raw = ("\n".join(lines) + "\n").encode()
    vals, st = parse_adeck(raw)
    want = [15, 20, 25, 30, 35, 45, 46, 47, 0, 185, 7]
    assert list(vals) == want, (list(vals), want)
    assert st["skip_short"] == 1 and st["skip_nonint_vmax"] == 1, st
    assert st["dup_lines"] == 3 and st["dup_conflicts"] == 1, st
    assert st["excluded_points"] == {"cmc": 1, "ecmwf_deterministic": 1, "ecmwf_ensemble": 2, "ukmo": 1}, st
    assert st["negative_tau_points"] == 2, st
    n_raw = st["lines"]
    assert parse_adeck_independent(raw) == (bytes(vals), n_raw, 0, 0)
    assert st.get("skip_out_of_range", 0) == 0 and st["out_of_range_lines"] == [] and st["unreliable_aids"] == {}, st
    # a single isolated out-of-range VMAX (real case: COAL 279 kt, aal042006) is skipped and counted,
    # never clipped, and does not claim its key: a later in-range repeat of the same key is kept.
    # COAL has 25 lines here, 1 out of range = 4 % <= 5 % -> the aid is kept.
    coal_ok = [_line("AL", "12", "2018092118", "COAL", 0, 279),
               _line("AL", "12", "2018092118", "COAL", 0, 41, rad="50")]
    coal_ok += [_line("AL", "12", "2018092118", "COAL", t, 40 + t // 6) for t in range(6, 6 * 24, 6)]
    one = raw + ("\n".join(coal_ok) + "\n").encode()
    v1, s1 = parse_adeck(one)
    assert list(v1) == want + [41] + [40 + t // 6 for t in range(6, 6 * 24, 6)], list(v1)[len(want):]
    assert s1["skip_out_of_range"] == 1 and "279" in s1["out_of_range_lines"][0], s1
    assert s1["out_of_range_by_tech"] == {"COAL": 1} and s1["unreliable_aids"] == {}, s1
    assert parse_adeck_independent(one) == (bytes(v1), s1["lines"], 1, 0)
    neg = raw + (_line("AL", "12", "2018092118", "SHIP", 0, -5) + "\n").encode()
    v2, s2 = parse_adeck(neg)
    assert s2["skip_out_of_range"] == 1 and list(v2) == want, s2
    assert parse_adeck_independent(neg) == (bytes(v2), s2["lines"], 1, 0)
    # unreliable aid-in-storm (real case: COAL 103/160 out of range in aal082006): 2 of 10 COAL
    # lines out of range (20 % > 5 %) -> every COAL line in the file is dropped, others untouched
    coal_bad = [_line("AL", "12", "2018092200", "COAL", t, 860 if t in (0, 30) else 30 + t)
                for t in range(0, 60, 6)]
    bad = raw + ("\n".join(coal_bad) + "\n").encode()
    v3, s3 = parse_adeck(bad)
    assert list(v3) == want, list(v3)
    assert s3["skip_out_of_range"] == 2 and s3["unreliable_aid_lines"] == 8, s3
    assert s3["unreliable_aids"] == {"COAL": {"lines": 10, "out_of_range": 2, "in_range_lines_dropped": 8}}, s3
    assert parse_adeck_independent(bad) == (bytes(v3), s3["lines"], 2, 8)
    # the 5 % boundary is exclusive in both parsers: 1 of 20 is kept, 1 of 19 is dropped
    for n_lines, dropped in ((20, False), (19, True)):
        blk = [_line("AL", "12", "2018092300", "XTRP", t, 999 if t == 0 else 20) for t in range(0, 6 * n_lines, 6)]
        b4 = raw + ("\n".join(blk) + "\n").encode()
        v4, s4 = parse_adeck(b4)
        assert (len(v4) == len(want)) == dropped, (n_lines, len(v4))
        assert parse_adeck_independent(b4)[0] == bytes(v4)
    # exclusion coverage and US guard
    for code in ["EMX", "EMXI", "EMX2", "EMH", "EHHI", "ECM", "ECMO", "ECOI", "ECME", "EC00", "EEMN",
                 "EMNI", "EMN4", "EN01", "EN25", "EP01", "EP25", "EE01", "EE50", "EAIO", "EAII", "EAI2",
                 "UKM", "UKMI", "UKX", "UKX2", "EGRR", "EGRI", "EGR2", "KEGR", "UE00", "UE35", "UEMN",
                 "UEM2", "A9UK", "P9UK", "GFDU", "GFUI", "CMC", "CMCI", "CMC2", "CEMN", "CEMI", "CC00",
                 "CP01", "CP20", "JGSM", "JGS2", "ECMF", "ECFI", "ECF2", "EMY", "ECS1", "ECS5",
                 "EGGR", "EGMN", "EGMI", "EGM2", "JUKM", "JUKI", "JUK2", "JJGS", "JGS1", "JGS5", "RJTD",
                 "JENS", "JENI", "JEN2", "GDMN", "GDMI", "GDM2", "GENC", "GENI", "GEN2", "GRPH",
                 "GRPI", "GRP2"]:
        assert excluded_family(code) is not None, code
    for code in US_GUARD:
        assert excluded_family(code) is None, f"US aid {code} caught by exclusion"
    # gzip / name checks
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "aal122018.dat.gz"
        p.write_bytes(gzip.compress(raw))
        r = check_file(p, "aal122018.dat.gz")
        assert r["points"] == len(want), r
        p.write_bytes(gzip.compress(bad))
        r = check_file(p, "aal122018.dat.gz")
        assert r["out_of_range_lines"] == 2 and "COAL" in r["unreliable_aids"], r
        p.write_bytes(raw)
        try:
            check_file(p, "aal122018.dat.gz")
        except ValueError:
            pass
        else:
            raise AssertionError("non-gzip must be rejected")
        p.write_bytes(gzip.compress(b"<html>not found</html>\n"))
        try:
            check_file(p, "aal122018.dat.gz")
        except ValueError:
            pass
        else:
            raise AssertionError("non-ATCF must be rejected")
        p.write_bytes(gzip.compress(raw.replace(b"AL, 12", b"EP, 03")))
        try:
            check_file(p, "aal122018.dat.gz")
        except ValueError:
            pass
        else:
            raise AssertionError("basin/number mismatch must be rejected")
    print("selftest ok")


# ----------------------------------------------------------------------------- build / verify

def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        assert header == ["year", "file_name", "size_bytes", "last_modified_utc", "sha256"], header
        for ln in fh:
            year, name, size, lm, sha = ln.rstrip("\n").split("\t")
            m = NAME_RE.match(name)
            assert m and m.group(3) == year, name
            rows.append({"year": int(year), "file_name": name, "size_bytes": int(size), "sha256": sha,
                         "basin": m.group(1).upper(), "number": int(m.group(2))})
    return rows


def sample_rel(name: str) -> str:
    stem = name[1:].split(".")[0]  # al122018
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"


def build(data_root: Path, recipe_dir: Path) -> None:
    sources = read_sources(recipe_dir)
    dl = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    rows = []
    totals = collections.Counter()
    excl_pts = collections.Counter()
    excl_codes: dict[str, set] = collections.defaultdict(set)
    tech_points = collections.Counter()
    hist = collections.Counter()
    empty = []
    oor_all: list[dict] = []
    oor_tech = collections.Counter()
    unreliable_all: list[dict] = []
    for src in sources:
        path = dl / src["file_name"]
        if not path.is_file() or path.stat().st_size != src["size_bytes"]:
            raise SystemExit(f"missing or wrong-size local file {path}")
        raw = gzip.decompress(path.read_bytes())
        vals, st = parse_adeck(raw)
        for k in ("lines", "blank_lines", "skip_short", "skip_bad_dtg", "skip_nonint_tau", "skip_nonint_vmax",
                  "skip_out_of_range", "excluded_lines", "unreliable_aid_lines", "dup_lines", "dup_conflicts",
                  "negative_tau_points"):
            totals[k] += st.get(k, 0)
        for ln in st["out_of_range_lines"]:
            oor_all.append({"file": f"{src['year']}/{src['file_name']}", "line": ln})
        oor_tech.update(st["out_of_range_by_tech"])
        for tech, d in st["unreliable_aids"].items():
            unreliable_all.append({"file": f"{src['year']}/{src['file_name']}", "tech": tech, **d})
        for fam, n in st["excluded_points"].items():
            excl_pts[fam] += n
        for fam, codes in st["excluded_codes"].items():
            excl_codes[fam].update(codes)
        tech_points.update(st["kept_techs"])
        if not vals:
            empty.append(src["file_name"])
            continue
        hist.update(vals)
        rel = sample_rel(src["file_name"])
        (data_root / rel).write_bytes(bytes(vals))
        c = collections.Counter(vals)
        mode_v, mode_n = c.most_common(1)[0]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(vals), "value_count": len(vals),
            "source_file": f"{src['year']}/{src['file_name']}", "storm_id": src["file_name"][1:9].upper(),
            "basin": src["basin"], "season": src["year"], "storm_number": src["number"],
            "source_lines": st.get("lines", 0), "skipped_short": st.get("skip_short", 0),
            "skipped_nonint_vmax": st.get("skip_nonint_vmax", 0),
            "skipped_out_of_range": st.get("skip_out_of_range", 0),
            "dropped_unreliable_aid_lines": st.get("unreliable_aid_lines", 0),
            "skipped_other": st.get("skip_bad_dtg", 0) + st.get("skip_nonint_tau", 0),
            "excluded_points": sum(st["excluded_points"].values()), "duplicate_lines": st.get("dup_lines", 0),
            "duplicate_conflicts": st.get("dup_conflicts", 0), "kept_aids": len(st["kept_techs"]),
            "min": min(vals), "max": max(vals), "zero_share": round(c[0] / len(vals), 6),
            "mode_value": mode_v, "mode_share": round(mode_n / len(vals), 6),
            "sha256": hashlib.sha256(vals).hexdigest(),
        })
        totals["values"] += len(vals)
    if len(oor_all) > OOR_TOTAL_FRAC * totals["lines"]:
        raise SystemExit(f"{len(oor_all)} out-of-range VMAX lines > {OOR_TOTAL_FRAC:.2%} of {totals['lines']} lines; "
                         f"by tech {dict(oor_tech.most_common(20))}")
    for o in oor_all:
        print(f"skipped out-of-range VMAX: {o['file']}: {o['line']}")
    for u in unreliable_all:
        print(f"dropped unreliable aid: {u['file']} {u['tech']}: {u['out_of_range']}/{u['lines']} lines out of range, "
              f"{u['in_range_lines_dropped']} in-range lines dropped")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    n_all = sum(hist.values())
    mode_v, mode_n = hist.most_common(1)[0]
    summary = {
        "files": len(sources), "samples": len(rows), "empty_files_skipped": empty,
        "values": totals["values"], "median_value_count": counts[len(counts) // 2] if counts else 0,
        "min_value_count": counts[0] if counts else 0, "max_value_count": counts[-1] if counts else 0,
        "samples_below_1000": sum(1 for x in counts if x < 1000),
        "line_counts": {k: totals[k] for k in ("lines", "blank_lines", "skip_short", "skip_bad_dtg",
                                               "skip_nonint_tau", "skip_nonint_vmax", "skip_out_of_range",
                                               "excluded_lines", "unreliable_aid_lines",
                                               "dup_lines", "dup_conflicts", "negative_tau_points")},
        "out_of_range_vmax_lines": oor_all,
        "out_of_range_by_tech": dict(oor_tech.most_common()),
        "unreliable_aid_storms": unreliable_all,
        "excluded_points_by_family": dict(sorted(excl_pts.items())),
        "excluded_codes_by_family": {k: sorted(v) for k, v in sorted(excl_codes.items())},
        "zero_share": round(hist[0] / n_all, 6), "mode_value": mode_v, "mode_share": round(mode_n / n_all, 6),
        "distinct_values": len(hist), "min": min(hist), "max": max(hist),
        "value_histogram": {str(k): hist[k] for k in sorted(hist)},
        "kept_aid_points": dict(sorted(tech_points.items(), key=lambda kv: (-kv[1], kv[0]))),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("value_histogram", "kept_aid_points", "excluded_codes_by_family",
                                   "out_of_range_vmax_lines", "unreliable_aid_storms")}, indent=1))
    for fam, codes in summary["excluded_codes_by_family"].items():
        print(f"excluded {fam}: {excl_pts[fam]} points, codes {' '.join(codes)}")
    print(f"kept aid codes: {len(tech_points)}; top 10: {list(summary['kept_aid_points'].items())[:10]}")


def verify(data_root: Path, recipe_dir: Path) -> None:
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    assert len(series) == 1
    ms = series[0]
    sources = read_sources(recipe_dir)
    dl = data_root / "downloads" / DATASET_ID
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    errors = []
    hist = collections.Counter()
    shas = set()
    counts = []
    expected_paths = []
    oor_total = 0
    lines_total = 0
    for src in sources:
        path = dl / src["file_name"]
        if not path.is_file() or path.stat().st_size != src["size_bytes"]:
            errors.append(f"missing/wrong-size {path}")
            continue
        if src["sha256"] != "-":
            if hashlib.sha256(path.read_bytes()).hexdigest() != src["sha256"]:
                errors.append(f"sha256 mismatch {path}")
        ref, n_lines, n_oor, n_unrel = parse_adeck_independent(gzip.decompress(path.read_bytes()))
        oor_total += n_oor
        lines_total += n_lines
        rel = sample_rel(src["file_name"])
        if not ref:
            if rel in by_path:
                errors.append(f"{rel}: indexed but re-derivation is empty")
            continue
        expected_paths.append(rel)
        r = by_path.get(rel)
        if r is None:
            errors.append(f"{rel}: missing from index")
            continue
        sp = data_root / rel
        got = sp.read_bytes() if sp.is_file() else b""
        if got != ref:
            errors.append(f"{rel}: bytes differ from independent re-derivation ({len(got)} vs {len(ref)})")
            continue
        if r.get("skipped_out_of_range") != n_oor:
            errors.append(f"{rel}: index skipped_out_of_range={r.get('skipped_out_of_range')} re-derived {n_oor}")
        if r.get("dropped_unreliable_aid_lines") != n_unrel:
            errors.append(f"{rel}: index dropped_unreliable_aid_lines={r.get('dropped_unreliable_aid_lines')} "
                          f"re-derived {n_unrel}")
        if r.get("source_lines") != n_lines:
            errors.append(f"{rel}: index source_lines={r.get('source_lines')} re-derived {n_lines}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", len(got)), ("value_count", len(got))):
            if r.get(k) != v:
                errors.append(f"{rel}: index {k}={r.get(k)!r} want {v!r}")
        sha = hashlib.sha256(got).hexdigest()
        if r.get("sha256") != sha:
            errors.append(f"{rel}: index sha256 mismatch")
        if sha in shas and len(got) >= 100:
            errors.append(f"{rel}: duplicate sample content")
        shas.add(sha)
        c = collections.Counter(got)
        if len(got) >= 100 and len(c) < 2:
            errors.append(f"{rel}: constant sample ({len(got)} values)")
        if r.get("min") != min(got) or r.get("max") != max(got):
            errors.append(f"{rel}: index min/max mismatch")
        hist.update(c)
        counts.append(len(got))
    extra = set(by_path) - set(expected_paths)
    if extra:
        errors.append(f"index rows without a source: {sorted(extra)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != set(expected_paths):
        errors.append(f"sample directory content differs from expected ({len(on_disk)} vs {len(expected_paths)})")
    if oor_total > OOR_TOTAL_FRAC * lines_total:
        errors.append(f"{oor_total} out-of-range VMAX lines > {OOR_TOTAL_FRAC:.2%} of {lines_total} lines")
    total = sum(counts)
    counts.sort()
    median = counts[len(counts) // 2] if counts else 0
    n = sum(hist.values())
    if n == 0:
        errors.append("no values")
    else:
        mode_v, mode_n = hist.most_common(1)[0]
        if mode_n / n >= 0.8:
            errors.append(f"global mode share {mode_n / n:.3f} >= 0.8")
        if len(hist) < 50:
            errors.append(f"only {len(hist)} distinct VMAX values")
        print(f"values={total} samples={len(counts)} median={median} min={counts[0]} max={counts[-1]} "
              f"distinct={len(hist)} zero_share={hist[0] / n:.4f} mode={mode_v} mode_share={mode_n / n:.4f} "
              f"below1000={sum(1 for x in counts if x < 1000)} skipped_out_of_range={oor_total}")
    if median < 1000:
        errors.append(f"median sample {median} < 1000")
    if total < 10000:
        errors.append(f"total values {total} < 10000")
    if ms.get("sample_count") != len(counts):
        errors.append(f"manifest sample_count {ms.get('sample_count')} != {len(counts)}")
    if ms.get("total_size_bytes") != total:
        errors.append(f"manifest total_size_bytes {ms.get('total_size_bytes')} != {total}")
    if total > 1_000_000_000:
        errors.append("primary output exceeds 1 GB")
    if errors:
        for e in errors[:50]:
            print("ERROR", e, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--name", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check":
        try:
            print(json.dumps(check_file(Path(a.file), a.name)))
        except (ValueError, OSError, EOFError, gzip.BadGzipFile) as exc:
            print(f"check failed: {exc}", file=sys.stderr)
            sys.exit(1)
    elif a.cmd == "build":
        build(Path(a.data_dir), Path(a.recipe_dir))
    else:
        verify(Path(a.data_dir), Path(a.recipe_dir))


if __name__ == "__main__":
    main()
