#!/usr/bin/env python3
"""DE-1 SAI vacuum-UV photometer images (SPDF/CDAWeb uv_sai_cdaweb), native
7-bit on-board compressed count codes: license check, byte-range planning,
payload validation and build. All local-only; download.sh does the curl I/O.

Subcommands:
  check-license NASA_HTML  the NASA Science Data license page must state CC0
                           for NASA-led mission data.
  plan --downloads D --recipe-dir R
                           for every pinned file, print the byte ranges still
                           needed to decode Image_Counts, Filter, Epoch and
                           ExpandedCount (one line per run of missing 16 KiB
                           blocks: name first_block block_count lo hi size
                           etag key). Empty output = everything cached.
  inventory                decode every pinned file from the range cache, run
                           all identity/layout checks, apply the frame policy,
                           write download_inventory.json
  build                    emit samples, index and ingest stats

Range cache: downloads/<id>/ranges/<file stem>/<first>_<count>.bin holds the
exact bytes of 16 KiB blocks first..first+count-1 of the pinned S3 object
(fetched with an If-Match on the pinned ETag). A fresh file starts with blocks
0..7 (the CDR/GDR/VDR/ADR area); later rounds follow the VXR trees.

One sample = one spin-scan image record: the 121 x 150 CDF_UINT1
Image_Counts record exactly as stored (CDF column-major with dims
[image_column, image_row], so the column index varies fastest: 121
consecutive bytes are one image row, rows 1..150 in order), unchanged
quasi-logarithmic on-board codes.

Frame policy (identical in scripts/verify_samples.py), per record in order:
  Filter number/peak != (12, 1300 A)               -> dropped_filter
  Epoch outside the file's UTC day                  -> dropped_time
  any code > 127 (overflow; ExpandedCount covers 0-127 only, 255 = FILLVAL)
                                                    -> dropped_overflow
  one code >= 80% of pixels, or < 16 distinct codes -> dropped_flat
  byte-identical to an earlier kept frame of the day-> dropped_duplicate
All remaining frames are kept (no thinning).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdf2 import CDF, CPR_GZIP, CDFError, MissingRange, SparseSource, coalesce  # noqa: E402

DATASET_ID = "spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8"
SERIES_ID = "de1_sai_uv_filter12_image_counts_u8"
BASE_URL = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
KEY_PREFIX = "spdf/cdaweb/data/de/de1/images_sai/uv_sai_cdaweb/"
SOURCES_SHA256 = "e57fd8da027bf4f353435835f0c0a59197aae046ae68c181599bbc7dfa255a5f"
SOURCES_COUNT = 400

BLOCK = 16384
INITIAL_BLOCKS = 8
MAX_FETCH_PER_FILE = 8 * 1024 * 1024  # sanity cap on cached bytes per object

VAR = "Image_Counts"
NCOL, NROW = 121, 150
FRAME = NCOL * NROW
FILL = 255
MAX_CODE = 127
KEEP_FILTER = (12, 1300)
MAX_MODE_FRACTION = 0.80
MIN_DISTINCT = 16
NEEDED = ("Epoch", "Filter", "ExpandedCount", VAR)

RESTRICTIVE = re.compile(r"restrict|proprietary|licen[cs]e|rules[ _]of|not for (re)?distribution|"
                         r"all rights reserved", re.I)
NASA_LICENSE_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)

if sys.byteorder != "little":
    raise SystemExit("this recipe assumes a little-endian host")


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path) -> list[dict]:
    raw = (recipe_dir / "sources.tsv").read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {got} != pinned {SOURCES_SHA256}")
    lines = raw.decode().splitlines()
    if lines[0].split("\t") != ["date", "key", "size_bytes", "etag", "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    out = []
    for ln in lines[1:]:
        date, key, size, etag, lm = ln.split("\t")
        m = re.fullmatch(re.escape(KEY_PREFIX) + r"(\d{4})/de_uv_sai_(\d{8})_v01\.cdf", key)
        if not m or m.group(2) != date or m.group(1) != date[:4] \
                or not re.fullmatch(r"[0-9a-f]{32}(-\d+)?", etag):
            raise SystemExit(f"bad sources.tsv row {ln!r}")
        out.append({"date": date, "year": date[:4], "key": key, "size": int(size), "etag": etag,
                    "last_modified": lm, "name": key.rsplit("/", 1)[1], "stem": key.rsplit("/", 1)[1][:-4]})
    if len(out) != SOURCES_COUNT or len({s["date"] for s in out}) != SOURCES_COUNT:
        raise SystemExit(f"sources.tsv has {len(out)} rows / duplicate dates, expected {SOURCES_COUNT}")
    return out


# --------------------------------------------------------------------- license
def cmd_check_license(nasa: Path) -> None:
    n = nasa.read_text(encoding="utf-8", errors="replace")
    n = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", n)))
    if NASA_LICENSE_SENTENCE not in n or "There are no restrictions on the usage of these data" not in n:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led missions")
    print("license ok: NASA Science Data license page states CC0 for NASA-led mission data")


# --------------------------------------------------------------------- decode
def source_cache(downloads: Path, src: dict) -> SparseSource:
    return SparseSource(downloads / "ranges" / src["stem"], src["size"], BLOCK)


def missing_blocks(sp: SparseSource, src: dict) -> list[int]:
    if not sp.run_files():
        return list(range(min(INITIAL_BLOCKS, sp.nblocks)))
    try:
        c = CDF(sp, src["size"])
    except MissingRange as m:
        return m.blocks
    miss: list[int] = []
    for name in NEEDED:
        if name not in c.zvars:
            raise CDFError(f"{src['name']}: variable {name} missing")
        try:
            c.read_raw(name)
        except MissingRange as m:
            miss += m.blocks
    return sorted(set(miss))


def epoch_utc(ms: float) -> datetime.datetime:
    return datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ms - 366 * 86400000)


def expanded_count_table() -> list[float]:
    """Mean uncompressed count per code of the SAI quasi-log compression as
    stored in every file: codes 0-32 exact, then groups of 16 codes whose step
    doubles (2, 4, ... 64): code 33+16k+j = 32*2^k + (j+1)*2^(k+1); 127 = 1984."""
    out = []
    for c in range(128):
        if c <= 32:
            out.append(float(c))
        else:
            k, j = divmod(c - 33, 16)
            out.append(float(32 * 2 ** k + (j + 1) * 2 ** (k + 1)))
    return out


def check_identity(c: CDF, src: dict) -> None:
    name = src["name"]
    g = {k: (v[0] if v else None) for k, v in c.global_attrs.items()}
    want = {"Project": "DE>Dynamics Explorer Program", "Source_name": "DE-1>Dynamics Explorer 1",
            "Descriptor": "SAI>Spin-Scan Auroral Imager", "Data_type": "UV>Ultraviolet Images",
            "Logical_file_id": f"DE_UV_SAI_{src['date']}_V01"}
    for k, v in want.items():
        if g.get(k) != v:
            raise CDFError(f"{name}: global {k} = {g.get(k)!r}, expected {v!r}")
    for k, vals in c.global_attrs.items():
        text = " ".join(str(x) for x in vals)
        if RESTRICTIVE.search(k) or RESTRICTIVE.search(text):
            raise CDFError(f"{name}: global attribute {k} looks like a restrictive notice: {text[:200]!r}")
    if c.version != (2, 6) or c.encoding != 1 or c.row_major:
        raise CDFError(f"{name}: CDF {c.version} encoding {c.encoding} row_major {c.row_major};"
                       " expected v2.6 NETWORK column-major")
    v = c.zvars[VAR]
    if v.data_type != 11 or v.dims != [NCOL, NROW] or v.dim_varys != [True, True] \
            or v.num_elems != 1 or not v.record_varying:
        raise CDFError(f"{name}: Image_Counts is not a record-varying CDF_UINT1 [121,150]")
    if c.compression(VAR)[0] not in (0, CPR_GZIP):
        raise CDFError(f"{name}: Image_Counts compression {c.compression(VAR)} is neither none nor GZIP")
    a = c.var_attrs[VAR]
    for k, want_v in (("FILLVAL", [FILL]), ("UNITS", "Counts"), ("DEPEND_0", "Epoch"),
                      ("DEPEND_1", "image_column"), ("DEPEND_2", "image_row")):
        if a.get(k) != want_v:
            raise CDFError(f"{name}: Image_Counts:{k} = {a.get(k)!r}, expected {want_v!r}")
    if "quasi-logarithmically compressed" not in str(a.get("CATDESC", "")):
        raise CDFError(f"{name}: Image_Counts CATDESC lacks 'quasi-logarithmically compressed'")
    nrec = v.max_rec + 1
    if not 1 <= nrec <= 1000:
        raise CDFError(f"{name}: implausible record count {nrec}")
    for pname, dt, dims in (("Epoch", 31, []), ("Filter", 4, [2])):
        pv = c.zvars[pname]
        if pv.data_type != dt or pv.dims != dims or pv.max_rec != v.max_rec or not pv.record_varying:
            raise CDFError(f"{name}: per-record variable {pname} missing or inconsistent")
    e = c.zvars["ExpandedCount"]
    if e.data_type != 21 or e.dims != [128] or e.record_varying:
        raise CDFError(f"{name}: ExpandedCount is not a non-record-varying CDF_REAL4 [128]")
    if list(struct.unpack(">128f", c.read_raw("ExpandedCount"))) != expanded_count_table():
        raise CDFError(f"{name}: ExpandedCount differs from the pinned quasi-log table (other encoding)")


def frame_stats(f: bytes) -> dict:
    hist = [f.count(bytes([v])) for v in range(256)]
    nz = [v for v in range(256) if hist[v]]
    mode = max(range(256), key=lambda v: (hist[v], -v))
    return {"distinct_values": len(nz), "min": nz[0], "max": nz[-1], "mode_value": mode,
            "mode_fraction": round(hist[mode] / len(f), 6),
            "zero_fraction": round(hist[0] / len(f), 6), "hist": hist}


def extract(c: CDF, src: dict) -> tuple[list[dict], dict]:
    """Return (kept frames [{record, bytes, meta}], per-file stats)."""
    check_identity(c, src)
    nrec = c.zvars[VAR].max_rec + 1
    epochs = struct.unpack(f">{nrec}d", c.read_raw("Epoch"))
    filt = struct.unpack(f">{2 * nrec}i", c.read_raw("Filter"))
    data = c.read_raw(VAR)
    if len(data) != nrec * FRAME:
        raise CDFError(f"{src['name']}: Image_Counts decoded to {len(data)} bytes")
    day0 = datetime.datetime.strptime(src["date"], "%Y%m%d")
    st = {"source_records": nrec, "dropped_filter": 0, "dropped_time": 0, "dropped_overflow": 0,
          "dropped_flat": 0, "dropped_duplicate": 0, "kept": 0, "filters": {}}
    kept, seen = [], set()
    for r in range(nrec):
        fn, wl = filt[2 * r], filt[2 * r + 1]
        st["filters"][f"{fn}/{wl}"] = st["filters"].get(f"{fn}/{wl}", 0) + 1
        if (fn, wl) != KEEP_FILTER:
            st["dropped_filter"] += 1
            continue
        if not -1e30 < epochs[r] < 1e30:
            st["dropped_time"] += 1
            continue
        t = epoch_utc(epochs[r])
        if not day0 <= t < day0 + datetime.timedelta(days=1):
            st["dropped_time"] += 1
            continue
        f = data[r * FRAME:(r + 1) * FRAME]
        fs = frame_stats(f)
        if fs["max"] > MAX_CODE:
            st["dropped_overflow"] += 1
            continue
        if fs["mode_fraction"] >= MAX_MODE_FRACTION or fs["distinct_values"] < MIN_DISTINCT:
            st["dropped_flat"] += 1
            continue
        h = hashlib.sha256(f).hexdigest()
        if h in seen:
            st["dropped_duplicate"] += 1
            continue
        seen.add(h)
        fs.pop("hist")
        kept.append({"record": r, "bytes": f, "sha256": h,
                     "epoch_utc": t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                     "filter_number": fn, "filter_wavelength_angstrom": wl, **fs})
    st["kept"] = len(kept)
    return kept, st


def open_cached(downloads: Path, src: dict) -> CDF:
    sp = source_cache(downloads, src)
    try:
        return CDF(sp, src["size"])
    except MissingRange as m:
        raise CDFError(f"{src['name']}: range cache incomplete ({m}); re-run download.sh") from None


def sample_rel(src: dict, fr: dict) -> str:
    hms = fr["epoch_utc"][11:19].replace(":", "")
    return (f"samples/{DATASET_ID}/{SERIES_ID}/{src['year']}/"
            f"de1_sai_uv_{src['date']}_{hms}_r{fr['record']:03d}.bin")


# --------------------------------------------------------------------- commands
def cmd_plan(downloads: Path, recipe_dir: Path) -> None:
    for s in load_sources(recipe_dir):
        sp = source_cache(downloads, s)
        miss = missing_blocks(sp, s)
        have = sum(p.stat().st_size for p in sp.run_files())
        want = sum(min((a + n) * BLOCK, s["size"]) - a * BLOCK for a, n in coalesce(miss))
        if have + want > MAX_FETCH_PER_FILE:
            raise SystemExit(f"{s['name']}: would cache {have + want} bytes (> {MAX_FETCH_PER_FILE}); layout unexpected")
        for a, n in coalesce(miss):
            lo, hi = a * BLOCK, min((a + n) * BLOCK, s["size"]) - 1
            print(s["stem"], a, n, lo, hi, s["size"], s["etag"], s["key"])


def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    inv = []
    for s in load_sources(recipe_dir):
        sp = source_cache(downloads, s)
        if missing_blocks(sp, s):
            raise SystemExit(f"{s['name']}: range cache incomplete; re-run download.sh")
        c = CDF(sp, s["size"])
        kept, st = extract(c, s)
        st.update({"file": s["name"], "cached_bytes": sum(p.stat().st_size for p in sp.run_files()),
                   "image_counts_leaves": len(c.leaves(VAR))})
        inv.append(st)
        print(f"{s['name']}: kept {st['kept']}/{st['source_records']} filters {st['filters']}")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
    print(f"inventory ok: {len(inv)} files, {sum(x['kept'] for x in inv)} kept frames, "
          f"{sum(1 for x in inv if x['kept'])} files with kept frames, "
          f"{sum(x['cached_bytes'] for x in inv)} cached bytes")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_root, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_root.rglob("*.bin"):
        old.unlink()
    rows, per_file, totals = [], [], {}
    pooled = [0] * 256
    filters: dict[str, int] = {}
    for s in load_sources(recipe_dir):
        c = open_cached(downloads, s)
        try:
            kept, st = extract(c, s)
        except MissingRange as m:
            raise SystemExit(f"{s['name']}: range cache incomplete ({m}); re-run download.sh") from None
        for k, v in st.items():
            if k == "filters":
                for fk, fv in v.items():
                    filters[fk] = filters.get(fk, 0) + fv
            else:
                totals[k] = totals.get(k, 0) + v
        per_file.append({"file": s["name"], **st})
        for fr in kept:
            b = fr.pop("bytes")
            for v in range(256):
                pooled[v] += b.count(bytes([v]))
            rel = sample_rel(s, fr)
            out = data_root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(b)
            tmp.replace(out)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(b), "value_count": len(b),
                "sample_shape": [NROW, NCOL], "sample_axes": ["image_row", "image_column"],
                "year": int(s["year"]), "date": s["date"], "source_key": s["key"], "source_variable": VAR,
                **fr,
            })
        print(f"{s['name']}: kept {st['kept']}/{st['source_records']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    tot = sum(pooled)
    top = sorted(range(256), key=lambda v: -pooled[v])[:8]
    stats = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
             "bytes": sum(r["sample_size_bytes"] for r in rows),
             "files_with_samples": len({r["date"] for r in rows}),
             "years": sorted({r["year"] for r in rows}), "totals": totals, "source_filters": filters,
             "pooled_top_codes": [[v, pooled[v], round(pooled[v] / tot, 6)] for v in top] if tot else [],
             "per_file": per_file}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build: {stats['samples']} samples, {stats['bytes']} bytes from {stats['files_with_samples']} days; "
          f"totals {totals}; source filters {filters}; pooled top codes {stats['pooled_top_codes'][:4]}")
    if not rows:
        raise SystemExit("no samples emitted")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("nasa", type=Path)
    for name in ("plan", "inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(a.nasa)
        elif a.cmd == "plan":
            cmd_plan(a.downloads, a.recipe_dir)
        elif a.cmd == "inventory":
            cmd_inventory(a.downloads, a.recipe_dir)
        else:
            cmd_build(a.downloads, a.recipe_dir, a.data_root)
    except CDFError as exc:
        raise SystemExit(f"CDF error: {exc}") from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
