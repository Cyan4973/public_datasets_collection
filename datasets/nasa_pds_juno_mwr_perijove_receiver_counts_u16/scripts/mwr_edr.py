#!/usr/bin/env python3
"""Juno MWR raw EDR (JNO-J-MWR-2-EDR-V2.0) receiver counts -> uint16 samples.

Subcommands:
  plan            write a curl config for missing/incomplete files (.part)
  check-downloads promote complete .part files, check size/MD5/label, parse
  build           emit one little-endian uint16 sample per (file, receiver)

Pure standard library.  Network I/O is done by curl in download.sh.
"""
import argparse
import array
import hashlib
import json
import os
import re
import shutil
import sys

DATASET_ID = "nasa_pds_juno_mwr_perijove_receiver_counts_u16"
BASE_URL = "https://atmos.nmsu.edu/PDS/data/jnomwr_0100V2/DATA/EDR"
STRUCTURE = "MWR_EDR_V04.FMT"
N_FIELDS = 147
HEADER_BYTES = 1275
# (series id, CSV column name).  R5Count (10 GHz) is deliberately NOT a series:
# its counts run ~36k-70.5k and exceed 65535 in 34 of the 68 selected hours
# (the hot noise-diode calibration states), so it is not a uint16 quantity and
# storing it as uint32 would be a hollow mostly-16-bit series.
SERIES = [
    ("juno_mwr_r1_low_gain_counts_u16", "R1_1Count"),
    ("juno_mwr_r1_high_gain_counts_u16", "R1_2Count"),
    ("juno_mwr_r2_low_gain_counts_u16", "R2_1Count"),
    ("juno_mwr_r2_high_gain_counts_u16", "R2_2Count"),
    ("juno_mwr_r3_counts_u16", "R3Count"),
    ("juno_mwr_r4_counts_u16", "R4Count"),
    ("juno_mwr_r6_counts_u16", "R6Count"),
]
MAX_DROP_FRACTION = 0.01
MAX_WITHHELD_FRACTION = 0.10
COUNT_RE = re.compile(rb"^[0-9]{1,10}$")


class EdrError(Exception):
    pass


def read_inventory(path):
    rows = []
    with open(path, encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                r = dict(zip(hdr, line.rstrip("\n").split("\t")))
                r["size_bytes"] = int(r["size_bytes"])
                r["rows"] = int(r["rows"])
                rows.append(r)
    if not rows:
        raise EdrError("empty inventory")
    return rows


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_label(text):
    """Return the PDS3 label keywords this recipe checks."""
    def get(pattern):
        m = re.search(pattern, text)
        if not m:
            raise EdrError("label keyword missing: %s" % pattern)
        return m.group(1)
    return {
        "product_id": get(r'PRODUCT_ID\s*=\s*"([^"]+)"'),
        "md5": get(r'MD5_CHECKSUM\s*=\s*"([0-9a-f]{32})"'),
        "file_records": int(get(r"FILE_RECORDS\s*=\s*(\d+)")),
        "rows": int(get(r"\bROWS\s*=\s*(\d+)")),
        "fields": int(get(r"\bFIELDS\s*=\s*(\d+)")),
        "header_bytes": int(get(r"OBJECT\s*=\s*HEADER\s+BYTES\s*=\s*(\d+)")),
        "structure": get(r'\^STRUCTURE\s*=\s*"([^"]+)"'),
        "data_set_id": get(r'DATA_SET_ID\s*=\s*"([^"]+)"'),
    }


def check_label(lab, rec):
    if lab["product_id"] != rec["file"]:
        raise EdrError("%s: label PRODUCT_ID %s" % (rec["file"], lab["product_id"]))
    if lab["md5"] != rec["md5"]:
        raise EdrError("%s: label MD5 %s != pinned %s" % (rec["file"], lab["md5"], rec["md5"]))
    if lab["rows"] != rec["rows"] or lab["file_records"] != rec["rows"] + 1:
        raise EdrError("%s: label ROWS/FILE_RECORDS %d/%d" % (rec["file"], lab["rows"], lab["file_records"]))
    if lab["fields"] != N_FIELDS or lab["structure"] != STRUCTURE or lab["header_bytes"] != HEADER_BYTES:
        raise EdrError("%s: label structure %r" % (rec["file"], lab))
    if lab["data_set_id"] != "JNO-J-MWR-2-EDR-V2.0":
        raise EdrError("%s: DATA_SET_ID %s" % (rec["file"], lab["data_set_id"]))


def parse_edr(data, expected_rows):
    """Parse one EDR CSV (bytes).  Returns (columns, stats).

    columns: {column_name: list of ints} for the 7 emitted count columns (SERIES) of kept rows.
    Policy: rows with pktType != 0 are dropped and counted; pktType 0 rows
    with any empty count field are dropped and counted; more than 1% dropped
    is fatal.  A non-digit count, a wrong field count or a data row count
    different from the label ROWS is fatal.  Values above 65535 are returned
    as-is; the caller withholds that (file, receiver) sample.
    """
    nl = data.find(b"\r\n")
    if nl < 0 or nl + 2 != HEADER_BYTES:
        raise EdrError("header line is not %d bytes incl. CRLF" % HEADER_BYTES)
    names = data[:nl].decode("ascii").split(",")
    if len(names) != N_FIELDS or len(set(names)) != N_FIELDS:
        raise EdrError("header has %d fields" % len(names))
    pos = {n: i for i, n in enumerate(names)}
    for need in ["t_ephem_time", "pktType", "RecvrConfig"] + [c for _, c in SERIES]:
        if need not in pos:
            raise EdrError("header lacks %s" % need)
    if not data.endswith(b"\r\n"):
        raise EdrError("file does not end with CRLF")
    lines = data[nl + 2:-2].split(b"\r\n")
    if len(lines) != expected_rows:
        raise EdrError("data rows %d != label ROWS %d" % (len(lines), expected_rows))
    cidx = [pos[c] for _, c in SERIES]
    i_pkt, i_cfg, i_t = pos["pktType"], pos["RecvrConfig"], pos["t_ephem_time"]
    cols = [[] for _ in SERIES]
    non_science = blank = gaps = 0
    cfg_counts = {}
    prev_t = None
    for ln in lines:
        f = ln.split(b",")
        if len(f) != N_FIELDS:
            raise EdrError("row with %d fields" % len(f))
        if f[i_pkt] != b"0":
            non_science += 1
            continue
        vals = [f[i] for i in cidx]
        if any(v == b"" for v in vals):
            blank += 1
            continue
        for k, v in enumerate(vals):
            if not COUNT_RE.match(v):
                raise EdrError("non-integer count %r" % v)
            cols[k].append(int(v))
        cfg = f[i_cfg].decode("ascii")
        cfg_counts[cfg] = cfg_counts.get(cfg, 0) + 1
        t = float(f[i_t])
        if prev_t is not None and not (0.09 <= t - prev_t <= 0.11):
            gaps += 1
        prev_t = t
    dropped = non_science + blank
    if dropped > MAX_DROP_FRACTION * expected_rows:
        raise EdrError("dropped %d of %d rows" % (dropped, expected_rows))
    stats = {
        "label_rows": expected_rows,
        "kept_rows": len(cols[0]),
        "dropped_non_science_rows": non_science,
        "dropped_blank_count_rows": blank,
        "time_gaps": gaps,
        "recvr_config_counts": dict(sorted(cfg_counts.items())),
    }
    return {c: cols[k] for k, (_, c) in enumerate(SERIES)}, stats


# ---------------------------------------------------------------- download

def paths(downloads, rec):
    base = rec["file"][:-4]
    return (os.path.join(downloads, "csv", rec["file"]),
            os.path.join(downloads, "lbl", base + ".LBL"))


def cmd_plan(args):
    recs = read_inventory(args.inventory)
    os.makedirs(os.path.join(args.downloads, "csv"), exist_ok=True)
    os.makedirs(os.path.join(args.downloads, "lbl"), exist_ok=True)
    promote(recs, args.downloads)  # first, so finished files are not re-planned
    out = []
    for rec in recs:
        csv_path, lbl_path = paths(args.downloads, rec)
        base = rec["file"][:-4]
        if not os.path.exists(lbl_path):
            part = lbl_path + ".part"
            if os.path.exists(part):
                os.remove(part)  # small file: refetch whole
            out.append('url = "%s/%s/%s.LBL"\noutput = "%s"\n' % (BASE_URL, rec["dir"], base, part))
        if not os.path.exists(csv_path):
            part = csv_path + ".part"
            if os.path.exists(part) and os.path.getsize(part) > rec["size_bytes"]:
                os.remove(part)
            out.append('url = "%s/%s/%s"\noutput = "%s"\n' % (BASE_URL, rec["dir"], rec["file"], part))
    with open(args.config, "w", encoding="ascii") as fh:
        fh.write("".join(out))


def promote(recs, downloads):
    """Promote finished .part files; drop corrupt ones."""
    for rec in recs:
        csv_path, lbl_path = paths(downloads, rec)
        part = lbl_path + ".part"
        if os.path.exists(part):
            try:
                lab = parse_label(open(part, encoding="ascii").read())
                check_label(lab, rec)
                os.replace(part, lbl_path)
            except (EdrError, UnicodeDecodeError) as e:
                print("discarding bad label part %s: %s" % (part, e))
                os.remove(part)
        part = csv_path + ".part"
        if os.path.exists(part) and os.path.getsize(part) == rec["size_bytes"]:
            got = md5_file(part)
            if got == rec["md5"]:
                os.replace(part, csv_path)
            else:
                print("discarding %s: md5 %s != %s" % (part, got, rec["md5"]))
                os.remove(part)


def cmd_plan_main(args):
    cmd_plan(args)
    with open(args.config, encoding="ascii") as fh:
        pending = sum(1 for ln in fh if ln.startswith("url = "))
    print("pending=%d" % pending)


def cmd_check_downloads(args):
    recs = read_inventory(args.inventory)
    total = 0
    for rec in recs:
        csv_path, lbl_path = paths(args.downloads, rec)
        if not os.path.exists(csv_path) or not os.path.exists(lbl_path):
            raise EdrError("missing %s" % rec["file"])
        check_label(parse_label(open(lbl_path, encoding="ascii").read()), rec)
        if os.path.getsize(csv_path) != rec["size_bytes"]:
            raise EdrError("%s: size mismatch" % rec["file"])
        if md5_file(csv_path) != rec["md5"]:
            raise EdrError("%s: md5 mismatch" % rec["file"])
        with open(csv_path, "rb") as fh:
            cols, st = parse_edr(fh.read(), rec["rows"])
        over = [c for _, c in SERIES if max(cols[c]) > 65535]
        print("ok %s rows=%d kept=%d dropped=%d gaps=%d over65535=%s"
              % (rec["file"], st["label_rows"], st["kept_rows"],
                 st["dropped_non_science_rows"] + st["dropped_blank_count_rows"],
                 st["time_gaps"], ",".join(over) or "-"))
        total += rec["size_bytes"]
    print("checked %d files, %d bytes" % (len(recs), total))


# ---------------------------------------------------------------- build

def cmd_build(args):
    recs = read_inventory(args.inventory)
    root = args.data_root
    downloads = os.path.join(root, "downloads", DATASET_ID)
    samples_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (samples_root, index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(samples_root, sid))
    os.makedirs(index_dir)
    os.makedirs(filtered_dir, exist_ok=True)

    index_rows, file_stats, withheld = [], [], []
    for rec in recs:
        csv_path, lbl_path = paths(downloads, rec)
        check_label(parse_label(open(lbl_path, encoding="ascii").read()), rec)
        with open(csv_path, "rb") as fh:
            data = fh.read()
        if len(data) != rec["size_bytes"] or hashlib.md5(data).hexdigest() != rec["md5"]:
            raise EdrError("%s: size/md5 mismatch" % rec["file"])
        cols, st = parse_edr(data, rec["rows"])
        st["file"] = rec["file"]
        file_stats.append(st)
        base = rec["file"][:-4]
        for sid, col in SERIES:
            vals = cols[col]
            vmax = max(vals)
            if vmax > 65535:
                withheld.append({"file": rec["file"], "series_id": sid, "max": vmax,
                                 "values_above_65535": sum(1 for v in vals if v > 65535)})
                continue
            arr = array.array("H", vals)
            if sys.byteorder != "little":
                arr.byteswap()
            raw = arr.tobytes()
            rel = os.path.join("samples", DATASET_ID, sid, base + ".u16")
            with open(os.path.join(root, rel), "wb") as fo:
                fo.write(raw)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "source_file": rec["file"],
                "source_column": col,
                "source_md5": rec["md5"],
                "orbit": int(rec["orbit"]),
                "pass_index": int(rec["pass_index"]),
                "hour_position": int(rec["hour_position"]),
                "start_time": rec["start_time"],
                "label_rows": st["label_rows"],
                "dropped_non_science_rows": st["dropped_non_science_rows"],
                "dropped_blank_count_rows": st["dropped_blank_count_rows"],
                "time_gaps": st["time_gaps"],
                "min": min(vals),
                "max": vmax,
                "distinct_values": len(set(vals)),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        print("built %s kept=%d dropped=%d gaps=%d" % (rec["file"], st["kept_rows"],
              st["dropped_non_science_rows"] + st["dropped_blank_count_rows"], st["time_gaps"]))
    for sid, _ in SERIES:
        lost = sum(1 for w in withheld if w["series_id"] == sid)
        if lost > MAX_WITHHELD_FRACTION * len(recs):
            raise EdrError("%s: %d of %d samples exceed 65535" % (sid, lost, len(recs)))
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="ascii") as fo:
        for r in index_rows:
            fo.write(json.dumps(r, sort_keys=True) + "\n")
    totals = {}
    for r in index_rows:
        t = totals.setdefault(r["series_id"], [0, 0, 0])
        t[0] += 1
        t[1] += r["value_count"]
        t[2] += r["sample_size_bytes"]
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="ascii") as fo:
        json.dump({"files": file_stats, "withheld_samples": withheld,
                   "series_totals": {k: {"sample_count": v[0], "value_count": v[1],
                                         "total_size_bytes": v[2]} for k, v in totals.items()}},
                  fo, indent=1, sort_keys=True)
    for sid, _ in SERIES:
        t = totals.get(sid, [0, 0, 0])
        print("series %s samples=%d values=%d bytes=%d" % (sid, t[0], t[1], t[2]))
    print("total samples=%d values=%d bytes=%d withheld=%d"
          % (len(index_rows), sum(r["value_count"] for r in index_rows),
             sum(r["sample_size_bytes"] for r in index_rows), len(withheld)))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--inventory", required=True)
    a.add_argument("--downloads", required=True)
    a.add_argument("--config", required=True)
    b = sub.add_parser("check-downloads")
    b.add_argument("--inventory", required=True)
    b.add_argument("--downloads", required=True)
    c = sub.add_parser("build")
    c.add_argument("--inventory", required=True)
    c.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "plan":
            cmd_plan_main(args)
        elif args.cmd == "check-downloads":
            cmd_check_downloads(args)
        else:
            cmd_build(args)
    except EdrError as e:
        sys.exit("FATAL: %s" % e)


if __name__ == "__main__":
    main()
