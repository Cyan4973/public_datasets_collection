"""Synthetic self-test for otpq.py and otvariant.decode_span (no data needed).

Builds column chunks for the nested layout used by the Open Targets variant
index (optional list > repeated list > optional struct > optional leaf, i.e.
max_def 4 / max_rep 1) with a tiny Thrift compact writer and an RLE/bit-packed
hybrid encoder, covering: null lists, empty lists, null structs, null leaves,
RLE and bit-packed level runs, PLAIN and dictionary (BYTE_ARRAY and DOUBLE)
pages, ZSTD and uncompressed codecs, multi-page chunks, and the
population-label pairing / rejection logic of otvariant.decode_span.
"""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import otpq  # noqa: E402
import otvariant as ov  # noqa: E402

from compression import zstd  # noqa: E402


# ------------------------------------------------------------ encoders -----


def uvarint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n):
    return uvarint((n << 1) ^ (n >> 63))


def t_struct(fields):
    """fields: list of (fid, kind, value); kind in i32|struct|bool."""
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        if kind == "bool":
            t = 1 if val else 2
        else:
            t = {"i32": 5, "struct": 12}[kind]
        delta = fid - last
        assert 0 < delta <= 15
        out.append((delta << 4) | t)
        if kind == "i32":
            out += zz(val)
        elif kind == "struct":
            out += val
        last = fid
    out.append(0)
    return bytes(out)


def rle_hybrid(vals, bw, mode):
    """Encode ints with RLE runs ("rle"), bit-packed groups ("bp") or a mix."""
    out = bytearray()
    i = 0
    n = len(vals)
    bytew = (bw + 7) // 8
    while i < n:
        use_rle = mode == "rle" or (mode == "mix" and (i // 8) % 2 == 0)
        if use_rle:
            j = i
            while j < n and vals[j] == vals[i]:
                j += 1
            out += uvarint((j - i) << 1)
            out += vals[i].to_bytes(bytew, "little") if bytew else b""
            i = j
        else:
            grp = vals[i : i + 8]
            i += len(grp)
            grp = grp + [0] * (8 - len(grp))
            out += uvarint((1 << 1) | 1)
            acc = 0
            for k, v in enumerate(grp):
                acc |= v << (k * bw)
            out += acc.to_bytes(bw, "little")
    return bytes(out)


def levels_block(vals, bw, mode):
    body = rle_hybrid(vals, bw, mode)
    return struct.pack("<I", len(body)) + body


def plain_ba(items):
    return b"".join(struct.pack("<I", len(x)) + x for x in items)


def compress(codec, raw):
    if codec == 0:
        return raw
    return zstd.compress(raw)


def data_page_v1(reps, defs, value_bytes, enc, codec, mode):
    raw = levels_block(reps, 1, mode) + levels_block(defs, 3, mode) + value_bytes
    comp = compress(codec, raw)
    dph = t_struct([(1, "i32", len(defs)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])
    ph = t_struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(comp)), (5, "struct", dph)])
    return ph + comp


def dict_page(dict_bytes, count, codec):
    comp = compress(codec, dict_bytes)
    dh = t_struct([(1, "i32", count), (2, "i32", 0)])
    ph = t_struct([(1, "i32", 2), (2, "i32", len(dict_bytes)), (3, "i32", len(comp)), (7, "struct", dh)])
    return ph + comp


# ------------------------------------------------------------ fixtures -----


def make_rows(rng, n_rows):
    """Rows of [(label, af | None) | None] | None, with the 10 populations."""
    rows = []
    for r in range(n_rows):
        x = rng.random()
        if r == 0:
            rows.append([(p, rng.choice([0.0, 1.0, rng.random()])) for p in ov.POPULATIONS])
        elif x < 0.05:
            rows.append(None)
        elif x < 0.12:
            rows.append([])
        else:
            pops = list(ov.POPULATIONS)
            rng.shuffle(pops)
            row = []
            for p in pops:
                y = rng.random()
                if y < 0.03:
                    row.append(None)  # null struct (no label, no value)
                elif y < 0.08:
                    row.append((p, None))
                else:
                    row.append((p, rng.choice([0.0, 0.0, 1.0, 1 / 912, 3 / 294, rng.random()])))
            rows.append(row)
    return rows


def shred(rows):
    reps, pdef, adef, labels, vals = [], [], [], [], []
    for row in rows:
        if row is None:
            reps.append(0); pdef.append(0); adef.append(0)
            continue
        if not row:
            reps.append(0); pdef.append(1); adef.append(1)
            continue
        for k, el in enumerate(row):
            reps.append(0 if k == 0 else 1)
            if el is None:
                pdef.append(2); adef.append(2)
                continue
            pdef.append(4); labels.append(el[0].encode())
            if el[1] is None:
                adef.append(3)
            else:
                adef.append(4); vals.append(el[1])
    return reps, pdef, adef, labels, vals


def build_chunk(base, reps, defs, present_values, kind, codec, pages, mode):
    """Return (chunk_bytes, col dict). kind: pop_dict | pop_plain | af_plain | af_dict."""
    n = len(defs)
    bounds = [round(i * n / pages) for i in range(pages + 1)]
    # never split a record between pages (rep level 0 must start each page)
    bounds = sorted({b for b in bounds if b == n or b == 0 or reps[b] == 0} | {0, n})
    out = bytearray()
    vi = 0
    dictionary = None
    enc_ids = []
    if kind in ("pop_dict", "af_dict"):
        uniq = sorted(set(present_values))
        dictionary = {v: i for i, v in enumerate(uniq)}
        dbytes = plain_ba(uniq) if kind == "pop_dict" else struct.pack(f"<{len(uniq)}d", *uniq)
        out += dict_page(dbytes, len(uniq), codec)
    for a, b in zip(bounds, bounds[1:]):
        present = sum(1 for d in defs[a:b] if d == 4)
        chunk_vals = present_values[vi : vi + present]
        vi += present
        if kind == "pop_plain":
            vb, enc = plain_ba(chunk_vals), 0
        elif kind == "af_plain":
            vb, enc = struct.pack(f"<{len(chunk_vals)}d", *chunk_vals), 0
        else:
            idx = [dictionary[v] for v in chunk_vals]
            bw = max(1, max(idx, default=0).bit_length())
            vb, enc = bytes([bw]) + rle_hybrid(idx, bw, mode), 8
        out += data_page_v1(reps[a:b], defs[a:b], vb, enc, codec, mode)
        enc_ids.append(enc)
    col = {"path": "", "type": 6 if kind.startswith("pop") else 5, "codec": codec, "num_values": n,
           "compressed": len(out), "data_page_offset": base, "dictionary_page_offset": None, "statistics": {}}
    if dictionary is not None:
        col["dictionary_page_offset"] = base
    return bytes(out), col


def leaf(ptype):
    return {"type": ptype, "max_def": 4, "max_rep": 1, "reps": [1, 2, 1, 1]}


def check(cond, msg):
    if not cond:
        raise SystemExit(f"SELFTEST FAILED: {msg}")


def run_case(seed, n_rows, codec, pages, mode, pop_kind, af_kind):
    rng = random.Random(seed)
    rows = make_rows(rng, n_rows)
    reps, pdef, adef, labels, vals = shred(rows)
    base = 1000 + seed
    pop_bytes, pop_col = build_chunk(base, reps, pdef, labels, pop_kind, codec, pages, mode)
    gap = b"\xee" * 17  # inline column metadata between chunks, never parsed
    af_base = base + len(pop_bytes) + len(gap)
    af_bytes, af_col = build_chunk(af_base, reps, adef, vals, af_kind, codec, pages, mode)
    span = pop_bytes + gap + af_bytes
    fh = otpq.RangeFile(span, base)

    r, d, got_labels = otpq.read_column(fh, pop_col, leaf(6))
    check(list(r) == reps and list(d) == pdef and got_labels == labels, f"pop levels/labels seed={seed}")
    r, d, raw = otpq.read_column(fh, af_col, leaf(5))
    check(list(r) == reps and list(d) == adef, f"af levels seed={seed}")
    check(raw == struct.pack(f"<{len(vals)}d", *vals), f"af values seed={seed}")
    otpq.walk_pages(fh, pop_col)
    otpq.walk_pages(fh, af_col)

    # end-to-end population split through otvariant.decode_span
    expect = {p: bytearray() for p in ov.POPULATIONS}
    for row in rows:
        for el in row or []:
            if el is not None and el[1] is not None:
                expect[el[0]] += struct.pack("<d", el[1])
    af_col["statistics"] = {5: struct.pack("<d", max(vals)), 6: struct.pack("<d", min(vals))}
    part = {"part": f"synthetic-{seed}", "pop_start": base, "pop_len": len(pop_bytes), "af_start": af_base,
            "af_len": len(af_bytes), "list_entries": len(labels), "rows": n_rows}
    info = {"pop": pop_col, "af": af_col, "leaves": {ov.POP_PATH: leaf(6), ov.AF_PATH: leaf(5)}}
    dec = ov.decode_span(span, part, info)
    for p in ov.POPULATIONS:
        check(dec["per"][p] == expect[p], f"population split {p} seed={seed}")
    check(dec["n_values"] == len(vals), "value count")
    return span, part, info, rows


def expect_failure(fn, what):
    try:
        fn()
    except (ov.RecipeError, otpq.ParquetError):
        return
    raise SystemExit(f"SELFTEST FAILED: {what} was not rejected")


def main():
    cases = 0
    for seed, (codec, pages, mode, pk, ak) in enumerate([
        (6, 1, "mix", "pop_plain", "af_plain"),
        (6, 3, "rle", "pop_dict", "af_plain"),
        (6, 4, "bp", "pop_dict", "af_dict"),
        (0, 2, "mix", "pop_plain", "af_dict"),
        (0, 1, "bp", "pop_dict", "af_plain"),
    ]):
        run_case(seed, 400 + 37 * seed, codec, pages, mode, pk, ak)
        cases += 1

    # rejection: an unknown population label
    rng = random.Random(99)
    rows = make_rows(rng, 50)
    rows[3] = [("all", 0.5)] + [(p, 0.1) for p in ov.POPULATIONS[1:]]
    reps, pdef, adef, labels, vals = shred(rows)
    pb, pc = build_chunk(10, reps, pdef, labels, "pop_plain", 6, 1, "mix")
    ab, ac = build_chunk(10 + len(pb), reps, adef, vals, "af_plain", 6, 1, "mix")
    part = {"part": "bad-label", "pop_start": 10, "pop_len": len(pb), "af_start": 10 + len(pb), "af_len": len(ab),
            "list_entries": len(labels), "rows": 50}
    info = {"pop": pc, "af": ac, "leaves": {ov.POP_PATH: leaf(6), ov.AF_PATH: leaf(5)}}
    expect_failure(lambda: ov.decode_span(pb + ab, part, info), "unknown label 'all'")

    # rejection: value outside [0, 1]
    rows = make_rows(random.Random(7), 50)
    rows[0][0] = (rows[0][0][0], 1.5)
    reps, pdef, adef, labels, vals = shred(rows)
    pb, pc = build_chunk(10, reps, pdef, labels, "pop_plain", 6, 1, "mix")
    ab, ac = build_chunk(10 + len(pb), reps, adef, vals, "af_plain", 6, 1, "mix")
    part.update({"part": "bad-range", "pop_len": len(pb), "af_start": 10 + len(pb), "af_len": len(ab),
                 "list_entries": len(labels)})
    info = {"pop": pc, "af": ac, "leaves": {ov.POP_PATH: leaf(6), ov.AF_PATH: leaf(5)}}
    expect_failure(lambda: ov.decode_span(pb + ab, part, info), "allele frequency 1.5")

    # rejection: truncated / corrupted chunk
    span, part, info, _ = run_case(42, 300, 6, 2, "mix", "pop_plain", "af_plain")
    bad = bytearray(span)
    bad[-5] ^= 0xFF
    expect_failure(lambda: ov.decode_span(bytes(bad), part, info), "corrupted zstd payload")
    expect_failure(lambda: ov.decode_span(span[:-1], part, info), "truncated span")
    print(f"selftest_otpq: ok ({cases} round-trip cases + 4 rejection cases)")


if __name__ == "__main__":
    main()
