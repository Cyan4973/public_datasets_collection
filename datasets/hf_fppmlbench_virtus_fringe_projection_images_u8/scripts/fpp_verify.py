"""Independent re-derivation and audit of the FPP-ML-Bench fringe-frame samples.

Shares no decoding code with fpp_frames.py: its own chunk walker (binascii
CRC), one-shot inflate, and a flat-buffer per-byte unfilter.
"""
import argparse
import binascii
import hashlib
import json
import os
import sys
import tomllib
import zlib

DATASET_ID = "hf_fppmlbench_virtus_fringe_projection_images_u8"
SERIES_ID = "fringe_image_u8"
SIDE = 960
VIEW_ORDER = ("A0", "A60", "A120", "A180", "A240", "A300")
FRAME_SET = (0, 25, 43)
DISTINCT_FLOOR = 16
MODE_CEILING = 0.60
INDEX_KEYS = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count", "sample_shape", "object",
    "viewpoint", "frame_index", "source_path", "source_revision", "source_size_bytes",
    "source_sha256", "sample_sha256", "min", "max", "mean", "distinct_values",
    "mode_value", "mode_share",
}


class VerifyPngError(Exception):
    pass


def _u32(b, i):
    return (b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3]


def decode_png(blob, width=SIDE, height=SIDE):
    mv = memoryview(blob)
    if bytes(mv[:8]) != bytes([137, 80, 78, 71, 13, 10, 26, 10]):
        raise VerifyPngError("signature")
    i = 8
    names = []
    idat = bytearray()
    while True:
        if i + 8 > len(blob):
            raise VerifyPngError("ran out of data before IEND")
        length = _u32(blob, i)
        name = bytes(mv[i + 4:i + 8])
        j = i + 8 + length
        if j + 4 > len(blob):
            raise VerifyPngError("chunk overruns file")
        if binascii.crc32(mv[i + 4:j]) != _u32(blob, j):
            raise VerifyPngError("crc")
        names.append(name)
        if name == b"IHDR":
            if len(names) != 1 or length != 13:
                raise VerifyPngError("IHDR position/length")
            h = bytes(mv[i + 8:j])
            if (_u32(h, 0), _u32(h, 4)) != (width, height) or tuple(h[8:13]) != (8, 0, 0, 0, 0):
                raise VerifyPngError("IHDR contract")
        elif name == b"IDAT":
            if names[-2] != b"IDAT" and b"IDAT" in names[:-1]:
                raise VerifyPngError("IDAT run broken")
            idat += mv[i + 8:j]
        elif name == b"IEND":
            if j + 4 != len(blob):
                raise VerifyPngError("bytes after IEND")
            break
        elif name == b"PLTE" or not (name[0] & 32):
            raise VerifyPngError("forbidden critical chunk")
        i = j + 4
    if names[0] != b"IHDR" or b"IDAT" not in names:
        raise VerifyPngError("chunk layout")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as e:
        raise VerifyPngError(f"inflate: {e}")
    stride = width + 1
    if len(raw) != stride * height:
        raise VerifyPngError("inflated length")
    pix = bytearray(width * height)
    for y in range(height):
        ftype = raw[y * stride]
        if ftype > 4:
            raise VerifyPngError("filter type")
        src = y * stride + 1
        dst = y * width
        up_base = dst - width
        for x in range(width):
            v = raw[src + x]
            a = pix[dst + x - 1] if x else 0
            b = pix[up_base + x] if y else 0
            c = pix[up_base + x - 1] if (x and y) else 0
            if ftype == 1:
                v += a
            elif ftype == 2:
                v += b
            elif ftype == 3:
                v += (a + b) // 2
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                v += a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            pix[dst + x] = v % 256
    return bytes(pix)


def stats(pix):
    hist = [0] * 256
    for v in range(256):
        hist[v] = pix.count(v)
    present = [v for v in range(256) if hist[v]]
    top = max(hist)
    mode = hist.index(top)
    return {
        "min": present[0],
        "max": present[-1],
        "mean": round(sum(v * hist[v] for v in present) / len(pix), 6),
        "distinct_values": len(present),
        "mode_value": mode,
        "mode_share": round(top / len(pix), 6),
    }


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def main():
    ap = argparse.ArgumentParser()
    for a in ("--pins", "--downloads", "--index", "--manifest", "--data-root", "--aggregate"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    root = os.path.abspath(args.data_root)

    pins = []
    for line in open(args.pins):
        if line.strip() and not line.startswith("#"):
            p, s, h = line.rstrip("\n").split("\t")
            pins.append((p, int(s), h))
    frames = [r for r in pins if r[0] != "README.md"]
    if len(pins) - len(frames) != 1:
        fail("pins.tsv must hold exactly one README.md row")
    objects = sorted({p.split("/")[1] for p, _, _ in frames})
    expected = [f"fpp_synthetic_dataset/{o}/{v}/A_{k}.png"
                for o in objects for v in VIEW_ORDER for k in FRAME_SET]
    if len(objects) != 50 or [p for p, _, _ in frames] != expected:
        fail("pinned frame grid is not 50 objects x 6 viewpoints x frames {0,25,43}")

    rows = [json.loads(l) for l in open(args.index) if l.strip()]
    if len(rows) != len(frames):
        fail(f"index has {len(rows)} rows, expected {len(frames)}")
    series_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    listed = set()
    digests = set()
    agg = hashlib.sha256()
    total = 0
    mode_max = 0.0
    for n, ((p, size, sha), row) in enumerate(zip(frames, rows)):
        if set(row) != INDEX_KEYS:
            fail(f"row {n}: keys {sorted(set(row) ^ INDEX_KEYS)}")
        _, obj, view, fname = p.split("/")
        k = int(fname[2:-4])
        name = f"{obj}__{view}__A_{k}.bin"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        fixed = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": SIDE * SIDE,
            "value_count": SIDE * SIDE, "sample_shape": [SIDE, SIDE], "object": obj,
            "viewpoint": view, "frame_index": k, "source_path": p,
            "source_revision": "4b4a095c2e8018a19dced96d5f8991c1b10ce874",
            "source_size_bytes": size, "source_sha256": sha,
        }
        for key, val in fixed.items():
            if row[key] != val:
                fail(f"{name}: index field {key}={row[key]!r}, expected {val!r}")
        blob = open(os.path.join(args.downloads, p), "rb").read()
        if len(blob) != size or hashlib.sha256(blob).hexdigest() != sha:
            fail(f"{p}: source does not match pin")
        try:
            pix = decode_png(blob)
        except VerifyPngError as e:
            fail(f"{p}: {e}")
        sample = open(os.path.join(root, rel), "rb").read()
        if sample != pix:
            fail(f"{name}: sample bytes differ from independent decode")
        d = hashlib.sha256(pix).hexdigest()
        if row["sample_sha256"] != d:
            fail(f"{name}: sample_sha256")
        if d in digests:
            fail(f"{name}: duplicate pixel payload")
        digests.add(d)
        st = stats(pix)
        for key, val in st.items():
            if row[key] != val:
                fail(f"{name}: {key}={row[key]} recomputed {val}")
        if st["min"] == st["max"] or st["distinct_values"] < DISTINCT_FLOOR \
                or st["mode_share"] > MODE_CEILING:
            fail(f"{name}: degenerate image {st}")
        mode_max = max(mode_max, st["mode_share"])
        agg.update(f"{name}\t{d}\n".encode())
        listed.add(name)
        total += len(pix)
        if (n + 1) % 50 == 0:
            print(f"verified {n + 1}/{len(frames)}", flush=True)
    on_disk = set(os.listdir(series_dir))
    if on_disk != listed:
        fail(f"sample dir differs from index: extra={sorted(on_disk - listed)[:5]} "
             f"missing={sorted(listed - on_disk)[:5]}")

    man = tomllib.load(open(args.manifest, "rb"))
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(man["series"]) != 1 or len(series) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    want = {"role": "primary", "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "sample_count": len(rows), "total_size_bytes": total,
            "output_path": f"samples/{DATASET_ID}/{SERIES_ID}/"}
    for key, val in want.items():
        if s.get(key) != val:
            fail(f"manifest series {key}={s.get(key)!r}, realized {val!r}")
    frame_bytes = sum(r[1] for r in frames)
    res = {r["id"]: r for r in man["resources"]}
    if res["fringe_frames"]["size_bytes"] != frame_bytes or res["fringe_frames"].get("file_count") != len(frames):
        fail("manifest fringe_frames size/count disagree with pins.tsv")
    card = [r for r in pins if r[0] == "README.md"][0]
    if res["dataset_card"]["size_bytes"] != card[1] or res["dataset_card"]["sha256"] != card[2]:
        fail("manifest dataset_card pin disagrees with pins.tsv")
    got_agg = agg.hexdigest()
    if args.aggregate and got_agg != args.aggregate:
        fail(f"aggregate sha256 {got_agg} != pinned {args.aggregate}")
    print(json.dumps({"verified_samples": len(rows), "total_bytes": total,
                      "objects": len(objects), "mode_share_max": mode_max,
                      "aggregate_sha256": got_agg,
                      "aggregate_pinned": bool(args.aggregate)}))


if __name__ == "__main__":
    main()
