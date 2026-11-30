#!/usr/bin/env python3
"""Validate / decode a byte-range prefix of one MPMcamera_L0xxx.tif ZIP member.

A prefix file holds zip bytes [local_header_offset, local_header_offset + n)
of the pinned archive: the 30-byte local file header, name, extra field, and
the first part of the member's Deflate64 stream.  It is decoded with the
pure-stdlib deflate64.py; only symbols fully contained in the prefix are
used, then the ImageJ TIFF header is parsed and complete 14,400-byte frames
are sliced from the first strip offset.  There is no CRC for a partial
member, so the decoded header is tied to the pinned central directory by the
exact identity

    uncompressed_size == strip0 + images * 14400 + (images - 1) * 126

(ImageJ writes the first 12-entry IFD up front and one 10-entry, 126-byte IFD
per further image after the pixel data).

CLI (used by download.sh):
  member.py check PREFIX SOURCES_TSV LAYER NEED_FRAMES MARGIN_BYTES
      exit 0 and print a JSON summary when the prefix decodes to at least
      strip0 + NEED_FRAMES*14400 + MARGIN_BYTES bytes; exit 3 when more bytes
      are needed; any other failure is fatal (exit 1).
  member.py reuse PREFIX SIDECAR SOURCES_TSV LAYER
      exit 0 when an existing prefix still matches its sidecar (size, sha256)
      and the pinned member row.
"""

import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deflate64 import inflate  # noqa: E402
import mpm_tiff  # noqa: E402

FRAME_W = 120
FRAME_H = 120
FRAME_BYTES = FRAME_W * FRAME_H
TRAILING_IFD_BYTES = 126


class MemberError(ValueError):
    pass


def load_sources(path):
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        rows = {}
        for line in f:
            vals = line.rstrip("\n").split("\t")
            row = dict(zip(head, vals))
            for k in ("layer", "zip_size", "local_header_offset", "compressed_size",
                      "uncompressed_size", "method"):
                row[k] = int(row[k])
            rows[row["layer"]] = row
    return rows


def split_prefix(prefix, row):
    """Return the compressed-stream bytes after checking the local header."""
    if len(prefix) < 30:
        raise MemberError("prefix shorter than a local header")
    (sig, _ver, flags, method, _t, _d, crc, cs, us, nl, el) = struct.unpack_from("<IHHHHHIIIHH", prefix, 0)
    if sig != 0x04034B50:
        raise MemberError("bad local header signature")
    name = prefix[30:30 + nl].decode("utf-8", "replace")
    if name != row["member_name"]:
        raise MemberError("local header name %r != %r" % (name, row["member_name"]))
    if method != 9 or row["method"] != 9:
        raise MemberError("member is not Deflate64 (method %d)" % method)
    if flags & 0x0009:
        raise MemberError("encrypted member or data descriptor (flags 0x%x)" % flags)
    if "%08x" % crc != row["crc32"]:
        raise MemberError("local header CRC %08x != pinned %s" % (crc, row["crc32"]))
    if cs != 0xFFFFFFFF and cs != row["compressed_size"]:
        raise MemberError("local compressed size %d != pinned %d" % (cs, row["compressed_size"]))
    if us != 0xFFFFFFFF and us != row["uncompressed_size"]:
        raise MemberError("local uncompressed size %d != pinned %d" % (us, row["uncompressed_size"]))
    start = 30 + nl + el
    if len(prefix) < start:
        raise MemberError("prefix ends inside the local header")
    max_len = start + row["compressed_size"]
    if len(prefix) > max_len:
        raise MemberError("prefix longer than the member")
    return prefix[start:], start


def decode(prefix, row):
    """Decode a member prefix -> (geometry dict, decoded bytes, info)."""
    comp, data_start = split_prefix(prefix, row)
    out, info = inflate(comp, deflate64=True)
    if info["complete"] and len(out) != row["uncompressed_size"]:
        raise MemberError("complete stream with wrong size")
    if len(out) < 4096:
        raise MemberError("prefix too short to hold the TIFF header")
    try:
        g = mpm_tiff.parse_header(bytes(out[:min(len(out), 8_000_000)]))
    except (mpm_tiff.TiffError, struct.error) as exc:
        raise MemberError("TIFF header: %s" % exc)
    if (g["width"], g["height"], g["bits"], g["spp"], g["compression"]) != (FRAME_W, FRAME_H, 8, 1, 1):
        raise MemberError("unexpected frame geometry %r" % ({k: g[k] for k in ("width", "height", "bits", "spp", "compression")},))
    if g["photometric"] not in (0, 1):
        raise MemberError("not a grayscale TIFF (photometric %r)" % g["photometric"])
    n = g["images"]
    expect_us = g["strip0"] + n * FRAME_BYTES + (n - 1) * TRAILING_IFD_BYTES
    if expect_us != row["uncompressed_size"]:
        raise MemberError("TIFF header (strip0=%d images=%d) implies %d bytes, central directory says %d"
                          % (g["strip0"], n, expect_us, row["uncompressed_size"]))
    g["complete_frames"] = min(n, max(0, (len(out) - g["strip0"]) // FRAME_BYTES))
    g["decoded_bytes"] = len(out)
    g["data_start"] = data_start
    return g, out, info


def frame(out, g, k):
    if k >= g["complete_frames"]:
        raise MemberError("frame %d not complete in decoded prefix" % k)
    off = g["strip0"] + k * FRAME_BYTES
    return bytes(out[off:off + FRAME_BYTES])


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv):
    cmd = argv[1]
    if cmd == "check":
        prefix_path, sources, layer, need_frames, margin = argv[2], argv[3], int(argv[4]), int(argv[5]), int(argv[6])
        row = load_sources(sources)[layer]
        with open(prefix_path, "rb") as f:
            prefix = f.read()
        try:
            g, out, info = decode(prefix, row)
        except MemberError as exc:
            # a header that is not yet fully decoded is a "need more" case
            if "too short" in str(exc) or "beyond buffer" in str(exc):
                return 3
            print("FATAL: layer %d: %s" % (layer, exc), file=sys.stderr)
            return 1
        need = g["strip0"] + need_frames * FRAME_BYTES + margin
        summary = {
            "layer": layer, "member_name": row["member_name"], "zip_name": row["zip_name"],
            "zip_size": row["zip_size"], "zip_sha256": row["zip_sha256"],
            "local_header_offset": row["local_header_offset"],
            "compressed_size": row["compressed_size"], "uncompressed_size": row["uncompressed_size"],
            "crc32": row["crc32"], "prefix_bytes": len(prefix),
            "prefix_sha256": hashlib.sha256(prefix).hexdigest(),
            "decoded_bytes": g["decoded_bytes"], "strip0": g["strip0"], "images": g["images"],
            "complete_frames": g["complete_frames"], "imagej": g["imagej"],
            "deflate64_symbols": info["stats"], "needed_decoded_bytes": need,
        }
        if g["decoded_bytes"] < need:
            print("layer %d: decoded %d < needed %d bytes; fetch more" % (layer, g["decoded_bytes"], need), file=sys.stderr)
            return 3
        print(json.dumps(summary, sort_keys=True))
        return 0
    if cmd == "reuse":
        prefix_path, side_path, sources, layer = argv[2], argv[3], argv[4], int(argv[5])
        row = load_sources(sources)[layer]
        try:
            with open(side_path) as f:
                side = json.load(f)
        except (OSError, ValueError):
            return 1
        if side.get("member_name") != row["member_name"] or side.get("crc32") != row["crc32"] \
                or side.get("local_header_offset") != row["local_header_offset"] \
                or side.get("zip_sha256") != row["zip_sha256"]:
            return 1
        if os.path.getsize(prefix_path) != side.get("prefix_bytes"):
            return 1
        if sha256_file(prefix_path) != side.get("prefix_sha256"):
            return 1
        return 0
    raise SystemExit("usage: member.py check|reuse ...")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
