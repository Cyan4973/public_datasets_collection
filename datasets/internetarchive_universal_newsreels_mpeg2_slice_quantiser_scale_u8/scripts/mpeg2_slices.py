#!/usr/bin/env python3
"""Pure-stdlib MPEG-2 program-stream demuxer and slice-header reader.

Primary reader used by discover.sh (prefix probe), download.sh (semantic
check of each file head) and build.sh (full decode).

Stage 1 - program stream (ISO/IEC 13818-1 2.5.3): walk pack headers
(0x000001BA, MPEG-2 form, 14 bytes + pack_stuffing_length), system headers
(0xBB) and PES packets back to back.  Only stream_id 0xE0 payloads are kept;
the PES header (9 + PES_header_data_length bytes) is stripped.  Every other
stream (audio 0xC0.., padding 0xBE, private 0xBD/0xBF, PSM 0xBC ...) is
skipped by its PES_packet_length.  Anything that is not a start code where
one is required is a fatal format error.

Stage 2 - video elementary stream (ISO/IEC 13818-2 6.2): walk start codes.
  0xB3 sequence_header          -> horizontal/vertical size, aspect, frame rate
  0xB5 id 1 sequence_extension  -> profile/level, progressive, chroma, size ext
  0x00 picture_header           -> picture_coding_type
  0xB5 id 8 picture_coding_ext  -> picture_structure, q_scale_type
  0x01..0xAF slice              -> quantiser_scale_code = first 5 bits
Every slice contributes one uint8 value, in decode order: the quantiser_scale
that the code denotes under the picture's q_scale_type (ISO/IEC 13818-2
7.4.2.2, Table 7-6): q_scale_type 0 -> 2 * code (2..62), q_scale_type 1 ->
NON_LINEAR[code] (1..112).
"""
from __future__ import annotations

import sys

PACK = 0xBA
SYSTEM_HEADER = 0xBB
END_CODE = 0xB9
VIDEO_STREAM = 0xE0
SEQ_HEADER = 0xB3
SEQ_END = 0xB7
EXTENSION = 0xB5
PICTURE = 0x00

# ISO/IEC 13818-2 Table 7-6, quantiser_scale for quantiser_scale_code 1..31.
LINEAR = (None,) + tuple(2 * c for c in range(1, 32))
NON_LINEAR = (None, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20, 22, 24,
              28, 32, 36, 40, 44, 48, 52, 56, 64, 72, 80, 88, 96, 104, 112)
SCALE = (LINEAR, NON_LINEAR)

# Encoding profile every kept file must show (sequence header / extension).
EXPECTED_SEQ = (720, 480, 2, 4)          # width, height, aspect code 2 (4:3), 29.97 fps
EXPECTED_SEQ_EXT = (0x48, 0, 1, 0, 0)    # Main Profile @ Main Level, interlaced, 4:2:0, no size ext
EXPECTED_ROWS = 30


class FormatError(Exception):
    pass


def demux_video(data: bytes, allow_truncated_tail: bool = False) -> tuple[bytes, dict]:
    """Return (video elementary stream, stats).

    allow_truncated_tail is only for prefix probes (range GETs): a packet cut
    by the end of the buffer is then dropped instead of being fatal.
    """
    n = len(data)
    pos = 0
    out = []
    st = {"packs": 0, "system_headers": 0, "video_pes": 0, "other_pes": {}, "end_code": False,
          "truncated_tail": False, "mpeg1_pes": 0}
    while pos < n:
        if pos + 4 > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"trailing {n - pos} bytes after last packet at {pos}")
        if data[pos] != 0 or data[pos + 1] != 0 or data[pos + 2] != 1:
            raise FormatError(f"lost program-stream sync at byte {pos}")
        sid = data[pos + 3]
        if sid == PACK:
            if pos + 14 > n:
                if allow_truncated_tail:
                    st["truncated_tail"] = True
                    break
                raise FormatError(f"truncated pack header at {pos}")
            if data[pos + 4] >> 6 != 1:
                raise FormatError(f"not an MPEG-2 pack header at {pos}")
            pos += 14 + (data[pos + 13] & 7)
            st["packs"] += 1
            continue
        if sid == END_CODE:
            st["end_code"] = True
            pos += 4
            # Anything after MPEG_program_end_code must be a new pack or zero fill.
            continue
        if sid < 0xBB:
            raise FormatError(f"unexpected start code 0x{sid:02X} in program stream at {pos}")
        if pos + 6 > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"truncated packet header at {pos}")
        length = (data[pos + 4] << 8) | data[pos + 5]
        end = pos + 6 + length
        if end > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"packet 0x{sid:02X} at {pos} runs past end of file")
        if sid == SYSTEM_HEADER:
            st["system_headers"] += 1
        elif sid == VIDEO_STREAM:
            if length == 0:
                raise FormatError(f"unbounded video PES at {pos}")
            q = pos + 6
            if data[q] >> 6 == 2:  # MPEG-2 PES header
                hdl = data[q + 2]
                start = q + 3 + hdl
            else:  # MPEG-1 style packet header fallback
                while data[q] == 0xFF:
                    q += 1
                if data[q] >> 6 == 1:
                    q += 2
                flag = data[q] >> 4
                if flag == 2:
                    q += 5
                elif flag == 3:
                    q += 10
                elif data[q] == 0x0F:
                    q += 1
                else:
                    raise FormatError(f"bad MPEG-1 packet header at {pos}")
                start = q
                st["mpeg1_pes"] += 1
            if start > end:
                raise FormatError(f"PES header longer than packet at {pos}")
            out.append(data[start:end])
            st["video_pes"] += 1
        else:
            key = f"0x{sid:02X}"
            st["other_pes"][key] = st["other_pes"].get(key, 0) + 1
        pos = end
    return b"".join(out), st


def parse_video(es: bytes, prefix: bool = False) -> tuple[bytearray, dict]:
    """Return (quantiser_scale_code per slice in decode order, stats).

    Fatal: no MPEG-2 sequence header/extension before the first picture, a
    slice outside a picture, a quantiser_scale_code of 0, a picture whose
    slices are not exactly rows 1..30 once each in order, a missing picture
    coding extension.  With prefix=True the last (possibly incomplete)
    picture is dropped instead of checked.
    """
    codes = bytearray()
    seqs = set()
    seq_ext = set()
    pic_types = {1: 0, 2: 0, 3: 0}
    qst_counts = {0: 0, 1: 0}
    code_counts = {0: 0, 1: 0}
    structures = {}
    intra_matrix_loads = 0
    n = len(es)
    j = es.find(b"\x00\x00\x01")
    if j < 0:
        raise FormatError("no start code in video elementary stream")
    have_seq = False
    have_seq_ext = False
    in_pic = False
    pic_ext = None
    pic_type = 0
    rows = []
    pic_codes = bytearray()
    pictures = 0
    seq_ends = 0
    rows_expected = None

    def close_picture() -> None:
        nonlocal pictures
        if pic_ext is None:
            raise FormatError(f"picture {pictures} has no picture coding extension")
        if rows != list(range(1, rows_expected + 1)):
            raise FormatError(f"picture {pictures} (type {pic_type}) has slice rows {rows[:6]}..."
                              f" ({len(rows)} slices), expected 1..{rows_expected}")
        codes.extend(pic_codes)
        pictures += 1

    while j >= 0:
        if j + 4 > n:
            break
        code = es[j + 3]
        nxt = es.find(b"\x00\x00\x01", j + 4)
        if 0x01 <= code <= 0xAF:
            if not in_pic:
                raise FormatError(f"slice 0x{code:02X} outside a picture at ES byte {j}")
            if j + 4 >= n:
                break
            qsc = es[j + 4] >> 3
            if qsc == 0:
                raise FormatError(f"quantiser_scale_code 0 in slice row {code} of picture {pictures}")
            if pic_ext is None:
                raise FormatError(f"slice before picture coding extension in picture {pictures}")
            rows.append(code)
            pic_codes.append(SCALE[pic_ext[1]][qsc])
            code_counts[pic_ext[1]] += 1
        else:
            if in_pic and code != EXTENSION and code != 0xB2:
                close_picture()
                in_pic = False
            if code == SEQ_HEADER:
                b = es[j + 4:j + 12]
                if len(b) < 8:
                    break
                w = (b[0] << 4) | (b[1] >> 4)
                h = ((b[1] & 0xF) << 8) | b[2]
                aspect = b[3] >> 4
                frc = b[3] & 0xF
                seqs.add((w, h, aspect, frc))
                if (b[7] >> 1) & 1:
                    intra_matrix_loads += 1
                have_seq = True
                rows_expected = (h + 15) // 16
            elif code == EXTENSION:
                if j + 5 > n:
                    break
                ext_id = es[j + 4] >> 4
                if ext_id == 1:
                    b = es[j + 4:j + 10]
                    if len(b) < 6:
                        break
                    prof_level = ((b[0] & 0xF) << 4) | (b[1] >> 4)
                    progressive = (b[1] >> 3) & 1
                    chroma = (b[1] >> 1) & 3
                    hext = ((b[1] & 1) << 1) | (b[2] >> 7)
                    vext = (b[2] >> 5) & 3
                    seq_ext.add((prof_level, progressive, chroma, hext, vext))
                    have_seq_ext = True
                elif ext_id == 8:
                    if not in_pic:
                        raise FormatError("picture coding extension outside a picture")
                    b = es[j + 4:j + 9]
                    if len(b) < 5:
                        break
                    structure = b[2] & 3
                    qst = (b[3] >> 4) & 1
                    pic_ext = (structure, qst)
                    qst_counts[qst] += 1
                    structures[structure] = structures.get(structure, 0) + 1
            elif code == PICTURE:
                if not (have_seq and have_seq_ext):
                    raise FormatError("picture before MPEG-2 sequence header + sequence extension")
                if j + 6 > n:
                    break
                pic_type = (es[j + 5] >> 3) & 7
                if pic_type not in (1, 2, 3):
                    raise FormatError(f"picture_coding_type {pic_type} (D-pictures or reserved)")
                pic_types[pic_type] += 1
                in_pic = True
                pic_ext = None
                rows = []
                pic_codes = bytearray()
            elif code == SEQ_END:
                seq_ends += 1
            # 0xB2 user data, 0xB8 GOP, 0xB4 sequence error ... are skipped.
        j = nxt
    if in_pic:
        if prefix:
            pass  # incomplete last picture of a range GET: dropped
        else:
            close_picture()
    stats = {
        "sequence_headers": sorted(seqs),
        "sequence_extensions": sorted(seq_ext),
        "pictures": pictures,
        "picture_types": {"I": pic_types[1], "P": pic_types[2], "B": pic_types[3]},
        "q_scale_type": qst_counts,
        "picture_structure": structures,
        "intra_matrix_loads": intra_matrix_loads,
        "sequence_end_codes": seq_ends,
        "slices": len(codes),
        "slices_by_q_scale_type": code_counts,
    }
    return codes, stats


def decode_file(data: bytes, prefix: bool = False) -> tuple[bytearray, dict]:
    es, dst = demux_video(data, allow_truncated_tail=prefix)
    codes, vst = parse_video(es, prefix=prefix)
    vst["demux"] = dst
    vst["video_es_bytes"] = len(es)
    return codes, vst


def profile_problems(st: dict) -> list[str]:
    """Homogeneity profile: one encoder configuration, NTSC 720x480 frame pictures."""
    bad = []
    if st["sequence_headers"] != [EXPECTED_SEQ]:
        bad.append(f"sequence_header {st['sequence_headers']}")
    if st["sequence_extensions"] != [EXPECTED_SEQ_EXT]:
        bad.append(f"sequence_extension {st['sequence_extensions']}")
    if set(st["picture_structure"]) != {3}:
        bad.append(f"picture_structure {st['picture_structure']}")
    if st["pictures"] == 0:
        bad.append("no complete picture")
    return bad


def main() -> int:
    import json
    from collections import Counter
    path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "full"
    prefix = mode in ("prefix", "profile")
    data = open(path, "rb").read()
    try:
        codes, st = decode_file(data, prefix=prefix)
    except FormatError as exc:
        print(json.dumps({"error": str(exc)}) if mode != "profile" else f"format error: {exc}")
        return 0
    if mode == "profile":
        bad = profile_problems(st)
        print("OK" if not bad else "; ".join(bad))
        return 0
    c = Counter(codes)
    st["min"] = min(codes) if codes else None
    st["max"] = max(codes) if codes else None
    st["top_fill"] = (c.most_common(1)[0][1] / len(codes)) if codes else None
    st["distinct"] = len(c)
    print(json.dumps(st))
    return 0


if __name__ == "__main__":
    sys.exit(main())
