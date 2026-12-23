#!/usr/bin/env python3
"""Independent verification for idc_htan_wustl_imc_marker_ion_counts_u16.

Does not import recipe.py or dicom_imc.py. For every pinned ROI it re-reads the
downloaded DICOM object, checks size and MD5 (= pinned single-part S3 ETag),
locates PixelData by a direct byte search for the explicit-VR OW PixelData
element whose length is 2*Rows*Columns and which is followed only by the
(FFFC,FFFC) trailing padding element up to end of file, re-reads Rows,
Columns, BitsAllocated/Stored, PixelRepresentation and transfer syntax by tag
search, and requires the sample file to equal that PixelData byte-for-byte.
It recomputes the statistics, compares every index field, checks the manifest
counts, the degeneracy rule (>= 16 distinct values, no value >= 80%), that no
patient ID leaks into the index, and the license evidence.

Usage: verify_samples.py <recipe_dir> <data_root>
"""
import array
import csv
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "idc_htan_wustl_imc_marker_ion_counts_u16"
SERIES_ID = "imc_histone_h3_ion_counts_u16"
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes",
              "sample_size_bytes", "value_count", "sample_shape", "sample_axes", "roi", "panel_channels", "marker",
              "optical_path_id", "crdc_series_uuid", "crdc_instance_uuid", "sop_instance_uid", "source_byte_range",
              "sha256", "min", "max", "mean", "distinct", "zero_share", "mode_value", "mode_share", "count_gt_255",
              "share_gt_255", "saturated_count"}


def fail(msg):
    print("VERIFY FAIL: %s" % msg, file=sys.stderr)
    sys.exit(1)


def find_us(buf, group, elem, limit):
    """Value of a top-level US element found by tag+VR byte search in the header."""
    key = struct.pack("<HH", group, elem) + b"US" + struct.pack("<H", 2)
    pos = buf.find(key, 132, limit)
    if pos < 0:
        fail("tag %04X,%04X US not found" % (group, elem))
    return struct.unpack_from("<H", buf, pos + 8)[0]


def locate_pixels(buf, rows, cols):
    n = rows * cols * 2
    key = b"\xe0\x7f\x10\x00OW\x00\x00" + struct.pack("<I", n)
    pos = buf.rfind(key)
    if pos < 0:
        fail("PixelData OW element with length %d not found" % n)
    start = pos + 12
    end = start + n
    rest = buf[end:]
    if rest:
        if len(rest) < 12 or rest[:6] != b"\xfc\xff\xfc\xffOB":
            fail("unexpected bytes after PixelData")
        (tlen,) = struct.unpack_from("<I", rest, 8)
        if 12 + tlen != len(rest):
            fail("trailing padding length mismatch")
    return start, end


def stats(pix):
    a = array.array("H")
    a.frombytes(pix)
    if sys.byteorder != "little":
        a.byteswap()
    c = Counter(a)
    n = len(a)
    mv, mn = max(c.items(), key=lambda kv: (kv[1], -kv[0]))
    gt = sum(v for k, v in c.items() if k > 255)
    return {"value_count": n, "min": min(c), "max": max(c), "mean": round(sum(a) / n, 4), "distinct": len(c),
            "zero_share": round(c.get(0, 0) / n, 6), "mode_value": mv, "mode_share": round(mn / n, 6),
            "count_gt_255": gt, "share_gt_255": round(gt / n, 6), "saturated_count": c.get(65535, 0)}


def main(recipe_dir, data_root):
    recipe = Path(recipe_dir)
    root = Path(data_root)
    with open(recipe / "instances.tsv", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if len(rows) != 78 or len({r["crdc_instance_uuid"] for r in rows}) != 78:
        fail("instances.tsv must pin 78 distinct ROIs")
    if any(r["marker"] != "Histone H3" or r["optical_path_id"] != "45" for r in rows):
        fail("non Histone H3 row in instances.tsv")
    dl = root / "downloads" / DATASET_ID
    lic = dl / "license"
    coll = json.loads((lic / "htan_wustl_collection.json").read_text())
    if {x["license_short_name"] for x in coll.get("licenses") or []} != {"CC BY 4.0"}:
        fail("collection license evidence is not CC BY 4.0")
    res = json.loads((lic / "imc_series_license_result.json").read_text())
    lrows = res.get("rows") or []
    if {x["crdc_series_uuid"] for x in lrows} != {r["crdc_series_uuid"] for r in rows} or any(
            x["license_short_name"] != "CC BY 4.0" for x in lrows):
        fail("per-series license evidence mismatch")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(idx) != len(rows):
        fail("index has %d rows, expected %d" % (len(idx), len(rows)))
    raw_index = index_path.read_text()
    for pid in {r["patient_id"] for r in rows}:
        if pid in raw_index:
            fail("patient ID %s appears in the index" % pid)
    by_uuid = {x["crdc_instance_uuid"]: x for x in idx}
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    seen = set()
    total_bytes = 0
    total_gt = 0
    digests = set()
    for r in rows:
        uuid = r["crdc_instance_uuid"]
        rows_n, cols_n = int(r["rows"]), int(r["cols"])
        buf = (dl / "instances" / (uuid + ".dcm")).read_bytes()
        if len(buf) != int(r["object_size"]) or hashlib.md5(buf).hexdigest() != r["s3_etag"]:
            fail("%s size/MD5 mismatch" % uuid)
        if buf[128:132] != b"DICM" or b"1.2.840.10008.1.2.1\x00" not in buf[132:400]:
            fail("%s is not explicit VR little endian Part-10" % uuid)
        hdr_end = int(r["pixel_offset"])
        if (find_us(buf, 0x0028, 0x0010, hdr_end), find_us(buf, 0x0028, 0x0011, hdr_end)) != (rows_n, cols_n):
            fail("%s Rows/Columns mismatch" % uuid)
        if [find_us(buf, 0x0028, e, hdr_end) for e in (0x0002, 0x0100, 0x0101, 0x0103)] != [1, 16, 16, 0]:
            fail("%s is not single-sample unsigned 16/16-bit" % uuid)
        if b"Histone H3" not in buf[:hdr_end] or r["sop_instance_uid"].encode() not in buf[:hdr_end]:
            fail("%s header lacks marker or SOPInstanceUID" % uuid)
        start, end = locate_pixels(buf, rows_n, cols_n)
        if start != hdr_end:
            fail("%s PixelData offset %d != pinned %d" % (uuid, start, hdr_end))
        pix = buf[start:end]
        x = by_uuid.get(uuid)
        if x is None:
            fail("%s missing from index" % uuid)
        if set(x) != INDEX_KEYS:
            fail("index keys mismatch for %s: %r" % (uuid, sorted(set(x) ^ INDEX_KEYS)))
        spath = root / x["sample_path"]
        if spath.parent != sdir or not spath.name.startswith("roi%02d_" % int(r["roi"])):
            fail("unexpected sample path %s" % x["sample_path"])
        data = spath.read_bytes()
        if data != pix:
            fail("%s sample bytes differ from source PixelData" % spath.name)
        st = stats(data)
        if st["distinct"] < 16 or st["mode_share"] >= 0.8 or st["min"] == st["max"]:
            fail("%s degenerate: %r" % (spath.name, st))
        sha = hashlib.sha256(data).hexdigest()
        if sha in digests:
            fail("duplicate sample content %s" % spath.name)
        digests.add(sha)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(data),
                "sample_shape": [rows_n, cols_n], "sample_axes": ["row", "column"], "roi": int(r["roi"]),
                "panel_channels": int(r["panel_channels"]), "marker": "Histone H3", "optical_path_id": 45,
                "crdc_series_uuid": r["crdc_series_uuid"], "sop_instance_uid": r["sop_instance_uid"],
                "source_byte_range": [start, end - 1], "sha256": sha, **st}
        for k, v in want.items():
            if x[k] != v:
                fail("%s index field %s=%r, recomputed %r" % (spath.name, k, x[k], v))
        if st["value_count"] * 2 != len(data):
            fail("value_count mismatch %s" % spath.name)
        seen.add(spath.name)
        total_bytes += len(data)
        total_gt += st["count_gt_255"]
    on_disk = {p.name for p in sdir.iterdir()}
    if on_disk != seen:
        fail("sample directory has unexpected files: %r" % sorted(on_disk ^ seen)[:5])
    if {p.name for p in sdir.parent.iterdir()} != {SERIES_ID}:
        fail("unexpected series directories")
    if total_gt == 0:
        fail("no value above 255: payload would be 8-bit data in a 16-bit container")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series %s" % SERIES_ID)
    s = ser[0]
    if s["sample_count"] != len(seen) or s["total_size_bytes"] != total_bytes:
        fail("manifest counts %d/%d != realized %d/%d" % (s["sample_count"], s["total_size_bytes"], len(seen),
                                                          total_bytes))
    counts = sorted(x["value_count"] for x in idx)
    print("verify ok: %d samples, %d bytes, %d values, median %d values, %d values > 255 (%.4f)" % (
        len(seen), total_bytes, sum(counts), counts[len(counts) // 2], total_gt, total_gt / sum(counts)))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    main(sys.argv[1], sys.argv[2])
