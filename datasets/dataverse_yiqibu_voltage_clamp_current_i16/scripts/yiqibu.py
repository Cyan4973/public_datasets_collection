#!/usr/bin/env python3
"""Download validation and build for dataverse_yiqibu_voltage_clamp_current_i16.

Subcommands:
  selftest                         ABF1 parser self-test on synthetic files
  check-metadata JSON SOURCES      pin version/license and every source row
  check-file PATH FILENAME SOURCES header of a downloaded file matches its row
  build --data-root D --sources S  emit int16 samples + index from local files
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("abf1", os.path.join(HERE, "abf1.py"))
abf1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abf1)

DATASET_ID = "dataverse_yiqibu_voltage_clamp_current_i16"
SERIES_ID = "voltage_clamp_im_i16"
PID = "doi:10.7910/DVN/YIQIBU"
TARGET_SCALE = "0.0305176"
EXPECTED_FILES = 174
RAIL = 32766  # codes with |v| >= RAIL count as rail/clipped (observed clip value -32766)
SAFE_NAME = re.compile(r"^[0-9A-Za-z._-]+\.abf$")


def load_sources(path):
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != EXPECTED_FILES:
        raise SystemExit("sources.tsv: expected %d rows, found %d" % (EXPECTED_FILES, len(rows)))
    names = set()
    for r in rows:
        if not SAFE_NAME.match(r["filename"]) or r["filename"] in names:
            raise SystemExit("sources.tsv: bad or duplicate filename %r" % r["filename"])
        names.add(r["filename"])
    return rows


def check_metadata(json_path, sources_path):
    doc = json.load(open(json_path))
    if doc.get("status") != "OK":
        raise SystemExit("dataset JSON status %r" % doc.get("status"))
    d = doc["data"]
    if d.get("datasetPersistentId") != PID:
        raise SystemExit("unexpected persistent id %r" % d.get("datasetPersistentId"))
    if (d.get("versionNumber"), d.get("versionMinorNumber"), d.get("versionState")) != (1, 0, "RELEASED"):
        raise SystemExit("unexpected version %r.%r %r" % (
            d.get("versionNumber"), d.get("versionMinorNumber"), d.get("versionState")))
    lic = d.get("license") or {}
    if lic.get("rightsIdentifier") != "CC0-1.0" or "publicdomain/zero/1.0" not in lic.get("uri", ""):
        raise SystemExit("unexpected license %r" % lic)
    by_id = {f["dataFile"]["id"]: f for f in d["files"]}
    total = 0
    for r in load_sources(sources_path):
        f = by_id.get(int(r["datafile_id"]))
        if f is None:
            raise SystemExit("datafile %s missing from version 1.0" % r["datafile_id"])
        df = f["dataFile"]
        if f.get("restricted"):
            raise SystemExit("datafile %s is restricted" % r["datafile_id"])
        if (df["filename"], str(df["filesize"]), df["md5"]) != (r["filename"], r["size_bytes"], r["md5"]):
            raise SystemExit("metadata drift for %s: %r" % (r["filename"], (df["filename"], df["filesize"], df["md5"])))
        total += int(r["size_bytes"])
    print("metadata ok: version 1.0 RELEASED, CC0-1.0, %d pinned files, %d bytes" % (EXPECTED_FILES, total))


def header_for(path, size):
    with open(path, "rb") as fh:
        h = abf1.parse_header(fh.read(abf1.HEADER_BYTES))
    bad = abf1.selection_failures(h, size)
    if bad:
        raise SystemExit("%s fails selection: %s" % (path, "; ".join(bad)))
    return h


def check_row(h, r, path):
    if abf1.scale_key(h) != TARGET_SCALE or abf1.scale_key(h) != r["pa_per_code"]:
        raise SystemExit("%s: scale %s pA/code, expected %s" % (path, abf1.scale_key(h), TARGET_SCALE))
    if str(h["actual_acq_length"]) != r["acq_length"] or str(h["data_section_ptr"]) != r["data_ptr_blocks"]:
        raise SystemExit("%s: header acq/ptr %d/%d disagree with sources.tsv" % (
            path, h["actual_acq_length"], h["data_section_ptr"]))


def check_file(path, filename, sources_path):
    rows = {r["filename"]: r for r in load_sources(sources_path)}
    r = rows[filename]
    h = header_for(path, os.path.getsize(path))
    check_row(h, r, path)
    print("header ok %s acq=%d pA/code=%s" % (filename, h["actual_acq_length"], abf1.scale_key(h)))


def build(data_root, sources_path):
    dl = os.path.join(data_root, "downloads", DATASET_ID, "abf")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for old in os.listdir(out_dir):
        if old.endswith(".bin"):
            os.remove(os.path.join(out_dir, old))
    rows = load_sources(sources_path)
    index, meta = [], []
    seen = {}
    total_bytes = total_values = 0
    for r in rows:
        path = os.path.join(dl, r["filename"])
        size = os.path.getsize(path)
        if str(size) != r["size_bytes"]:
            raise SystemExit("%s: size %d != pinned %s" % (path, size, r["size_bytes"]))
        h = header_for(path, size)
        check_row(h, r, path)
        raw = abf1.read_codes(path, h)  # int16 little-endian on disk == output layout
        n = h["actual_acq_length"]
        vals = struct.unpack("<%dh" % n, raw)
        vmin, vmax = min(vals), max(vals)
        if vmin == vmax:
            raise SystemExit("%s: constant data section" % path)
        distinct = len(set(vals))
        sat = sum(1 for v in vals if v >= RAIL or v <= -RAIL)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            raise SystemExit("%s: data section identical to %s" % (r["filename"], seen[digest]))
        seen[digest] = r["filename"]
        stem = r["filename"][:-4]
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, os.path.join(data_root, rel))
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": n,
            "min": vmin, "max": vmax, "distinct_values": distinct,
            "saturated_values": sat, "sha256": digest,
            "source_file": r["filename"], "datafile_id": int(r["datafile_id"]),
            "source_md5": r["md5"], "paper_category": r["paper_category"],
            "sample_interval_us": h["adc_sample_interval_us"],
            "units": h["channel_units"], "pa_per_code": abf1.scale_key(h),
        })
        meta.append({
            "source_file": r["filename"], "datafile_id": int(r["datafile_id"]),
            "file_version": h["file_version"], "operation_mode": h["operation_mode"],
            "actual_acq_length": n, "data_section_ptr": h["data_section_ptr"],
            "file_size": size, "trailing_bytes_after_data": size - h["data_end_bytes"],
            "tag_section_ptr": h["tag_section_ptr"], "num_tag_entries": h["num_tag_entries"],
            "channel_name": h["channel_name"], "channel_units": h["channel_units"],
            "physical_channel": h["physical_channel"],
            "adc_range_v": h["adc_range_v"], "adc_resolution": h["adc_resolution"],
            "instrument_scale_factor": h["instrument_scale_factor"],
            "instrument_offset": h["instrument_offset"],
            "signal_gain": h["signal_gain"], "signal_offset": h["signal_offset"],
            "adc_programmable_gain": h["adc_programmable_gain"],
            "telegraph_enable": h["telegraph_enable"],
            "telegraph_addit_gain": h["telegraph_addit_gain"],
            "telegraph_filter_hz": h["telegraph_filter_hz"],
            "pa_per_code": h["units_per_code"],
        })
        total_bytes += len(raw)
        total_values += n
        print("sample %s values=%d min=%d max=%d distinct=%d saturated=%d" % (
            stem, n, vmin, vmax, distinct, sat))
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "abf_header_gains.jsonl"), "w") as fh:
        for row in meta:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print("build_summary samples=%d values=%d bytes=%d" % (len(index), total_values, total_bytes))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-metadata")
    p.add_argument("json")
    p.add_argument("sources")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("filename")
    p.add_argument("sources")
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--sources", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        abf1.selftest()
    elif a.cmd == "check-metadata":
        check_metadata(a.json, a.sources)
    elif a.cmd == "check-file":
        check_file(a.path, a.filename, a.sources)
    elif a.cmd == "build":
        build(a.data_root, a.sources)


if __name__ == "__main__":
    sys.exit(main())
