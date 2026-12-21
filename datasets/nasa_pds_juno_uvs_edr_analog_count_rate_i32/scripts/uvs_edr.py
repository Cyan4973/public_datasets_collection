#!/usr/bin/env python3
"""Juno UVS EDR analog count-rate tables -> little-endian int32 samples.

Subcommands
  check-label   --inventory files.tsv --label X.LBL --product P
  check-slice   --inventory files.tsv --slice X.bin --product P
  check-downloads --inventory files.tsv --downloads DIR
  build         --inventory files.tsv --downloads DIR --data-root ROOT

A "slice" is the byte range [ (analog_header_record-1)*2880,
(analog_table_record-1)*2880 + rows*12 ) of the product's FITS file: the
2880-byte FITS header record of the 'Analog Count Rates' BINTABLE extension
followed by its rows*12 data bytes (rows are '>di': SCLK_TIME float64,
COUNT_RATE int32, TFORM2 = 'J', no TZERO/TSCAL).  Pure standard library.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_juno_uvs_edr_analog_count_rate_i32"
SERIES_ID = "juno_uvs_analog_count_rate_i32"
RECORD = 2880
ROW_BYTES = 12
COUNTER_CEILING = 655350  # 16-bit analog counter x 10 (Hz per 0.1 s interval)
U16_MAX = 65535
NAME_RE = re.compile(r"^UVS_ENG_(\d{9})_(\d{7})_P(\d{2})OBS_V01$")
SCLK_TOLERANCE_S = 3600.0
MIN_POSITIVE_STEP_FRACTION = 0.99
MIN_NOMINAL_STEP_FRACTION = 0.95
NOMINAL_STEP = (0.09, 0.11)
MAX_WITHHELD_FRACTION = 0.10
MAX_FILL_ROW_FRACTION = 0.01


class InputError(Exception):
    pass


def load_inventory(path):
    with open(path, encoding="ascii") as fh:
        lines = [line.rstrip("\n") for line in fh if line.strip()]
    header = lines[0].split("\t")
    want = ["orbit_dir", "product", "perijove", "analog_header_record", "analog_table_record", "rows",
            "slice_bytes", "label_bytes", "label_sha256", "fits_md5_full_file", "start_time", "stop_time",
            "probe_table_sha256"]
    if header != want:
        raise InputError(f"inventory header mismatch: {header}")
    out = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(want):
            raise InputError(f"inventory row has {len(parts)} fields: {line!r}")
        row = dict(zip(want, parts))
        for key in ("analog_header_record", "analog_table_record", "rows", "slice_bytes", "label_bytes"):
            row[key] = int(row[key])
        m = NAME_RE.match(row["product"])
        if not m or m.group(3) != row["perijove"]:
            raise InputError(f"bad product name {row['product']}")
        row["name_sclk"] = int(m.group(1))
        if row["probe_table_sha256"] == "-":
            row["probe_table_sha256"] = ""
        elif not re.fullmatch(r"[0-9a-f]{64}", row["probe_table_sha256"]):
            raise InputError(f"{row['product']}: bad probe_table_sha256")
        if row["analog_header_record"] + 1 != row["analog_table_record"]:
            raise InputError(f"{row['product']}: header record must precede the table record")
        if row["slice_bytes"] != RECORD + ROW_BYTES * row["rows"]:
            raise InputError(f"{row['product']}: slice_bytes inconsistent with rows")
        out.append(row)
    if len({r["product"] for r in out}) != len(out):
        raise InputError("duplicate products in inventory")
    return out


def inventory_row(inventory, product):
    for row in inventory:
        if row["product"] == product:
            return row
    raise InputError(f"product {product} not in inventory")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- labels
def parse_label(text):
    out = {}
    for key in ("HEADER", "TABLE"):
        m = re.search(r'\^ANALOG_COUNT_RATE_' + key + r'\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*\)', text)
        if not m:
            raise InputError(f"label has no ^ANALOG_COUNT_RATE_{key} pointer")
        out[key.lower() + "_file"] = m.group(1)
        out[key.lower() + "_record"] = int(m.group(2))
    o = re.search(r"OBJECT\s*=\s*ANALOG_COUNT_RATE_TABLE(.*?)END_OBJECT\s*=\s*ANALOG_COUNT_RATE_TABLE", text, re.S)
    if not o:
        raise InputError("label has no ANALOG_COUNT_RATE_TABLE object")
    body = o.group(1)
    out["rows"] = int(re.search(r"^\s*ROWS\s*=\s*(\d+)", body, re.M).group(1))
    out["row_bytes"] = int(re.search(r"^\s*ROW_BYTES\s*=\s*(\d+)", body, re.M).group(1))
    out["columns"] = re.findall(r'NAME\s*=\s*"([^"]+)"', body)
    m = re.search(r'^PRODUCT_ID\s*=\s*"([^"]+)"', text, re.M)
    out["product_id"] = m.group(1) if m else ""
    m = re.search(r"^RECORD_BYTES\s*=\s*(\d+)", text, re.M)
    out["record_bytes"] = int(m.group(1)) if m else 0
    return out


def check_label(row, path):
    size = os.path.getsize(path)
    if size != row["label_bytes"]:
        raise InputError(f"{row['product']}: label size {size} != pinned {row['label_bytes']}")
    digest = sha256_file(path)
    if digest != row["label_sha256"]:
        raise InputError(f"{row['product']}: label sha256 {digest} != pinned {row['label_sha256']}")
    with open(path, "rb") as fh:
        lab = parse_label(fh.read().decode("ascii", "replace"))
    fit = row["product"] + ".FIT"
    problems = []
    if lab["product_id"] != fit:
        problems.append(f"PRODUCT_ID {lab['product_id']}")
    if lab["header_file"] != fit or lab["table_file"] != fit:
        problems.append("pointer file name")
    if lab["header_record"] != row["analog_header_record"] or lab["table_record"] != row["analog_table_record"]:
        problems.append(f"pointer records {lab['header_record']}/{lab['table_record']}")
    if lab["rows"] != row["rows"] or lab["row_bytes"] != ROW_BYTES or lab["record_bytes"] != RECORD:
        problems.append(f"rows/row_bytes/record_bytes {lab['rows']}/{lab['row_bytes']}/{lab['record_bytes']}")
    if lab["columns"] != ["SCLK_TIME", "COUNT_RATE"]:
        problems.append(f"columns {lab['columns']}")
    if problems:
        raise InputError(f"{row['product']}: label disagrees with inventory: {'; '.join(problems)}")


# ---------------------------------------------------------------- FITS header
def parse_fits_header(record):
    if len(record) != RECORD:
        raise InputError("FITS header record must be 2880 bytes")
    try:
        text = record.decode("ascii")
    except UnicodeDecodeError:
        raise InputError("FITS header record is not ASCII")
    cards = {}
    ended = False
    for i in range(0, RECORD, 80):
        card = text[i:i + 80]
        key = card[:8].strip()
        if key == "END":
            ended = True
            break
        if card[8:10] != "= ":
            continue
        value = card[10:]
        if value.lstrip().startswith("'"):
            m = re.match(r"\s*'((?:[^']|'')*)'", value)
            parsed = m.group(1).replace("''", "'").rstrip() if m else None
        else:
            raw = value.split("/", 1)[0].strip()
            try:
                parsed = int(raw)
            except ValueError:
                try:
                    parsed = float(raw)
                except ValueError:
                    parsed = raw
        cards[key] = parsed
    if not ended:
        raise InputError("FITS header record has no END card")
    return cards


def check_fits_header(cards, rows):
    expect = {
        "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": ROW_BYTES, "NAXIS2": rows,
        "PCOUNT": 0, "GCOUNT": 1, "TFIELDS": 2, "TTYPE1": "SCLK_TIME", "TTYPE2": "COUNT_RATE",
        "TFORM1": "D", "TFORM2": "J", "EXTNAME": "Analog Count Rates",
    }
    bad = [f"{k}={cards.get(k)!r} (want {v!r})" for k, v in expect.items() if cards.get(k) != v]
    if "TZERO2" in cards and cards["TZERO2"] != 0:
        bad.append(f"TZERO2={cards['TZERO2']!r} (raw int32 must not be offset)")
    if "TSCAL2" in cards and cards["TSCAL2"] != 1:
        bad.append(f"TSCAL2={cards['TSCAL2']!r} (raw int32 must not be scaled)")
    if bad:
        raise InputError("FITS header mismatch: " + "; ".join(bad))


# ---------------------------------------------------------------- table
def decode_table(data, rows):
    """Return (sclk, counts, fill_rows, fill_nonzero) from table bytes; rows whose
    SCLK_TIME is not finite are dropped and counted."""
    if len(data) != rows * ROW_BYTES:
        raise InputError(f"table bytes {len(data)} != rows*12 {rows * ROW_BYTES}")
    sclk = []
    counts = array.array("i")
    fill_rows = fill_nonzero = 0
    for t, c in struct.iter_unpack(">di", data):
        if not math.isfinite(t):
            # no-data row (SCLK_TIME NaN, seen at the start of P70): dropped and counted
            fill_rows += 1
            fill_nonzero += c != 0
            continue
        sclk.append(t)
        counts.append(c)
    if fill_rows > MAX_FILL_ROW_FRACTION * rows:
        raise InputError(f"{fill_rows} of {rows} rows have a non-finite SCLK_TIME (> 1%)")
    return sclk, counts, fill_rows, fill_nonzero


def time_stats(sclk, name_sclk):
    steps = len(sclk) - 1
    positive = nominal = 0
    for i in range(steps):
        d = sclk[i + 1] - sclk[i]
        if d > 0:
            positive += 1
        if NOMINAL_STEP[0] <= d <= NOMINAL_STEP[1]:
            nominal += 1
    finite = all(math.isfinite(t) for t in sclk)
    return {
        "finite": finite,
        "first": sclk[0] if sclk else None,
        "last": sclk[-1] if sclk else None,
        "steps": steps,
        "positive_steps": positive,
        "nominal_steps": nominal,
        "irregular_steps": steps - nominal,
        "first_offset_s": (sclk[0] - name_sclk) if sclk else None,
    }


def check_time(ts, product):
    if not ts["finite"]:
        raise InputError(f"{product}: non-finite SCLK_TIME")
    if abs(ts["first_offset_s"]) > SCLK_TOLERANCE_S:
        raise InputError(f"{product}: first SCLK_TIME {ts['first']} is {ts['first_offset_s']:.1f} s from the file-name SCLK")
    if ts["steps"] and ts["positive_steps"] < MIN_POSITIVE_STEP_FRACTION * ts["steps"]:
        raise InputError(f"{product}: only {ts['positive_steps']}/{ts['steps']} increasing SCLK steps")
    if ts["steps"] and ts["nominal_steps"] < MIN_NOMINAL_STEP_FRACTION * ts["steps"]:
        raise InputError(f"{product}: only {ts['nominal_steps']}/{ts['steps']} SCLK steps within 0.09-0.11 s")


def read_slice(row, path):
    size = os.path.getsize(path)
    if size != row["slice_bytes"]:
        raise InputError(f"{row['product']}: slice size {size} != pinned {row['slice_bytes']}")
    with open(path, "rb") as fh:
        data = fh.read()
    cards = parse_fits_header(data[:RECORD])
    check_fits_header(cards, row["rows"])
    table = data[RECORD:]
    if row["probe_table_sha256"]:
        digest = hashlib.sha256(table).hexdigest()
        if digest != row["probe_table_sha256"]:
            raise InputError(f"{row['product']}: table sha256 {digest} != pinned probe {row['probe_table_sha256']}")
    try:
        sclk, counts, fill_rows, fill_nonzero = decode_table(table, row["rows"])
    except InputError as exc:
        raise InputError(f"{row['product']}: {exc}")
    ts = time_stats(sclk, row["name_sclk"])
    ts["fill_rows"] = fill_rows
    ts["fill_rows_nonzero_count"] = fill_nonzero
    check_time(ts, row["product"])
    return data, counts, ts


def count_stats(counts):
    n = len(counts)
    c = collections.Counter(counts)
    top_value, top_count = c.most_common(1)[0]
    return {
        "min": min(counts),
        "max": max(counts),
        "distinct": len(c),
        "negative_count": sum(v for k, v in c.items() if k < 0),
        "above_ceiling_count": sum(v for k, v in c.items() if k > COUNTER_CEILING),
        "above_u16_count": sum(v for k, v in c.items() if k > U16_MAX),
        "above_u16_fraction": round(sum(v for k, v in c.items() if k > U16_MAX) / n, 6),
        "zero_fraction": round(c.get(0, 0) / n, 6),
        "top_value": top_value,
        "top_value_fraction": round(top_count / n, 6),
        "saturated_count": c.get(COUNTER_CEILING, 0),
        "off_lattice_count": sum(v for k, v in c.items() if k % 10),
    }


def withhold_reason(stats):
    if stats["negative_count"] or stats["above_ceiling_count"]:
        return f"values outside [0, {COUNTER_CEILING}]: negative={stats['negative_count']} above={stats['above_ceiling_count']}"
    if stats["max"] <= U16_MAX:
        return f"max {stats['max']} never leaves the uint16 range"
    return None


def le_bytes(counts):
    out = array.array("i", counts)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


# ---------------------------------------------------------------- commands
def cmd_check_label(a):
    inv = load_inventory(a.inventory)
    check_label(inventory_row(inv, a.product), a.label)
    print(f"label ok {a.product}")


def cmd_check_slice(a):
    inv = load_inventory(a.inventory)
    row = inventory_row(inv, a.product)
    _, counts, ts = read_slice(row, a.slice)
    st = count_stats(counts)
    print(f"slice ok {a.product} rows={len(counts)} min={st['min']} max={st['max']} "
          f">u16={st['above_u16_fraction']:.4f} irregular_steps={ts['irregular_steps']} fill_rows={ts['fill_rows']}")


def cmd_check_downloads(a):
    inv = load_inventory(a.inventory)
    sums = []
    for row in inv:
        check_label(row, os.path.join(a.downloads, "lbl", row["product"] + ".LBL"))
        path = os.path.join(a.downloads, "slices", row["product"] + ".analog.bin")
        data, counts, ts = read_slice(row, path)
        sums.append(f"{hashlib.sha256(data).hexdigest()}  slices/{row['product']}.analog.bin")
    with open(os.path.join(a.downloads, "slices.sha256"), "w", encoding="ascii") as fh:
        fh.write("\n".join(sums) + "\n")
    print(f"downloads ok products={len(inv)}")


def cmd_build(a):
    inv = load_inventory(a.inventory)
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    recorded = {}
    sums_path = os.path.join(dl, "slices.sha256")
    if os.path.isfile(sums_path):
        for line in open(sums_path, encoding="ascii"):
            if line.strip():
                digest, rel = line.split()
                recorded[rel] = digest
    index_rows, withheld, per_product = [], [], []
    for row in inv:
        check_label(row, os.path.join(dl, "lbl", row["product"] + ".LBL"))
        rel = f"slices/{row['product']}.analog.bin"
        data, counts, ts = read_slice(row, os.path.join(dl, rel))
        slice_sha = hashlib.sha256(data).hexdigest()
        if rel in recorded and recorded[rel] != slice_sha:
            raise InputError(f"{row['product']}: slice sha256 differs from the one recorded at download time")
        st = count_stats(counts)
        reason = withhold_reason(st)
        info = {"product": row["product"], "perijove": int(row["perijove"]), "rows": len(counts), **st,
                "irregular_steps": ts["irregular_steps"], "dropped_fill_rows": ts["fill_rows"],
                "fill_rows_nonzero_count": ts["fill_rows_nonzero_count"], "first_sclk_offset_s": round(ts["first_offset_s"], 3)}
        per_product.append(info)
        if reason:
            withheld.append({"product": row["product"], "reason": reason})
            print(f"WITHHELD {row['product']}: {reason}")
            continue
        payload = le_bytes(counts)
        rel_sample = f"samples/{DATASET_ID}/{SERIES_ID}/{row['product']}.i32"
        with open(os.path.join(root, rel_sample), "wb") as fh:
            fh.write(payload)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel_sample,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(counts),
            "product": row["product"], "orbit_dir": row["orbit_dir"], "perijove": int(row["perijove"]),
            "start_time": row["start_time"], "stop_time": row["stop_time"],
            "source_url": f"https://pds-atmospheres.nmsu.edu/PDS/data/jnouvs_2001/DATA/{row['orbit_dir']}/{row['product']}.FIT",
            "source_byte_range": [(row["analog_table_record"] - 1) * RECORD,
                                  (row["analog_table_record"] - 1) * RECORD + row["rows"] * ROW_BYTES - 1],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "above_u16_fraction": st["above_u16_fraction"], "zero_fraction": st["zero_fraction"],
            "top_value": st["top_value"], "top_value_fraction": st["top_value_fraction"],
            "saturated_655350_count": st["saturated_count"], "off_lattice_count": st["off_lattice_count"],
            "irregular_time_steps": ts["irregular_steps"],
            "dropped_fill_rows": ts["fill_rows"], "source_rows": row["rows"],
            "slice_sha256": slice_sha, "sample_sha256": hashlib.sha256(payload).hexdigest(),
        })
        print(f"sample {row['product']} n={len(counts)} min={st['min']} max={st['max']} "
              f">u16={st['above_u16_fraction']:.4f} top={st['top_value']}@{st['top_value_fraction']:.4f} "
              f"distinct={st['distinct']} irregular_steps={ts['irregular_steps']} fill_rows={ts['fill_rows']}")
    if len(withheld) > a.max_withheld_fraction * len(inv):
        raise InputError(f"{len(withheld)} of {len(inv)} products withheld (> {a.max_withheld_fraction:.0%})")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {"products": len(inv), "samples": len(index_rows), "withheld": withheld,
               "total_values": total_values, "total_bytes": total_bytes,
               "values_above_u16": sum(p["above_u16_count"] for p in per_product if p["product"] not in {w["product"] for w in withheld}),
               "per_product": per_product}
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w", encoding="ascii") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(f"build done samples={len(index_rows)} withheld={len(withheld)} values={total_values} bytes={total_bytes}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-label")
    p.add_argument("--inventory", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--product", required=True)
    p.set_defaults(fn=cmd_check_label)
    p = sub.add_parser("check-slice")
    p.add_argument("--inventory", required=True)
    p.add_argument("--slice", required=True)
    p.add_argument("--product", required=True)
    p.set_defaults(fn=cmd_check_slice)
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.set_defaults(fn=cmd_check_downloads)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--max-withheld-fraction", type=float, default=MAX_WITHHELD_FRACTION,
                   help="fatal threshold for withheld products (the self-test raises it for its 3-product case)")
    p.set_defaults(fn=cmd_build)
    a = ap.parse_args(argv)
    try:
        a.fn(a)
    except InputError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
