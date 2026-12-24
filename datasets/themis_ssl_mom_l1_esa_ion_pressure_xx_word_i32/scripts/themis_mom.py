#!/usr/bin/env python3
"""THEMIS L1 onboard moments (thX_mom), ESA-ion pres1 word: range planning,
validation and build. All subcommands are local-only; download.sh does the
curl I/O.

  check-license NASA SPASE_A SPASE_D SPASE_E
                       the NASA Science Data license page and the SPASE records
                       of the THEMIS-A/D/E MOM products must still state CC0
  plan                 walk each pinned file's CDF records over cached 64 KiB
                       blocks; write block_requests.tsv and exit 3 while blocks
                       are missing, exit 0 once every day is fully cached
  inventory            decode every day, run all identity/layout checks,
                       cross-check the whole control file, write
                       download_inventory.json
  build                emit samples, index and ingest stats

One sample = one probe-day's ESA-ion pres1 words (thX_mom[record][type 0]
[comp 4], i.e. int32 element 4 of each 52-int32 record), for the records that
pass the quality policy, in stored record (time) order, little-endian int32.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import re
import struct
import sys
import time as _time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import (  # noqa: E402
    CDF,
    BytesSource,
    CDFError,
    MissingRange,
    SparseSource,
    coalesce,
)

DATASET_ID = "themis_ssl_mom_l1_esa_ion_pressure_xx_word_i32"
SERIES_ID = "esa_ion_pres1_word_i32"
BASE_URL = "https://themis.ssl.berkeley.edu/data/themis/"
PROBES = ("tha", "thd", "the")
PROBE_NAMES = {"tha": "tha>THEMIS Probe A", "thd": "thd>THEMIS Probe D", "the": "the>THEMIS Probe E"}
SOURCES_HEADER = ["k", "probe", "target_date", "date", "size_bytes", "etag", "last_modified",
                  "mom_records"]
SOURCES_SHA256 = "de20014f88b12a8131c0f4443bb423b2947de9d970a34b89f230abf5a2eb1019"
SOURCES_COUNT = 139
FIRST_TARGET, STEP_DAYS, LAST_TARGET = "20080101", 50, "20261130"
BLOCK = 65536
MAX_RUN_BLOCKS = 64  # at most 4 MiB per ranged GET
N_TYPE, N_COMP = 4, 13
REC_INTS = N_TYPE * N_COMP
REC_BYTES = 4 * REC_INTS
TYPE_INDEX, COMP_INDEX = 0, 4  # 01=ESA-ions ; comp 'pres1'
WORD = TYPE_INDEX * N_COMP + COMP_INDEX  # = 4
FILL = -2147483648
QF_ESA_VALID = 0x0001
QF_UNDEFINED_LOW = 0x00FC  # bits 2-7: never set in normal records, set in corrupted spins
MIN_MOM_RECORDS = 10000
MIN_SAMPLE_VALUES = 1000
# Label strings, fixed-width CDF_CHAR elements (13 and 5 chars); padding is
# blanks in older files and NULs in newer ones.
LABL_TYPE = (13, ["esa_ions", "esa_electrons", "sst_ions", "sst_electrons"])
LABL_COMP = (5, ["dens", "flux1", "flux2", "flux3", "pres1", "pres2", "pres3", "pres4",
                 "pres5", "pres6", "hflx1", "hflx2", "hflx3"])
CATDESC = "[ADC UNITS ONLY] Partial moments of ESA and SST electrons and ions"
LABL_TYPE_NOTES = "01=ESA-ions, 02=ESA-electrons, 03=SST-ions, 04=SST-electrons"
NASA_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)
SPASE_SENTENCE = ("CC0 1.0 Universal is the Creative Commons license applicable to all "
                  "publicly available NASA Heliophysics data products")
SPASE_DOIS = {"A": "10.48322/pfsr-hk98", "D": "10.48322/ryqr-m277", "E": "10.48322/x7y9-hx44"}


# --------------------------------------------------------------------- sources
def file_url(probe: str, date: str) -> str:
    return f"{BASE_URL}{probe}/l1/mom/{date[:4]}/{probe}_l1_mom_{date}_v01.cdf"


def target_dates() -> list[tuple[int, str, str]]:
    """Fixed selection: target k is FIRST_TARGET + STEP_DAYS*k (<= LAST_TARGET),
    probe PROBES[k % 3]. Decided before looking at any data values."""
    import datetime as dt
    d0 = dt.date(int(FIRST_TARGET[:4]), int(FIRST_TARGET[4:6]), int(FIRST_TARGET[6:]))
    last = dt.date(int(LAST_TARGET[:4]), int(LAST_TARGET[4:6]), int(LAST_TARGET[6:]))
    out, k = [], 0
    while d0 + dt.timedelta(days=STEP_DAYS * k) <= last:
        out.append((k, PROBES[k % 3], (d0 + dt.timedelta(days=STEP_DAYS * k)).strftime("%Y%m%d")))
        k += 1
    return out


def load_sources(recipe_dir: Path, check_digest: bool = True) -> list[dict]:
    raw = (recipe_dir / "sources.tsv").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if check_digest and digest != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {digest} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        raise SystemExit("sources.tsv header changed")
    targets = {k: (p, d) for k, p, d in target_dates()}
    rows = []
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) != len(SOURCES_HEADER):
            raise SystemExit(f"bad sources.tsv line: {line}")
        d = dict(zip(SOURCES_HEADER, f))
        k = int(d["k"])
        if targets.get(k) != (d["probe"], d["target_date"]):
            raise SystemExit(f"sources.tsv row k={k} does not match the fixed target rule")
        if not re.fullmatch(r"\d{8}", d["date"]):
            raise SystemExit(f"bad date in sources.tsv: {line}")
        if not re.fullmatch(r"[0-9a-f]+-[0-9a-f]+", d["etag"]):
            raise SystemExit(f"bad ETag in sources.tsv: {line}")
        rows.append({
            "k": k, "probe": d["probe"], "target_date": d["target_date"], "date": d["date"],
            "size": int(d["size_bytes"]), "etag": d["etag"], "last_modified": d["last_modified"],
            "mom_records": int(d["mom_records"]),
            "name": f"{d['probe']}_l1_mom_{d['date']}_v01.cdf",
            "url": file_url(d["probe"], d["date"]),
        })
    if check_digest and len(rows) != SOURCES_COUNT:
        raise SystemExit(f"sources.tsv must list {SOURCES_COUNT} probe-days, has {len(rows)}")
    if [r["k"] for r in rows] != sorted({r["k"] for r in rows}):
        raise SystemExit("sources.tsv not sorted by k or has duplicate k")
    if len({(r["probe"], r["date"]) for r in rows}) != len(rows):
        raise SystemExit("sources.tsv lists a probe-day twice")
    return rows


def control_row(rows: list[dict]) -> dict:
    """The control day is the pinned day with the smallest file (ties: lowest k)."""
    return min(rows, key=lambda r: (r["size"], r["k"]))


def day_key(row: dict) -> str:
    return f"{row['probe']}_{row['date']}"


def day_dir(downloads: Path, row: dict) -> Path:
    return downloads / "days" / day_key(row)


def control_path(downloads: Path, row: dict) -> Path:
    return downloads / "control" / row["name"]


# --------------------------------------------------------------------- checks
def _one(attrs: dict, name: str):
    v = attrs.get(name)
    if not isinstance(v, list) or len(v) != 1:
        raise CDFError(f"global attribute {name} missing or multi-valued: {v!r}")
    return v[0]


def open_day(src, size: int, probe: str, date: str) -> CDF:
    """Parse the file and apply every identity and layout check (no bulk decode)."""
    c = CDF(src, size)
    tag = f"{probe} {date}"
    if c.version[0] != 3 or c.encoding != 1 or not c.row_major:
        raise CDFError(f"{tag}: CDF v{c.version} encoding {c.encoding} row_major {c.row_major}")
    g = c.global_attrs
    expect = {
        "Project": "themis",
        "Source_name": PROBE_NAMES[probe],
        "Descriptor": "mom> ESA, SST ion and electron moments",
        "Data_type": "l1>Level 1 raw data",
        "Logical_source": f"{probe}_l1_mom",
        "Generated_by": "THEMIS SOC",
    }
    for name, want in expect.items():
        val = _one(g, name)
        if val != want:
            raise CDFError(f"{tag}: global attribute {name} = {val!r}, expected {want!r}")
    # Older files carry the placeholder date 00000000 in Logical_file_id.
    lfid = _one(g, "Logical_file_id")
    if lfid not in (f"{probe}_l1_mom_{date}_v01", f"{probe}_l1_mom_00000000_v01"):
        raise CDFError(f"{tag}: Logical_file_id = {lfid!r}")
    if not str(_one(g, "Logical_source_description")).startswith("[UNCALIBRATED RAW DATA ONLY]"):
        raise CDFError(f"{tag}: Logical_source_description changed")
    var = f"{probe}_mom"
    if var not in c.zvars:
        raise CDFError(f"{tag}: no zVariable {var}")
    v = c.zvars[var]
    if v.data_type != 4 or v.dims != [N_TYPE, N_COMP] or v.dim_varys != [True, True] \
            or v.num_elems != 1 or not (v.flags & 1):
        raise CDFError(f"{tag}: {var} type {v.data_type} dims {v.dims} varys {v.dim_varys} "
                       f"elems {v.num_elems} flags {v.flags}")
    if v.compressed or v.cpr_offset != -1 or v.s_records != 0:
        raise CDFError(f"{tag}: {var} compressed/sparse (flags {v.flags}, CPR {v.cpr_offset}, "
                       f"sRecords {v.s_records})")
    if v.max_rec + 1 < MIN_MOM_RECORDS:
        raise CDFError(f"{tag}: {var} has only {v.max_rec + 1} records")
    a = c.var_attrs[var]
    want = {"CATDESC": CATDESC, "UNITS": "ADC", "FILLVAL": [FILL], "VAR_TYPE": "data",
            "DEPEND_1": f"{probe}_mom_type", "DEPEND_2": f"{probe}_mom_compno",
            "LABL_PTR_1": f"{probe}_mom_labl_type", "LABL_PTR_2": f"{probe}_mom_labl_comp",
            "DEPEND_TIME": f"{probe}_mom_time"}
    for k, val in want.items():
        if a.get(k) != val:
            raise CDFError(f"{tag}: {var} attribute {k} = {a.get(k)!r}, expected {val!r}")
    lt = c.var_attrs.get(f"{probe}_mom_labl_type", {})
    if lt.get("VAR_NOTES") != LABL_TYPE_NOTES:
        raise CDFError(f"{tag}: labl_type VAR_NOTES = {lt.get('VAR_NOTES')!r}")
    qn = c.var_attrs.get(f"{probe}_mom_qf", {}).get("VAR_NOTES", "")
    if "ESA data valid: bit0=1" not in str(qn):
        raise CDFError(f"{tag}: {probe}_mom_qf VAR_NOTES changed: {qn!r}")
    for name, dtype in ((f"{probe}_mom_qf", 12), (f"{probe}_mom_time", 22)):
        s = c.zvars.get(name)
        if s is None or s.data_type != dtype or s.dims != [] or s.max_rec != v.max_rec \
                or s.compressed:
            raise CDFError(f"{tag}: support variable {name} missing, retyped or misaligned")
    for name in (f"{probe}_mom_labl_type", f"{probe}_mom_labl_comp"):
        s = c.zvars.get(name)
        if s is None or s.data_type not in (51, 52) or s.compressed:
            raise CDFError(f"{tag}: label variable {name} missing or retyped")
    return c


def labels(raw: bytes, width: int) -> list[str]:
    if len(raw) % width:
        raise CDFError(f"label variable of {len(raw)} bytes is not a multiple of {width}")
    # C-string semantics: the element ends at its first NUL. Files reprocessed
    # in 2026 NUL-terminate shorter labels and leave stale buffer bytes after
    # the NUL (e.g. b'esa_ions\x00\x001] '), so anything past it is ignored.
    return [raw[i:i + width].split(b"\x00", 1)[0].decode("ascii").strip()
            for i in range(0, len(raw), width)]


def mom_leaf(c: CDF, probe: str, date: str):
    """The single plain VVR holding all thX_mom records (asserted)."""
    var = f"{probe}_mom"
    leaves = c.leaves(var)
    if len(leaves) != 1:
        raise CDFError(f"{probe} {date}: {var} has {len(leaves)} data records, expected exactly one VVR")
    first, last, off, rs, rt = leaves[0]
    if rt != 7 or first != 0 or last != c.zvars[var].max_rec:
        raise CDFError(f"{probe} {date}: {var} leaf {leaves[0]} is not one plain VVR over all records")
    return leaves[0]


def plan_day(src, size: int, probe: str, date: str) -> list[int]:
    """Return the missing block indexes for this day (empty when complete)."""
    try:
        c = open_day(src, size, probe, date)
        for suffix in ("_mom_labl_type", "_mom_labl_comp", "_mom_qf", "_mom_time"):
            c.read_raw(probe + suffix)
        leaf = mom_leaf(c, probe, date)
        return src.missing([(leaf[2], leaf[3])])
    except MissingRange as m:
        return m.blocks


def decode_day(src, size: int, probe: str, date: str) -> tuple[CDF, bytes, tuple, tuple]:
    c = open_day(src, size, probe, date)
    for suffix, (width, want) in (("_mom_labl_type", LABL_TYPE), ("_mom_labl_comp", LABL_COMP)):
        got = labels(c.read_raw(probe + suffix), width)
        if got != want:
            raise CDFError(f"{probe} {date}: {suffix[1:]} strings {got} != {want}")
    mom_leaf(c, probe, date)
    raw = c.read_raw(f"{probe}_mom")
    nrec = c.zvars[f"{probe}_mom"].max_rec + 1
    if len(raw) != nrec * REC_BYTES:
        raise CDFError(f"{probe} {date}: decoded mom length {len(raw)}")
    qf = struct.unpack(f">{nrec}H", c.read_raw(f"{probe}_mom_qf"))
    tm = struct.unpack(f">{nrec}d", c.read_raw(f"{probe}_mom_time"))
    return c, raw, qf, tm


def split_records(raw: bytes, qf: tuple, tm: tuple) -> tuple[list[int], dict]:
    """Record policy. Every record is tested in this order and dropped whole on
    the first failing condition (counted): qf bit0 (ESA data valid) clear;
    any of qf bits 2-7 set (undefined bits, set only in corrupted spins);
    pres1 word == FILLVAL -2^31; pres1 word <= 0 (a pressure-tensor diagonal
    accumulator is positive). Kept records contribute their pres1 word."""
    nrec = len(raw) // REC_BYTES
    words = struct.unpack(f">{nrec * REC_INTS}i", raw)[WORD::REC_INTS]
    st = {"source_records": nrec, "kept_records": 0, "dropped_esa_invalid_records": 0,
          "dropped_qf_undefined_bits_records": 0, "dropped_fill_records": 0,
          "dropped_nonpositive_records": 0, "time_backsteps": 0}
    keep: list[int] = []
    t_kept: list[float] = []
    for r in range(nrec):
        q, w = qf[r], words[r]
        if not q & QF_ESA_VALID:
            st["dropped_esa_invalid_records"] += 1
        elif q & QF_UNDEFINED_LOW:
            st["dropped_qf_undefined_bits_records"] += 1
        elif w == FILL:
            st["dropped_fill_records"] += 1
        elif w <= 0:
            st["dropped_nonpositive_records"] += 1
        else:
            st["kept_records"] += 1
            keep.append(w)
            t_kept.append(tm[r])
    st["time_backsteps"] = sum(1 for a, b in zip(t_kept, t_kept[1:]) if b < a)
    st["time_first_unix"] = round(t_kept[0], 3) if t_kept else None
    st["time_last_unix"] = round(t_kept[-1], 3) if t_kept else None
    return keep, st


def check_day_times(st: dict, date: str) -> None:
    """Kept record times must fall inside the file's UTC day (1 h slack)."""
    t0 = calendar.timegm(_time.strptime(date, "%Y%m%d"))
    for k in ("time_first_unix", "time_last_unix"):
        t = st[k]
        if t is not None and not t0 - 3600 <= t <= t0 + 90000:
            raise CDFError(f"{date}: {k} {t} outside the UTC day")


def sample_stats(vals: list[int]) -> dict:
    counts: dict[int, int] = {}
    for x in vals:
        counts[x] = counts.get(x, 0) + 1
    return {"min": min(vals), "max": max(vals), "distinct_values": len(counts),
            "mode_share": round(max(counts.values()) / len(vals), 6),
            "share_above_2p24": round(sum(1 for x in vals if x >= 1 << 24) / len(vals), 6)}


# --------------------------------------------------------------------- commands
def _text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


def cmd_check_license(nasa: Path, spase: dict[str, Path]) -> None:
    t = _text(nasa)
    if NASA_SENTENCE not in t or "There are no restrictions on the usage of these data" not in t:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led mission data")
    for p, path in spase.items():
        s = _text(path)
        if f"THEMIS-{p}: On Board moments" not in s or SPASE_DOIS[p] not in s:
            raise SystemExit(f"SPASE record of THEMIS-{p} MOM changed (title or DOI {SPASE_DOIS[p]})")
        if SPASE_SENTENCE not in s or "CC0-1.0" not in s:
            raise SystemExit(f"SPASE record of THEMIS-{p} MOM no longer states CC0-1.0")
    print("license: NASA CC0 sentence present; SPASE THEMIS-A/D/E MOM records state CC0-1.0 "
          + ", ".join(f"{p}={d}" for p, d in SPASE_DOIS.items()))


def cmd_plan(downloads: Path, recipe_dir: Path) -> int:
    rows = load_sources(recipe_dir)
    reqs = []
    pending = 0
    for row in rows:
        root = day_dir(downloads, row)
        root.mkdir(parents=True, exist_ok=True)
        src = SparseSource(root, row["size"], BLOCK)
        miss = plan_day(src, row["size"], row["probe"], row["date"])
        if miss:
            pending += 1
        for first, count in coalesce(miss):
            while count > 0:
                take = min(count, MAX_RUN_BLOCKS)
                start = first * BLOCK
                end = min((first + take) * BLOCK, row["size"]) - 1
                reqs.append([row["url"], str(start), str(end), str(root / f"{first}_{take}.bin"),
                             str(row["size"]), row["etag"]])
                first += take
                count -= take
    out = downloads / "block_requests.tsv"
    out.write_text("".join("\t".join(r) + "\n" for r in reqs))
    print(f"plan: {pending} of {len(rows)} days need {len(reqs)} block runs")
    return 3 if reqs else 0


def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    rows = load_sources(recipe_dir)
    inv = []
    digests = {}
    for row in rows:
        src = SparseSource(day_dir(downloads, row), row["size"], BLOCK)
        try:
            c, raw, qf, tm = decode_day(src, row["size"], row["probe"], row["date"])
        except MissingRange as m:
            raise SystemExit(f"{day_key(row)}: {len(m.blocks)} blocks still missing; re-run download.sh")
        nrec = len(raw) // REC_BYTES
        if nrec != row["mom_records"]:
            raise SystemExit(f"{day_key(row)}: mom has {nrec} records, pinned {row['mom_records']}")
        kept, st = split_records(raw, qf, tm)
        check_day_times(st, row["date"])
        digests[day_key(row)] = hashlib.sha256(raw).hexdigest()
        cached = sum(p.stat().st_size for p in day_dir(downloads, row).glob("*.bin"))
        inv.append({"k": row["k"], "probe": row["probe"], "date": row["date"],
                    "size_bytes": row["size"], "etag": row["etag"], "cached_bytes": cached,
                    "mom_sha256": digests[day_key(row)],
                    "rules_of_use": c.global_attrs.get("Rules_of_use", [None])[0],
                    "kept_values": len(kept), **st})
        print(f"inventory {day_key(row)} records={nrec} kept={st['kept_records']} "
              f"esa_invalid={st['dropped_esa_invalid_records']} "
              f"qf_bits={st['dropped_qf_undefined_bits_records']} "
              f"nonpos={st['dropped_nonpositive_records']} cached={cached}")
    ctrl = control_row(rows)
    whole = control_path(downloads, ctrl).read_bytes()
    if len(whole) != ctrl["size"]:
        raise SystemExit("control file size mismatch")
    _, wraw, _, _ = decode_day(BytesSource(whole), len(whole), ctrl["probe"], ctrl["date"])
    if hashlib.sha256(wraw).hexdigest() != digests[day_key(ctrl)]:
        raise SystemExit("control day: range decode differs from whole-file decode")
    for p in day_dir(downloads, ctrl).glob("*.bin"):
        first, _count = (int(x) for x in p.stem.split("_"))
        if p.read_bytes() != whole[first * BLOCK:first * BLOCK + p.stat().st_size]:
            raise SystemExit(f"control day: cached run {p.name} differs from the whole file")
    print(f"control {day_key(ctrl)}: cached runs equal the whole file; range decode == whole-file decode")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")


def sample_rel(row: dict) -> str:
    return (f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'][:4]}/"
            f"{row['probe']}_l1_mom_{row['date']}_esa_ion_pres1.bin")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    out_root = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in (out_root, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_root.rglob("*.bin"):
        old.unlink()
    index_rows, skipped = [], []
    count_keys = ["source_records", "kept_records", "dropped_esa_invalid_records",
                  "dropped_qf_undefined_bits_records", "dropped_fill_records",
                  "dropped_nonpositive_records", "time_backsteps"]
    totals = {"values": 0, "bytes": 0, **{k: 0 for k in count_keys}}
    per_probe: dict[str, int] = {}
    for row in rows:
        src = SparseSource(day_dir(downloads, row), row["size"], BLOCK)
        _c, raw, qf, tm = decode_day(src, row["size"], row["probe"], row["date"])
        kept, st = split_records(raw, qf, tm)
        check_day_times(st, row["date"])
        if len(kept) < MIN_SAMPLE_VALUES:
            skipped.append({"probe": row["probe"], "date": row["date"],
                            "reason": f"kept_values={len(kept)}", **st})
            print(f"skip {day_key(row)} kept_values={len(kept)}")
            continue
        data = struct.pack(f"<{len(kept)}i", *kept)
        rel = sample_rel(row)
        path = data_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(kept),
            "k": row["k"], "probe": row["probe"], "date": row["date"],
            "target_date": row["target_date"], "source_url": row["url"],
            "source_variable": f"{row['probe']}_mom[record][0][4]",
            **st, **sample_stats(kept), "sha256": hashlib.sha256(data).hexdigest(),
        })
        for k in count_keys:
            totals[k] += st[k]
        totals["values"] += len(kept)
        totals["bytes"] += len(data)
        per_probe[row["probe"]] = per_probe.get(row["probe"], 0) + 1
        r = index_rows[-1]
        print(f"sample {day_key(row)} kept={st['kept_records']}/{st['source_records']} "
              f"min={r['min']} max={r['max']} distinct={r['distinct_values']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered / "ingest_stats.json").write_text(json.dumps(
        {"samples": len(index_rows), "samples_per_probe": per_probe, "skipped_days": skipped,
         **totals}, indent=1) + "\n")
    print(f"build: samples={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"skipped={len(skipped)} per_probe={per_probe}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("nasa", type=Path)
    lic.add_argument("spase_a", type=Path)
    lic.add_argument("spase_d", type=Path)
    lic.add_argument("spase_e", type=Path)
    for name in ("plan", "inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(a.nasa, {"A": a.spase_a, "D": a.spase_d, "E": a.spase_e})
        return 0
    if a.cmd == "plan":
        return cmd_plan(a.downloads, a.recipe_dir)
    if a.cmd == "inventory":
        cmd_inventory(a.downloads, a.recipe_dir)
        return 0
    cmd_build(a.downloads, a.recipe_dir, a.data_root)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CDFError as exc:
        raise SystemExit(f"CDF validation failed: {exc}")
