#!/usr/bin/env python3
"""MAVEN IUVS L1A apoapse MUV primary-HDU slices -> little-endian int32 samples.

Pure standard library.  Sub-commands:

  check-label     validate one downloaded PDS4 label against files.tsv
  check-slice     validate one downloaded primary-HDU byte-range slice
  check-downloads re-check every label and slice, write slices.sha256
  build           decode every slice and write samples + samples.jsonl

The pinned observing regime (REGIME) is the IUVS dayside apoapse disk-imaging
mode used from late 2020 on: binning table 'LINEAR 0,18 linear_0074'
(15 spectral x 133 spatial bins, spectral offset 206 / 34 px per bin,
spatial offset 103 / 6 px per bin), 0.4 s integrations, MCP 595.482 V.
"""
import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32"
SERIES_ID = "iuvs_apoapse_muv_raw_dn_i32"
BASE_URL = "https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/l1a/disk"
BLOCK = 2880

# Exact header-card pins (string values, after stripping quotes/whitespace).
REGIME = {
    "SIMPLE": "T",
    "BITPIX": "32",
    "NAXIS": "3",
    "NAXIS1": "15",
    "NAXIS2": "133",
    "BLANK": "-1",
    "XUV": "MUV",
    "BIN_TBL": "LINEAR 0,18 linear_0074",
    "SPA_OFS": "103",
    "SPA_SIZE": "6",
    "SPE_OFS": "206",
    "SPE_SIZE": "34",
    "N_FILL": "0",
}
REGIME_FLOAT = {"INT_TIME": 0.400, "MCP_VOLT": 595.482}
MIN_NAXIS3 = 20
FORBIDDEN = ("BSCALE", "BZERO")

TSV_FIELDS = [
    "month_dir", "stem", "version", "orbit", "capture", "naxis3",
    "header_bytes", "slice_bytes", "header_sha256", "label_bytes",
    "label_sha256", "mir_deg",
]

STEM_RE = re.compile(r"^mvn_iuv_l1a_apoapse-orbit(\d{5})-muv_(\d{8})T(\d{6})$")


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_header(buf):
    """Return (cards dict, header_bytes) for a FITS primary header in buf.

    Raises ValueError if END is not found within buf or the header is not
    made of whole 2880-byte blocks of printable ASCII cards."""
    cards = {}
    order = []
    i = 0
    while True:
        if i + 80 > len(buf):
            raise ValueError("END card not found within %d bytes" % len(buf))
        card = buf[i:i + 80]
        try:
            text = card.decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("non-ASCII header card at byte %d" % i)
        if any(ord(ch) < 32 or ord(ch) > 126 for ch in text):
            raise ValueError("non-printable header card at byte %d" % i)
        key = text[:8].rstrip()
        if key == "END":
            hbytes = (i // BLOCK + 1) * BLOCK
            if buf[i + 80:hbytes].strip(b" ") not in (b"",):
                raise ValueError("non-blank bytes after END card")
            return cards, hbytes, order
        if text[8:10] == "= ":
            raw = text[10:]
            if raw.lstrip().startswith("'"):
                s = raw.lstrip()[1:]
                end = s.find("'")
                if end < 0:
                    raise ValueError("unterminated string card %s" % key)
                val = s[:end].strip()
            else:
                val = raw.split("/")[0].strip()
            if key in cards:
                raise ValueError("duplicate card %s" % key)
            cards[key] = val
            order.append(key)
        i += 80


def regime_errors(cards, stem=None):
    errs = []
    for k, v in REGIME.items():
        if cards.get(k) != v:
            errs.append("%s=%r (want %r)" % (k, cards.get(k), v))
    for k, v in REGIME_FLOAT.items():
        try:
            if abs(float(cards.get(k, "nan")) - v) > 5e-4:
                errs.append("%s=%r (want %r)" % (k, cards.get(k), v))
        except ValueError:
            errs.append("%s=%r unparsable" % (k, cards.get(k)))
    for k in FORBIDDEN:
        if k in cards:
            errs.append("unexpected %s card" % k)
    try:
        n3 = int(cards.get("NAXIS3", "x"))
        if n3 < MIN_NAXIS3:
            errs.append("NAXIS3=%d < %d" % (n3, MIN_NAXIS3))
    except ValueError:
        errs.append("NAXIS3 unparsable")
    if stem is not None:
        fn = cards.get("FILENAME", "")
        if not fn.startswith(stem + "_v13_r01.fits"):
            errs.append("FILENAME=%r does not match %s" % (fn, stem))
    return errs


def value_count(naxis3):
    return 15 * 133 * int(naxis3)


def read_inventory(path):
    rows = []
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        if head != TSV_FIELDS:
            die("inventory header mismatch: %r" % head)
        for line in f:
            if not line.strip():
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(TSV_FIELDS):
                die("bad inventory line: %r" % line)
            r = dict(zip(TSV_FIELDS, parts))
            for k in ("naxis3", "header_bytes", "slice_bytes", "label_bytes"):
                r[k] = int(r[k])
            if r["slice_bytes"] != r["header_bytes"] + 4 * value_count(r["naxis3"]):
                die("inventory slice_bytes inconsistent for %s" % r["stem"])
            m = STEM_RE.match(r["stem"])
            if not m or m.group(1) != r["orbit"] or r["version"] != "v13_r01":
                die("inventory stem/version malformed: %s %s" % (r["stem"], r["version"]))
            rows.append(r)
    stems = [r["stem"] for r in rows]
    if len(set(stems)) != len(stems):
        die("duplicate stems in inventory")
    return rows


def find_row(rows, stem):
    for r in rows:
        if r["stem"] == stem:
            return r
    die("stem %s not in inventory" % stem)


def label_facts(text):
    """Extract file_name, primary offset, axis elements and the next header offset."""
    fn = re.search(r"<file_name>([^<]+)</file_name>", text)
    m = re.search(r"<Array_3D_Spectrum>(.*?)</Array_3D_Spectrum>", text, re.S)
    if not fn or not m:
        raise ValueError("label lacks file_name or Array_3D_Spectrum")
    arr = m.group(1)
    lid = re.search(r"<local_identifier>([^<]+)</local_identifier>", arr)
    off = re.search(r'<offset unit="byte">(\d+)</offset>', arr)
    dtype = re.search(r"<data_type>([^<]+)</data_type>", arr)
    axes = re.findall(r"<axis_name>([^<]+)</axis_name>\s*<elements>(\d+)</elements>", arr)
    nxt = re.search(r"<local_identifier>header_Integration</local_identifier>\s*"
                    r'<offset unit="byte">(\d+)</offset>', text)
    if not (lid and off and dtype and nxt) or len(axes) != 3:
        raise ValueError("label primary array description incomplete")
    return {
        "file_name": fn.group(1).strip(),
        "local_identifier": lid.group(1).strip(),
        "offset": int(off.group(1)),
        "data_type": dtype.group(1).strip(),
        "axes": [(a, int(n)) for a, n in axes],
        "next_header_offset": int(nxt.group(1)),
    }


def label_errors(text, row):
    try:
        f = label_facts(text)
    except ValueError as e:
        return [str(e)]
    errs = []
    want_name = "%s_%s.fits" % (row["stem"], row["version"])
    if f["file_name"] != want_name:
        errs.append("label file_name %s != %s" % (f["file_name"], want_name))
    if f["local_identifier"] != "data_Primary":
        errs.append("label array id %s" % f["local_identifier"])
    if f["offset"] != row["header_bytes"]:
        errs.append("label primary offset %d != %d" % (f["offset"], row["header_bytes"]))
    if f["data_type"] != "SignedMSB4":
        errs.append("label data_type %s" % f["data_type"])
    want_axes = [("Time", row["naxis3"]), ("Line", 133), ("Sample", 15)]
    if f["axes"] != want_axes:
        errs.append("label axes %r != %r" % (f["axes"], want_axes))
    data_bytes = 4 * value_count(row["naxis3"])
    padded = -(-data_bytes // BLOCK) * BLOCK
    if f["next_header_offset"] != row["header_bytes"] + padded:
        errs.append("label next HDU offset %d != %d" % (f["next_header_offset"], row["header_bytes"] + padded))
    return errs


def slice_errors(buf, row):
    errs = []
    if len(buf) != row["slice_bytes"]:
        return ["slice has %d bytes, want %d" % (len(buf), row["slice_bytes"])]
    try:
        cards, hbytes, _ = parse_header(buf[:row["header_bytes"]])
    except ValueError as e:
        return ["header: %s" % e]
    if hbytes != row["header_bytes"]:
        errs.append("header bytes %d != %d" % (hbytes, row["header_bytes"]))
    if sha256_bytes(buf[:row["header_bytes"]]) != row["header_sha256"]:
        errs.append("header SHA-256 differs from the pinned value")
    errs += regime_errors(cards, row["stem"])
    if cards.get("NAXIS3") != str(row["naxis3"]):
        errs.append("NAXIS3 %s != %d" % (cards.get("NAXIS3"), row["naxis3"]))
    return errs


def data_anomalies(st):
    """Data-level reasons to withhold a structurally valid sample (never clipped)."""
    errs = []
    if st["blank_count"]:
        errs.append("%d BLANK (-1) values although N_FILL=0" % st["blank_count"])
    if st["min"] < 0:
        errs.append("negative DN %d" % st["min"])
    if st["distinct"] < 256 or st["max"] == st["min"]:
        errs.append("degenerate: %d distinct values" % st["distinct"])
    if st["top_fraction"] > 0.5:
        errs.append("one value covers %.1f%% of the cube" % (100 * st["top_fraction"]))
    return errs


def decode_values(buf, row):
    data = buf[row["header_bytes"]:row["header_bytes"] + 4 * value_count(row["naxis3"])]
    vals = array.array("i")
    if vals.itemsize != 4:
        die("platform int is not 32-bit")
    vals.frombytes(data)
    if sys.byteorder == "little":
        vals.byteswap()  # FITS is big-endian; now native (little-endian) ints
    return vals


def stats(vals):
    n = len(vals)
    s = sorted(vals)
    distinct = 1 + sum(1 for i in range(1, n) if s[i] != s[i - 1])
    top_val, top_run, run = s[0], 1, 1
    for i in range(1, n):
        if s[i] == s[i - 1]:
            run += 1
        else:
            run = 1
        if run > top_run:
            top_run, top_val = run, s[i]
    return {
        "min": s[0],
        "max": s[-1],
        "median": s[n // 2],
        "distinct": distinct,
        "blank_count": sum(1 for v in vals if v == -1),
        "odd_count": sum(1 for v in vals if v & 1),
        "above_65535": sum(1 for v in vals if v > 65535),
        "top_value": top_val,
        "top_fraction": round(top_run / n, 6),
    }


def le_bytes(vals):
    out = array.array("i", vals)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def cmd_check_label(a):
    rows = read_inventory(a.inventory)
    row = find_row(rows, a.stem)
    b = open(a.label, "rb").read()
    if len(b) != row["label_bytes"] or sha256_bytes(b) != row["label_sha256"]:
        die("label %s size/SHA-256 differs from the pinned value" % a.stem)
    errs = label_errors(b.decode("utf-8"), row)
    if errs:
        die("label %s: %s" % (a.stem, "; ".join(errs)))
    print("label ok %s" % a.stem)


def cmd_check_slice(a):
    rows = read_inventory(a.inventory)
    row = find_row(rows, a.stem)
    errs = slice_errors(open(a.slice, "rb").read(), row)
    if errs:
        die("slice %s: %s" % (a.stem, "; ".join(errs)))
    print("slice ok %s" % a.stem)


def cmd_check_downloads(a):
    rows = read_inventory(a.inventory)
    lines = []
    for r in rows:
        lp = os.path.join(a.downloads, "labels", r["stem"] + ".xml")
        sp = os.path.join(a.downloads, "slices", r["stem"] + ".primary.bin")
        for p in (lp, sp):
            if not os.path.isfile(p):
                die("missing %s" % p)
        lb = open(lp, "rb").read()
        if len(lb) != r["label_bytes"] or sha256_bytes(lb) != r["label_sha256"]:
            die("label %s changed" % r["stem"])
        errs = label_errors(lb.decode("utf-8"), r)
        sb = open(sp, "rb").read()
        errs += slice_errors(sb, r)
        if errs:
            die("%s: %s" % (r["stem"], "; ".join(errs)))
        lines.append("%s  %s.primary.bin\n" % (sha256_bytes(sb), r["stem"]))
    extra = set(os.listdir(os.path.join(a.downloads, "slices"))) - {r["stem"] + ".primary.bin" for r in rows}
    extra = {e for e in extra if not e.endswith(".part")}
    if extra:
        die("unexpected files in slices/: %s" % sorted(extra)[:5])
    with open(os.path.join(a.downloads, "slices.sha256"), "w") as f:
        f.writelines(lines)
    print("downloads ok: %d labels, %d slices" % (len(rows), len(rows)))


def cmd_build(a):
    rows = read_inventory(a.inventory)
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    pinned = {}
    shafile = os.path.join(dl, "slices.sha256")
    if not os.path.isfile(shafile):
        die("slices.sha256 missing; run download.sh first")
    for line in open(shafile):
        h, name = line.split()
        pinned[name] = h
    for old in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, old))
    index = []
    withheld = []
    total_vals = total_bytes = above = 0
    for r in rows:
        name = r["stem"] + ".primary.bin"
        sp = os.path.join(dl, "slices", name)
        buf = open(sp, "rb").read()
        if pinned.get(name) != sha256_bytes(buf):
            die("slice %s changed since download (SHA-256)" % r["stem"])
        lb = open(os.path.join(dl, "labels", r["stem"] + ".xml"), "rb").read()
        errs = label_errors(lb.decode("utf-8"), r) + slice_errors(buf, r)
        if errs:
            die("%s: %s" % (r["stem"], "; ".join(errs)))
        cards, _, _ = parse_header(buf[:r["header_bytes"]])
        vals = decode_values(buf, r)
        st = stats(vals)
        bad = data_anomalies(st)
        if bad:
            withheld.append({"stem": r["stem"], "reasons": bad})
            print("withheld %s: %s" % (r["stem"], "; ".join(bad)))
            continue
        payload = le_bytes(vals)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, r["stem"] + ".i32")
        with open(os.path.join(root, rel), "wb") as f:
            f.write(payload)
        n = len(vals)
        total_vals += n
        total_bytes += len(payload)
        above += st["above_65535"]
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": r["stem"],
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "shape": [r["naxis3"], 133, 15],
            "axes": ["integration", "spatial_bin", "spectral_bin"],
            "orbit": int(r["orbit"]),
            "capture": cards.get("CAPTURE"),
            "int_time_s": float(cards["INT_TIME"]),
            "mcp_volt": float(cards["MCP_VOLT"]),
            "mir_deg": float(cards["MIR_DEG"]),
            "bin_tbl": cards["BIN_TBL"],
            "obs_id": cards.get("OBS_ID"),
            "source_url": "%s/%s/%s_%s.fits" % (BASE_URL, r["month_dir"], r["stem"], r["version"]),
            "fetched_byte_range": [0, r["slice_bytes"] - 1],
            "primary_data_byte_range": [r["header_bytes"], r["slice_bytes"] - 1],
            "min": st["min"],
            "max": st["max"],
            "median": st["median"],
            "distinct_values": st["distinct"],
            "values_above_65535": st["above_65535"],
            "blank_count": st["blank_count"],
            "odd_values": st["odd_count"],
            "top_value": st["top_value"],
            "top_value_fraction": st["top_fraction"],
            "slice_sha256": pinned[name],
            "sample_sha256": sha256_bytes(payload),
        })
        print("ok %s n=%d min=%d max=%d" % (r["stem"], n, st["min"], st["max"]))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for rec in index:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "samples": len(index),
        "values": total_vals,
        "bytes": total_bytes,
        "values_above_65535": above,
        "samples_with_max_above_65535": sum(1 for x in index if x["max"] > 65535),
        "withheld": withheld,
        "inventory_rows": len(rows),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print("build summary: %s" % json.dumps(summary, sort_keys=True))
    if len(withheld) > 0.1 * len(rows):
        die("%d of %d inventory products withheld (> 10%%)" % (len(withheld), len(rows)))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-label")
    s.add_argument("--inventory", required=True)
    s.add_argument("--label", required=True)
    s.add_argument("--stem", required=True)
    s = sub.add_parser("check-slice")
    s.add_argument("--inventory", required=True)
    s.add_argument("--slice", required=True)
    s.add_argument("--stem", required=True)
    s = sub.add_parser("check-downloads")
    s.add_argument("--inventory", required=True)
    s.add_argument("--downloads", required=True)
    s = sub.add_parser("build")
    s.add_argument("--inventory", required=True)
    s.add_argument("--data-root", required=True)
    a = p.parse_args()
    {"check-label": cmd_check_label, "check-slice": cmd_check_slice,
     "check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
