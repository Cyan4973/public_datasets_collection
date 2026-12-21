"""Synthetic self-test of adastra_pq.py / adastra_power.py (no network, no downloaded data).

Builds a tiny parquet file with the Adastra shapes: OPTIONAL BYTE_ARRAY partition, OPTIONAL
INT64 num_nodes_alloc, OPTIONAL DOUBLE job_id (max def 1) and an OPTIONAL LIST of OPTIONAL
DOUBLE node_power_consumption (max rep 1, max def 3). Every chunk is ZSTD with a PLAIN
dictionary page followed by RLE_DICTIONARY data pages whose levels and indices use bit-packed,
RLE and mixed runs, PLAIN fallback pages, DATA_PAGE v1 and v2. Checks that

  * the reader returns bit-exactly the original doubles / int64 / strings and list boundaries,
  * the job selection keeps exactly the genoa single-node jobs with >= MIN_STEPS finite,
    positive, non-constant values and no null element, and counts every exclusion reason,
  * little-endian float64 output equals struct.pack('<Nd') of the source values,
  * a corrupted chunk is rejected.

Exits non-zero on any failure.
"""

from __future__ import annotations

import random
import struct
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adastra_pq as pq  # noqa: E402
import adastra_power as ap  # noqa: E402
from compression import zstd  # noqa: E402

I32, I64, BIN, LIST, STRUCT, TRUE, FALSE = 5, 6, 8, 9, 12, 1, 2


def uvarint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n: int) -> bytes:
    return uvarint((n << 1) ^ (n >> 63))


def enc_value(t, v) -> bytes:
    if t in (I32, I64):
        return zz(v)
    if t == BIN:
        return uvarint(len(v)) + v
    if t == STRUCT:
        return enc_struct(v)
    if t == LIST:
        et, items = v
        n = len(items)
        head = bytes([(n << 4) | et]) if n < 15 else bytes([0xF0 | et]) + uvarint(n)
        return head + b"".join(enc_value(et, x) for x in items)
    raise AssertionError(t)


def enc_struct(fields) -> bytes:
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        if t == "bool":
            t, v = (TRUE if v else FALSE), None
        delta = fid - last
        assert 0 < delta < 16
        out.append((delta << 4) | t)
        if v is not None:
            out += enc_value(t, v)
        last = fid
    out.append(0)
    return bytes(out)


def rle_hybrid(vals, bw, mode) -> bytes:
    """'rle': runs of equal values; 'bp': one bit-packed run; 'mix': bp then rle halves."""
    if mode == "mix":
        h = (len(vals) // 2) // 8 * 8
        return rle_hybrid(vals[:h], bw, "bp") + rle_hybrid(vals[h:], bw, "rle") if h else rle_hybrid(vals, bw, "rle")
    out = bytearray()
    if mode == "rle":
        i = 0
        while i < len(vals):
            j = i
            while j < len(vals) and vals[j] == vals[i]:
                j += 1
            out += uvarint((j - i) << 1) + vals[i].to_bytes((bw + 7) // 8, "little")
            i = j
        return bytes(out)
    padded = list(vals) + [0] * (-len(vals) % 8)
    out += uvarint(((len(padded) // 8) << 1) | 1)
    for g in range(0, len(padded), 8):
        acc = 0
        for k, x in enumerate(padded[g : g + 8]):
            acc |= x << (k * bw)
        out += acc.to_bytes(bw, "little")
    return bytes(out)


def plain(ptype, vals) -> bytes:
    if ptype == pq.DOUBLE:
        return struct.pack(f"<{len(vals)}d", *vals)
    if ptype == pq.INT64:
        return struct.pack(f"<{len(vals)}q", *vals)
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def key(ptype, v):
    return struct.pack("<d", v) if ptype == pq.DOUBLE else v  # NaN-safe identity for doubles


def levels_for(rows):
    """rows: list of lists (None = null list, None element = null element) -> reps, defs, leaves."""
    reps, defs, leaves = [], [], []
    for row in rows:
        if row is None:
            reps.append(0); defs.append(0)
            continue
        if not row:
            reps.append(0); defs.append(1)
            continue
        for k, v in enumerate(row):
            reps.append(0 if k == 0 else 1)
            if v is None:
                defs.append(2)
            else:
                defs.append(3)
                leaves.append(v)
    return reps, defs, leaves


def page_v1(n, enc, levels_blob, values_blob):
    body = levels_blob + values_blob
    comp = zstd.compress(body)
    hdr = [(1, I32, n), (2, I32, enc), (3, I32, 3), (4, I32, 3)]
    return enc_struct([(1, I32, 0), (2, I32, len(body)), (3, I32, len(comp)), (5, STRUCT, hdr)]) + comp


def page_v2(n, nulls, nrows, enc, rep_blob, def_blob, values_blob):
    comp = zstd.compress(values_blob)
    hdr = [(1, I32, n), (2, I32, nulls), (3, I32, nrows), (4, I32, enc), (5, I32, len(def_blob)),
           (6, I32, len(rep_blob)), (7, "bool", True)]
    unc = len(rep_blob) + len(def_blob) + len(values_blob)
    tot = len(rep_blob) + len(def_blob) + len(comp)
    return enc_struct([(1, I32, 3), (2, I32, unc), (3, I32, tot), (8, STRUCT, hdr)]) + rep_blob + def_blob + comp


def build_chunk(rows, ptype, is_list):
    """Dictionary page, v1 dict (bp), v1 dict (rle), v1 plain, v2 dict (mix), v2 plain pages."""
    if is_list:
        all_leaves = levels_for(rows)[2]
    else:
        all_leaves = [v for v in rows if v is not None]
    dictionary, pos = [], {}
    for v in all_leaves:
        k = key(ptype, v)
        if k not in pos:
            pos[k] = len(dictionary)
            dictionary.append(v)
    bw = max(1, (len(dictionary) - 1).bit_length())
    dbody = plain(ptype, dictionary)
    dcomp = zstd.compress(dbody)
    chunk = enc_struct([(1, I32, 2), (2, I32, len(dbody)), (3, I32, len(dcomp)),
                        (7, STRUCT, [(1, I32, len(dictionary)), (2, I32, 0)])]) + dcomp
    n = len(rows)
    cuts = [0, n // 5, 2 * n // 5, 3 * n // 5, 4 * n // 5, n]
    kinds = [("v1", 8, "bp"), ("v1", 8, "rle"), ("v1", 0, None), ("v2", 8, "mix"), ("v2", 0, None)]
    nlevels = 0
    max_rep, max_def = (1, 3) if is_list else (0, 1)
    for (kind, enc, mode), lo, hi in zip(kinds, cuts, cuts[1:]):
        part = rows[lo:hi]
        if is_list:
            reps, defs, leaves = levels_for(part)
        else:
            reps = []
            defs = [0 if v is None else 1 for v in part]
            leaves = [v for v in part if v is not None]
        nl = len(defs)
        nlevels += nl
        rep_blob = rle_hybrid(reps, max_rep.bit_length(), mode or "bp") if max_rep else b""
        def_blob = rle_hybrid(defs, max_def.bit_length(), "rle" if mode != "bp" else "bp")
        if enc == 0:
            vals = plain(ptype, leaves)
        else:
            vals = bytes([bw]) + rle_hybrid([pos[key(ptype, v)] for v in leaves], bw, mode)
        if kind == "v1":
            lv = b""
            if max_rep:
                lv += struct.pack("<I", len(rep_blob)) + rep_blob
            lv += struct.pack("<I", len(def_blob)) + def_blob
            chunk += page_v1(nl, enc, lv, vals)
        else:
            chunk += page_v2(nl, nl - len(leaves), len(part), enc, rep_blob, def_blob, vals)
    return chunk, nlevels


COLS = [  # (path parts, ptype, is_list, schema elements)
    (["partition"], pq.BYTE_ARRAY, False),
    (["num_nodes_alloc"], pq.INT64, False),
    (["job_id"], pq.DOUBLE, False),
    (["node_power_consumption", "list", "element"], pq.DOUBLE, True),
]


def make_file(table):
    body = bytearray(b"PAR1")
    metas = []
    for path, ptype, is_list in COLS:
        rows = table[path[0]]
        ch, nl = build_chunk(rows, ptype, is_list)
        start = len(body)
        body += ch
        md_ = [(1, I32, ptype), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [p.encode() for p in path])),
               (4, I32, 6), (5, I64, nl), (6, I64, len(ch) * 3), (7, I64, len(ch)), (9, I64, start + 1),
               (11, I64, start)]
        metas.append([(2, I64, start), (3, STRUCT, md_)])
    n = len(table["partition"])
    schema = [
        [(4, BIN, b"schema"), (5, I32, 4)],
        [(1, I32, pq.BYTE_ARRAY), (3, I32, 1), (4, BIN, b"partition")],
        [(1, I32, pq.INT64), (3, I32, 1), (4, BIN, b"num_nodes_alloc")],
        [(1, I32, pq.DOUBLE), (3, I32, 1), (4, BIN, b"job_id")],
        [(3, I32, 1), (4, BIN, b"node_power_consumption"), (5, I32, 1), (6, I32, 3)],
        [(3, I32, 2), (4, BIN, b"list"), (5, I32, 1)],
        [(1, I32, pq.DOUBLE), (3, I32, 1), (4, BIN, b"element")],
    ]
    rg = [(1, LIST, (STRUCT, metas)), (2, I64, len(body)), (3, I64, n)]
    meta = enc_struct([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, n), (4, LIST, (STRUCT, [rg]))])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body)


def run_selection(blob, tmp):
    ml = pq.footer_length(blob[-8:])
    meta = pq.parse_footer(blob[-8 - ml :])
    leaves = pq.leaf_levels(meta)
    rgs = pq.row_groups(meta)
    for path, (pt, mr, md) in ap.EXPECT.items():
        el, r, d = leaves[path]
        assert (el.get(1), r, d) == (pt, mr, md), path
    for path in ap.EXPECT:
        c = rgs[0]["columns"][path]
        ap.chunk_file(tmp, 0, path).write_bytes(blob[c["start"] : c["start"] + c["compressed"]])
    reasons: Counter = Counter()
    pages: dict = {}
    kept = list(ap.select_row_group(tmp, leaves, rgs, 0, reasons, pages))
    return kept, reasons, pages


def main() -> int:
    rng = random.Random(20261221)
    lattice = [round(rng.uniform(150, 1400), 6) + rng.random() * 1e-7 for _ in range(400)]

    def trace(n):
        out, cur = [], rng.choice(lattice)
        for _ in range(n):
            r = rng.random()
            if r < 0.2:
                pass  # exact repeat
            elif r < 0.6:
                cur = rng.choice(lattice)
            else:
                cur = rng.uniform(150.0, 1450.0)
            out.append(cur)
        return out

    L = ap.MIN_STEPS
    spec = []  # (partition, nodes, list, expected reason)
    for _ in range(6):
        spec.append((b"genoa", 1, trace(rng.randrange(L, L + 300)), "kept"))
    spec.append((b"genoa", 1, trace(L), "kept"))
    spec.append((b"genoa", 1, trace(L - 1), "excluded_short_lt_min_steps"))
    spec.append((b"genoa", 1, trace(37), "excluded_short_lt_min_steps"))
    spec.append((b"genoa", 1, None, "excluded_null_list"))
    spec.append((b"genoa", 1, [], "excluded_empty_list"))
    t = trace(L + 5); t[17] = None
    spec.append((b"genoa", 1, t, "excluded_null_element"))
    t = trace(L + 5); t[3] = 0.0
    spec.append((b"genoa", 1, t, "excluded_implausible_value"))
    t = trace(L + 5); t[-1] = float("nan")
    spec.append((b"genoa", 1, t, "excluded_implausible_value"))
    t = trace(L + 5); t[100] = 6000.0
    spec.append((b"genoa", 1, t, "excluded_implausible_value"))
    spec.append((b"genoa", 1, [512.25] * (L + 3), "excluded_constant"))
    spec.append((b"genoa", 4, trace(L + 50), "skip_multi_or_null_nodes"))
    spec.append((b"genoa", None, trace(L + 50), "skip_multi_or_null_nodes"))
    spec.append((b"mi250", 1, trace(L + 50), None))
    spec.append((b"mi250", 2, trace(30), None))
    for _ in range(4):
        spec.append((b"genoa", 1, trace(L + rng.randrange(0, 2000)), "kept"))
    rng.shuffle(spec)
    table = {
        "partition": [s[0] for s in spec],
        "num_nodes_alloc": [s[1] for s in spec],
        "job_id": [float(4593492 + 7 * k) for k in range(len(spec))],
        "node_power_consumption": [s[2] for s in spec],
    }
    blob = make_file(table)
    ok = True
    with tempfile.TemporaryDirectory(prefix="adastra_selftest_") as tmp:
        kept, reasons, pages = run_selection(blob, tmp)
        exp_kept = [(k, int(table["job_id"][k]), s[2]) for k, s in enumerate(spec) if s[3] == "kept"]
        if [(k, j) for k, j, _ in kept] != [(k, j) for k, j, _ in exp_kept]:
            print("selftest FAIL: kept job set differs", file=sys.stderr)
            return 1
        for (_, _, seg), (_, _, src) in zip(kept, exp_kept):
            if seg.tobytes() != struct.pack(f"<{len(src)}d", *src):
                print("selftest FAIL: float64 output is not bit-exact", file=sys.stderr)
                return 1
        exp = Counter(s[3] for s in spec if s[3] is not None)
        exp["genoa_single_node_rows"] = sum(1 for s in spec if s[0] == b"genoa" and s[1] == 1)
        if reasons != exp:
            print(f"selftest FAIL: reasons {dict(reasons)} != {dict(exp)}", file=sys.stderr)
            return 1
        # power chunk: dictionary, v1 dict (bp), v1 dict (rle), v1 plain, v2 dict (mix), v2 plain
        for k, n in (("dictionary", 1), ("v1_dict", 2), ("v1_plain", 1), ("v2_dict", 1), ("v2_plain", 1)):
            if pages.get(k) != n:
                print(f"selftest FAIL: page kinds {pages}", file=sys.stderr)
                return 1
        # plain column decode of selectors, bit-exact
        ml = pq.footer_length(blob[-8:])
        meta = pq.parse_footer(blob[-8 - ml :])
        leaves, rgs = pq.leaf_levels(meta), pq.row_groups(meta)
        for name in ("partition", "num_nodes_alloc", "job_id"):
            got = ap.read_col(tmp, leaves, rgs, 0, name)[0]
            if list(got) != table[name]:
                print(f"selftest FAIL: column {name} differs", file=sys.stderr)
                return 1
        # damaged page header / truncated chunk must be rejected (zstd frames written by
        # parquet-cpp carry no content checksum, so integrity of the bytes themselves rests on
        # download.sh: exact 206 ranges of the pinned LFS object plus the pinned footer sha256)
        c = rgs[0]["columns"][ap.POWER_COL]
        good = blob[c["start"] : c["start"] + c["compressed"]]
        bad_hdr = bytearray(good)
        bad_hdr[1] ^= 0x5A
        for label, bad in (("damaged page header", bytes(bad_hdr)), ("truncated chunk", good[:-1])):
            ap.chunk_file(tmp, 0, ap.POWER_COL).write_bytes(bad)
            try:
                list(ap.select_row_group(tmp, leaves, rgs, 0, Counter()))
                print(f"selftest FAIL: {label} was accepted", file=sys.stderr)
                ok = False
            except (pq.ParquetError, ap.CheckError):
                pass
    # split_lists must reject a continuation of a null list
    try:
        pq.split_lists([0, 1], [0, 3], 3)
        print("selftest FAIL: malformed levels accepted", file=sys.stderr)
        ok = False
    except pq.ParquetError:
        pass
    if not ok:
        return 1
    print(f"selftest_adastra_pq=ok rows={len(spec)} kept={len(kept)} "
          f"values={sum(len(s) for _, _, s in kept)} pages={pages}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
