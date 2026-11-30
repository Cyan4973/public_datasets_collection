#!/usr/bin/env python3
"""Independently re-derive and check the melt-pool frame samples.

Checks
  * every member prefix still matches its download sidecar (size, sha256) and
    the pinned sources.tsv row;
  * re-decodes each prefix (deflate64.py + TIFF header + central-directory
    size identity), re-applies the selection rule (k % 25 == 12, k < 1000,
    drop max < 20) and requires the sample set and every sample's bytes to
    match exactly; no extra or missing files;
  * independent decoder cross-check: when /usr/bin/unzip has Deflate64
    support, each prefix is wrapped as a one-member zip, inflated by unzip,
    the strip offset is re-read from the raw IFD with separate code, and all
    40 candidate frames of every layer must be byte-identical;
  * index rows: required keys, sizes, kinds, statistics, sha256;
  * manifest sample_count / total_size_bytes equal the realized output;
  * degeneracy: no constant frame, no laser-off frame, no duplicate frame,
    a broad global value distribution, and every layer contributes.
Usage: verify.py DATA_ROOT RECIPE_DIR
"""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import member  # noqa: E402

DATASET_ID = "nist_ammt_overhang_x16_meltpool_camera_u8"
SERIES_ID = "mpm_meltpool_frame_u8"
CANDIDATES = list(range(12, 1000, 25))
LASER_ON_MIN_MAX = 20
F = 120 * 120
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
UNZIP = "/usr/bin/unzip"


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def unzip_supports_deflate64():
    if not os.path.exists(UNZIP):
        return False
    res = subprocess.run([UNZIP, "-v"], capture_output=True, text=True)
    return "USE_DEFLATE64" in res.stdout


def unzip_decode(prefix, row, tmpdir):
    """Inflate a member prefix with Info-ZIP unzip (independent decoder)."""
    nl, el = struct.unpack_from("<HH", prefix, 26)
    name = prefix[30:30 + nl]
    comp = prefix[30 + nl + el:]
    # a fresh single-member archive whose compressed size is the prefix length;
    # unzip inflates until the data runs out, then reports an error (ignored).
    lh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 45, 0, 9, 0, 0x21, int(row["crc32"], 16),
                     len(comp), row["uncompressed_size"] & 0xFFFFFFFF, nl, 0) + name
    cd = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 45, 45, 0, 9, 0, 0x21, int(row["crc32"], 16),
                     len(comp), row["uncompressed_size"] & 0xFFFFFFFF, nl, 0, 0, 0, 0, 0, 0) + name
    body = lh + comp
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cd), len(body), 0)
    zpath = os.path.join(tmpdir, "member.zip")
    with open(zpath, "wb") as f:
        f.write(body + cd + eocd)
    res = subprocess.run([UNZIP, "-p", zpath, name.decode()], capture_output=True)
    os.remove(zpath)
    return res.stdout


def raw_strip0(buf):
    if buf[:4] != b"MM\x00\x2a":
        fail("unzip output is not a big-endian TIFF")
    ifd = struct.unpack_from(">I", buf, 4)[0]
    n = struct.unpack_from(">H", buf, ifd)[0]
    vals = {}
    for i in range(n):
        tag, typ, cnt, v = struct.unpack_from(">HHII", buf, ifd + 2 + 12 * i)
        if typ == 3 and cnt == 1:
            v >>= 16
        vals[tag] = v
    if (vals.get(256), vals.get(257), vals.get(258), vals.get(279)) != (120, 120, 8, F):
        fail("unzip-decoded IFD geometry %r" % vals)
    return vals[273]


def main(argv):
    data_root, recipe_dir = argv[1], argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the series %s" % SERIES_ID)
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["role"]) != ("uint", 8, "primary"):
        fail("manifest series kind/width/role")

    sources = member.load_sources(os.path.join(recipe_dir, "sources.tsv"))
    if sorted(sources) != list(range(1, 251)):
        fail("sources.tsv must list layers 1..250")
    mem_dir = os.path.join(data_root, "downloads", DATASET_ID, "members")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")

    rows = {}
    with open(index_path) as f:
        for n, line in enumerate(f, 1):
            r = json.loads(line)
            missing = [k for k in INDEX_KEYS if k not in r]
            if missing:
                fail("index line %d missing %s" % (n, missing))
            if r["sample_path"] in rows:
                fail("duplicate index row %s" % r["sample_path"])
            rows[r["sample_path"]] = r
    on_disk = set(os.listdir(sample_dir))
    if os.listdir(os.path.join(data_root, "samples", DATASET_ID)) != [SERIES_ID]:
        fail("unexpected entries under samples/%s" % DATASET_ID)

    use_unzip = unzip_supports_deflate64()
    if not use_unzip:
        print("WARNING: /usr/bin/unzip with USE_DEFLATE64 not found; independent-decoder cross-check skipped")
    tmpdir = tempfile.mkdtemp(prefix="verify_", dir=os.path.join(data_root, "filtered", DATASET_ID))

    expected_paths = set()
    hist = [0] * 256
    digests = set()
    per_layer_kept = {}
    unzip_frames_checked = 0
    try:
        for layer in range(1, 251):
            row = sources[layer]
            stem = os.path.join(mem_dir, "MPMcamera_L%04d" % layer)
            with open(stem + ".json") as f:
                side = json.load(f)
            with open(stem + ".prefix", "rb") as f:
                prefix = f.read()
            if len(prefix) != side["prefix_bytes"] or hashlib.sha256(prefix).hexdigest() != side["prefix_sha256"]:
                fail("layer %d prefix differs from its download sidecar" % layer)
            if side["crc32"] != row["crc32"] or side["local_header_offset"] != row["local_header_offset"]:
                fail("layer %d sidecar disagrees with sources.tsv" % layer)
            g, out, _info = member.decode(prefix, row)
            if g["images"] != side["images"] or g["strip0"] != side["strip0"]:
                fail("layer %d TIFF header differs from download summary" % layer)
            if g["complete_frames"] < 1000:
                fail("layer %d decodes only %d frames" % (layer, g["complete_frames"]))
            ref = None
            if use_unzip:
                ref = unzip_decode(prefix, row, tmpdir)
                s0 = raw_strip0(ref)
                if s0 != g["strip0"]:
                    fail("layer %d strip0 %d (unzip) != %d" % (layer, s0, g["strip0"]))
                if len(ref) < s0 + 1000 * F:
                    fail("layer %d unzip decoded only %d bytes" % (layer, len(ref)))
                common = min(len(ref), len(out))
                if ref[:common] != bytes(out[:common]):
                    fail("layer %d: unzip and deflate64.py disagree" % layer)
            kept = 0
            for k in CANDIDATES:
                off = g["strip0"] + k * F
                fr = bytes(out[off:off + F])
                if len(fr) != F:
                    fail("layer %d frame %d incomplete" % (layer, k))
                if ref is not None:
                    if ref[off:off + F] != fr:
                        fail("layer %d frame %d differs from unzip" % (layer, k))
                    unzip_frames_checked += 1
                name = "L%04d_f%06d.bin" % (layer, k)
                rel = "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name)
                mx = max(fr)
                if mx < LASER_ON_MIN_MAX:
                    if name in on_disk or rel in rows:
                        fail("laser-off frame %s was emitted" % name)
                    continue
                if name not in on_disk or rel not in rows:
                    fail("expected sample %s missing" % name)
                with open(os.path.join(sample_dir, name), "rb") as f:
                    got = f.read()
                if got != fr:
                    fail("sample %s bytes differ from re-derived frame" % name)
                mn = min(fr)
                if mn == mx:
                    fail("constant frame %s" % name)
                d = hashlib.sha256(fr).hexdigest()
                if d in digests:
                    fail("duplicate frame %s" % name)
                digests.add(d)
                r = rows[rel]
                want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                        "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                        "sample_size_bytes": F, "value_count": F, "layer": layer,
                        "tiff_frame_index": k, "min": mn, "max": mx, "sha256": d,
                        "source_member": row["member_name"], "source_zip": row["zip_name"],
                        "zero_fraction": round(fr.count(0) / F, 6),
                        "saturated_fraction": round(fr.count(255) / F, 6)}
                for key, val in want.items():
                    if r.get(key) != val:
                        fail("index %s field %s=%r expected %r" % (name, key, r.get(key), val))
                for v in range(256):
                    c = fr.count(v)
                    if c:
                        hist[v] += c
                expected_paths.add(rel)
                kept += 1
            per_layer_kept[layer] = kept
            if layer % 25 == 0:
                print("verified through layer %d (samples so far %d)" % (layer, len(expected_paths)), flush=True)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    if set(rows) != expected_paths:
        fail("index rows differ from re-derived sample set (%d vs %d)" % (len(rows), len(expected_paths)))
    if on_disk != {os.path.basename(p) for p in expected_paths}:
        fail("sample directory has extra or missing files")
    n = len(expected_paths)
    total = n * F
    if series["sample_count"] != n or series["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
             % (series["sample_count"], series["total_size_bytes"], n, total))
    empty = [l for l, k in per_layer_kept.items() if k < 20]
    if empty:
        fail("layers with fewer than 20 laser-on frames: %s" % empty[:10])
    zero_frac = hist[0] / sum(hist)
    distinct = sum(1 for c in hist if c)
    if distinct < 200 or zero_frac > 0.95 or hist[255] == 0:
        fail("degenerate value distribution: distinct=%d zero_fraction=%.4f" % (distinct, zero_frac))
    print("VERIFY OK samples=%d bytes=%d layers=%d zero_fraction=%.4f saturated_fraction=%.5f distinct_values=%d unzip_frames_checked=%d"
          % (n, total, len(per_layer_kept), zero_frac, hist[255] / sum(hist), distinct, unzip_frames_checked))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
