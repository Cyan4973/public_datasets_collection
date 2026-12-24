#!/usr/bin/env python3
"""HSMV sys-casa (Microptic SCA CASA) AVI frame extraction, pure stdlib.

Subcommands (all offline, they only read files fetched by download.sh):
  plan       parse each clip's cached header range (bytes 0-8191) and idx1
             range (file tail), check every structural pin, write
             <download-dir>/frame_ranges.tsv (one exact byte range per kept frame)
  inventory  check every fetched frame range (8-byte '00db' chunk header +
             1,310,720 payload bytes), SHA-256 vs clips.tsv pins when present,
             non-degenerate content; write <download-dir>/inventory.tsv
  build      write one raw uint8 sample per kept frame + samples.jsonl

The AVI layout pinned for every clip (verified at author time on all 65
200x clips, re-verified by `plan` on every run):
  RIFF 'AVI ' > LIST 'hdrl' > avih (1280x1024, dwTotalFrames 901, 33,333 us/frame),
  LIST 'strl' > strh 'vids' fccHandler 'DIB ', strf BITMAPINFOHEADER
  (40 bytes, 1280x1024, 1 plane, biBitCount 8, BI_RGB, 256-entry palette with
  palette[k] == (k, k, k, 0)); JUNK; LIST 'movi' whose data starts with an
  empty '00dc' chunk followed by 900 '00db' chunks of 1,310,720 bytes; then
  idx1 (901 entries, offsets relative to the 'movi' fourcc).
"""
import argparse
import hashlib
import json
import os
import struct
import sys

WIDTH = 1280
HEIGHT = 1024
FRAME_BYTES = WIDTH * HEIGHT  # 1,310,720
CHUNK_BYTES = 8 + FRAME_BYTES
N_FRAMES = 900
FILE_SIZE = 1179674112
HEADER_BYTES = 8192
FRAME_INDICES = (225, 675)  # 0-based indices among the 900 real '00db' frames
DATASET_ID = "hf_dfl_hsmv_sca_casa_sperm_microscopy_frames_u8"
SERIES_ID = "sca_casa_200x_frame_u8"
MIN_DISTINCT = 16
MAX_FILL = 0.80


class AviError(Exception):
    pass


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def parse_header(buf):
    """Parse the AVI header range. Returns dict with movi/idx1 positions."""
    if len(buf) < 4200:
        raise AviError("header range too short: %d" % len(buf))
    if buf[0:4] != b"RIFF" or buf[8:12] != b"AVI ":
        raise AviError("not a RIFF AVI")
    riff_size = _u32(buf, 4)
    info = {"riff_end": 8 + riff_size}
    o = 12
    movi = None
    avih = strh = strf = None
    while o + 8 <= len(buf):
        fcc = buf[o:o + 4]
        sz = _u32(buf, o + 4)
        if fcc == b"LIST":
            kind = buf[o + 8:o + 12]
            if kind == b"movi":
                movi = (o, sz)
                break
            if kind != b"hdrl":
                raise AviError("unexpected top-level LIST %r" % kind)
            p = o + 12
            end = o + 8 + sz
            while p + 8 <= end:
                f2 = buf[p:p + 4]
                s2 = _u32(buf, p + 4)
                if f2 == b"avih":
                    avih = buf[p + 8:p + 8 + s2]
                elif f2 == b"LIST" and buf[p + 8:p + 12] == b"strl":
                    q = p + 12
                    qend = p + 8 + s2
                    while q + 8 <= qend:
                        f3 = buf[q:q + 4]
                        s3 = _u32(buf, q + 4)
                        if f3 == b"strh":
                            if strh is not None:
                                raise AviError("more than one stream")
                            strh = buf[q + 8:q + 8 + s3]
                        elif f3 == b"strf":
                            strf = buf[q + 8:q + 8 + s3]
                        q += 8 + s3 + (s3 & 1)
                elif f2 == b"LIST":
                    raise AviError("unexpected hdrl LIST %r" % buf[p + 8:p + 12])
                p += 8 + s2 + (s2 & 1)
        elif fcc != b"JUNK":
            raise AviError("unexpected top-level chunk %r at %d" % (fcc, o))
        o += 8 + sz + (sz & 1)
    if movi is None or avih is None or strh is None or strf is None:
        raise AviError("missing movi/avih/strh/strf in header range")
    us_per_frame, _maxbps, _pad, _flags, total_frames, _init, streams, _sugg, w, h = struct.unpack_from("<10I", avih, 0)
    if (w, h) != (WIDTH, HEIGHT):
        raise AviError("avih size %dx%d" % (w, h))
    # avih/idx1 count 901 entries: the empty leading '00dc' chunk + 900 frames
    if total_frames != N_FRAMES + 1 or streams != 1:
        raise AviError("avih frames=%d streams=%d" % (total_frames, streams))
    if us_per_frame != 33333:
        raise AviError("avih us_per_frame=%d" % us_per_frame)
    if strh[0:4] != b"vids":
        raise AviError("strh type %r" % strh[0:4])
    bi_size, bw, bh, planes, bits, comp, size_image = struct.unpack_from("<IiiHHII", strf, 0)
    if bi_size != 40 or (bw, abs(bh)) != (WIDTH, HEIGHT) or planes != 1 or bits != 8 or comp != 0:
        raise AviError("strf bi=%d %dx%d planes=%d bits=%d comp=%d" % (bi_size, bw, bh, planes, bits, comp))
    clr_used = struct.unpack_from("<I", strf, 32)[0]
    if clr_used not in (0, 256) or len(strf) < 40 + 1024:
        raise AviError("strf palette clr_used=%d len=%d" % (clr_used, len(strf)))
    for k in range(256):
        if tuple(strf[40 + 4 * k:40 + 4 * k + 3]) != (k, k, k):
            raise AviError("palette entry %d is not grey identity" % k)
    mo, msz = movi
    movi_fourcc = mo + 8
    data = mo + 12
    if buf[data:data + 4] != b"00dc" or _u32(buf, data + 4) != 0:
        raise AviError("movi does not start with an empty 00dc chunk")
    first = data + 8
    if buf[first:first + 4] != b"00db" or _u32(buf, first + 4) != FRAME_BYTES:
        raise AviError("first frame chunk at %d is not 00db/%d" % (first, FRAME_BYTES))
    movi_end = mo + 8 + msz
    if movi_end - first != N_FRAMES * CHUNK_BYTES:
        raise AviError("movi length %d != 900 fixed-size frames" % (movi_end - first))
    info.update(
        movi_list=mo,
        movi_fourcc=movi_fourcc,
        first_frame=first,
        idx1_pos=movi_end,
        bottom_up=bh > 0,
        size_image=size_image,
    )
    return info


def parse_idx1(buf, movi_fourcc):
    """Return absolute chunk-header offsets of the 900 non-empty frames."""
    if buf[0:4] != b"idx1":
        raise AviError("idx1 fourcc missing: %r" % buf[0:4])
    sz = _u32(buf, 4)
    if sz % 16 or 8 + sz > len(buf):
        raise AviError("idx1 size %d (have %d)" % (sz, len(buf)))
    frames = []
    for i in range(sz // 16):
        ckid, _flags, off, length = struct.unpack_from("<4sIII", buf, 8 + 16 * i)
        if length == 0:
            continue
        if ckid != b"00db" or length != FRAME_BYTES:
            raise AviError("idx1 entry %d: %r len %d" % (i, ckid, length))
        frames.append(movi_fourcc + off)
    if len(frames) != N_FRAMES:
        raise AviError("idx1 has %d frames" % len(frames))
    return frames, 8 + sz


def read_tsv(path):
    with open(path) as fh:
        rows = [line.rstrip("\n").split("\t") for line in fh if line.strip()]
    head = rows[0]
    return [dict(zip(head, r)) for r in rows[1:]]


def clip_dir(download_dir, row):
    return os.path.join(download_dir, "clips", row["clip_id"])


def frame_file(download_dir, row, k):
    return os.path.join(clip_dir(download_dir, row), "frame_%03d.chunk" % k)


def frame_stats(payload):
    hist = [0] * 256
    for v in payload:
        hist[v] += 1
    distinct = sum(1 for c in hist if c)
    top = max(hist)
    mn = next(i for i in range(256) if hist[i])
    mx = next(i for i in range(255, -1, -1) if hist[i])
    total = sum(i * c for i, c in enumerate(hist))
    return {
        "distinct": distinct,
        "top_fill": top / len(payload),
        "min": mn,
        "max": mx,
        "mean": total / len(payload),
    }


def check_degenerate(stats, label):
    if stats["distinct"] < MIN_DISTINCT:
        raise AviError("%s: only %d distinct values" % (label, stats["distinct"]))
    if stats["top_fill"] >= MAX_FILL:
        raise AviError("%s: one value fills %.3f of the frame" % (label, stats["top_fill"]))


def cmd_plan(args):
    rows = read_tsv(os.path.join(args.recipe_dir, "clips.tsv"))
    out = []
    for row in rows:
        d = clip_dir(args.download_dir, row)
        side = json.load(open(os.path.join(d, "sidecar.json")))
        if side.get("Magnification") != "200" or side.get("ManufacturersModelName") != "Sperm Class Analyzer (SCA)" \
                or side.get("Manufacturer") != "MICROPTIC S.L." or side.get("System") != "casa" \
                or side.get("SamplingFrequency") != "30 fps":
            raise AviError("%s: sidecar does not match the 200x SCA pin" % row["clip_id"])
        for key, col in (("SubjectID", "subject"), ("Session", "session"), ("Run", "run"),
                         ("Type", "prep_type"), ("Dilution", "dilution")):
            if side.get(key) != row[col]:
                raise AviError("%s: sidecar %s=%r != pinned %r" % (row["clip_id"], key, side.get(key), row[col]))
        hdr = open(os.path.join(d, "header.bin"), "rb").read()
        info = parse_header(hdr)
        if info["riff_end"] > FILE_SIZE:
            raise AviError("%s: RIFF end beyond file" % row["clip_id"])
        if info["idx1_pos"] != int(row["idx1_pos"]) or info["first_frame"] != int(row["first_frame"]):
            raise AviError("%s: layout moved (idx1 %d first %d)" % (row["clip_id"], info["idx1_pos"], info["first_frame"]))
        if not info["bottom_up"]:
            raise AviError("%s: expected a bottom-up DIB" % row["clip_id"])
        tail = open(os.path.join(d, "idx1.bin"), "rb").read()
        if len(tail) != FILE_SIZE - info["idx1_pos"]:
            raise AviError("%s: idx1 range length %d" % (row["clip_id"], len(tail)))
        frames, idx_len = parse_idx1(tail, info["movi_fourcc"])
        if info["idx1_pos"] + idx_len != info["riff_end"]:
            raise AviError("%s: idx1 does not end at RIFF end" % row["clip_id"])
        for k in FRAME_INDICES:
            off = frames[k]
            if off != info["first_frame"] + k * CHUNK_BYTES or off != int(row["frame_%03d_offset" % k]):
                raise AviError("%s: frame %d offset %d not on the pinned fixed stride" % (row["clip_id"], k, off))
            out.append((row["clip_id"], str(k), str(off), str(off + CHUNK_BYTES - 1), row["path"],
                        os.path.relpath(frame_file(args.download_dir, row, k), args.download_dir)))
    with open(os.path.join(args.download_dir, "frame_ranges.tsv"), "w") as fh:
        fh.write("clip_id\tframe\tstart\tend\tpath\tlocal_path\n")
        for r in out:
            fh.write("\t".join(r) + "\n")
    print("plan clips=%d frame_ranges=%d" % (len(rows), len(out)))


def load_frame(path, label):
    b = open(path, "rb").read()
    if len(b) != CHUNK_BYTES:
        raise AviError("%s: %d bytes" % (label, len(b)))
    if b[0:4] != b"00db" or _u32(b, 4) != FRAME_BYTES:
        raise AviError("%s: chunk header %r" % (label, b[0:8]))
    return b[8:]


def cmd_inventory(args):
    rows = read_tsv(os.path.join(args.recipe_dir, "clips.tsv"))
    lines = []
    missing_pins = 0
    for row in rows:
        for k in FRAME_INDICES:
            label = "%s frame %d" % (row["clip_id"], k)
            path = frame_file(args.download_dir, row, k)
            payload = load_frame(path, label)
            sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
            pin = row.get("frame_%03d_sha256" % k, "-")  # '-' = not pinned yet
            if pin != "-":
                if pin != sha:
                    raise AviError("%s: sha256 %s != pinned %s" % (label, sha, pin))
            else:
                missing_pins += 1
            st = frame_stats(payload)
            check_degenerate(st, label)
            lines.append("%s\t%d\t%s\t%d\t%d\t%d\t%.4f\t%.3f" % (row["clip_id"], k, sha, CHUNK_BYTES, st["min"], st["max"],
                                                              st["top_fill"], st["mean"]))
    with open(os.path.join(args.download_dir, "inventory.tsv"), "w") as fh:
        fh.write("clip_id\tframe\tsha256\tbytes\tmin\tmax\ttop_fill\tmean\n")
        fh.write("\n".join(lines) + "\n")
    print("inventory frames=%d unpinned_sha256=%d" % (len(lines), missing_pins))
    if args.require_pins and missing_pins:
        raise AviError("%d frame ranges have no pinned sha256 in clips.tsv" % missing_pins)


def cmd_build(args):
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    rows = read_tsv(os.path.join(args.recipe_dir, "clips.tsv"))
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        os.remove(os.path.join(sdir, name))
    index = []
    total = 0
    for row in rows:
        for k in FRAME_INDICES:
            label = "%s frame %d" % (row["clip_id"], k)
            payload = load_frame(frame_file(dl, row, k), label)
            st = frame_stats(payload)
            check_degenerate(st, label)
            name = "%s_f%03d.u8" % (row["clip_id"], k)
            path = os.path.join(sdir, name)
            with open(path + ".tmp", "wb") as fh:
                fh.write(payload)
            os.replace(path + ".tmp", path)
            total += len(payload)
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(path, root),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(payload),
                "shape": [HEIGHT, WIDTH],
                "row_order": "bottom_up_as_stored",
                "clip_id": row["clip_id"],
                "source_path": row["path"],
                "source_lfs_sha256": row["lfs_sha256"],
                "frame_index": k,
                "source_byte_offset": int(row["frame_%03d_offset" % k]) + 8,
                "subject": row["subject"],
                "session": row["session"],
                "run": row["run"],
                "prep_type": row["prep_type"],
                "dilution": row["dilution"],
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct"],
                "top_value_fill": round(st["top_fill"], 6),
            })
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "build_stats.json"), "w") as fh:
        json.dump({"samples": len(index), "total_bytes": total, "clips": len(rows),
                   "frame_indices": list(FRAME_INDICES)}, fh, indent=1)
    print("build samples=%d total_bytes=%d" % (len(index), total))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--require-pins", action="store_true")
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "inventory": cmd_inventory, "build": cmd_build}[args.cmd](args)
    except AviError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
