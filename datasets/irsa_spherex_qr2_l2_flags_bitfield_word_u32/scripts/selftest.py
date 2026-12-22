#!/usr/bin/env python3
"""Synthetic self-test of both header walkers, both big-endian int32 decoders and the semantic
FLAGS checks.

Builds an in-memory PRIMARY + IMAGE header range and a FLAGS HDU shaped like a SPHEREx QR2 L2
file (multi-block headers, HIERARCH cards, the pinned MP_* bit-definition block, N_<flag> count
cards computed from the synthetic words) and checks that build-side and verify-side paths agree
bit-for-bit with a struct reference, that the N_<flag> cross-check, the defined-bit check, the
negative-word check and the content rule fire when they should.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import spherex_flags as sf  # noqa: E402
import verify as vf  # noqa: E402

NAME = "level2_2025W30_1B_0312_1D1_spx_l2b-v20-2025-262.fits"


def card(key: str, value: str, comment: str = "") -> bytes:
    s = f"{key:<8}= {value:>20}" + (f" / {comment}" if comment else "")
    return s.ljust(80)[:80].encode("ascii")


def header(cards: list[bytes]) -> bytes:
    raw = b"".join(c.ljust(80)[:80] for c in cards) + b"END".ljust(80)
    return raw + b" " * ((-len(raw)) % 2880)


def flags_hdu(words: list[int], counts: dict[str, int], date: str) -> bytes:
    cards = [card("XTENSION", "'IMAGE   '"), card("BITPIX", "32"), card("NAXIS", "2"), card("NAXIS1", "2040"),
             card("NAXIS2", "2040"), card("PCOUNT", "0"), card("GCOUNT", "1")]
    cards += [f"HIERARCH L2 N_{k} = {v} / number of flagged pixels".encode() for k, v in counts.items()]
    cards += [m.encode() for m in sf.MASK_CARDS]
    cards += [card("EXTNAME", "'FLAGS   '"), card("DATE-OBS", f"'{date}'"), card("XPOSURE", "113.5826")]
    cards += [b"A_%d_0   = 1.0E-06 / SIP distortion coefficient" % i for i in range(60)]
    return header(cards) + struct.pack(f">{len(words)}i", *words)


def main() -> None:
    date = "2025-07-21T10:11:54.031"
    primary = header([card("SIMPLE", "T"), card("BITPIX", "8"), card("NAXIS", "0"), card("EXTEND", "T"),
                      card("VERSION", "'6.4+psffix1'", "SSDC Pipelines software version")])
    img = header([card("XTENSION", "'IMAGE   '"), card("BITPIX", "-32"), card("NAXIS", "2"),
                  card("NAXIS1", "2040"), card("NAXIS2", "2040"), card("PCOUNT", "0"), card("GCOUNT", "1"),
                  card("EXTNAME", "'IMAGE   '"), card("BUNIT", "'MJy / sr'"), card("DETECTOR", "1"),
                  card("OBSID", "'2025W30_1B_0312_1'"), card("EXPIDN", "202530102031211"),
                  card("JACTIVE", "2040"), card("KACTIVE", "2040"),
                  b"HIERARCH NON_SURVEY = 'False   ' / Observation is not part of a science survey",
                  card("L1DQAFLG", "'Pass    '"), card("DETCOORD", "'sky     '"), card("L2DQAFLG", "'Pass    '"),
                  card("DATE-OBS", f"'{date}'"), card("XPOSURE", "113.5826"), card("TESTQ", "'it''s / ok'")]
                 + [b"HISTORY filler card %d = not a value" % i for i in range(100)])
    hdr = primary + img
    assert len(img) > 2 * 2880

    rng = random.Random(20261222)
    palette = [0, 0x200000, 0x80000, 0x5, 0x200005, 0x1, 0x220000, 0x4, 0x40, 0x800, 0x1000, 0x20000,
               0x220805, 0x200040, 0x8000, 0x400]
    weights = [55, 35, 3, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0.5, 0.5, 0.1, 0.1, 0.1, 0.1]
    words = rng.choices(palette, weights, k=sf.VALUES)
    words[:len(palette)] = palette
    counts = {}
    for cname, flag in sf.COUNT_CARDS.items():
        bit = sf.FLAG_BITS[flag]
        counts[cname] = sum(1 for w in words if (w >> bit) & 1)
    fbuf = flags_hdu(words, counts, date)
    ref_le = struct.pack(f"<{len(words)}I", *words)

    info = sf.walk_headers(hdr)
    assert info["image_data_offset"] == len(hdr) and info["flags_hdr_offset"] == len(hdr) + sf.DATA_BYTES
    assert sf.check_exposure(info, NAME) == [], sf.check_exposure(info, NAME)
    assert info["image"]["TESTQ"] == "it's / ok"
    assert sf.check_exposure(info, NAME.replace("1D1", "1D2")), "D2 must be rejected"
    assert sf.check_exposure(dict(info, image=dict(info["image"], **{"HIERARCH NON_SURVEY": "True"})), NAME)
    fl = sf.walk_flags(fbuf)
    assert sf.check_flags_header(fl, info["image"]) == [], sf.check_flags_header(fl, info["image"])
    words_a = sf.decode_be_i32(fbuf[fl["header_len"]:])
    assert words_a.tobytes() == ref_le, "build decoder not bit-exact"
    assert vf.swap_be32(fbuf[fl["header_len"]:]) == ref_le, "verify decoder not bit-exact"
    st = sf.word_stats(words_a)
    assert sf.semantic_problems(st, fl["cards"]) == [], sf.semantic_problems(st, fl["cards"])
    assert sf.content_rule_ok(st) and st["modal_word"] == 0
    st2 = vf.stats(ref_le)
    for k in ("distinct_words", "min_word", "max_word", "modal_word", "bit_counts"):
        assert st[k] == st2[k], (k, st[k], st2[k])
    assert abs(st["modal_share"] - st2["modal_share"]) < 1e-12

    prim2, p_end = vf.hdu_header(hdr, 0)
    img2, i_end = vf.hdu_header(hdr, p_end)
    fl2, f_end = vf.hdu_header(fbuf, 0)
    assert i_end == info["image_data_offset"] and f_end == fl["header_len"]
    assert img2["HIERARCH NON_SURVEY"] == "False" and img2["OBSID"] == "2025W30_1B_0312_1"
    assert fl2["HIERARCH L2 N_OUTLIER"] == str(counts["OUTLIER"]) and fl2["MP_HOT"] == "10"
    assert fl2["HIERARCH MP_SOURCE"] == "21" and fl2["EXTTYPE"] == "MASK"

    # wrong header count must be caught
    bad_counts = dict(counts, OUTLIER=counts["OUTLIER"] + 1)
    fl_bad = sf.walk_flags(flags_hdu(words, bad_counts, date))
    assert sf.semantic_problems(st, fl_bad["cards"]), "N_OUTLIER mismatch must be caught"
    # undefined bit (bit 3) and >= 2^22 must be caught
    st_u = sf.word_stats(sf.decode_be_i32(struct.pack(f">{sf.VALUES}i", *([8] + words[1:]))))
    assert any("outside the MP_" in p for p in sf.semantic_problems(st_u, fl["cards"]))
    st_big = sf.word_stats(sf.decode_be_i32(struct.pack(f">{sf.VALUES}i", *([1 << 22] + words[1:]))))
    assert any(">= 2^22" in p for p in sf.semantic_problems(st_big, fl["cards"]))
    # negative word must be rejected by the decoder
    try:
        sf.decode_be_i32(struct.pack(f">{sf.VALUES}i", *([-1] + words[1:])))
    except sf.FitsError:
        pass
    else:
        raise AssertionError("negative word must fail")
    # altered bit-definition block must be caught
    fbad = fbuf.replace(b"HIERARCH MP_SOURCE = 21", b"HIERARCH MP_SOURCE = 20")
    assert sf.check_flags_header(sf.walk_flags(fbad), info["image"]), "MP_ block change must be caught"
    # content rule: 85% of one word fails
    dense = [0x200000] * int(0.85 * sf.VALUES) + words[int(0.85 * sf.VALUES):]
    assert not sf.content_rule_ok(sf.word_stats(sf.decode_be_i32(struct.pack(f">{sf.VALUES}i", *dense))))
    try:
        sf.walk_headers(hdr[:len(primary) + 2880])
    except sf.FitsError:
        pass
    else:
        raise AssertionError("truncated header must fail")
    print("selftest_ok decoders, header walkers and semantic checks agree on synthetic SPHEREx FLAGS")


if __name__ == "__main__":
    main()
