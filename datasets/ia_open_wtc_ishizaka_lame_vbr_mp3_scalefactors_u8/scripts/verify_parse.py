#!/usr/bin/env python3
"""Independent MPEG-1 Layer III scalefactor re-extractor (verify path).

Written separately from mp3sf.py: the whole main-data reservoir of a track is
held as one '0'/'1' text string, the side information is sliced from a text
bit string of the 32 side-info bytes with fixed field offsets, the frame
length comes from its own bitrate table, and trailing tags are found by a
different scan. Policy is identical: long-type granules (block_type 0/1/3)
emit 21 effective scalefactors (SCFSI groups copied from granule 0 of the same
channel), short/mixed granules (block_type 2) and long granules with
scalefac_scale = 1 are parsed and skipped (the latter still feed SCFSI), frames
whose main_data_begin points before the reservoir start are skipped.
"""
from __future__ import annotations

KBPS = (None, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, None)
# scalefac_compress -> slen1 / slen2 (ISO/IEC 11172-3 2.4.2.7), spelled out separately
SLEN1 = (0, 0, 0, 0, 3, 1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4)
SLEN2 = (0, 1, 2, 3, 0, 1, 2, 3, 1, 2, 3, 1, 2, 3, 2, 3)
GROUP_OF_BAND = [0] * 6 + [1] * 5 + [2] * 5 + [3] * 5


class VerifyError(ValueError):
    pass


def _bits(b: bytes) -> str:
    return bin(int.from_bytes(b, "big") | (1 << (8 * len(b))))[3:] if b else ""


def _strip_tags(data: bytes) -> tuple[int, int]:
    lo = 0
    if data.startswith(b"ID3"):
        s = data[6:10]
        lo = 10 + ((s[0] & 0x7F) << 21 | (s[1] & 0x7F) << 14 | (s[2] & 0x7F) << 7 | (s[3] & 0x7F))
        if data[3] == 4 and data[5] & 0x10:
            lo += 10
    while data[lo] == 0:
        lo += 1
    hi = len(data)
    changed = True
    while changed:
        changed = False
        if data[hi - 32:hi - 24] == b"APETAGEX":
            size = int.from_bytes(data[hi - 20:hi - 16], "little")
            flags = int.from_bytes(data[hi - 12:hi - 8], "little")
            hi -= size + (32 if flags >> 31 else 0)
            changed = True
        elif data[hi - 128:hi - 125] == b"TAG":
            hi -= 128
            changed = True
        elif data[hi - 9:hi] == b"LYRICS200":
            hi -= int(data[hi - 15:hi - 9]) + 15
            changed = True
    return lo, hi


def _frame(data: bytes, p: int) -> tuple[int, int]:
    """Return (frame length, side-info offset) after validating the header."""
    hb = _bits(data[p:p + 4])
    if hb[:11] != "1" * 11 or hb[11:13] != "11" or hb[13:15] != "01":
        raise VerifyError(f"bad MPEG-1 Layer III header at {p}")
    if hb[20:22] != "01":
        raise VerifyError(f"not 48 kHz at {p}")
    if hb[24:26] == "11":
        raise VerifyError(f"mono frame at {p}")
    kbps = KBPS[int(hb[16:20], 2)]
    if kbps is None:
        raise VerifyError(f"bad bitrate index at {p}")
    length = 3 * kbps + int(hb[22])  # 144 * kbps * 1000 / 48000 bytes + padding
    si = p + 4 + (2 if hb[15] == "0" else 0)
    return length, si


def reextract(data: bytes) -> tuple[bytes, dict]:
    lo, hi = _strip_tags(data)
    flen, si = _frame(data, lo)
    x = si + 32
    if data[x:x + 4] != b"Xing":
        raise VerifyError("first frame is not a Xing frame")
    xflags = int.from_bytes(data[x + 4:x + 8], "big")
    if xflags & 3 != 3:
        raise VerifyError("Xing tag lacks frame/byte counts")
    xframes = int.from_bytes(data[x + 8:x + 12], "big")
    xbytes = int.from_bytes(data[x + 12:x + 16], "big")
    lame_at = x + 16 + (100 if xflags & 4 else 0) + (4 if xflags & 8 else 0)
    encoder = data[lame_at:lame_at + 9].decode("latin-1")

    # pass 1: walk frames, collect side info strings and main-data text
    p = lo + flen
    sides = []
    md_parts = []
    md_len = 0
    while p < hi:
        flen, si = _frame(data, p)
        if p + flen > hi:
            raise VerifyError("truncated frame")
        sides.append((_bits(data[si:si + 32]), md_len))
        chunk = data[si + 32:p + flen]
        md_parts.append(chunk)
        md_len += len(chunk)
        p += flen
    if p != hi:
        raise VerifyError("frames do not end at audio end")
    md = _bits(b"".join(md_parts))

    out = bytearray()
    skipped = 0
    dropped = 0
    dropped_sfs = 0
    for s, frame_md in sides:
        mdb = int(s[0:9], 2)
        if mdb > frame_md:
            skipped += 1
            continue
        cur = (frame_md - mdb) * 8
        scfsi = (s[12:16], s[16:20])
        g0 = [None, None]
        for g in (0, 1):
            for c in (0, 1):
                f = s[20 + 59 * (2 * g + c):20 + 59 * (2 * g + c + 1)]
                p23 = int(f[0:12], 2)
                sc = int(f[29:33], 2)
                wsf = f[33] == "1"
                btype = int(f[34:36], 2) if wsf else 0
                mixed = wsf and f[36] == "1"
                sfs = f[57] == "1"  # 59-bit granule: ..., preflag, scalefac_scale, count1table_select
                l1, l2 = SLEN1[sc], SLEN2[sc]
                q = cur
                if btype == 2:
                    n_bits = (17 * l1 + 18 * l2) if mixed else (18 * l1 + 18 * l2)
                    q += n_bits
                    dropped += 1
                    if g == 0:
                        g0[c] = None
                else:
                    vec = []
                    for band in range(21):
                        w = l1 if band <= 10 else l2
                        if g == 1 and scfsi[c][GROUP_OF_BAND[band]] == "1":
                            if g0[c] is None:
                                raise VerifyError("scfsi reuse after a short granule 0")
                            vec.append(g0[c][band])
                        else:
                            vec.append(int(md[q:q + w], 2) if w else 0)
                            q += w
                    if g == 0:
                        g0[c] = vec
                    if sfs:
                        dropped_sfs += 1
                    else:
                        out += bytes(vec)
                if q - cur > p23:
                    raise VerifyError("part2 longer than part2_3_length")
                cur += p23
        if cur > len(md):
            raise VerifyError("granule data beyond main data")
    stats = {"frames": len(sides), "xing_frames": xframes, "xing_bytes": xbytes,
             "stream_bytes": hi - lo, "encoder": encoder, "skipped_frames": skipped,
             "dropped_short_or_mixed": dropped, "dropped_scalefac_scale": dropped_sfs}
    return bytes(out), stats
