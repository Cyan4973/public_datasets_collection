#!/usr/bin/env python3
"""Juno SRU EDR dark-sky radiation frames: label/FITS checks and build.

Pure standard library.  Commands:
  check-label --inventory frames.tsv --label X.LBL --product P
  check-fit   --inventory frames.tsv --fit X.FIT --label X.LBL --product P
  check-index --index INDEX.TAB --inventory frames.tsv
  build       --recipe DIR --data-root DIR

Source layout (pinned from the volume SIS, the labels and authoring probes):
  * detached PDS3 label <product>.LBL, ^IMAGE = ("<product>.FIT", 2881 <BYTES>)
    i.e. the image starts at byte offset 2880 (one FITS header record);
  * <product>.FIT: a primary FITS HDU, BITPIX 16, NAXIS 2, NAXIS1 = NAXIS2 =
    512, no BZERO/BSCALE; 2880-byte header + 524,288 data bytes + 2,752 bytes
    of FITS padding.  The expected file size is DERIVED from the FITS header
    (header records + ceil(|BITPIX|/8 * NAXIS1 * NAXIS2 / 2880) data records),
    never hard-coded; for every authoring probe it came to 529,920 bytes.  The
    label's RECORD_BYTES 532800 is not the file size and is not used.
  * pixels are big-endian signed 16-bit DN (SAMPLE_TYPE MSB_INTEGER, OFFSET 0,
    SCALING_FACTOR 1.0).
"""
import argparse
import array
import hashlib
import json
import os
import re
import sys

DATASET_ID = "pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16"
SERIES_ID = "sru_dark_sky_radiation_frame_dn_i16"
BASE_URL = "https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001"
INDEX_MD5 = "61232c5a004262b0646082c7450ffadc"
RECORD = 2880
LINES = 512
SAMPLES = 512
VALUES = LINES * SAMPLES
DATA_BYTES = VALUES * 2
INV_COLS = ["product_id", "rel_dir", "orbit", "start_time", "exposure_s",
            "label_md5", "fit_md5"]

# Label keyword -> required value (after stripping quotes/whitespace).
LABEL_REQUIRED = {
    "INSTRUMENT_NAME": "STELLAR REFERENCE UNIT",
    "STANDARD_DATA_PRODUCT_ID": "SRU_EDR",
    "DATA_SET_ID": "JNO-J-SRU-EDR-2-L0-V1.0",
    "TARGET_NAME": "DARK SKY",
    "RATIONALE_DESC": "Radiation",
    "JNO:TDI_ON": "NO",
    "LINES": "512",
    "LINE_SAMPLES": "512",
    "SAMPLE_BITS": "16",
    "SAMPLE_TYPE": "MSB_INTEGER",
    "OFFSET": "0",
    "SCALING_FACTOR": "1.0",
    "INTERCHANGE_FORMAT": "BINARY",
}


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def load_inventory(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != INV_COLS:
            raise SystemExit(f"inventory header mismatch: {header}")
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            vals = line.split("\t")
            if len(vals) != len(INV_COLS):
                raise SystemExit(f"bad inventory row: {line!r}")
            rows.append(dict(zip(INV_COLS, vals)))
    ids = [r["product_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate product ids in inventory")
    return rows


def inventory_row(rows, product):
    for r in rows:
        if r["product_id"] == product:
            return r
    raise SystemExit(f"product {product} not in inventory")


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1].strip()
    return v


def parse_label(text):
    """First occurrence of each KEY = value line (PDS3 ODL, single-line values)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\^?[A-Z0-9_:]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) not in out:
            out[m.group(1)] = m.group(2)
    return out


def exposure_seconds(raw):
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*<s>", raw.strip())
    if not m:
        raise ValueError(f"bad EXPOSURE_DURATION {raw!r}")
    return m.group(1)


def label_failures(kv, product):
    """Return a list of reasons why the label is not an in-scope frame."""
    bad = []
    for key, want in LABEL_REQUIRED.items():
        got = unquote(kv.get(key, "<missing>"))
        if got != want:
            bad.append(f"{key}={got!r} (want {want!r})")
    img = kv.get("^IMAGE", "")
    m = re.fullmatch(r'\(\s*"([^"]+)"\s*,\s*([0-9]+)\s*<BYTES>\s*\)', img)
    if not m or m.group(1) != product + ".FIT" or m.group(2) != "2881":
        bad.append(f"^IMAGE={img!r} (want (\"{product}.FIT\", 2881 <BYTES>))")
    if unquote(kv.get("PRODUCT_ID", "")) != product:
        bad.append(f"PRODUCT_ID={kv.get('PRODUCT_ID')!r}")
    if not re.fullmatch(r'"[0-9a-f]{32}"', kv.get("MD5_CHECKSUM", "")):
        bad.append(f"MD5_CHECKSUM={kv.get('MD5_CHECKSUM')!r}")
    try:
        exposure_seconds(kv.get("EXPOSURE_DURATION", ""))
    except ValueError as e:
        bad.append(str(e))
    return bad


def check_label(row, path):
    data = open(path, "rb").read()
    if hashlib.md5(data).hexdigest() != row["label_md5"]:
        raise SystemExit(f"{path}: label MD5 {hashlib.md5(data).hexdigest()} != pinned {row['label_md5']}")
    kv = parse_label(data.decode("ascii"))
    bad = label_failures(kv, row["product_id"])
    if bad:
        raise SystemExit(f"{path}: label out of scope: {'; '.join(bad)}")
    if unquote(kv["MD5_CHECKSUM"]) != row["fit_md5"]:
        raise SystemExit(f"{path}: label MD5_CHECKSUM differs from pinned fit_md5")
    if exposure_seconds(kv["EXPOSURE_DURATION"]) != row["exposure_s"]:
        raise SystemExit(f"{path}: EXPOSURE_DURATION differs from inventory")
    if unquote(kv.get("ORBIT_NUMBER", "")) != row["orbit"]:
        raise SystemExit(f"{path}: ORBIT_NUMBER differs from inventory")
    return kv


def parse_fits_header(block):
    """Parse 80-char cards up to END; return (cards dict, header bytes used)."""
    cards = {}
    pos = 0
    while True:
        if pos + 80 > len(block):
            raise ValueError("FITS header has no END card in the first record(s)")
        card = block[pos:pos + 80].decode("ascii", errors="replace")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            break
        if card[8:10] == "= ":
            val = card[10:].split("/", 1)[0].strip()
            cards.setdefault(key, val)
    used = ((pos + RECORD - 1) // RECORD) * RECORD
    return cards, used


def fits_failures(cards, used):
    bad = []
    want = {"SIMPLE": "T", "BITPIX": "16", "NAXIS": "2", "NAXIS1": "512", "NAXIS2": "512"}
    for k, v in want.items():
        if cards.get(k) != v:
            bad.append(f"{k}={cards.get(k)!r} (want {v})")
    if "BZERO" in cards and float(cards["BZERO"]) != 0.0:
        bad.append(f"BZERO={cards['BZERO']}")
    if "BSCALE" in cards and float(cards["BSCALE"]) != 1.0:
        bad.append(f"BSCALE={cards['BSCALE']}")
    if used != RECORD:
        bad.append(f"header occupies {used} bytes, label ^IMAGE says {RECORD}")
    return bad


def fits_expected_size(cards, used):
    nbytes = abs(int(cards["BITPIX"])) // 8 * int(cards["NAXIS1"]) * int(cards["NAXIS2"])
    return used + -(-nbytes // RECORD) * RECORD


def decode_frame(data):
    """Return the 262,144 pixels as array('h') in native order (big-endian source)."""
    a = array.array("h")
    a.frombytes(data[RECORD:RECORD + DATA_BYTES])
    if sys.byteorder == "little":
        a.byteswap()
    return a


def le_bytes(a):
    b = array.array("h", a)
    if sys.byteorder == "big":
        b.byteswap()
    return b.tobytes()


def check_fit(row, fit_path):
    data = open(fit_path, "rb").read()
    if hashlib.md5(data).hexdigest() != row["fit_md5"]:
        raise SystemExit(f"{fit_path}: MD5 mismatch")
    cards, used = parse_fits_header(data[:4 * RECORD])
    bad = fits_failures(cards, used)
    if bad:
        raise SystemExit(f"{fit_path}: FITS header out of scope: {'; '.join(bad)}")
    want = fits_expected_size(cards, used)
    if len(data) != want:
        raise SystemExit(f"{fit_path}: size {len(data)} != FITS-derived {want}")
    if any(data[RECORD + DATA_BYTES:]):
        raise SystemExit(f"{fit_path}: nonzero FITS padding after the image")
    return data


def frame_stats(a):
    s = sorted(a)
    n = len(s)
    counts = {}
    for v in a:
        counts[v] = counts.get(v, 0) + 1
    top_v, top_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    med = s[n // 2]
    return {
        "min": s[0],
        "max": s[-1],
        "median": med,
        "distinct": len(counts),
        "zero_count": counts.get(0, 0),
        "negative_count": sum(1 for v in s if v < 0),
        "top_value": top_v,
        "top_fraction": round(top_n / n, 6),
        "hit_fraction_med_plus_50": round(sum(1 for v in a if v > med + 50) / n, 6),
    }


BORDER_PIXELS = 2 * SAMPLES + 2 * LINES - 4  # 2,044


def border_zero(a):
    """Count zeros in the fixed readout border: columns 0-1 of every line plus
    the last two lines (510-511) in FITS storage order = 2,044 pixels."""
    z = 0
    for y in range(LINES):
        base = y * SAMPLES
        if y >= LINES - 2:
            z += sum(1 for v in a[base:base + SAMPLES] if v == 0)
        else:
            z += (a[base] == 0) + (a[base + 1] == 0)
    return z


def check_index(index_path, rows):
    data = open(index_path, "rb").read()
    if hashlib.md5(data).hexdigest() != INDEX_MD5:
        raise SystemExit(f"{index_path}: MD5 {hashlib.md5(data).hexdigest()} != pinned {INDEX_MD5}")
    by_label = {}
    for line in data.decode("ascii").splitlines()[1:]:
        f = [x.strip().strip('"').strip() for x in line.split(",")]
        if len(f) != 9:
            raise SystemExit(f"bad INDEX.TAB row {line!r}")
        by_label[f[6]] = f[8]
    for r in rows:
        key = f"{r['rel_dir']}/{r['product_id']}.LBL"
        if by_label.get(key) != r["label_md5"]:
            raise SystemExit(f"{key}: label MD5 not matching INDEX.TAB")
    return len(by_label)


def cmd_check_label(a):
    rows = load_inventory(a.inventory)
    check_label(inventory_row(rows, a.product), a.label)


def cmd_check_fit(a):
    rows = load_inventory(a.inventory)
    row = inventory_row(rows, a.product)
    check_label(row, a.label)
    check_fit(row, a.fit)


def cmd_check_index(a):
    rows = load_inventory(a.inventory)
    n = check_index(a.index, rows)
    print(f"INDEX.TAB ok ({n} rows); all {len(rows)} inventory labels match")


def cmd_build(a):
    recipe = a.recipe
    root = a.data_root
    rows = load_inventory(os.path.join(recipe, "frames.tsv"))
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    check_index(os.path.join(dl, "INDEX.TAB"), rows)
    sha_manifest = {}
    with open(os.path.join(dl, "fit.md5"), encoding="utf-8") as f:
        for line in f:
            h, name = line.split()
            sha_manifest[name] = h
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    index_rows = []
    dropped = []
    total_values = 0
    for r in sorted(rows, key=lambda r: (r["start_time"], r["product_id"])):
        p = r["product_id"]
        lbl = os.path.join(dl, "lbl", p + ".LBL")
        fit = os.path.join(dl, "fit", p + ".FIT")
        try:
            check_label(r, lbl)
            data = check_fit(r, fit)
        except SystemExit as e:
            dropped.append({"product_id": p, "reason": str(e)})
            print(f"DROP {p}: {e}")
            continue
        if sha_manifest.get(p + ".FIT") != r["fit_md5"]:
            raise SystemExit(f"{p}: fit.md5 from download disagrees with inventory")
        a16 = decode_frame(data)
        st = frame_stats(a16)
        reason = None
        if st["negative_count"]:
            reason = f"{st['negative_count']} negative DN values"
        elif st["max"] <= st["min"]:
            reason = "constant frame"
        elif border_zero(a16) != BORDER_PIXELS:
            reason = f"readout border not all zero ({border_zero(a16)} of {BORDER_PIXELS})"
        elif st["zero_count"] > VALUES // 2:
            reason = f"mostly missing data: {st['zero_count']} zero-filled pixels"
        if reason:
            dropped.append({"product_id": p, "reason": reason})
            print(f"DROP {p}: {reason}")
            continue
        payload = le_bytes(a16)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{p}.i16"
        with open(os.path.join(root, rel), "wb") as f:
            f.write(payload)
        total_values += VALUES
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": VALUES,
            "sample_shape": [LINES, SAMPLES],
            "product_id": p,
            "orbit": int(r["orbit"]),
            "start_time": r["start_time"],
            "exposure_s": r["exposure_s"],
            "source_url": f"{BASE_URL}/{r['rel_dir']}/{p}.FIT",
            "source_byte_offset": RECORD,
            "source_fit_md5": r["fit_md5"],
            "sample_sha256": sha256_bytes(payload),
        }
        row.update(st)
        index_rows.append(row)
    if len(dropped) > max(10, len(rows) // 20):
        raise SystemExit(f"too many dropped frames: {len(dropped)} of {len(rows)}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "inventory_frames": len(rows),
        "samples": len(index_rows),
        "dropped": dropped,
        "total_values": total_values,
        "total_bytes": total_values * 2,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print(f"built {len(index_rows)} samples, {len(dropped)} dropped, "
          f"{total_values} values, {total_values * 2} bytes")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-label")
    p.add_argument("--inventory", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--product", required=True)
    p.set_defaults(fn=cmd_check_label)
    p = sub.add_parser("check-fit")
    p.add_argument("--inventory", required=True)
    p.add_argument("--fit", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--product", required=True)
    p.set_defaults(fn=cmd_check_fit)
    p = sub.add_parser("check-index")
    p.add_argument("--index", required=True)
    p.add_argument("--inventory", required=True)
    p.set_defaults(fn=cmd_check_index)
    p = sub.add_parser("build")
    p.add_argument("--recipe", required=True)
    p.add_argument("--data-root", required=True)
    p.set_defaults(fn=cmd_build)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
