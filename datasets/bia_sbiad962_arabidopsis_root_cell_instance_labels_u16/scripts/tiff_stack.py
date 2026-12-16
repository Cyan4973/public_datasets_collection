#!/usr/bin/env python3
"""S-BIAD962 corrected-segmentation TIFF helpers (pure standard library).

Subcommands
  study    <study.json>                      validate accession, title, CC0 license
  filelist <annotation_file_list.json> <selection.tsv>
                                             validate the 37-file listing and pinned sizes
  validate <tif> <size> <slices> <offset0>   full IFD-chain layout validation of one file
  build    --selection ... --download-dir ... --samples-dir ... --index ...
           --stats ... --data-root ...       emit one raw uint16 volume per TIFF

Layout contract (checked on every IFD, not just the first): classic little-endian
TIFF, ImageWidth 1024, ImageLength 512, BitsPerSample 16, Compression 1,
SamplesPerPixel 1, SampleFormat absent or 1 (unsigned), exactly one strip of
1,048,576 bytes per IFD, strips contiguous (StripOffsets[i] = StripOffsets[0] +
i * 1 MiB), no IFD inside the pixel block, ImageJ description images=N (and
slices=N when present) equal to the IFD count, file size equal to the pinned size.

Content policy (build): zero share <= 0.80, >= 50 distinct labels, no duplicate
volumes, and no all-zero Z slice anywhere (an empty slice signals that the
deposited annotation stops partway through the root).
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
WIDTH = 1024
HEIGHT = 512
SLICE_BYTES = WIDTH * HEIGHT * 2
MAX_ZERO_FRACTION = 0.80
MIN_DISTINCT_LABELS = 50
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
NAME_RE = re.compile(r"^(Ler|fca1|fca3)_?FLC[Vv]enus_root(\d+)\.tif$")
EXPECTED_FILE_COUNT = 37
EXPECTED_TOTAL_BYTES = 3330861538
PATH_PREFIX = "S-BIAD425/segmentations/"


def fail(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_selection(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            rep, name, geno, root, size, etag, slices, off0, sha = line.split("\t")
            m = NAME_RE.match(name)
            if not m or m.group(1) != geno or m.group(2) != root:
                fail("selection row name/genotype/root mismatch: " + line)
            if rep not in ("Venus_rep1", "Venus_rep2"):
                fail("unexpected replicate: " + rep)
            rows.append({
                "replicate": rep, "file_name": name, "genotype": geno, "root": int(root),
                "size_bytes": int(size), "etag": etag, "slices": int(slices),
                "strip_offset0": int(off0), "sha256": sha,
                "rel_path": f"{PATH_PREFIX}{rep}/corrected_segmentations/{name}",
                "stem": f"{rep}__{name[:-4]}",
            })
    if not rows:
        fail("empty selection")
    return rows


def parse_layout(read, size):
    """Walk the whole IFD chain. `read(offset, n)` returns exactly n bytes."""
    if read(0, 4) != b"II*\x00":
        raise ValueError("not a classic little-endian TIFF")
    ifd = struct.unpack("<I", read(4, 4))[0]
    seen = set()
    offsets = []
    ifd_spans = []
    description = None
    while ifd:
        if ifd in seen or len(seen) > 5000:
            raise ValueError("IFD loop or too many IFDs")
        seen.add(ifd)
        if ifd + 2 > size:
            raise ValueError("IFD offset beyond EOF")
        n = struct.unpack("<H", read(ifd, 2))[0]
        body = read(ifd + 2, 12 * n + 4)
        ifd_spans.append((ifd, ifd + 2 + 12 * n + 4))
        tags = {}
        for i in range(n):
            tag, typ, cnt, val = struct.unpack_from("<HHII", body, 12 * i)
            if typ not in TYPE_SIZES:
                raise ValueError(f"unknown TIFF type {typ} for tag {tag}")
            nbytes = TYPE_SIZES[typ] * cnt
            if nbytes <= 4:
                raw = body[12 * i + 8:12 * i + 8 + nbytes]
            else:
                if val + nbytes > size:
                    raise ValueError(f"tag {tag} data beyond EOF")
                raw = read(val, nbytes)
                ifd_spans.append((val, val + nbytes))
            if typ == 3:
                tags[tag] = struct.unpack("<%dH" % cnt, raw)
            elif typ == 4:
                tags[tag] = struct.unpack("<%dI" % cnt, raw)
            else:
                tags[tag] = raw
        k = len(offsets)

        def one(tag, default=None):
            v = tags.get(tag)
            if v is None:
                if default is None:
                    raise ValueError(f"IFD {k}: missing tag {tag}")
                return default
            if len(v) != 1:
                raise ValueError(f"IFD {k}: tag {tag} count {len(v)}")
            return v[0]

        got = (one(256), one(257), one(258), one(259), one(277, 1), one(339, 1), one(284, 1), one(254, 0))
        if got != (WIDTH, HEIGHT, 16, 1, 1, 1, 1, 0):
            raise ValueError(f"IFD {k}: unexpected (W,H,bps,comp,spp,fmt,planar,subfile)={got}")
        if one(262) not in (0, 1):
            raise ValueError(f"IFD {k}: photometric {one(262)} is not grayscale")
        if one(278, HEIGHT) < HEIGHT:
            raise ValueError(f"IFD {k}: RowsPerStrip < image height")
        so, sc = tags.get(273), tags.get(279)
        if so is None or sc is None or len(so) != 1 or len(sc) != 1 or sc[0] != SLICE_BYTES:
            raise ValueError(f"IFD {k}: expected one strip of {SLICE_BYTES} bytes, got {sc}")
        offsets.append(so[0])
        if k == 0:
            description = tags.get(270)
        ifd = struct.unpack_from("<I", body, 12 * n)[0]
    nimg = len(offsets)
    if nimg == 0:
        raise ValueError("no IFDs")
    off0 = offsets[0]
    for i, o in enumerate(offsets):
        if o != off0 + i * SLICE_BYTES:
            raise ValueError(f"strip {i} not contiguous: {o} != {off0 + i * SLICE_BYTES}")
    pix_end = off0 + nimg * SLICE_BYTES
    if pix_end > size:
        raise ValueError("pixel block runs past EOF")
    for a, b in ifd_spans:
        if a < pix_end and b > off0:
            raise ValueError(f"IFD structure [{a},{b}) overlaps pixel block")
    if not description or not description.startswith(b"ImageJ="):
        raise ValueError("IFD0 lacks an ImageJ ImageDescription")
    desc = description.rstrip(b"\x00").decode("ascii", "replace")
    kv = dict(line.split("=", 1) for line in desc.splitlines() if "=" in line)
    if int(kv.get("images", -1)) != nimg:
        raise ValueError(f"ImageJ images={kv.get('images')} != IFD count {nimg}")
    if "slices" in kv and int(kv["slices"]) != nimg:
        raise ValueError(f"ImageJ slices={kv['slices']} != IFD count {nimg}")
    for key in ("channels", "frames"):
        if key in kv and int(kv[key]) != 1:
            raise ValueError(f"ImageJ {key}={kv[key]} (expected a single-channel Z stack)")
    return {"slices": nimg, "strip_offset0": off0, "pixel_end": pix_end, "imagej": kv}


def file_reader(fh):
    def read(off, n):
        fh.seek(off)
        b = fh.read(n)
        if len(b) != n:
            raise ValueError(f"short read at {off}")
        return b
    return read


def validate_file(path, size, slices, off0):
    real = os.path.getsize(path)
    if real != size:
        raise ValueError(f"size {real} != pinned {size}")
    with open(path, "rb") as fh:
        lay = parse_layout(file_reader(fh), real)
    if lay["slices"] != slices or lay["strip_offset0"] != off0:
        raise ValueError(f"layout slices={lay['slices']} off0={lay['strip_offset0']} != pinned {slices}/{off0}")
    return lay


def label_stats(data):
    arr = array.array("H")
    arr.frombytes(data)
    if sys.byteorder != "little":
        arr.byteswap()
    counts = collections.Counter(arr)
    n = len(arr)
    nz = counts.get(0, 0)
    empty_z = []
    zero_slice = bytes(SLICE_BYTES)
    for z, i in enumerate(range(0, len(data), SLICE_BYTES)):
        if data[i:i + SLICE_BYTES] == zero_slice:
            empty_z.append(z)
    return {
        "value_count": n,
        "min": min(counts),
        "max": max(counts),
        "distinct_values": len(counts),
        "zero_count": nz,
        "zero_fraction": round(nz / n, 6),
        "empty_slices": len(empty_z),
        "empty_slice_z": empty_z,
    }


def cmd_study(args):
    d = json.load(open(args.path, encoding="utf-8"))
    if d.get("accno") != "S-BIAD962":
        fail("study accession mismatch")
    attrs = {}
    for a in d.get("section", {}).get("attributes", []):
        attrs.setdefault(a.get("name"), []).append(a.get("value"))
    if attrs.get("License") != ["CC0"]:
        fail(f"license is {attrs.get('License')}, expected ['CC0']")
    if not any("Segmentation masks for arabidopsis root cells" in t for t in attrs.get("Title", [])):
        fail("study title mismatch")
    if attrs.get("File List") != ["annotation_file_list.json"]:
        fail("unexpected File List attribute")
    print("study_ok accession=S-BIAD962 license=CC0")


def cmd_filelist(args):
    d = json.load(open(args.path, encoding="utf-8"))
    by_path = {e["path"]: e for e in d}
    total = sum(int(e["size"]) for e in d)
    if len(d) != EXPECTED_FILE_COUNT or total != EXPECTED_TOTAL_BYTES:
        fail(f"file list has {len(d)} files / {total} bytes, expected {EXPECTED_FILE_COUNT} / {EXPECTED_TOTAL_BYTES}")
    for row in read_selection(args.selection):
        e = by_path.get(row["rel_path"])
        if e is None:
            fail("selected file missing from list: " + row["rel_path"])
        if int(e["size"]) != row["size_bytes"]:
            fail(f"size drift for {row['rel_path']}: {e['size']} != {row['size_bytes']}")
        attrs = {a["name"]: a["value"] for a in e.get("attributes", [])}
        if attrs.get("Annotation type") != "segmentation mask":
            fail("not a segmentation mask: " + row["rel_path"])
    print(f"filelist_ok files={len(d)} bytes={total}")


def cmd_validate(args):
    try:
        lay = validate_file(args.path, args.size, args.slices, args.offset0)
    except (ValueError, struct.error) as exc:
        fail(f"{args.path}: {exc}")
    print(f"layout_ok file={os.path.basename(args.path)} slices={lay['slices']} offset0={lay['strip_offset0']}")


def cmd_build(args):
    rows = read_selection(args.selection)
    sdir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".u16"):
            os.remove(os.path.join(sdir, f))
    index_rows = []
    hashes = {}
    for row in rows:
        tif = os.path.join(args.download_dir, "tiff", row["replicate"], row["file_name"])
        try:
            lay = validate_file(tif, row["size_bytes"], row["slices"], row["strip_offset0"])
        except (ValueError, struct.error, OSError) as exc:
            fail(f"{tif}: {exc}")
        with open(tif, "rb") as fh:
            fh.seek(lay["strip_offset0"])
            data = fh.read(lay["slices"] * SLICE_BYTES)
        if len(data) != lay["slices"] * SLICE_BYTES:
            fail("short pixel read: " + tif)
        st = label_stats(data)
        if st["distinct_values"] < MIN_DISTINCT_LABELS:
            fail(f"{row['stem']}: only {st['distinct_values']} distinct labels (degenerate)")
        if st["zero_fraction"] > MAX_ZERO_FRACTION:
            fail(f"{row['stem']}: zero fraction {st['zero_fraction']} > {MAX_ZERO_FRACTION}")
        if st["empty_slices"] > 0:
            fail(f"{row['stem']}: {st['empty_slices']} all-zero slice(s) at z={st['empty_slice_z']} "
                 "(partial annotation: 0 would mean 'not annotated', not background)")
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            fail(f"{row['stem']} duplicates {hashes[digest]}")
        hashes[digest] = row["stem"]
        out = os.path.join(sdir, row["stem"] + ".u16")
        with open(out + ".part", "wb") as oh:
            oh.write(data)
        os.replace(out + ".part", out)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": st["value_count"],
            "shape": [lay["slices"], HEIGHT, WIDTH],
            "axes": ["z_slice", "image_row", "image_column"],
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "zero_fraction": st["zero_fraction"],
            "empty_slices": st["empty_slices"],
            "sha256": digest,
            "replicate": row["replicate"],
            "genotype": row["genotype"],
            "root": row["root"],
            "source_file": row["rel_path"],
            "source_strip_offset0": lay["strip_offset0"],
        }
        index_rows.append(rec)
        print(f"sample {row['stem']} slices={lay['slices']} bytes={len(data)} max_label={st['max']} "
              f"distinct={st['distinct_values']} zero_fraction={st['zero_fraction']} empty_slices={st['empty_slices']}")
    with open(args.index + ".part", "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_slices": sum(r["shape"][0] for r in index_rows),
        "zero_fraction_range": [min(r["zero_fraction"] for r in index_rows), max(r["zero_fraction"] for r in index_rows)],
        "max_label_range": [min(r["max"] for r in index_rows), max(r["max"] for r in index_rows)],
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("summary " + json.dumps(summary, sort_keys=True))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("study"); s.add_argument("path"); s.set_defaults(fn=cmd_study)
    s = sub.add_parser("filelist"); s.add_argument("path"); s.add_argument("selection"); s.set_defaults(fn=cmd_filelist)
    s = sub.add_parser("validate"); s.add_argument("path"); s.add_argument("size", type=int)
    s.add_argument("slices", type=int); s.add_argument("offset0", type=int); s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("build")
    for a in ("--selection", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        s.add_argument(a, required=True)
    s.set_defaults(fn=cmd_build)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
