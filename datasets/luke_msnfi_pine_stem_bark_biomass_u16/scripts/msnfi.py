#!/usr/bin/env python3
"""Plan, validate and build the Luke MS-NFI 2023 pine stem+bark biomass recipe.

Subcommands (no network access; download.sh does all fetching with curl):
  plan            check the pinned header and sheet list, write the byte-range plan
  check-downloads validate every fetched tile run (layout + sample LZW decodes)
  build           decode the covering tiles, crop each TM35 1:50 000 sheet,
                  write raw little-endian uint16 samples and the index
"""

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msnfi_tiff as m  # noqa: E402
import select_sheets  # noqa: E402

DATASET_ID = "luke_msnfi_pine_stem_bark_biomass_u16"
SERIES_ID = "msnfi2023_pine_stem_bark_biomass_10kg_per_ha_u16"
YEAR = 2023
SOURCE_NAME = "bm_manty_runkokuori_vmi1x_1923.tif"
SOURCE_SIZE = 2992650893
HEADER_BYTES = 131072
HEADER_SHA256 = "854f734a29f4528e82af15bab795453e4e62c235c2974511216f403831bc3832"
README_SHA256 = "860e82bb05b4df933f9953ee91c061dbd50097367b4d9dca72f26856c7ce7dd5"
README_SIZE = 23090
EXPECT_W, EXPECT_H = 42240, 73472
EXPECT_TIEPOINT = (57632.0, 7778304.0)
NO_IMAGERY = 32766
NOT_FORESTRY_LAND = 32767
VALID_MAX = 30000
MAX_SINGLE_VALUE_SHARE = 0.80
MIN_DISTINCT = 1000

HERE = os.path.dirname(os.path.abspath(__file__))
SHEETS_TSV = os.path.join(HERE, "sheets.tsv")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_header(dl):
    path = os.path.join(dl, "header_0_131071.bin")
    with open(path, "rb") as fh:
        head = fh.read()
    if len(head) != HEADER_BYTES:
        raise SystemExit("header has %d bytes, want %d" % (len(head), HEADER_BYTES))
    if sha256_bytes(head) != HEADER_SHA256:
        raise SystemExit("header SHA-256 mismatch: upstream file changed")
    info = m.parse_first_ifd(head)
    m.check_layout(info)
    if (info["width"], info["height"]) != (EXPECT_W, EXPECT_H):
        raise SystemExit("unexpected raster size")
    if (info["tiepoint"][3], info["tiepoint"][4]) != EXPECT_TIEPOINT:
        raise SystemExit("unexpected tiepoint")
    last = max(o + c for o, c in zip(info["tile_offsets"], info["tile_byte_counts"]))
    if last > SOURCE_SIZE:
        raise SystemExit("tile beyond end of file")
    return info


def load_sheets():
    with open(SHEETS_TSV) as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    cols = lines[0].split("\t")
    if cols != select_sheets.COLUMNS:
        raise SystemExit("sheets.tsv columns changed")
    rows = []
    for ln in lines[1:]:
        f = ln.split("\t")
        d = dict(zip(cols, f))
        for k in cols[1:]:
            d[k] = int(d[k])
        rows.append(d)
    return rows


def check_selection(info):
    """sheets.tsv must equal the metadata-only selection rule's output."""
    sel, _ = select_sheets.select(info)
    pinned = load_sheets()
    if [tuple(s[k] for k in select_sheets.COLUMNS) for s in sel] != \
            [tuple(s[k] for k in select_sheets.COLUMNS) for s in pinned]:
        raise SystemExit("sheets.tsv differs from select_sheets.py output")
    for s in pinned:
        win = m.sheet_window(s["sheet"], info)
        if win != (s["x0"], s["y0"], s["nx"], s["ny"]):
            raise SystemExit("window mismatch for %s" % s["sheet"])
    return pinned


def plan_runs(info, sheets):
    """Contiguous same-row tile runs covering all selected sheets."""
    tx, _ = m.check_layout(info)
    need = set()
    for s in sheets:
        for r, c0, c1 in m.window_tiles(s["x0"], s["y0"], s["nx"], s["ny"]):
            for c in range(c0, c1 + 1):
                need.add((r, c))
    runs = []
    for r, c in sorted(need):
        if runs and runs[-1][0] == r and runs[-1][2] == c - 1:
            runs[-1][2] = c
        else:
            runs.append([r, c, c])
    offs, cnts = info["tile_offsets"], info["tile_byte_counts"]
    out = []
    for r, c0, c1 in runs:
        start = offs[r * tx + c0]
        end = offs[r * tx + c1] + cnts[r * tx + c1] - 1
        for c in range(c0, c1):
            if offs[r * tx + c + 1] < offs[r * tx + c] + cnts[r * tx + c]:
                raise SystemExit("overlapping tiles in run")
        out.append({"name": "r%03d_c%02d-%02d.bin" % (r, c0, c1), "row": r,
                    "col0": c0, "col1": c1, "start": start, "end": end})
    return out


def cmd_plan(a):
    info = load_header(a.downloads)
    sheets = check_selection(info)
    runs = plan_runs(info, sheets)
    with open(a.out, "w") as fh:
        for run in runs:
            fh.write("%s\t%d\t%d\n" % (run["name"], run["start"], run["end"]))
    total = sum(r["end"] - r["start"] + 1 for r in runs)
    print("plan sheets=%d runs=%d bytes=%d" % (len(sheets), len(runs), total))


def tile_bytes(dl, info, run, c):
    """Raw LZW bytes of tile (run.row, c) from a downloaded run file."""
    tx, _ = m.check_layout(info)
    i = run["row"] * tx + c
    off = info["tile_offsets"][i] - run["start"]
    cnt = info["tile_byte_counts"][i]
    with open(os.path.join(dl, "runs", run["name"]), "rb") as fh:
        fh.seek(off)
        data = fh.read(cnt)
    if len(data) != cnt:
        raise SystemExit("short tile in %s" % run["name"])
    return data


def check_run_file(args):
    dl, info, run = args
    tx, _ = m.check_layout(info)
    path = os.path.join(dl, "runs", run["name"])
    size = os.path.getsize(path)
    if size != run["end"] - run["start"] + 1:
        return "%s: size %d != %d" % (run["name"], size, run["end"] - run["start"] + 1)
    with open(path, "rb") as fh:
        blob = fh.read()
    for c in range(run["col0"], run["col1"] + 1):
        i = run["row"] * tx + c
        off = info["tile_offsets"][i] - run["start"]
        cnt = info["tile_byte_counts"][i]
        if blob[off] != 0x80:
            return "%s: tile c%d does not start with an LZW Clear code" % (run["name"], c)
        if c > run["col0"]:
            # GDAL writes each tile's byte count as a 4-byte leader
            lead = struct.unpack_from("<I", blob, off - 4)[0]
            if lead != cnt:
                return "%s: tile c%d leader %d != count %d" % (run["name"], c, lead, cnt)
    # full decode of the last tile of the run
    c = run["col1"]
    i = run["row"] * tx + c
    off = info["tile_offsets"][i] - run["start"]
    try:
        m.lzw_decode(blob[off: off + info["tile_byte_counts"][i]], m.TILE_BYTES)
    except ValueError as exc:
        return "%s: decode failed: %s" % (run["name"], exc)
    return None


def cmd_check_downloads(a):
    dl = a.downloads
    with open(os.path.join(dl, "README-2023.txt"), "rb") as fh:
        readme = fh.read()
    if len(readme) != README_SIZE or sha256_bytes(readme) != README_SHA256:
        raise SystemExit("README-2023.txt changed: re-review the licence")
    text = readme.decode("utf-8")
    for needle in ("Creative Commons Attribution 4.0", "Natural Resources Institute Finland",
                   "bm_manty_runkokuori_", "32766", "32767", "TM35"):
        if needle not in text:
            raise SystemExit("README lacks %r" % needle)
    info = load_header(dl)
    sheets = check_selection(info)
    runs = plan_runs(info, sheets)
    with Pool(min(32, os.cpu_count() or 1)) as pool:
        errs = [e for e in pool.map(check_run_file, [(dl, info, r) for r in runs]) if e]
    if errs:
        for e in errs:
            print("ERROR", e)
        raise SystemExit("%d invalid run files" % len(errs))
    print("check-downloads ok runs=%d sheets=%d" % (len(runs), len(sheets)))


def build_sheet(args):
    dl, info, runs_by_row, s = args
    x0, y0, nx, ny = s["x0"], s["y0"], s["nx"], s["ny"]
    out = bytearray(nx * ny * 2)
    for r, c0, c1 in m.window_tiles(x0, y0, nx, ny):
        run = next(rr for rr in runs_by_row[r] if rr["col0"] <= c0 and c1 <= rr["col1"])
        for c in range(c0, c1 + 1):
            tile = m.lzw_decode(tile_bytes(dl, info, run, c), m.TILE_BYTES)
            m.crop_into(out, tile, r, c, x0, y0, nx, ny)
    vals = array("H")
    vals.frombytes(bytes(out))
    if sys.byteorder != "little":
        vals.byteswap()
    cnt = collections.Counter(vals)
    return s["sheet"], bytes(out), cnt


def value_stats(cnt, n):
    valid = [v for v in cnt if v < NO_IMAGERY]
    top_v, top_n = cnt.most_common(1)[0]
    return {
        "count_not_forestry_land_32767": cnt.get(NOT_FORESTRY_LAND, 0),
        "count_no_imagery_32766": cnt.get(NO_IMAGERY, 0),
        "count_zero": cnt.get(0, 0),
        "count_valid": sum(cnt[v] for v in valid),
        "valid_min": min(valid) if valid else None,
        "valid_max": max(valid) if valid else None,
        "min": min(cnt),
        "max": max(cnt),
        "distinct_values": len(cnt),
        "most_common_value": top_v,
        "most_common_share": round(top_n / n, 6),
    }


def policy_errors(sheet, cnt, n):
    errs = []
    bad = [v for v in cnt if VALID_MAX < v < NO_IMAGERY]
    if bad:
        errs.append("%s: %d values in (%d, %d)" % (sheet, sum(cnt[v] for v in bad), VALID_MAX, NO_IMAGERY))
    top_v, top_n = cnt.most_common(1)[0]
    if top_n / n >= MAX_SINGLE_VALUE_SHARE:
        errs.append("%s: value %d covers %.1f%%" % (sheet, top_v, 100.0 * top_n / n))
    if len(cnt) < MIN_DISTINCT:
        errs.append("%s: only %d distinct values" % (sheet, len(cnt)))
    return errs


def cmd_build(a):
    dl = a.downloads
    root = a.data_root
    info = load_header(dl)
    sheets = check_selection(info)
    runs = plan_runs(info, sheets)
    runs_by_row = collections.defaultdict(list)
    for r in runs:
        runs_by_row[r["row"]].append(r)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    by_sheet = {s["sheet"]: s for s in sheets}
    rows = []
    errs = []
    total_hist = collections.Counter()
    with Pool(min(48, os.cpu_count() or 1)) as pool:
        jobs = [(dl, info, runs_by_row, s) for s in sheets]
        for sheet, raw, cnt in pool.imap(build_sheet, jobs):
            s = by_sheet[sheet]
            n = s["nx"] * s["ny"]
            errs += policy_errors(sheet, cnt, n)
            total_hist.update(cnt)
            name = "msnfi%d_%s.bin" % (YEAR, sheet)
            rel = "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name)
            with open(os.path.join(root, rel), "wb") as fh:
                fh.write(raw)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": n,
                "sample_shape": [s["ny"], s["nx"]],
                "sample_axes": ["northing_row_north_to_south", "easting_col_west_to_east"],
                "tm35_sheet_1_50000": sheet,
                "inventory_year": YEAR,
                "source_file": SOURCE_NAME,
                "e_min": s["e_min"], "n_min": s["n_min"],
                "e_max": s["e_min"] + s["nx"] * 16, "n_max": s["n_min"] + s["ny"] * 16,
                "pixel_window_x0_y0": [s["x0"], s["y0"]],
                "selection_score_mean_tile_bytes": s["score"],
                "sha256": sha256_bytes(raw),
            }
            row.update(value_stats(cnt, n))
            rows.append(row)
            print("sheet=%s bytes=%d fill32767=%.3f zero=%.3f valid_max=%s distinct=%d" % (
                sheet, len(raw), row["count_not_forestry_land_32767"] / n,
                row["count_zero"] / n, row["valid_max"], row["distinct_values"]), flush=True)
    if errs:
        for e in errs:
            print("ERROR", e)
        raise SystemExit("value policy violated")
    rows.sort(key=lambda r: r["tm35_sheet_1_50000"])
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    nvals = sum(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(rows),
        "total_size_bytes": total_bytes, "value_count": nvals,
        "count_not_forestry_land_32767": total_hist.get(NOT_FORESTRY_LAND, 0),
        "count_no_imagery_32766": total_hist.get(NO_IMAGERY, 0),
        "count_zero": total_hist.get(0, 0),
        "valid_max": max(v for v in total_hist if v < NO_IMAGERY),
        "distinct_values": len(total_hist),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        raise SystemExit("manifest sample_count/total_size_bytes (%d/%d) != realized (%d/%d)" % (
            ser["sample_count"], ser["total_size_bytes"], len(rows), total_bytes))
    print("build ok samples=%d bytes=%d values=%d" % (len(rows), total_bytes, nvals))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--downloads", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
