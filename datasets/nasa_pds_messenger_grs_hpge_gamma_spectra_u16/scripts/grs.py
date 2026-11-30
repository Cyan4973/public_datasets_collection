#!/usr/bin/env python3
"""MESSENGER GRS HPGe raw spectra (GRS_RAW EDR): plan, check and build.

Pure standard library. Subcommands:

  headers  parse a curl multipart/byteranges response of 24-byte row headers
           (discover.sh only) and append the decoded headers to a JSON file
  plan     build sources.tsv from index.tab, the volume MD5 manifest, the month
           directory listings and the decoded row headers (discover.sh only)
  check    validate downloaded .dat/.lbl/.fmt files (download.sh)
  build    decode qualifying rows into little-endian uint16 samples (build.sh)

Row layout (label/grs_hpge_raw.fmt, 32792-byte fixed records, big-endian):
  MET u32, ACCUM_TIME u32, MIDPOINT_MET u32, ORBIT_NUMBER u16, START_BIN u16,
  NUMBER_OF_BINS u16, GRS_PRIORITY_LEVEL u16, MISSING_DATA_PACKETS u16,
  BAD_DATA_FLAG u16, HPGE_RAW 16384 x MSB_UNSIGNED_INTEGER (2 bytes).
"""
import argparse
import csv
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_messenger_grs_hpge_gamma_spectra_u16"
SERIES_ID = "grs_hpge_raw_3600s_spectrum_u16"
ROW_BYTES = 32792
HEADER = struct.Struct(">IIIHHHHHH")
N_CHAN = 16384
SPEC = struct.Struct(">%dH" % N_CHAN)
VOLUME_ROOT = "https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-grs-rawdata-v1/"
FMT_URL = VOLUME_ROOT + "messgrs_1001/label/grs_hpge_raw.fmt"

# Ge operational periods in Mercury orbit (DOY of 2011, inclusive) from the
# data set catalog document/mess_grsedr_ds.txt ("Mercury Orbit ... Ge" rows);
# the catalog says periods with high voltage down or broad energy resolution
# are already removed from this list. The catalog table ends on 2011-09-17,
# the end of release 7 coverage.
GE_PERIODS = [(82, 154), (162, 165), (167, 186), (201, 206), (209, 249), (251, 260)]
# Solar particle events that did not safe the detector; the catalog says these
# "should probably be eliminated from analysis" (SPE2 08-02, SPE3 08-04/05,
# SPE4 08-09, SPE5 09-08/09-2011).
SPE_DAYS = {214, 216, 217, 221, 251, 252}

ACCUM_TIME = 3600
# Row-level total-count gate for the 3600 s spectra. Sampled spectra from the
# documented Ge periods hold 445k-714k counts; solar-particle-event spectra in
# neighbouring excluded days hold 2.5M-13.5M; high-voltage-off rows hold 0.
MIN_TOTAL = 300_000
MAX_TOTAL = 1_000_000

SOURCES_FIELDS = [
    "ordinal", "doy", "date", "mission_phase", "dat_url", "dat_bytes", "dat_md5",
    "lbl_url", "lbl_bytes", "lbl_md5", "rows", "rows_3600",
]


def selected_days():
    return [d for a, b in GE_PERIODS for d in range(a, b + 1) if d not in SPE_DAYS]


def row_qualifies(h):
    """Header-level filter: (qualifies, reason)."""
    met, accum, mid, orbit, start_bin, nbins, prio, missing, bad = h
    if accum != ACCUM_TIME:
        return False, "accum_time"
    if start_bin != 0 or nbins != 1024:
        return False, "bin_layout"
    if missing != 0:
        return False, "missing_packets"
    if bad != 0:
        return False, "bad_data_flag"
    return True, ""


def spectrum_gate(spec):
    """Row-level count gate on a decoded spectrum: (keep, reason, total)."""
    total = sum(spec)
    if max(spec) == min(spec):
        return False, "constant", total
    if max(spec) >= 65535:
        return False, "channel_saturated", total
    if total < MIN_TOTAL:
        return False, "total_below_%d" % MIN_TOTAL, total
    if total > MAX_TOTAL:
        return False, "total_above_%d" % MAX_TOTAL, total
    return True, "", total


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    for i, r in enumerate(rows, 1):
        if int(r["ordinal"]) != i:
            raise SystemExit("sources.tsv ordinal sequence broken")
    return rows


def label_values(text):
    vals = {}
    for line in text.splitlines():
        m = re.match(r"\s*([\^A-Z_]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) not in vals:
            vals[m.group(1)] = m.group(2).strip('"').strip()
    return vals


def check_label(path, stem, dat_bytes):
    text = open(path, encoding="ascii", errors="strict").read()
    v = label_values(text)
    rows = dat_bytes // ROW_BYTES
    want = {
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": str(ROW_BYTES),
        "FILE_RECORDS": str(rows),
        "ROWS": str(rows),
        "ROW_BYTES": str(ROW_BYTES),
        "PRODUCT_ID": stem.upper() + "_DAT",
        "STANDARD_DATA_PRODUCT_ID": "GRS_HPGE_RAW_SPECTRA",
        "INSTRUMENT_HOST_NAME": "MESSENGER",
        "DETECTOR_ID": "HPGE",
        "MISSION_PHASE_NAME": "MERCURY ORBIT",
        "INTERCHANGE_FORMAT": "BINARY",
        "^TABLE": stem.upper() + ".DAT",
        "^STRUCTURE": "GRS_HPGE_RAW.FMT",
        "COLUMNS": "10",
    }
    for k, val in want.items():
        if v.get(k) != val:
            raise SystemExit(f"{path}: label {k}={v.get(k)!r}, expected {val!r}")


def check_fmt(path):
    text = open(path, encoding="ascii").read()
    cols = re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT", text, re.S)
    got = []
    for c in cols:
        d = {k: v.strip().strip('"') for k, v in re.findall(r"^\s*(NAME|BYTES|DATA_TYPE|START_BYTE|ITEMS|ITEM_BYTES)\s*=\s*(\S+)", c, re.M)}
        got.append((d.get("NAME"), d.get("START_BYTE"), d.get("BYTES"), d.get("DATA_TYPE"), d.get("ITEMS")))
    want = [
        ("MET", "1", "4", "MSB_UNSIGNED_INTEGER", None),
        ("ACCUM_TIME", "5", "4", "MSB_UNSIGNED_INTEGER", None),
        ("MIDPOINT_MET", "9", "4", "MSB_UNSIGNED_INTEGER", None),
        ("ORBIT_NUMBER", "13", "2", "MSB_UNSIGNED_INTEGER", None),
        ("START_BIN", "15", "2", "MSB_UNSIGNED_INTEGER", None),
        ("NUMBER_OF_BINS", "17", "2", "MSB_UNSIGNED_INTEGER", None),
        ("GRS_PRIORITY_LEVEL", "19", "2", "MSB_UNSIGNED_INTEGER", None),
        ("MISSING_DATA_PACKETS", "21", "2", "MSB_UNSIGNED_INTEGER", None),
        ("BAD_DATA_FLAG", "23", "2", "MSB_UNSIGNED_INTEGER", None),
        ("HPGE_RAW", "25", "32768", "MSB_UNSIGNED_INTEGER", "16384"),
    ]
    if got != want:
        raise SystemExit(f"{path}: column layout differs from the expected GRS_HPGE_RAW.FMT: {got}")


def iter_rows(path):
    """Yield (row_index, header tuple, raw big-endian spectrum bytes)."""
    size = os.path.getsize(path)
    if size % ROW_BYTES:
        raise SystemExit(f"{path}: size {size} not a multiple of {ROW_BYTES}")
    with open(path, "rb") as f:
        i = 0
        while True:
            rec = f.read(ROW_BYTES)
            if not rec:
                break
            if len(rec) != ROW_BYTES:
                raise SystemExit(f"{path}: truncated row {i}")
            yield i, HEADER.unpack_from(rec, 0), rec[24:]
            i += 1


# ---------------------------------------------------------------- discover

def cmd_headers(a):
    raw = open(a.response, "rb").read()
    heads = open(a.response_headers, "rb").read()
    m = re.search(rb"boundary=([^\s;]+)", heads)
    if not m:
        raise SystemExit(f"{a.response}: not a multipart/byteranges response")
    bnd = b"--" + m.group(1).strip(b'"')
    out = json.load(open(a.json)) if os.path.exists(a.json) else {}
    rows = out.setdefault(a.key, {})
    for part in raw.split(bnd)[1:-1]:
        hd, _, body = part.partition(b"\r\n\r\n")
        cr = re.search(rb"Content-Range: bytes (\d+)-(\d+)/(\d+)", hd)
        if not cr or int(cr.group(1)) % ROW_BYTES or int(cr.group(2)) - int(cr.group(1)) != 23:
            raise SystemExit(f"{a.response}: unexpected part range")
        rows[str(int(cr.group(1)) // ROW_BYTES)] = list(HEADER.unpack(body[:24]))
    json.dump(out, open(a.json, "w"))


def cmd_plan(a):
    # MD5 manifest: "HEX  messgrs_1001\\data\\2011\\month\\grs_raw2011DDDzzz.dat"
    md5 = {}
    for line in open(a.md5, encoding="latin-1"):
        parts = line.split(None, 1)
        if len(parts) == 2:
            md5[parts[1].strip().replace("\\", "/").lower()] = parts[0].lower()
    # Month listings (IIS): "<size> <A HREF="/messenger/.../file">"
    sizes = {}
    for path in a.listing:
        for s, href in re.findall(r"\s(\d+) <A HREF=\"([^\"]+)\"", open(path, encoding="latin-1").read()):
            sizes[href.lower()] = int(s)
    # index.tab: product file path and mission phase
    phase = {}
    for line in open(a.index, encoding="ascii"):
        f = [x.strip().strip('"').strip() for x in line.split(",")]
        if len(f) > 8 and f[8] == "GRS_HPGE_RAW_SPECTRA":
            phase[f[1].lower()] = (f[2], f[9][:10])
    heads = json.load(open(a.headers))
    out = []
    skipped = []
    for doy in selected_days():
        stem = "grs_raw2011%03dzzz" % doy
        idx_key = None
        for k in phase:
            if k.endswith("/" + stem + ".lbl") and k.startswith("data/2011/"):
                idx_key = k
        if idx_key is None:
            raise SystemExit(f"{stem} missing from index.tab")
        mission_phase, date = phase[idx_key]
        if mission_phase != "MERCURY ORBIT":
            raise SystemExit(f"{stem}: mission phase {mission_phase}")
        rel = "messgrs_1001/" + idx_key[:-4]
        dat_rel, lbl_rel = rel + ".dat", rel + ".lbl"
        href = "/messenger/mess-e_v_h-grns-2-grs-rawdata-v1/"
        dat_bytes, lbl_bytes = sizes[(href + dat_rel)], sizes[(href + lbl_rel)]
        if dat_bytes % ROW_BYTES:
            raise SystemExit(f"{stem}: size {dat_bytes}")
        nrows = dat_bytes // ROW_BYTES
        h = heads.get(str(doy))
        if h is None or len(h) != nrows:
            raise SystemExit(f"{stem}: decoded headers {0 if h is None else len(h)} != rows {nrows}")
        n3600 = sum(1 for i in range(nrows) if row_qualifies(h[str(i)])[0])
        if n3600 == 0:
            skipped.append(doy)
            continue
        out.append({
            "ordinal": len(out) + 1, "doy": doy, "date": date, "mission_phase": mission_phase,
            "dat_url": VOLUME_ROOT + dat_rel, "dat_bytes": dat_bytes, "dat_md5": md5[dat_rel],
            "lbl_url": VOLUME_ROOT + lbl_rel, "lbl_bytes": lbl_bytes, "lbl_md5": md5[lbl_rel],
            "rows": nrows, "rows_3600": n3600,
        })
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SOURCES_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    total = sum(r["dat_bytes"] + r["lbl_bytes"] for r in out)
    print(f"plan: {len(selected_days())} documented Ge-period days (SPE days removed); "
          f"{len(skipped)} without any qualifying 3600 s row skipped: {skipped}")
    print(f"plan: {len(out)} products, {sum(r['rows_3600'] for r in out)} qualifying rows, {total} bytes")
    print(f"fmt_md5 {md5['messgrs_1001/label/grs_hpge_raw.fmt']}")


# ---------------------------------------------------------------- download check

def cmd_check(a):
    rows = read_sources(a.sources)
    check_fmt(os.path.join(a.download_dir, "grs_hpge_raw.fmt"))
    n = 0
    for r in rows:
        stem = "grs_raw2011%03dzzz" % int(r["doy"])
        dat = os.path.join(a.download_dir, stem + ".dat")
        lbl = os.path.join(a.download_dir, stem + ".lbl")
        if os.path.getsize(dat) != int(r["dat_bytes"]) or md5_file(dat) != r["dat_md5"]:
            raise SystemExit(f"{dat}: size/md5 mismatch")
        if os.path.getsize(lbl) != int(r["lbl_bytes"]) or md5_file(lbl) != r["lbl_md5"]:
            raise SystemExit(f"{lbl}: size/md5 mismatch")
        check_label(lbl, stem, int(r["dat_bytes"]))
        q = 0
        for i, h, _ in iter_rows(dat):
            if h[1] == 0 or h[5] != 1024:
                raise SystemExit(f"{dat}: row {i} implausible header {h}")
            q += row_qualifies(h)[0]
        if q != int(r["rows_3600"]):
            raise SystemExit(f"{dat}: {q} qualifying rows, pinned {r['rows_3600']}")
        n += q
    print(f"check ok: {len(rows)} products, {n} qualifying 3600 s rows")


# ---------------------------------------------------------------- build

def cmd_build(a):
    rows = read_sources(a.sources)
    check_fmt(os.path.join(a.download_dir, "grs_hpge_raw.fmt"))
    os.makedirs(a.samples_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    # remove stale samples
    for root, dirs, files in os.walk(a.samples_dir, topdown=False):
        for fn in files:
            os.remove(os.path.join(root, fn))
        for dn in dirs:
            os.rmdir(os.path.join(root, dn))
    index = []
    dropped = []
    header_reasons = {}
    for r in rows:
        stem = "grs_raw2011%03dzzz" % int(r["doy"])
        dat = os.path.join(a.download_dir, stem + ".dat")
        lbl = os.path.join(a.download_dir, stem + ".lbl")
        if os.path.getsize(dat) != int(r["dat_bytes"]):
            raise SystemExit(f"{dat}: size mismatch")
        check_label(lbl, stem, int(r["dat_bytes"]))
        q = 0
        for i, h, raw in iter_rows(dat):
            ok, why = row_qualifies(h)
            if not ok:
                header_reasons[why] = header_reasons.get(why, 0) + 1
                continue
            q += 1
            spec = SPEC.unpack(raw)
            keep, why, total = spectrum_gate(spec)
            if not keep:
                dropped.append({"product": stem, "row": i, "met": h[0], "orbit": h[3], "reason": why, "total_counts": total})
                continue
            out_dir = os.path.join(a.samples_dir, stem)
            os.makedirs(out_dir, exist_ok=True)
            out = os.path.join(out_dir, "row%05d_orbit%04d.bin" % (i, h[3]))
            le = struct.pack("<%dH" % N_CHAN, *spec)
            with open(out, "wb") as f:
                f.write(le)
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(out, a.data_root),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(le),
                "value_count": N_CHAN,
                "source_product": stem.upper() + ".DAT",
                "source_row": i,
                "met": h[0],
                "accum_time_s": h[1],
                "midpoint_met": h[2],
                "orbit_number": h[3],
                "grs_priority_level": h[6],
                "total_counts": total,
                "min": min(spec),
                "max": max(spec),
                "zero_fraction": round(spec.count(0) / N_CHAN, 6),
            })
        if q != int(r["rows_3600"]):
            raise SystemExit(f"{dat}: {q} qualifying rows, pinned {r['rows_3600']}")
    with open(a.index, "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "products": len(rows),
        "qualifying_rows": sum(int(r["rows_3600"]) for r in rows),
        "samples": len(index),
        "total_size_bytes": sum(x["sample_size_bytes"] for x in index),
        "values": sum(x["value_count"] for x in index),
        "header_excluded_rows": header_reasons,
        "dropped": dropped,
        "total_counts_min": min(x["total_counts"] for x in index),
        "total_counts_max": max(x["total_counts"] for x in index),
        "channel_max": max(x["max"] for x in index),
        "zero_fraction_mean": round(sum(x["zero_fraction"] for x in index) / len(index), 6),
    }
    json.dump(summary, open(a.stats, "w"), indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "dropped"}, indent=1))
    print(f"dropped {len(dropped)}: {dropped}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("headers")
    s.add_argument("--response", required=True)
    s.add_argument("--response-headers", required=True)
    s.add_argument("--json", required=True)
    s.add_argument("--key", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--index", required=True)
    s.add_argument("--md5", required=True)
    s.add_argument("--headers", required=True)
    s.add_argument("--listing", action="append", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("check")
    s.add_argument("--sources", required=True)
    s.add_argument("--download-dir", required=True)
    s = sub.add_parser("build")
    s.add_argument("--sources", required=True)
    s.add_argument("--download-dir", required=True)
    s.add_argument("--samples-dir", required=True)
    s.add_argument("--index", required=True)
    s.add_argument("--stats", required=True)
    s.add_argument("--data-root", required=True)
    a = p.parse_args()
    {"headers": cmd_headers, "plan": cmd_plan, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
