#!/usr/bin/env python3
"""Independent verification for the S-BIAD962 cell-instance label volumes.

Re-derives every sample from the downloaded TIFF with its own IFD walker (it
does not import tiff_stack.py), byte-compares by SHA-256, recomputes the label
statistics from the emitted sample, re-applies the build policy (zero share at
most 80 %, at least 50 distinct labels, no duplicate volumes, no all-zero Z
slice, recomputed per slice from the emitted sample) and checks the
index against the selection and the manifest totals.
"""
import argparse
import array
import collections
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "bia_sbiad962_arabidopsis_root_cell_instance_labels_u16"
SERIES_ID = "arabidopsis_root_cell_instance_label_u16"
SLICE = 1024 * 512 * 2
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")

errors = []


def err(msg):
    errors.append(msg)
    print("ERROR: " + msg)


def strip_table(path):
    """Return (strip offsets, strip byte counts, per-IFD (w,h,bps,comp), imagej images=)."""
    with open(path, "rb") as fh:
        buf_size = os.fstat(fh.fileno()).st_size

        def at(off, n):
            fh.seek(off)
            return fh.read(n)

        assert at(0, 4) == b"II*\x00", "byte order / magic"
        nxt = int.from_bytes(at(4, 4), "little")
        offs, counts, shapes, images = [], [], set(), None
        guard = 0
        while nxt and guard < 5000:
            guard += 1
            n = int.from_bytes(at(nxt, 2), "little")
            ent = at(nxt + 2, n * 12 + 4)
            vals = {}
            for i in range(n):
                tag, typ, cnt = struct.unpack_from("<HHI", ent, i * 12)
                inline = ent[i * 12 + 8:i * 12 + 12]
                width = {3: 2, 4: 4, 2: 1}.get(typ)
                if width is None:
                    continue
                if width * cnt <= 4:
                    raw = inline[:width * cnt]
                else:
                    raw = at(int.from_bytes(inline, "little"), width * cnt)
                if typ == 2:
                    vals[tag] = raw
                else:
                    vals[tag] = [int.from_bytes(raw[j:j + width], "little") for j in range(0, len(raw), width)]
            shapes.add((vals[256][0], vals[257][0], vals[258][0], vals[259][0], tuple(vals.get(339, [1])),
                        tuple(vals.get(277, [1]))))
            offs.extend(vals[273])
            counts.extend(vals[279])
            if images is None and 270 in vals:
                m = re.search(rb"images=(\d+)", vals[270])
                images = int(m.group(1)) if m else None
            nxt = int.from_bytes(ent[n * 12:n * 12 + 4], "little")
    return offs, counts, shapes, images, buf_size


def main():
    ap = argparse.ArgumentParser()
    for a in ("--selection", "--download-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()

    sel = []
    for line in open(args.selection, encoding="utf-8"):
        if line.strip() and not line.startswith("#"):
            f = line.rstrip("\n").split("\t")
            sel.append({"rep": f[0], "name": f[1], "geno": f[2], "root": int(f[3]), "size": int(f[4]),
                        "slices": int(f[6]), "off0": int(f[7]), "sha": f[8]})
    rows = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    if len(rows) != len(sel):
        err(f"index has {len(rows)} rows, selection has {len(sel)}")
    by_path = {}
    for r in rows:
        for k in REQUIRED_KEYS:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        by_path[r["sample_path"]] = r

    digests = set()
    total_bytes = 0
    total_values = 0
    for s in sel:
        stem = f"{s['rep']}__{s['name'][:-4]}"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.u16"
        r = by_path.get(rel)
        if r is None:
            err("no index row for " + rel)
            continue
        tif = os.path.join(args.download_dir, "tiff", s["rep"], s["name"])
        try:
            offs, counts, shapes, images, fsize = strip_table(tif)
        except (AssertionError, KeyError, struct.error, OSError) as exc:
            err(f"{tif}: cannot parse TIFF: {exc}")
            continue
        n = len(offs)
        if fsize != s["size"]:
            err(f"{stem}: file size {fsize} != pinned {s['size']}")
        if shapes != {(1024, 512, 16, 1, (1,), (1,))}:
            err(f"{stem}: unexpected IFD shapes {shapes}")
        if n != s["slices"] or images != n or set(counts) != {SLICE}:
            err(f"{stem}: strips={n} images={images} counts={set(counts)} pinned slices={s['slices']}")
        if any(offs[i] != offs[0] + i * SLICE for i in range(n)) or offs[0] != s["off0"]:
            err(f"{stem}: strips not contiguous from pinned offset {s['off0']}")
        h_src = hashlib.sha256()
        with open(tif, "rb") as fh:
            for o in offs:
                fh.seek(o)
                h_src.update(fh.read(SLICE))
        sample = os.path.join(args.data_root, rel)
        data = open(sample, "rb").read()
        h_out = hashlib.sha256(data).hexdigest()
        if h_out != h_src.hexdigest():
            err(f"{stem}: sample bytes differ from TIFF strips")
        if h_out != r.get("sha256"):
            err(f"{stem}: index sha256 mismatch")
        if h_out in digests:
            err(f"{stem}: duplicate volume content")
        digests.add(h_out)
        if s["sha"] != "-":
            h_file = hashlib.sha256(open(tif, "rb").read()).hexdigest()
            if h_file != s["sha"]:
                err(f"{stem}: TIFF sha256 {h_file} != pinned {s['sha']}")
        vals = array.array("H")
        vals.frombytes(data)
        if sys.byteorder != "little":
            vals.byteswap()
        c = collections.Counter(vals)
        nv = len(vals)
        zf = round(c.get(0, 0) / nv, 6)
        expect = {"numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                  "sample_size_bytes": len(data), "value_count": nv, "min": min(c), "max": max(c),
                  "distinct_values": len(c), "zero_fraction": zf, "dataset_id": DATASET_ID,
                  "series_id": SERIES_ID, "shape": [n, 512, 1024], "replicate": s["rep"],
                  "genotype": s["geno"], "root": s["root"]}
        for k, v in expect.items():
            if r.get(k) != v:
                err(f"{stem}: index {k}={r.get(k)!r} recomputed {v!r}")
        if nv != n * 512 * 1024:
            err(f"{stem}: value count {nv} != slices*512*1024")
        if len(c) < 50:
            err(f"{stem}: degenerate, only {len(c)} distinct labels")
        if zf > 0.80:
            err(f"{stem}: zero fraction {zf} > 0.80")
        empty_z = [z for z in range(n) if not any(vals[z * 512 * 1024:(z + 1) * 512 * 1024])]
        if empty_z:
            err(f"{stem}: all-zero slices at z={empty_z} (partial annotation)")
        if r.get("empty_slices") != len(empty_z):
            err(f"{stem}: index empty_slices={r.get('empty_slices')!r} recomputed {len(empty_z)}")
        total_bytes += len(data)
        total_values += nv
        print(f"ok {stem} slices={n} max_label={max(c)} distinct={len(c)} zero_fraction={zf}")

    sdir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    extra = sorted(set(os.listdir(sdir)) - {os.path.basename(p) for p in by_path})
    if extra:
        err(f"unindexed files in sample dir: {extra}")

    man = open(args.manifest, encoding="utf-8").read()
    m_count = re.search(r"^sample_count\s*=\s*(\d+)", man, re.M)
    m_size = re.search(r"^total_size_bytes\s*=\s*(\d+)", man, re.M)
    if not m_count or int(m_count.group(1)) != len(rows):
        err(f"manifest sample_count {m_count and m_count.group(1)} != realized {len(rows)}")
    if not m_size or int(m_size.group(1)) != total_bytes:
        err(f"manifest total_size_bytes {m_size and m_size.group(1)} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        err(f"primary output {total_bytes} exceeds 1e9 bytes")
    print(f"totals samples={len(rows)} bytes={total_bytes} values={total_values}")
    if errors:
        print(f"verify FAILED with {len(errors)} error(s)")
        sys.exit(1)
    print("verify OK")


if __name__ == "__main__":
    main()
