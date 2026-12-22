#!/usr/bin/env python3
"""CEEW smart-meter (Harvard Dataverse doi:10.7910/DVN/GOCHJH) helper.

Subcommands:
  selftest
  check-metadata <dataset.json> <sources.tsv>
  check-file <path> <file_id> <sources.tsv>
  build <sources.tsv> <download_dir> <data_root> <dataset_id> <series_id>

Pure standard library. The build parses each district-year CSV with the csv
module, converts t_kWh to integer Wh exactly (Decimal(s) * 1000 must be
integral), groups rows into contiguous per-meter blocks, applies the written
whole-sample exclusion rules, and writes one uint8 file per kept meter-year.
"""
import csv
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation

EXPECTED_HEADER = ["x_Timestamp", "t_kWh", "z_Avg Voltage (Volt)",
                   "z_Avg Current (Amp)", "y_Freq (Hz)", "meter"]
EXPECTED_VERSION = (2, 0)
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
METER_RE = {"bareilly": re.compile(r"^BR\d{2}$"), "mathura": re.compile(r"^MH\d{2}$")}
MISSING_TOKENS = {"", "NA", "N/A", "NaN", "nan", "null", "NULL", "None"}
MIN_ROWS = 1000          # whole meter-year dropped below this many kept rows
DOMINANT_SHARE = 0.80    # whole meter-year dropped if one value holds >= 80%
U8_MAX = 255


def read_sources(path):
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 6:
        raise SystemExit(f"FATAL: expected 6 sources, got {len(rows)}")
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
    return rows


_WH_CACHE = {}


def kwh_to_wh(s):
    """Exact conversion of a t_kWh decimal string to integer Wh.

    Returns None for a missing token. Raises ValueError for anything that is
    not a finite decimal on the 0.001 kWh lattice.
    """
    v = _WH_CACHE.get(s)
    if v is not None or s in _WH_CACHE:
        return v
    t = s.strip()
    if t in MISSING_TOKENS:
        _WH_CACHE[s] = None
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise ValueError(f"unparseable t_kWh {s!r}")
    if not d.is_finite():
        raise ValueError(f"non-finite t_kWh {s!r}")
    w = d * 1000
    if w != w.to_integral_value():
        raise ValueError(f"t_kWh {s!r} not on the 0.001 kWh lattice")
    v = int(w)
    _WH_CACHE[s] = v
    return v


def iter_meter_blocks(fh, district):
    """Yield (meter, values, info) per contiguous meter block of one file.

    values: list of int Wh in stored row order (missing rows skipped).
    info: rows, missing, dup_ts, first_ts, last_ts.
    Fatal if a meter re-appears after its block ended, if a timestamp is
    malformed or decreases inside a block, or if a row is malformed.
    """
    reader = csv.reader(fh)
    header = next(reader)
    if header != EXPECTED_HEADER:
        raise SystemExit(f"FATAL: unexpected header {header!r}")
    seen = set()
    cur = None
    vals = []
    info = None
    prev_ts = None
    mre = METER_RE[district]
    for lineno, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != 6:
            raise SystemExit(f"FATAL: line {lineno}: {len(row)} fields")
        ts, kwh, meter = row[0], row[1], row[5]
        if meter != cur:
            if cur is not None:
                yield cur, vals, info
            if not mre.match(meter):
                raise SystemExit(f"FATAL: line {lineno}: unexpected meter code {meter!r}")
            if meter in seen:
                raise SystemExit(f"FATAL: line {lineno}: meter {meter} re-appears (not one contiguous block)")
            seen.add(meter)
            cur = meter
            vals = []
            info = {"rows": 0, "missing": 0, "dup_ts": 0, "first_ts": ts, "last_ts": ts}
            prev_ts = None
        if not TS_RE.match(ts):
            raise SystemExit(f"FATAL: line {lineno}: malformed timestamp {ts!r}")
        if prev_ts is not None:
            if ts < prev_ts:
                raise SystemExit(f"FATAL: line {lineno}: {meter} timestamp decreases {prev_ts} -> {ts}")
            if ts == prev_ts:
                info["dup_ts"] += 1
        prev_ts = ts
        info["rows"] += 1
        info["last_ts"] = ts
        try:
            w = kwh_to_wh(kwh)
        except ValueError as exc:
            raise SystemExit(f"FATAL: line {lineno}: {exc}")
        if w is None:
            info["missing"] += 1
            continue
        vals.append(w)
    if cur is not None:
        yield cur, vals, info


def classify(vals):
    """Whole-sample exclusion rules, applied in this order."""
    n = len(vals)
    if n == 0:
        return "excluded", "empty", None
    mn, mx = min(vals), max(vals)
    if mn < 0:
        return "excluded", "negative_value", None
    if mx > U8_MAX:
        return "excluded", "value_above_255", None
    if n < MIN_ROWS:
        return "excluded", "fewer_than_1000_values", None
    mode_v, mode_c = Counter(vals).most_common(1)[0]
    share = mode_c / n
    if share >= DOMINANT_SHARE:
        return "excluded", f"dominant_value_{mode_v}_share_{share:.4f}", share
    return "kept", "", share


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check_metadata(json_path, sources_path):
    with open(json_path) as fh:
        d = json.load(fh)["data"]
    if d.get("persistentUrl") != "https://doi.org/10.7910/DVN/GOCHJH":
        raise SystemExit(f"FATAL: unexpected persistentUrl {d.get('persistentUrl')}")
    v = d["latestVersion"]
    ver = (v.get("versionNumber"), v.get("versionMinorNumber"))
    if ver != EXPECTED_VERSION or v.get("versionState") != "RELEASED":
        raise SystemExit(f"FATAL: dataset version {ver} {v.get('versionState')} != 2.0 RELEASED")
    lic = v.get("license") or {}
    if lic.get("name") != "CC0 1.0" or lic.get("rightsIdentifier") != "CC0-1.0":
        raise SystemExit(f"FATAL: license changed: {lic}")
    files = {f["dataFile"]["id"]: f for f in v["files"]}
    for s in read_sources(sources_path):
        f = files.get(int(s["file_id"]))
        if f is None:
            raise SystemExit(f"FATAL: file {s['file_id']} missing from dataset")
        df = f["dataFile"]
        if f.get("label") != s["label"] or f.get("restricted"):
            raise SystemExit(f"FATAL: file {s['file_id']} label/restricted changed: {f.get('label')} {f.get('restricted')}")
        size = df.get("originalFileSize") if s["access"] == "original" else df.get("filesize")
        if size != s["size_bytes"] or df.get("md5") != s["md5"]:
            raise SystemExit(f"FATAL: file {s['file_id']} size/md5 changed: {size} {df.get('md5')}")
    print(f"metadata ok: version 2.0 RELEASED, license CC0 1.0, 6 pinned files")


def cmd_check_file(path, file_id, sources_path):
    src = {s["file_id"]: s for s in read_sources(sources_path)}[file_id]
    size = os.path.getsize(path)
    if size != src["size_bytes"]:
        raise SystemExit(f"FATAL: {path}: size {size} != {src['size_bytes']}")
    with open(path, "rb") as fh:
        head = fh.readline().decode("ascii", "replace").rstrip("\r\n")
    if head != ",".join(EXPECTED_HEADER):
        raise SystemExit(f"FATAL: {path}: unexpected header {head!r}")
    md5 = md5_file(path)
    if md5 != src["md5"]:
        raise SystemExit(f"FATAL: {path}: md5 {md5} != {src['md5']}")
    print(f"file ok: {file_id} {src['local_name']} size={size} md5={md5}")


def cmd_build(sources_path, download_dir, data_root, dataset_id, series_id):
    sample_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    index_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))
    index_rows = []
    table = []
    for s in read_sources(sources_path):
        path = os.path.join(download_dir, s["local_name"])
        if os.path.getsize(path) != s["size_bytes"]:
            raise SystemExit(f"FATAL: {path} size mismatch; re-run download.sh")
        with open(path, newline="", encoding="ascii") as fh:
            for meter, vals, info in iter_meter_blocks(fh, s["district"]):
                status, reason, share = classify(vals)
                rec = {"district": s["district"], "year": s["year"], "meter": meter,
                       "file_id": s["file_id"], "rows": info["rows"], "missing": info["missing"],
                       "dup_ts": info["dup_ts"], "first_ts": info["first_ts"], "last_ts": info["last_ts"],
                       "values": len(vals), "min": min(vals) if vals else "",
                       "max": max(vals) if vals else "",
                       "mode_share": f"{share:.4f}" if share is not None else "",
                       "status": status, "reason": reason}
                table.append(rec)
                print(f"{s['district']} {s['year']} {meter} rows={info['rows']} missing={info['missing']} "
                      f"dup_ts={info['dup_ts']} max={rec['max']} -> {status} {reason}")
                if status != "kept":
                    continue
                payload = bytes(vals)
                name = f"{s['district']}_{s['year']}_{meter}.bin"
                with open(os.path.join(sample_dir, name), "wb") as out:
                    out.write(payload)
                index_rows.append({
                    "dataset_id": dataset_id, "series_id": series_id,
                    "sample_path": f"samples/{dataset_id}/{series_id}/{name}",
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": len(payload),
                    "value_count": len(vals), "min": min(vals), "max": max(vals),
                    "district": s["district"], "year": int(s["year"]), "meter": meter,
                    "source_file_id": int(s["file_id"]), "first_timestamp": info["first_ts"],
                    "last_timestamp": info["last_ts"], "source_rows": info["rows"],
                    "missing_rows_skipped": info["missing"], "duplicate_timestamps": info["dup_ts"],
                    "sha256": hashlib.sha256(payload).hexdigest()})
    cols = ["district", "year", "meter", "file_id", "rows", "missing", "dup_ts", "first_ts",
            "last_ts", "values", "min", "max", "mode_share", "status", "reason"]
    with open(os.path.join(filt_dir, "meter_years.tsv"), "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in table:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    reasons = Counter(r["reason"].split("_share_")[0] if r["reason"].startswith("dominant") else r["reason"]
                      for r in table if r["status"] != "kept")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    print(f"build_summary meter_years={len(table)} kept={len(index_rows)} total_bytes={total} "
          f"median_values={counts[len(counts) // 2] if counts else 0} "
          f"missing_rows_skipped={sum(r['missing'] for r in table)} "
          f"dup_ts={sum(r['dup_ts'] for r in table)} excluded={dict(reasons)}")
    if not index_rows:
        raise SystemExit("FATAL: no samples kept")


def selftest():
    assert kwh_to_wh("0.002") == 2 and kwh_to_wh("0.0") == 0 and kwh_to_wh("0.02") == 20
    assert kwh_to_wh("0.288") == 288 and kwh_to_wh("1.5") == 1500 and kwh_to_wh("") is None
    assert kwh_to_wh("NA") is None
    for bad in ("0.0005", "abc", "Infinity", "NaN1"):
        try:
            kwh_to_wh(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    head = ",".join(EXPECTED_HEADER)
    rows = [head]
    for i in range(1200):
        rows.append(f"2020-01-01 {i // 20:02d}:{(i % 20) * 3:02d}:00,0.0{i % 7:02d},230.1,0.5,50.0,BR02")
    rows.append("2020-01-01 59:57:00,,230.1,0.5,50.0,BR02")        # missing value, skipped
    rows.append("2020-01-01 59:57:00,0.001,230.1,0.5,50.0,BR02")   # duplicate ts, kept
    for i in range(1100):
        rows.append(f"2020-01-01 {i // 20:02d}:{(i % 20) * 3:02d}:00,0.0,0,0,0,BR03")
    rows.append("2020-01-01 00:00:00,0.300,230,1,50,BR05")
    text = "\r\n".join(rows) + "\r\n"
    blocks = list(iter_meter_blocks(io.StringIO(text, newline=""), "bareilly"))
    assert [b[0] for b in blocks] == ["BR02", "BR03", "BR05"]
    m, vals, info = blocks[0]
    assert len(vals) == 1201 and info["missing"] == 1 and info["dup_ts"] == 2 and vals[-1] == 1
    assert vals[:8] == [0, 1, 2, 3, 4, 5, 6, 0]
    assert classify(vals)[0] == "kept"
    assert classify(blocks[1][1])[1].startswith("dominant_value_0")
    assert classify(blocks[2][1])[1] == "value_above_255"
    assert classify([1, 2] * 100)[1] == "fewer_than_1000_values"
    for bad_text in (text + "2020-01-01 00:00:00,0.0,0,0,0,BR02\r\n",          # re-appearing meter
                     head + "\n2020-01-02 00:00:00,0.0,0,0,0,BR02\n2020-01-01 00:00:00,0.0,0,0,0,BR02\n",
                     head + "\n2020-01-02 00:00:00,0.0,0,0,0,MH02\n"):
        try:
            list(iter_meter_blocks(io.StringIO(bad_text, newline=""), "bareilly"))
        except SystemExit:
            pass
        else:
            raise AssertionError("expected failure")
    print("selftest ok")


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "check-metadata":
        cmd_check_metadata(argv[2], argv[3])
    elif cmd == "check-file":
        cmd_check_file(argv[2], argv[3], argv[4])
    elif cmd == "build":
        cmd_build(*argv[2:7])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
