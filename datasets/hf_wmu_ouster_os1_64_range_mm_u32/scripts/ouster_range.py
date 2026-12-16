"""WMU Ouster OS1-64 niro_2021 range_mm recipe: validation and build.

Subcommands (all local, no network):
  check-readme README            licence/schema evidence in the pinned dataset card
  check-footer PINS PATH FOOTER  footer bytes match the pin (sha256, length, offsets)
  check-chunk  PINS PATH FOOTER CHUNK
                                 decode the pinned range_mm column chunk and apply
                                 the semantic checks below (used by download.sh)
  build DATA_ROOT                emit one little-endian uint32 sample per scan and
                                 the sample index (used by build.sh)

Semantic checks per scan (shared by download and build):
  * exactly 65,536 elements per row (repetition level 0 starts a row), no null
    list / empty list / null element (every definition level == max_def 3)
  * every value < 2**20 (Ouster's 20-bit range field)
  * zero (no-return) fraction within [0.05, 0.95]; not constant; at least
    1,000 distinct non-zero values
  * azimuth-major layout (1024 columns x 64 beams): among value pairs that are
    both non-zero, the fraction within 3 % of each other at lag 64 (same beam,
    next azimuth step) is at least 0.30 and at least 1.5x the fraction at lag 1
    (next beam, same column). Measured on the first 16 chunks: real scans have
    a ratio of at least 2.45; the same scans read beam-major have at most 0.98.
Per chunk: decoded min/max equal the footer column statistics when present;
the chunk's overall zero fraction lies within [0.10, 0.90] (scene-dependent: dense urban scenes return more).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owpq  # noqa: E402

DATASET_ID = "hf_wmu_ouster_os1_64_range_mm_u32"
SERIES_ID = "range_mm_u32"
COLUMN = "range_mm.list.element"
ROW_LEN = 65536
N_COLS, N_BEAMS = 1024, 64
VALUE_LIMIT = 1 << 20
README_SHA256 = "8209d09e8755bebdfadddb3fa2440802d95463e1bb936f3722809c28cfeea795"
README_BYTES = 9661
EXPECTED_FILES = 47
EXPECTED_DRIVES = 11

if sys.byteorder != "little":  # array('I') bytes are written as-is
    raise SystemExit("this recipe assumes a little-endian host")
if array("I").itemsize != 4:
    raise SystemExit("array('I') is not 4 bytes on this platform")


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def load_pins(path):
    rows = []
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(head, line.rstrip("\n").split("\t")))
            for k in head:
                if k not in ("path", "lfs_sha256", "footer_sha256"):
                    rec[k] = int(rec[k])
            rows.append(rec)
    if len(rows) != EXPECTED_FILES:
        fail(f"pins.tsv lists {len(rows)} files, expected {EXPECTED_FILES}")
    if len({r["path"].split("/")[1] for r in rows}) != EXPECTED_DRIVES:
        fail("pins.tsv does not cover the 11 niro_2021 drives")
    return rows


def pin_for(pins, path):
    for r in pins:
        if r["path"] == path:
            return r
    fail(f"{path} is not pinned")


def local_names(pin):
    """(relative footer path, relative chunk path) under downloads/<id>/."""
    _, drive, _, fname = pin["path"].split("/")
    stem = fname[: -len(".parquet")]
    return (f"{drive}/{stem}.footer.bin", f"{drive}/{stem}.rg{pin['rg_index']}.range_mm.chunk.bin")


def check_readme(path):
    data = open(path, "rb").read()
    if len(data) != README_BYTES or hashlib.sha256(data).hexdigest() != README_SHA256:
        fail(f"{path}: dataset card differs from the pinned revision")
    text = data.decode("utf-8")
    for needle in ("license: cc-by-4.0", "`range_mm` (2020-21)", "uint32 × 65,536", "range in mm",
                   "orders\npoints by azimuth column, then beam: reshape to (1024, 64)", "OS1-64"):
        if needle not in text:
            fail(f"{path}: dataset card lacks {needle!r}")
    print("readme_ok license=cc-by-4.0")


def parse_footer(pin, footer):
    if len(footer) != pin["footer_bytes"]:
        fail(f"{pin['path']}: footer is {len(footer)} bytes, pinned {pin['footer_bytes']}")
    if hashlib.sha256(footer).hexdigest() != pin["footer_sha256"]:
        fail(f"{pin['path']}: footer sha256 differs from the pin")
    meta, fbytes = owpq.read_footer(footer)
    if fbytes != len(footer):
        fail(f"{pin['path']}: footer length field disagrees with the pin")
    leaf = owpq.schema_leaves(meta)[COLUMN]
    if (leaf["type"], leaf["converted_type"], leaf["max_def"], leaf["max_rep"]) != (1, 13, 3, 1):
        fail(f"{pin['path']}: range_mm is not OPTIONAL LIST<OPTIONAL UINT32> ({leaf})")
    rgs = owpq.row_groups(meta)
    if meta[3] != pin["file_rows"] or len(rgs) != pin["n_row_groups"]:
        fail(f"{pin['path']}: row/row-group counts differ from the pin")
    rg = rgs[pin["rg_index"]]
    col = rg["columns"][COLUMN]
    want = (pin["rg_rows"], pin["chunk_offset"], pin["chunk_bytes"], pin["num_values"], pin["codec"])
    got = (rg["num_rows"], col["chunk_start"], col["compressed"], col["num_values"], col["codec"])
    if got != want:
        fail(f"{pin['path']}: column chunk {got} differs from the pin {want}")
    if col["num_values"] != rg["num_rows"] * ROW_LEN:
        fail(f"{pin['path']}: range_mm holds {col['num_values']} values for {rg['num_rows']} rows")
    return leaf, col


def stats_bounds(col):
    """(min, max) from the footer column statistics, or None."""
    st = col.get("statistics") or {}
    lo = st.get(6, st.get(2))
    hi = st.get(5, st.get(1))
    if lo is None or hi is None or len(lo) != 4 or len(hi) != 4:
        return None
    return int.from_bytes(lo, "little"), int.from_bytes(hi, "little")


def lag_smooth(a, lag):
    """Fraction of both-non-zero pairs (a[i], a[i+lag]) within 3 % of each other."""
    n = ok = 0
    for x, y in zip(a, a[lag:]):
        if x and y:
            n += 1
            if 100 * abs(x - y) <= 3 * max(x, y):
                ok += 1
    return ok / n if n else 0.0


def scan_metrics(raw):
    a = array("I")
    a.frombytes(raw)
    if len(a) != ROW_LEN:
        fail("scan does not hold 65,536 values")
    zeros = a.count(0)
    mx = max(a)
    mn = min(a)
    gt16 = sum(1 for x in a if x > 0xFFFF)
    distinct_nz = len(set(a)) - (1 if zeros else 0)
    s64 = lag_smooth(a, N_BEAMS)
    s1 = lag_smooth(a, 1)
    return {
        "min": mn,
        "max": mx,
        "zero_count": zeros,
        "count_gt_u16": gt16,
        "distinct_nonzero": distinct_nz,
        "smooth_lag64": s64,
        "smooth_lag1": s1,
    }


def check_scan(m, label):
    if m["max"] >= VALUE_LIMIT:
        fail(f"{label}: value {m['max']} exceeds the 20-bit range field")
    zf = m["zero_count"] / ROW_LEN
    if not 0.05 <= zf <= 0.95:
        fail(f"{label}: implausible no-return fraction {zf:.3f}")
    if m["min"] == m["max"] or m["distinct_nonzero"] < 1000:
        fail(f"{label}: degenerate scan ({m['distinct_nonzero']} distinct non-zero values)")
    s64, s1 = m["smooth_lag64"], m["smooth_lag1"]
    if s64 < 0.30 or s64 < 1.5 * s1:
        fail(f"{label}: lag-64 smoothness {s64:.3f} vs lag-1 {s1:.3f} (not azimuth-major?)")


def decode_chunk(pin, footer, chunk):
    leaf, col = parse_footer(pin, footer)
    if len(chunk) != pin["chunk_bytes"]:
        fail(f"{pin['path']}: chunk is {len(chunk)} bytes, pinned {pin['chunk_bytes']}")
    pages = {}
    reps, defs, values = owpq.read_column_chunk(chunk, col, leaf, pages)
    rows = owpq.split_fixed_lists(reps, defs, values, leaf["max_def"], 4, ROW_LEN, pin["rg_rows"])
    metrics = []
    for k, raw in enumerate(rows):
        m = scan_metrics(raw)
        check_scan(m, f"{pin['path']} rg{pin['rg_index']} row{k}")
        metrics.append(m)
    lo = min(m["min"] for m in metrics)
    hi = max(m["max"] for m in metrics)
    sb = stats_bounds(col)
    if sb is not None and sb != (lo, hi):
        fail(f"{pin['path']}: decoded (min, max) {(lo, hi)} != footer statistics {sb}")
    zf = sum(m["zero_count"] for m in metrics) / (ROW_LEN * len(rows))
    if not 0.10 <= zf <= 0.90:
        fail(f"{pin['path']}: chunk no-return fraction {zf:.3f} outside [0.10, 0.90]")
    return rows, metrics, pages, sb


def cmd_check_footer(pins_path, path, footer_path):
    pin = pin_for(load_pins(pins_path), path)
    parse_footer(pin, open(footer_path, "rb").read())
    print(f"footer_ok path={path}")


def cmd_check_chunk(pins_path, path, footer_path, chunk_path):
    pin = pin_for(load_pins(pins_path), path)
    rows, metrics, pages, sb = decode_chunk(pin, open(footer_path, "rb").read(), open(chunk_path, "rb").read())
    zf = sum(m["zero_count"] for m in metrics) / (ROW_LEN * len(rows))
    gt = sum(m["count_gt_u16"] for m in metrics) / (ROW_LEN * len(rows))
    print(f"chunk_ok path={path} rg={pin['rg_index']} scans={len(rows)} max={max(m['max'] for m in metrics)} "
          f"zero_frac={zf:.4f} frac_gt_u16={gt:.4f} pages={json.dumps(pages, sort_keys=True)} footer_stats={sb}")


def cmd_build(data_root):
    recipe = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pins = load_pins(os.path.join(recipe, "pins.tsv"))
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sums = {}
    with open(os.path.join(dl, "chunk_sha256.tsv")) as fh:
        for line in fh:
            rel, digest = line.rstrip("\n").split("\t")
            sums[rel] = digest
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".tmp"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    agg = {"scans": 0, "values": 0, "zero": 0, "gt16": 0, "max": 0, "pages": {}, "per_drive": {}}
    for pin in pins:
        frel, crel = local_names(pin)
        footer = open(os.path.join(dl, frel), "rb").read()
        chunk = open(os.path.join(dl, crel), "rb").read()
        if sums.get(crel) != hashlib.sha256(chunk).hexdigest():
            fail(f"{crel}: sha256 differs from the one recorded by download.sh")
        rows, metrics, pages, _ = decode_chunk(pin, footer, chunk)
        for k, v in pages.items():
            agg["pages"][k] = agg["pages"].get(k, 0) + v
        _, drive, _, fname = pin["path"].split("/")
        stem = fname[: -len(".parquet")]
        for k, (raw, m) in enumerate(zip(rows, metrics)):
            scan_in_file = pin["rg_index"] * 50 + k
            name = f"{drive}__{stem}__scan{scan_in_file:03d}.bin"
            path = os.path.join(out_dir, name)
            with open(path + ".tmp", "wb") as fh:
                fh.write(raw)
            os.replace(path + ".tmp", path)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": ROW_LEN,
                "sample_shape": [N_COLS, N_BEAMS],
                "sample_layout": "azimuth_column_major_then_beam",
                "source_path": pin["path"],
                "row_group": pin["rg_index"],
                "row_in_group": k,
                "scan_in_file": scan_in_file,
                "drive": drive,
                "min": m["min"],
                "max": m["max"],
                "zero_count": m["zero_count"],
                "count_gt_u16": m["count_gt_u16"],
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            agg["scans"] += 1
            agg["values"] += ROW_LEN
            agg["zero"] += m["zero_count"]
            agg["gt16"] += m["count_gt_u16"]
            agg["max"] = max(agg["max"], m["max"])
            agg["per_drive"][drive] = agg["per_drive"].get(drive, 0) + 1
        print(f"built {pin['path']} rg{pin['rg_index']} scans={len(rows)}")
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": agg["scans"],
        "value_count": agg["values"],
        "total_size_bytes": agg["values"] * 4,
        "zero_fraction": agg["zero"] / agg["values"],
        "fraction_gt_65535": agg["gt16"] / agg["values"],
        "max_value": agg["max"],
        "drives": len(agg["per_drive"]),
        "scans_per_drive": agg["per_drive"],
        "source_files": len(pins),
        "page_kinds": agg["pages"],
        "zstd_backend": owpq.ZSTD_BACKEND,
    }
    with open(os.path.join(idx_dir, "build_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


def main(argv):
    if len(argv) < 2:
        fail(__doc__)
    cmd, args = argv[1], argv[2:]
    if cmd == "check-readme" and len(args) == 1:
        check_readme(*args)
    elif cmd == "check-footer" and len(args) == 3:
        cmd_check_footer(*args)
    elif cmd == "check-chunk" and len(args) == 4:
        cmd_check_chunk(*args)
    elif cmd == "build" and len(args) == 1:
        cmd_build(*args)
    else:
        fail(f"bad arguments: {argv[1:]}")


if __name__ == "__main__":
    main(sys.argv)
