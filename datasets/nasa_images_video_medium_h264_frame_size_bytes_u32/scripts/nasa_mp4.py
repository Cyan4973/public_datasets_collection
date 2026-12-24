#!/usr/bin/env python3
"""Pure-stdlib ISO-BMFF (MP4) box walker and NASA ~medium.mp4 regime filter.

Used by fetch_ranges.py (top-level layout), build.py (moov parse + filter).
verify.py deliberately re-implements the parse independently.
"""
import re
import struct

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"edts", b"dinf"}

# FFmpeg mov muxer default MP4 ftyp: major 'isom', minor 0x200, compatible
# isom/iso2/avc1/mp41.  The AWS Elemental renditions use major 'M4V '.
REQUIRED_FTYP = bytes.fromhex("000000206674797069736f6d0000020069736f6d69736f32617663316d703431")
REQUIRED_ENCODER_TAG = b"Lavf57.71.100"
REQUIRED_X264_CORE = b"x264 - core 148 "
REQUIRED_X264_OPTIONS = ("bframes=3", "keyint=90", "rc=abr", "bitrate=2200")
REQUIRED_WIDTH = 1280
# 1280x674 is a letterboxed variant produced by the same transcode profile
# (identical encoder build, x264 options and ABR target); it is included.
ALLOWED_HEIGHTS = (720, 674)
REQUIRED_FPS = 30
MIN_FRAMES = 1000


class BoxError(ValueError):
    pass


def parse_box_header(buf, off, end, file_end=None):
    """Return (type, header_len, box_size) for the box header at buf[off:].

    Handles 32-bit size, size==1 (64-bit largesize) and size==0 (to end).
    `end` bounds the parent; `file_end` (if given) is used for size==0.
    """
    if off + 8 > len(buf):
        raise BoxError(f"truncated box header at {off}")
    size, typ = struct.unpack_from(">I4s", buf, off)
    hlen = 8
    if size == 1:
        if off + 16 > len(buf):
            raise BoxError(f"truncated largesize header at {off}")
        size = struct.unpack_from(">Q", buf, off + 8)[0]
        hlen = 16
    elif size == 0:
        size = (file_end if file_end is not None else end) - off
    if size < hlen:
        raise BoxError(f"box {typ!r} at {off} has size {size} < header {hlen}")
    if not all(32 <= c < 127 or c == 0xA9 for c in typ):  # 0xA9 = iTunes '(c)xxx' atoms
        raise BoxError(f"non-printable box type {typ!r} at {off}")
    return typ, hlen, size


def iter_boxes(buf, start, end):
    """Yield (type, box_offset, payload_offset, box_end) for children in [start, end)."""
    off = start
    while off < end:
        if end - off < 8:
            raise BoxError(f"trailing {end - off} bytes at {off}")
        typ, hlen, size = parse_box_header(buf, off, end)
        box_end = off + size
        if box_end > end:
            raise BoxError(f"box {typ!r} at {off} overruns parent ({box_end} > {end})")
        yield typ, off, off + hlen, box_end
        off = box_end


def children(buf, start, end, typ):
    return [(p, e) for t, _o, p, e in iter_boxes(buf, start, end) if t == typ]


def only_child(buf, start, end, typ):
    found = children(buf, start, end, typ)
    if len(found) != 1:
        raise BoxError(f"expected exactly one {typ!r}, found {len(found)}")
    return found[0]


def path(buf, start, end, *types):
    for typ in types:
        start, end = only_child(buf, start, end, typ)
    return start, end


def parse_stsz(buf, p, e):
    version_flags, sample_size, count = struct.unpack_from(">III", buf, p)
    if version_flags != 0:
        raise BoxError(f"stsz version/flags {version_flags}")
    if sample_size == 0:
        if e - p != 12 + 4 * count:
            raise BoxError(f"stsz length {e - p} != 12 + 4*{count}")
        entries = struct.unpack_from(f">{count}I", buf, p + 12)
    else:
        if e - p != 12:
            raise BoxError("constant-size stsz with entry table")
        entries = None
    return sample_size, count, entries


def parse_chunk_offsets(buf, stbl_p, stbl_e):
    stco = children(buf, stbl_p, stbl_e, b"stco")
    co64 = children(buf, stbl_p, stbl_e, b"co64")
    if len(stco) + len(co64) != 1:
        raise BoxError("expected exactly one stco or co64")
    if stco:
        p, e = stco[0]
        fmt, width = "I", 4
    else:
        p, e = co64[0]
        fmt, width = "Q", 8
    _vf, n = struct.unpack_from(">II", buf, p)
    if e - p != 8 + width * n:
        raise BoxError("chunk offset table length mismatch")
    return struct.unpack_from(f">{n}{fmt}", buf, p + 8)


def parse_trak(buf, p, e):
    mdia = path(buf, p, e, b"mdia")
    hp, _he = only_child(buf, *mdia, b"hdlr")
    handler = buf[hp + 8:hp + 12]
    mp, _me = only_child(buf, *mdia, b"mdhd")
    version = buf[mp]
    if version == 0:
        timescale = struct.unpack_from(">I", buf, mp + 12)[0]
    elif version == 1:
        timescale = struct.unpack_from(">I", buf, mp + 20)[0]
    else:
        raise BoxError(f"mdhd version {version}")
    stbl = path(buf, *mdia, b"minf", b"stbl")
    sp, se = only_child(buf, *stbl, b"stsd")
    _vf, n_entries = struct.unpack_from(">II", buf, sp)
    entry_type = buf[sp + 12:sp + 16] if n_entries else b""
    width = height = None
    if handler == b"vide" and n_entries:
        # VisualSampleEntry: 8 hdr + 6 reserved + 2 dref + 16 predefined/reserved
        width, height = struct.unpack_from(">HH", buf, sp + 8 + 8 + 24)
    tp, te = only_child(buf, *stbl, b"stts")
    _vf, n_stts = struct.unpack_from(">II", buf, tp)
    if te - tp != 8 + 8 * n_stts:
        raise BoxError("stts length mismatch")
    stts = [struct.unpack_from(">II", buf, tp + 8 + 8 * i) for i in range(n_stts)]
    if children(buf, *stbl, b"stz2"):
        raise BoxError("stz2 compact sample sizes not supported")
    sample_size, count, entries = parse_stsz(buf, *only_child(buf, *stbl, b"stsz"))
    offsets = parse_chunk_offsets(buf, *stbl)
    return {
        "handler": handler, "timescale": timescale, "stsd_entries": n_entries,
        "codec": entry_type, "width": width, "height": height, "stts": stts,
        "sample_size": sample_size, "sample_count": count, "sizes": entries,
        "chunk_offsets": offsets,
    }


def encoder_tag(buf, moov_p, moov_e):
    """moov/udta/meta/ilst/(c)too/data value, or None."""
    udta = children(buf, moov_p, moov_e, b"udta")
    if len(udta) != 1:
        return None
    meta = children(buf, *udta[0], b"meta")
    if len(meta) != 1:
        return None
    mp, me = meta[0]
    ilst = children(buf, mp + 4, me, b"ilst")  # meta is a FullBox
    if len(ilst) != 1:
        return None
    too = children(buf, *ilst[0], b"\xa9too")
    if len(too) != 1:
        return None
    data = children(buf, *too[0], b"data")
    if len(data) != 1:
        return None
    dp, de = data[0]
    return bytes(buf[dp + 8:de])


def parse_moov(moov):
    typ, hlen, size = parse_box_header(moov, 0, len(moov))
    if typ != b"moov" or size != len(moov):
        raise BoxError("buffer is not exactly one moov box")
    traks = [parse_trak(moov, p, e) for p, e in children(moov, hlen, size, b"trak")]
    return {"traks": traks, "encoder": encoder_tag(moov, hlen, size)}


def x264_options(mdat_head):
    i = mdat_head.find(REQUIRED_X264_CORE[:12])  # b"x264 - core "
    if i < 0:
        return None, None
    j = mdat_head.find(b"\x00", i)
    s = bytes(mdat_head[i:j if j > 0 else len(mdat_head)])
    core = s[:len(REQUIRED_X264_CORE)]
    k = s.find(b"options: ")
    opts = s[k + 9:].decode("ascii", "replace").split() if k >= 0 else []
    return core, opts


def regime_check(layout, moov, mdat_head):
    """Apply the recipe filter. Return (ok, reason, info)."""
    boxes = layout["boxes"]
    types = [b[0] for b in boxes]
    if types[0] != "ftyp":
        return False, "first_box_not_ftyp", {}
    if bytes.fromhex(layout["ftyp_hex"]) != REQUIRED_FTYP:
        return False, "ftyp_not_lavf_isom", {}
    if types.count("moov") != 1 or types.count("mdat") != 1:
        return False, "moov_mdat_count", {}
    if types.index("moov") > types.index("mdat"):
        return False, "moov_after_mdat", {}
    if sum(b[2] for b in boxes) != layout["content_length"]:
        return False, "top_level_sizes_ne_content_length", {}
    mdat = boxes[types.index("mdat")]
    mdat_payload_off = mdat[1] + mdat[3]
    mdat_payload_len = mdat[2] - mdat[3]
    parsed = parse_moov(moov)
    if parsed["encoder"] != REQUIRED_ENCODER_TAG:
        return False, "encoder_tag", {"encoder": repr(parsed["encoder"])}
    if b"Elemental" in moov:
        return False, "elemental_string", {}
    vide = [t for t in parsed["traks"] if t["handler"] == b"vide"]
    if len(vide) != 1:
        return False, "vide_trak_count", {}
    v = vide[0]
    info = {"width": v["width"], "height": v["height"], "frames": v["sample_count"]}
    if v["stsd_entries"] != 1 or v["codec"] != b"avc1":
        return False, "codec", info
    if v["width"] != REQUIRED_WIDTH:
        return False, "width", info
    if v["height"] not in ALLOWED_HEIGHTS:
        return False, "height", info
    ts = v["timescale"]
    if ts % REQUIRED_FPS:
        return False, "timescale_not_multiple_of_30", info
    delta = ts // REQUIRED_FPS
    if any(d != delta for _c, d in v["stts"]):
        return False, "stts_not_constant_30fps", info
    if sum(c for c, _d in v["stts"]) != v["sample_count"]:
        return False, "stts_count_ne_stsz_count", info
    if v["sample_size"] != 0:
        return False, "stsz_constant_sample_size", info
    if v["sample_count"] < MIN_FRAMES:
        return False, "too_few_frames", info
    core, opts = x264_options(mdat_head)
    if core != REQUIRED_X264_CORE:
        return False, "x264_core", info
    if not all(o in opts for o in REQUIRED_X264_OPTIONS):
        return False, "x264_options", info
    total = 0
    for t in parsed["traks"]:
        total += sum(t["sizes"]) if t["sample_size"] == 0 else t["sample_size"] * t["sample_count"]
        for o in t["chunk_offsets"]:
            if not (mdat_payload_off <= o < mdat_payload_off + mdat_payload_len):
                return False, "chunk_offset_outside_mdat", info
    if total != mdat_payload_len:
        info["stsz_sum"] = total
        info["mdat_payload"] = mdat_payload_len
        return False, "stsz_sum_ne_mdat_payload", info
    info["sizes"] = v["sizes"]
    return True, "ok", info
