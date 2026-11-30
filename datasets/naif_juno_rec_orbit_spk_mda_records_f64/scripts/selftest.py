#!/usr/bin/env python3
"""Synthetic self-test for spk_type1.py (no network, no local data).

Builds complete synthetic DAF/SPK files (both byte orders) with comment
records, a two-record summary chain (30 summaries > 25 per record), mixed
segment types/targets, and SPK type-1 segments of several lengths around the
100-record directory boundary. Checks that the summary walk finds every
summary, that the type-1 splitter returns bit-exact little-endian MDA blocks,
and that corrupted chains, lengths, directories and record fields are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_type1 as spk  # noqa: E402


def mda_record(rng: random.Random, tl: float) -> list[float]:
    kqmax1 = rng.randint(8, 14)
    kq = [rng.randint(5, kqmax1 - 1) for _ in range(3)]
    g = [rng.uniform(1e3, 5e4) * (k + 1) for k in range(kqmax1 - 1)] + [-1.0] * (16 - kqmax1)
    ref = []
    for _ in range(3):
        ref += [rng.uniform(1e5, 8e6) * rng.choice((-1, 1)), rng.uniform(-50, 50)]
    dt = []
    for c in range(3):
        col = [rng.uniform(-1e-6, 1e-6) * 10.0 ** (-2 * j) for j in range(kq[c] + 1)]
        dt += col + [0.0] * (15 - len(col))
    rec = [tl] + g + ref + dt + [float(kqmax1)] + [float(q) for q in kq]
    assert len(rec) == 71
    return rec


def type1_segment(rng: random.Random, n: int, t0: float):
    epochs, t = [], t0
    for _ in range(n):
        t += rng.uniform(100.0, 40000.0)
        epochs.append(t)
    records = [mda_record(rng, e) for e in epochs]
    words = [w for r in records for w in r] + epochs + [epochs[100 * (j + 1) - 1] for j in range(n // 100)] + [float(n)]
    assert len(words) == 72 * n + n // 100 + 1
    return words, records, epochs


def build_daf(endian: str, segments: list[dict], comment_records: int = 3) -> bytes:
    """segments: dicts with 'words', 'target', 'center', 'frame', 'type', 'et0', 'et1'."""
    first_summary = 2 + comment_records
    # Layout: file record, comments, summary A, names A, data..., summary B, names B.
    data_start_word = (first_summary + 1) * 128 + 1
    addr = data_start_word
    for seg in segments:
        seg["begin"] = addr
        seg["end"] = addr + len(seg["words"]) - 1
        addr = seg["end"] + 1
    data_end_record = (addr - 2) // 128 + 1
    second_summary = data_end_record + 1
    free = (second_summary + 1) * 128 + 1
    groups = [segments[:25], segments[25:]]
    fr = bytearray(1024)
    fr[0:8] = b"DAF/SPK "
    fr[8:16] = struct.pack(endian + "2i", 2, 6)
    fr[16:76] = b"SYNTHETIC".ljust(60)
    fr[76:88] = struct.pack(endian + "3i", first_summary, second_summary, free)
    fr[88:96] = b"BIG-IEEE" if endian == ">" else b"LTL-IEEE"
    fr[699 : 699 + len(spk.FTPSTR)] = spk.FTPSTR
    total_records = second_summary + 1
    out = bytearray(total_records * 1024)
    out[0:1024] = fr
    for seg in segments:
        raw = struct.pack(f"{endian}{len(seg['words'])}d", *seg["words"])
        out[(seg["begin"] - 1) * 8 : seg["end"] * 8] = raw

    def summary_record(items, nxt, prv):
        rec = bytearray(1024)
        rec[0:24] = struct.pack(endian + "3d", nxt, prv, len(items))
        for k, s in enumerate(items):
            off = 24 + 40 * k
            rec[off : off + 16] = struct.pack(endian + "2d", s["et0"], s["et1"])
            rec[off + 16 : off + 40] = struct.pack(endian + "6i", s["target"], s["center"], s["frame"], s["type"], s["begin"], s["end"])
        return bytes(rec)

    out[(first_summary - 1) * 1024 : first_summary * 1024] = summary_record(groups[0], second_summary, 0)
    out[(second_summary - 1) * 1024 : second_summary * 1024] = summary_record(groups[1], 0, first_summary)
    return bytes(out)


def expect_error(func, *args) -> None:
    try:
        func(*args)
    except spk.SPKError:
        return
    raise AssertionError(f"expected SPKError from {func.__name__}")


def main() -> None:
    rng = random.Random(20261130)
    for n in (1, 99, 100, 101, 199, 200, 1234, 10000):
        assert spk.type1_record_count(72 * n + n // 100 + 1) == n
    expect_error(spk.type1_record_count, 72 * 150 + 1)

    for endian in (">", "<"):
        segments, truth = [], {}
        t0 = 5.0e8
        sizes = [1, 99, 100, 101, 250, 7, 3, 64, 120, 33] * 3
        for i, n in enumerate(sizes):
            if i % 3 == 2:  # a non-Juno, non-type-1 segment (Chebyshev-like filler)
                words = [rng.uniform(-1, 1) for _ in range(40)]
                segments.append({"words": words, "target": 599, "center": 5, "frame": 1, "type": 2, "et0": t0, "et1": t0 + 10})
                continue
            words, records, epochs = type1_segment(rng, n, t0)
            seg = {"words": words, "target": -61, "center": 5 if i % 2 else 10, "frame": 1, "type": 1,
                   "et0": t0, "et1": epochs[-1] - (0.0 if n == 1 else 1.0)}
            truth[i] = struct.pack(f"<{71 * n}d", *[w for r in records for w in r])
            segments.append(seg)
            t0 = epochs[-1]
        blob = build_daf(endian, segments)
        get = lambda k: blob[(k - 1) * 1024 : k * 1024]  # noqa: E731
        fr = spk.parse_file_record(get(1))
        assert fr["endian"] == endian
        summaries = spk.walk_summaries(fr, get)
        assert len(summaries) == len(segments) == 30
        assert len({s["summary_record"] for s in summaries}) == 2
        for s, seg in zip(summaries, segments):
            assert (s["begin"], s["end"], s["target"], s["type"]) == (seg["begin"], seg["end"], seg["target"], seg["type"])
        for i, s in enumerate(summaries):
            if i not in truth:
                continue
            raw = blob[(s["begin"] - 1) * 8 : s["end"] * 8]
            result = spk.split_type1(raw, endian, s["et_begin"], s["et_end"], f"synthetic {i}")
            assert result["mda_le"] == truth[i], f"MDA mismatch segment {i} endian {endian}"
            assert result["tl_equals_epoch"] == result["n"] == result["g_padding_consistent"] == result["dt_tail_zero_consistent"]
        # Corruptions.
        bad = bytearray(blob)
        k = fr["bward"]
        bad[(k - 1) * 1024 + 8 : (k - 1) * 1024 + 16] = struct.pack(endian + "d", 3.0)  # wrong PREV
        expect_error(spk.walk_summaries, fr, lambda r: bytes(bad[(r - 1) * 1024 : r * 1024]))
        fr_bad = dict(fr, bward=fr["fward"])  # chain longer than BWARD says
        expect_error(spk.walk_summaries, fr_bad, get)
        bad_fr = bytearray(get(1))
        bad_fr[699:705] = b"XXXXXX"
        expect_error(spk.parse_file_record, bytes(bad_fr))
        s = summaries[3]
        raw = bytearray(blob[(s["begin"] - 1) * 8 : s["end"] * 8])
        n = spk.type1_record_count(len(raw) // 8)
        expect_error(spk.split_type1, bytes(raw[:-8]), endian, s["et_begin"], s["et_end"])
        def poke(word_index: int, value: float) -> bytes:
            r2 = bytearray(raw)
            r2[word_index * 8 : word_index * 8 + 8] = struct.pack(endian + "d", value)
            return bytes(r2)
        expect_error(spk.split_type1, poke(72 * n, 0.0), endian, s["et_begin"], s["et_end"])  # directory
        expect_error(spk.split_type1, poke(71 * n + 1, 0.0), endian, s["et_begin"], s["et_end"])  # epochs order
        expect_error(spk.split_type1, poke(67, 17.0), endian, s["et_begin"], s["et_end"])  # KQMAX1
        expect_error(spk.split_type1, poke(68, 0.5), endian, s["et_begin"], s["et_end"])  # KQ
        expect_error(spk.split_type1, poke(5, float("nan")), endian, s["et_begin"], s["et_end"])  # non-finite
        inside = bytearray(raw)
        for w in (16, 18, 20):
            inside[w * 8 : w * 8 + 8] = struct.pack(endian + "d", 1000.0)
        expect_error(spk.split_type1, bytes(inside), endian, s["et_begin"], s["et_end"])  # REFPOS inside Jupiter
        expect_error(spk.split_type1, bytes(raw), endian, s["et_begin"], 1e12)  # coverage
    print("selftest ok: DAF summary chain walk and SPK type-1 MDA splitter")


if __name__ == "__main__":
    main()
