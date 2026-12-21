#!/usr/bin/env python3
"""Independent verification for idc_htan_hms_tcycif_rarecyte_channel_frames_u16.

Does not import recipe.py or dicom_sm.py. It re-checks every instance header by
direct byte-pattern lookup of the explicit-VR-LE elements (a different method
than the build's element walker), re-reads each downloaded frame, compares it
byte for byte with the emitted sample, recomputes per-sample statistics and
the index fields, rejects degenerate frames (same thresholds: >= 256 distinct
values, no single value filling >= 50%), and checks manifest counts/sizes.

usage: verify_frames.py <recipe_dir> <data_root>
"""
import array
import csv
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "idc_htan_hms_tcycif_rarecyte_channel_frames_u16"
FRAME_BYTES = 2097152
MIN_DISTINCT = 256
MAX_MODE_SHARE = 0.5
DNA_SERIES = "tcycif_dna_hoechst_frame_u16"
AB_SERIES = "tcycif_antibody_marker_frame_u16"
AB_MARKERS = {"Pan-cytokeratin", "Aortic smooth muscle actin", "CD45", "CD68", "Antigen Ki67", "CD31"}


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def find_short(buf, group, elem, vr):
    pat = struct.pack("<HH", group, elem) + vr
    i = buf.find(pat)
    if i < 0:
        fail("element %04X,%04X not found" % (group, elem))
    (ln,) = struct.unpack_from("<H", buf, i + 6)
    return buf[i + 8:i + 8 + ln]


def us(buf, g, e):
    return struct.unpack("<H", find_short(buf, g, e, b"US"))[0]


def ul(buf, g, e):
    return struct.unpack("<I", find_short(buf, g, e, b"UL"))[0]


def text(buf, g, e, vr):
    return find_short(buf, g, e, vr).decode("latin-1").rstrip("\x00 ")


def check_header(buf, r):
    if buf[128:132] != b"DICM":
        fail("no DICM magic for %s" % r["crdc_instance_uuid"])
    if text(buf, 0x0002, 0x0010, b"UI") != "1.2.840.10008.1.2.1":
        fail("transfer syntax")
    if text(buf, 0x0008, 0x0008, b"CS") != "DERIVED\\PRIMARY\\VOLUME\\NONE":
        fail("ImageType of %s" % r["crdc_instance_uuid"])
    if text(buf, 0x0008, 0x0018, b"UI") != r["sop_instance_uid"]:
        fail("SOPInstanceUID of %s" % r["crdc_instance_uuid"])
    if text(buf, 0x0008, 0x0070, b"LO") != "RareCyte":
        fail("Manufacturer")
    for (g, e), want in {(0x0028, 0x0010): 1024, (0x0028, 0x0011): 1024, (0x0028, 0x0100): 16,
                         (0x0028, 0x0101): 16, (0x0028, 0x0103): 0, (0x0028, 0x0002): 1}.items():
        if us(buf, g, e) != want:
            fail("%04X,%04X != %d in %s" % (g, e, want, r["crdc_instance_uuid"]))
    if ul(buf, 0x0048, 0x0006) != int(r["matrix_cols"]) or ul(buf, 0x0048, 0x0007) != int(r["matrix_rows"]):
        fail("matrix size of %s" % r["crdc_instance_uuid"])
    if int(text(buf, 0x0028, 0x0008, b"IS")) != int(r["number_of_frames"]):
        fail("NumberOfFrames of %s" % r["crdc_instance_uuid"])
    if text(buf, 0x0048, 0x0107, b"ST") != r["marker"] and text(buf, 0x0048, 0x0107, b"LO") != r["marker"]:
        fail("optical path description of %s" % r["crdc_instance_uuid"])
    pat = struct.pack("<HH", 0x7FE0, 0x0010) + b"OW\x00\x00"
    i = buf.find(pat)
    if i < 0 or i + 12 != int(r["pixel_offset"]):
        fail("PixelData offset of %s: found %d, pinned %s" % (r["crdc_instance_uuid"], i + 12, r["pixel_offset"]))
    (ln,) = struct.unpack_from("<I", buf, i + 8)
    if ln != int(r["number_of_frames"]) * FRAME_BYTES:
        fail("PixelData length of %s" % r["crdc_instance_uuid"])


def stats(data):
    a = array.array("H")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    hist = [0] * 65536
    for v in a:
        hist[v] += 1
    n = len(a)
    nz = [i for i, c in enumerate(hist) if c]
    mode_n = max(hist)
    total = sum(i * c for i, c in enumerate(hist))
    mean = total / n
    var = sum(c * (i - mean) ** 2 for i, c in enumerate(hist) if c) / n
    return {"n": n, "min": nz[0], "max": nz[-1], "distinct": len(nz), "mode_share": mode_n / n,
            "mean": mean, "std": var ** 0.5, "sat": hist[65535] / n}


def main(recipe_dir, data_root):
    recipe = Path(recipe_dir)
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID
    with open(recipe / "frames.tsv", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    mseries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(mseries) != {DNA_SERIES, AB_SERIES}:
        fail("manifest primary series %r" % sorted(mseries))
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(idx) != len(rows):
        fail("index rows %d != frames.tsv rows %d" % (len(idx), len(rows)))
    by_name = {}
    for r in rows:
        name = "%s_%s_k%04d_r%02dc%02d" % (r["patient_id"], r["marker_slug"], int(r["frame_index"]),
                                         int(r["tile_row"]), int(r["tile_col"]))
        tc = -(-int(r["matrix_cols"]) // 1024)
        if int(r["frame_index"]) != int(r["tile_row"]) * tc + int(r["tile_col"]):
            fail("frame index arithmetic %s" % name)
        if int(r["byte_start"]) != int(r["pixel_offset"]) + int(r["frame_index"]) * FRAME_BYTES:
            fail("byte offset arithmetic %s" % name)
        by_name[(r["series_id"], name)] = r
    headers_seen = set()
    per_series = {DNA_SERIES: [0, 0], AB_SERIES: [0, 0]}
    per_slide = {}
    digests = set()
    for x in idx:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in x:
                fail("index row lacks %s" % k)
        if (x["dataset_id"], x["numeric_kind"], x["bit_width"], x["endianness"], x["element_size_bytes"]) != (
                DATASET_ID, "uint", 16, "little", 2):
            fail("index type fields %r" % x)
        sp = root / x["sample_path"]
        stem = sp.name[:-4]
        r = by_name.get((x["series_id"], stem))
        if r is None:
            fail("sample %s not in frames.tsv" % x["sample_path"])
        if x["sample_path"] != "samples/%s/%s/%s.bin" % (DATASET_ID, x["series_id"], stem):
            fail("sample path layout %s" % x["sample_path"])
        if r["crdc_instance_uuid"] not in headers_seen:
            check_header((dl / "headers" / (r["crdc_instance_uuid"] + ".hdr")).read_bytes(), r)
            headers_seen.add(r["crdc_instance_uuid"])
        data = sp.read_bytes()
        src = (dl / "frames" / x["series_id"] / (stem + ".u16")).read_bytes()
        if data != src:
            fail("%s differs from the downloaded stored frame" % x["sample_path"])
        if len(data) != FRAME_BYTES or x["sample_size_bytes"] != FRAME_BYTES or x["value_count"] != FRAME_BYTES // 2:
            fail("size fields of %s" % x["sample_path"])
        d = hashlib.sha256(data).hexdigest()
        if d != x.get("sha256"):
            fail("sha256 of %s" % x["sample_path"])
        if d in digests:
            fail("duplicate sample bytes %s" % x["sample_path"])
        digests.add(d)
        st = stats(data)
        if st["distinct"] < MIN_DISTINCT or st["mode_share"] >= MAX_MODE_SHARE or st["std"] <= 0:
            fail("degenerate sample %s (%r)" % (x["sample_path"], st))
        if (x.get("min"), x.get("max"), x.get("distinct")) != (st["min"], st["max"], st["distinct"]):
            fail("index stats of %s" % x["sample_path"])
        if x["series_id"] == DNA_SERIES and r["marker"] != "DNA":
            fail("non-DNA frame in DNA series")
        if x["series_id"] == AB_SERIES and r["marker"] not in AB_MARKERS:
            fail("unexpected marker %s" % r["marker"])
        per_series[x["series_id"]][0] += 1
        per_series[x["series_id"]][1] += len(data)
        per_slide.setdefault(r["patient_id"], []).append(r["marker"])
    for p, ms in per_slide.items():
        if sorted(ms) != sorted(["DNA"] * 4 + list(AB_MARKERS)):
            fail("slide %s channel mix %r" % (p, sorted(ms)))
    if len(per_slide) != 16:
        fail("%d slides" % len(per_slide))
    for s, (n, b) in per_series.items():
        if mseries[s]["sample_count"] != n or mseries[s]["total_size_bytes"] != b:
            fail("manifest %s sample_count/total_size_bytes %d/%d != realized %d/%d" % (
                s, mseries[s]["sample_count"], mseries[s]["total_size_bytes"], n, b))
        files = sorted((root / "samples" / DATASET_ID / s).iterdir())
        if len(files) != n:
            fail("%s has %d files on disk, %d indexed" % (s, len(files), n))
        print("verified %s: %d samples, %d bytes" % (s, n, b))
    print("verify ok: %d samples, %d instance headers, 16 slides" % (len(idx), len(headers_seen)))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
