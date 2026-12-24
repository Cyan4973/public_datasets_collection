#!/usr/bin/env python3
"""THEMIS-A L1 FBK (tha_l1_fbk) SCM1 filter-bank codes: license check, download
inventory and build. Pure standard library; local files only.

Commands:
  check-license NASA DATACITE SPASE    the three license documents must still
                                       state CC0 (NASA Science Data license
                                       page, DataCite record of the THEMIS-A
                                       FBK DOI, SPASE record of THEMIS/A/FBK)
  inventory --downloads D --recipe-dir R
                                       every pinned daily CDF is present with
                                       its pinned size (and SHA-256 once
                                       pinned), passes the identity/layout
                                       checks; writes download_inventory.json
  build --downloads D --recipe-dir R --data-root ROOT
                                       apply the block/record policy and emit
                                       one uint8 sample per day per kept band

Policy (see README): per 256-record header block keep only tha_fb2_src == 9
('scm1'), header config byte 12 == 0x32, speed byte 14 == 0x20, and no code
> 220 in tha_fb2 or tha_fb1 (corrupted telemetry stretches); within kept blocks
drop records with an invalid tha_fbk_time and records whose six tha_fb2 codes
are all 0 (dropouts). Bands 2..6 (tha_fbk_freqno) are written as separate
series; band 1 is excluded (see README).
"""
from __future__ import annotations

import argparse
import calendar
import collections
import hashlib
import html
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import CDF, BytesSource, CDFError  # noqa: E402

DATASET_ID = "themis_ssl_fbk_l1_scm1_filterbank_amplitude_codes_u8"
BASE_URL = "https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk"
# SHA-256 of sources.tsv; any edit of the pinned list must update this.
SOURCES_SHA256 = "8a3e5cf401a0bfc4825cdcefb4381e8b1267b4ca157ac72ffbec81d496b63768"

VAR = "tha_fb2"
VAR1 = "tha_fb1"
HED = "tha_fbk_hed"
SRC = "tha_fb2_src"
TIME = "tha_fbk_time"
HEDTIME = "tha_fbk_hed_time"
MATCH_TOL = 1.0  # s; a data block's first record time vs its header's tha_fbk_hed_time
SRCCHAR = "tha_fbk_srcchar"
FCENTER = "tha_fbk_fcenter"
NBANDS = 6
BLOCK = 256  # records per header block (one tha_fbk_hed / tha_fb2_src entry)
KEEP_SRC = 9  # index of 'scm1' in tha_fbk_srcchar
KEEP_CONFIG = 0x32  # tha_fbk_hed byte 12
KEEP_SPEED = 0x20  # tha_fbk_hed byte 14
MAX_CODE = 220  # legitimate codes never exceed 216 in the probes
MIN_KEPT_RECORDS = 1024
MIN_DISTINCT = 8
MAX_MODE_SHARE = 0.95
FCENTER_HZ = (2689.0, 572.0, 144.2, 36.2, 9.05, 2.26)
GLOBAL_ID = {
    "Project": "themis",
    "Source_name": "tha>THEMIS Probe A",
    "Data_type": "l1>L1 raw data",
    "Descriptor": "fbk>Filter Bank and HF data",
    "Logical_source": "tha_l1_fbk",
    "Generated_by": "THEMIS SOC",
}
OLD_FILE_ID = "tha_l1_fbk_00000000_v01"  # carried by files written by an older SOC run
# Kept bands: tha_fbk_freqno (1-based) -> series id
SERIES = {
    2: "tha_fbk_scm1_band2_572hz_codes_u8",
    3: "tha_fbk_scm1_band3_144hz_codes_u8",
    4: "tha_fbk_scm1_band4_36hz_codes_u8",
    5: "tha_fbk_scm1_band5_9hz_codes_u8",
    6: "tha_fbk_scm1_band6_2hz_codes_u8",
}
YEARS = [str(y) for y in range(2007, 2025)]

NASA_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)
SPASE_SENTENCE = ("CC0 1.0 Universal is the Creative Commons license applicable to all "
                  "publicly available NASA Heliophysics data products")
DATACITE_DOI = "10.48322/ed7r-tt72"
DATACITE_TITLE = "THEMIS-A: Probe Electric Field Instrument and Search Coil Magnetometer Instrument, Digital Fields Board"


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path, check_digest: bool = True) -> list[dict]:
    p = Path(recipe_dir) / "sources.tsv"
    raw = p.read_bytes()
    if check_digest and hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {hashlib.sha256(raw).hexdigest()} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != ["date", "size_bytes", "etag", "last_modified", "sha256"]:
        raise SystemExit("sources.tsv header mismatch")
    out = []
    for ln in lines[1:]:
        date, size, etag, lm, sha = ln.split("\t")
        out.append({"date": date, "size": int(size), "etag": etag, "last_modified": lm, "sha256": sha})
    dates = [s["date"] for s in out]
    if dates != sorted(set(dates)):
        raise SystemExit("sources.tsv dates not strictly increasing")
    return out


def file_name(date: str) -> str:
    return f"tha_l1_fbk_{date}_v01.cdf"


def day_path(downloads: Path, date: str) -> Path:
    return Path(downloads) / "days" / date[:4] / file_name(date)


def day_start(date: str) -> float:
    return float(calendar.timegm((int(date[:4]), int(date[4:6]), int(date[6:]), 0, 0, 0)))


# ---------------------------------------------------------------------- decode
def _attr(c: CDF, name: str) -> str:
    v = c.global_attrs.get(name)
    if not v or not isinstance(v[0], str):
        raise CDFError(f"global attribute {name} missing")
    return v[0]


def open_day(src, size: int, date: str) -> CDF:
    """Open one daily file and check identity and layout; raise CDFError."""
    c = CDF(src, size)
    if c.encoding != 1 or not c.row_major:
        raise CDFError(f"encoding {c.encoding} row_major {c.row_major}; expected NETWORK row-major")
    for k, want in GLOBAL_ID.items():
        if _attr(c, k) != want:
            raise CDFError(f"global {k} = {_attr(c, k)!r}, expected {want!r}")
    fid = _attr(c, "Logical_file_id")
    if fid not in (f"tha_l1_fbk_{date}_v01", OLD_FILE_ID):
        raise CDFError(f"Logical_file_id {fid!r} does not match {date}")
    for name, dtype, dims in ((VAR, 11, [NBANDS]), (VAR1, 11, [NBANDS]), (HED, 11, [16]),
                              (SRC, 11, []), (TIME, 22, []), (HEDTIME, 22, [])):
        v = c.zvars.get(name)
        if v is None:
            raise CDFError(f"zVariable {name} missing")
        if v.data_type != dtype or v.dims != dims or not all(v.dim_varys) or v.num_elems != 1:
            raise CDFError(f"{name}: type {v.data_type} dims {v.dims} varys {v.dim_varys}; expected {dtype} {dims}")
        if v.compressed or v.cpr_offset not in (-1, 0):
            raise CDFError(f"{name}: compressed variable (flags {v.flags}, CPR {v.cpr_offset})")
    fill = c.var_attrs[VAR].get("FILLVAL")
    if fill != [255]:
        raise CDFError(f"{VAR} FILLVAL {fill}")
    n = c.zvars[VAR].max_rec + 1
    nh = c.zvars[HED].max_rec + 1
    # Data come in whole 256-record blocks; a header block may exist without its
    # data block (seen once: 2008-07-14, src 0 header with no records), so headers
    # are paired with data blocks by tha_fbk_hed_time, not by index.
    if n < BLOCK or n % BLOCK or nh < n // BLOCK or c.zvars[VAR1].max_rec + 1 != n \
            or c.zvars[TIME].max_rec + 1 != n or c.zvars[SRC].max_rec + 1 != nh \
            or c.zvars[HEDTIME].max_rec + 1 != nh:
        raise CDFError(f"record counts fb2 {n} fb1 {c.zvars[VAR1].max_rec + 1} time "
                       f"{c.zvars[TIME].max_rec + 1} hed {nh} src {c.zvars[SRC].max_rec + 1} "
                       f"hed_time {c.zvars[HEDTIME].max_rec + 1} not block-aligned")
    sc = c.read_raw(SRCCHAR)
    if sc[KEEP_SRC * 7:KEEP_SRC * 7 + 7].rstrip(b" \x00") != b"scm1":
        raise CDFError(f"{SRCCHAR}[{KEEP_SRC}] is {sc[KEEP_SRC * 7:KEEP_SRC * 7 + 7]!r}, not 'scm1'")
    fc = struct.unpack(f"{c.order}6f", c.read_raw(FCENTER))
    if any(abs(a - b) > 1e-3 * b for a, b in zip(fc, FCENTER_HZ)):
        raise CDFError(f"{FCENTER} {fc} != {FCENTER_HZ}")
    return c


def decode_day(src, size: int, date: str) -> dict:
    c = open_day(src, size, date)
    n = c.zvars[VAR].max_rec + 1
    nh = c.zvars[HED].max_rec + 1
    t = struct.unpack(f"{c.order}{n}d", c.read_raw(TIME))
    ht = struct.unpack(f"{c.order}{nh}d", c.read_raw(HEDTIME))
    return {"fb2": c.read_raw(VAR), "fb1": c.read_raw(VAR1), "hed": c.read_raw(HED),
            "src": c.read_raw(SRC), "time": t, "hed_time": ht}


def pair_headers(t, ht) -> list:
    """For each 256-record data block, the index of the unique header whose
    tha_fbk_hed_time is within MATCH_TOL of the block's first record time, or
    None (block dropped as unmatched)."""
    out = []
    for j in range(len(t) // BLOCK):
        t0 = t[j * BLOCK]
        ks = [k for k, h in enumerate(ht) if math.isfinite(t0) and abs(h - t0) < MATCH_TOL]
        out.append(ks[0] if len(ks) == 1 else None)
    return out


def apply_policy(d: dict, date: str) -> tuple[bytes, dict]:
    """Return (kept record-major fb2 bytes, counters)."""
    fb2, fb1, hed, src, t = d["fb2"], d["fb1"], d["hed"], d["src"], d["time"]
    nb = len(t) // BLOCK
    pairing = pair_headers(t, d["hed_time"])
    t_lo, t_hi = day_start(date) - 7200.0, day_start(date) + 86400.0 + 7200.0
    st = collections.Counter()
    src_seen, cfg_seen = collections.Counter(), collections.Counter()
    out = bytearray()
    w = BLOCK * NBANDS
    for j in range(nb):
        b2 = fb2[j * w:(j + 1) * w]
        b1 = fb1[j * w:(j + 1) * w]
        k = pairing[j]
        if k is None:
            st["dropped_unmatched_blocks"] += 1
            continue
        if k != j:
            st["shifted_blocks"] += 1
        s, cfg, speed = src[k], hed[16 * k + 12], hed[16 * k + 14]
        src_seen[str(s)] += 1
        cfg_seen[f"0x{cfg:02x}"] += 1
        if s != KEEP_SRC:
            st["dropped_src_blocks"] += 1
            continue
        if cfg != KEEP_CONFIG:
            st["dropped_config_blocks"] += 1
            continue
        if speed != KEEP_SPEED:
            st["dropped_speed_blocks"] += 1
            continue
        if max(b2) > MAX_CODE or max(b1) > MAX_CODE:
            st["dropped_corrupt_blocks"] += 1
            continue
        st["kept_blocks"] += 1
        for i in range(BLOCK):
            r = j * BLOCK + i
            tv = t[r]
            if not (math.isfinite(tv) and t_lo <= tv <= t_hi):
                st["dropped_time_records"] += 1
                continue
            row = b2[i * NBANDS:(i + 1) * NBANDS]
            if not any(row):
                st["dropped_zero_records"] += 1
                continue
            out += row
    counts = {
        "source_records": len(fb2) // NBANDS,
        "source_blocks": nb,
        "header_blocks": len(src),
        "dropped_unmatched_blocks": st["dropped_unmatched_blocks"],
        "shifted_blocks": st["shifted_blocks"],
        "kept_records": len(out) // NBANDS,
        "kept_blocks": st["kept_blocks"],
        "dropped_src_blocks": st["dropped_src_blocks"],
        "dropped_config_blocks": st["dropped_config_blocks"],
        "dropped_speed_blocks": st["dropped_speed_blocks"],
        "dropped_corrupt_blocks": st["dropped_corrupt_blocks"],
        "dropped_time_records": st["dropped_time_records"],
        "dropped_zero_records": st["dropped_zero_records"],
        "src_blocks": dict(sorted(src_seen.items())),
        "config_blocks": dict(sorted(cfg_seen.items())),
    }
    return bytes(out), counts


def band_stream(kept: bytes, freqno: int) -> bytes:
    return kept[freqno - 1::NBANDS]


def sample_stats(b: bytes) -> dict:
    cnt = collections.Counter(b)
    mc = max(cnt.values())
    mode = min(v for v, n in cnt.items() if n == mc)  # smallest code among ties
    return {"min": min(b), "max": max(b), "distinct_values": len(cnt), "mode_value": mode,
            "mode_share": round(mc / len(b), 6), "sha256": hashlib.sha256(b).hexdigest()}


def skip_reason(kept: bytes) -> str | None:
    n = len(kept) // NBANDS
    if n < MIN_KEPT_RECORDS:
        return f"kept_records {n} < {MIN_KEPT_RECORDS}"
    for f in SERIES:
        b = band_stream(kept, f)
        cnt = collections.Counter(b)
        if len(cnt) < MIN_DISTINCT:
            return f"band {f} has {len(cnt)} distinct codes < {MIN_DISTINCT}"
        if max(cnt.values()) / len(b) >= MAX_MODE_SHARE:
            return f"band {f} mode share >= {MAX_MODE_SHARE}"
    return None


def sample_rel(series: str, date: str, freqno: int) -> str:
    return f"samples/{DATASET_ID}/{series}/{date[:4]}/tha_l1_fbk_{date}_scm1_band{freqno}.bin"


# -------------------------------------------------------------------- commands
def _text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


def cmd_check_license(nasa: Path, datacite: Path, spase: Path) -> None:
    t = _text(nasa)
    if NASA_SENTENCE not in t or "There are no restrictions on the usage of these data" not in t:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led mission data")
    d = json.loads(datacite.read_text())["data"]
    attrs = d["attributes"]
    if d["id"] != DATACITE_DOI or not str(attrs["titles"][0]["title"]).startswith(DATACITE_TITLE) \
            or "(FBK)" not in str(attrs["titles"][0]["title"]):
        raise SystemExit("DataCite record is not the THEMIS-A FBK DOI")
    if not any(r.get("rightsIdentifier") == "cc0-1.0" for r in attrs.get("rightsList", [])):
        raise SystemExit(f"DataCite rightsList of {DATACITE_DOI} no longer cc0-1.0")
    s = _text(spase)
    if SPASE_SENTENCE not in s or "CC0-1.0" not in s or "ed7r-tt72" not in s:
        raise SystemExit("SPASE THEMIS/A/FBK record no longer states CC0 for NASA Heliophysics data products")
    print(f"license: NASA CC0 sentence present; DataCite {DATACITE_DOI} cc0-1.0; SPASE CC0 statement present")


def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    sources = load_sources(recipe_dir)
    inv = {}
    bad = []
    for s in sources:
        p = day_path(downloads, s["date"])
        if not p.is_file() or p.stat().st_size != s["size"]:
            bad.append(f"{s['date']}: missing or size != {s['size']}")
            continue
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if s["sha256"] != "-" and sha != s["sha256"]:
            bad.append(f"{s['date']}: sha256 {sha} != pinned {s['sha256']}")
            continue
        try:
            d = decode_day(BytesSource(data), len(data), s["date"])
        except CDFError as exc:
            bad.append(f"{s['date']}: {exc}")
            continue
        t0 = d["time"][0]
        ds = day_start(s["date"])
        if not (math.isfinite(t0) and ds - 7200.0 <= t0 < ds + 86400.0):
            bad.append(f"{s['date']}: first tha_fbk_time {t0} not within the UTC day (-2 h)")
            continue
        inv[s["date"]] = {"sha256": sha, "size": len(data), "records": len(d["fb2"]) // NBANDS,
                          "blocks": len(d["src"]),
                          "scm1_blocks": sum(1 for x in d["src"] if x == KEEP_SRC)}
    if bad:
        for b in bad[:40]:
            print("INVALID", b, file=sys.stderr)
        raise SystemExit(f"inventory: {len(bad)} of {len(sources)} files invalid")
    (Path(downloads) / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n")
    print(f"inventory ok: {len(inv)} files, {sum(v['size'] for v in inv.values())} bytes, "
          f"{sum(v['records'] for v in inv.values())} records, "
          f"{sum(1 for v in inv.values() if v['scm1_blocks'] == 0)} files without scm1 blocks")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    sources = load_sources(recipe_dir)
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    if samples_root.exists():
        for p in sorted(samples_root.rglob("*.bin")):
            p.unlink()
    rows, days, skipped = [], [], []
    tot = collections.Counter()
    for s in sources:
        date = s["date"]
        data = day_path(downloads, date).read_bytes()
        if len(data) != s["size"] or (s["sha256"] != "-" and hashlib.sha256(data).hexdigest() != s["sha256"]):
            raise SystemExit(f"{date}: local file does not match the pin; re-run download.sh")
        d = decode_day(BytesSource(data), len(data), date)
        kept, counts = apply_policy(d, date)
        for k, v in counts.items():
            if isinstance(v, int):
                tot[k] += v
        reason = skip_reason(kept)
        days.append({"date": date, **counts, "skipped": reason})
        if reason:
            skipped.append({"date": date, "reason": reason, "kept_records": counts["kept_records"],
                            "src_blocks": counts["src_blocks"], "config_blocks": counts["config_blocks"]})
            continue
        for f, series in SERIES.items():
            b = band_stream(kept, f)
            rel = sample_rel(series, date, f)
            out = data_root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b)
            rows.append({"dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                         "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                         "element_size_bytes": 1, "sample_size_bytes": len(b), "value_count": len(b),
                         "date": date, "source_file": file_name(date), "band_freqno": f,
                         "band_fcenter_hz": FCENTER_HZ[f - 1], "records": counts["kept_records"],
                         **sample_stats(b)})
    with (index_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_series = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        per_series[r["series_id"]][0] += 1
        per_series[r["series_id"]][1] += r["sample_size_bytes"]
    stats = {"dataset_id": DATASET_ID, "source_days": len(sources), "sampled_days": len(days) - len(skipped),
             "skipped_days": skipped, "totals": dict(tot),
             "series": {k: {"sample_count": v[0], "total_size_bytes": v[1]} for k, v in sorted(per_series.items())},
             "days": days}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build: {len(sources)} source days, {len(skipped)} skipped, {len(rows)} samples, "
          f"{sum(r['sample_size_bytes'] for r in rows)} bytes")
    for k, v in sorted(per_series.items()):
        print(f"  {k}: sample_count={v[0]} total_size_bytes={v[1]}")
    print("  totals: " + json.dumps(dict(tot), sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("nasa", type=Path)
    lic.add_argument("datacite", type=Path)
    lic.add_argument("spase", type=Path)
    for name in ("inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(a.nasa, a.datacite, a.spase)
    elif a.cmd == "inventory":
        cmd_inventory(a.downloads, a.recipe_dir)
    else:
        cmd_build(a.downloads, a.recipe_dir, a.data_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
