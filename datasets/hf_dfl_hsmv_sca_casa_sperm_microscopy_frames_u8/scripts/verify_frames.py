#!/usr/bin/env python3
"""Independent verification of the built samples (does not import hsmv_avi).

Re-derives each frame offset from the cached header range with a plain byte
search for the 'movi' LIST and the fixed stride, cross-checks it against the
cached idx1 entry, re-reads the fetched chunk, byte-compares the payload with
the sample file, re-checks every samples.jsonl field, the shared degeneracy
rule (>= 16 distinct values, no single value >= 80% of pixels), duplicates,
stray files and the manifest totals."""
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "hf_dfl_hsmv_sca_casa_sperm_microscopy_frames_u8"
SERIES_ID = "sca_casa_200x_frame_u8"
FRAME = 1280 * 1024
STRIDE = FRAME + 8
FRAMES = (225, 675)


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(recipe_dir, "clips.tsv")) as fh:
        lines = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    head = lines[0]
    clips = [dict(zip(head, r)) for r in lines[1:]]
    manifest = open(os.path.join(recipe_dir, "manifest.toml")).read()
    m_count = int(re.search(r"^sample_count\s*=\s*(\d+)", manifest, re.M).group(1))
    m_bytes = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", manifest, re.M).group(1))
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_key = {(r["clip_id"], r["frame_index"]): r for r in rows}
    if len(by_key) != len(rows):
        fail("duplicate (clip, frame) rows in samples.jsonl")
    expected = len(clips) * len(FRAMES)
    if len(rows) != expected or len(rows) != m_count:
        fail("rows=%d expected=%d manifest=%d" % (len(rows), expected, m_count))
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    files = set(os.listdir(sdir))
    if files != {os.path.basename(r["sample_path"]) for r in rows}:
        fail("sample directory does not match index (stray or missing files)")
    total = 0
    digests = set()
    subjects = set()
    for c in clips:
        cdir = os.path.join(dl, "clips", c["clip_id"])
        side = json.load(open(os.path.join(cdir, "sidecar.json")))
        if side["Magnification"] != "200" or side["ManufacturersModelName"] != "Sperm Class Analyzer (SCA)":
            fail("%s: sidecar not 200x SCA" % c["clip_id"])
        hdr = open(os.path.join(cdir, "header.bin"), "rb").read()
        pos = -1  # position of the 'movi' fourcc (idx1 offsets are relative to it)
        for m in re.finditer(re.escape(b"movi"), hdr):
            if hdr[m.start() - 8:m.start() - 4] == b"LIST":
                pos = m.start()
                break
        if pos < 0:
            fail("%s: no movi LIST in header" % c["clip_id"])
        if hdr[pos + 4:pos + 12] != b"00dc\0\0\0\0" or hdr[pos + 12:pos + 16] != b"00db":
            fail("%s: unexpected movi start" % c["clip_id"])
        first = pos + 12
        if hdr[first + 4:first + 8] != struct.pack("<I", FRAME):
            fail("%s: first frame size" % c["clip_id"])
        # the BITMAPINFOHEADER: biBitCount 8, BI_RGB, positive height (bottom-up)
        sf = hdr.find(b"strf")
        bi = struct.unpack_from("<IiiHHI", hdr, sf + 8)
        if bi != (40, 1280, 1024, 1, 8, 0):
            fail("%s: strf %r" % (c["clip_id"], bi))
        idx1 = open(os.path.join(cdir, "idx1.bin"), "rb").read()
        subjects.add(c["subject"])
        for k in FRAMES:
            off = first + k * STRIDE
            if off != int(c["frame_%03d_offset" % k]):
                fail("%s: frame %d offset %d != pinned" % (c["clip_id"], k, off))
            # idx1 entry k+1 (entry 0 is the empty leading chunk), relative to the 'movi' fourcc
            ck, _fl, rel, ln = struct.unpack_from("<4sIII", idx1, 8 + 16 * (k + 1))
            if ck != b"00db" or ln != FRAME or pos + rel != off:
                fail("%s: idx1 entry for frame %d disagrees" % (c["clip_id"], k))
            raw = open(os.path.join(cdir, "frame_%03d.chunk" % k), "rb").read()
            if len(raw) != STRIDE or raw[:8] != b"00db" + struct.pack("<I", FRAME):
                fail("%s: frame %d chunk header" % (c["clip_id"], k))
            pin = c.get("frame_%03d_sha256" % k, "-")
            if pin == "-":
                fail("%s: frame %d has no pinned sha256 in clips.tsv" % (c["clip_id"], k))
            if hashlib.sha256(raw).hexdigest() != pin:
                fail("%s: frame %d sha256 mismatch" % (c["clip_id"], k))
            r = by_key.get((c["clip_id"], k))
            if r is None:
                fail("%s: frame %d missing from index" % (c["clip_id"], k))
            sample = open(os.path.join(data_root, r["sample_path"]), "rb").read()
            if sample != raw[8:]:
                fail("%s: frame %d sample bytes differ from source chunk" % (c["clip_id"], k))
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                    "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": FRAME,
                    "value_count": FRAME, "source_lfs_sha256": c["lfs_sha256"], "source_path": c["path"],
                    "source_byte_offset": off + 8}
            for key, val in want.items():
                if r.get(key) != val:
                    fail("%s: index %s=%r != %r" % (c["clip_id"], key, r.get(key), val))
            if not r["sample_path"].startswith("samples/%s/%s/" % (DATASET_ID, SERIES_ID)):
                fail("bad sample_path %s" % r["sample_path"])
            counts = [0] * 256
            for v in sample:
                counts[v] += 1
            distinct = sum(1 for x in counts if x)
            fill = max(counts) / FRAME
            if distinct < 16 or fill >= 0.80:
                fail("%s: frame %d degenerate (distinct=%d fill=%.3f)" % (c["clip_id"], k, distinct, fill))
            if r["distinct_values"] != distinct or abs(r["top_value_fill"] - fill) > 1e-6:
                fail("%s: index stats disagree" % c["clip_id"])
            mn = min(i for i in range(256) if counts[i])
            mx = max(i for i in range(256) if counts[i])
            if (r["min"], r["max"]) != (mn, mx):
                fail("%s: index min/max disagree" % c["clip_id"])
            d = hashlib.sha256(sample).digest()
            if d in digests:
                fail("%s: duplicate frame content" % c["clip_id"])
            digests.add(d)
            total += len(sample)
    if total != m_bytes:
        fail("total bytes %d != manifest %d" % (total, m_bytes))
    print("verify ok samples=%d total_bytes=%d clips=%d subjects=%d" % (len(rows), total, len(clips), len(subjects)))


if __name__ == "__main__":
    main()
