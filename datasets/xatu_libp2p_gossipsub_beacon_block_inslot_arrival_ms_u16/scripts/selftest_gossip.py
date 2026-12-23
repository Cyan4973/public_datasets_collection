"""Synthetic self-test of xatu_gossip.py (no network, no downloaded data).

Writes a tiny parquet footer with the pinned 37-column layout (the four fetched columns typed
exactly as in the Xatu export: INT32 UINT_32 / Int(32, unsigned) and BYTE_ARRAY) plus ZSTD
column chunks produced by the shared selftest's page writer (dictionary, RLE_DICTIONARY v1/v2
and PLAIN v1/v2 pages). The day holds in-slot rows (including 0 and 11999 ms), past-slot rows
(huge diffs) and pre-slot rows whose UInt32 diff wrapped around (raw INT32 negative). Checks:

  * footer validation, chunk planning and load_day accept it
  * the build selection (select_inslot) and the verify path (verify_day) both return exactly
    the expected in-slot values in file order, and the uint16 bytes agree
  * an in-slot value of 12000, an in-slot negative (wrapped) value, a foreign client name,
    a decreasing slot and a slot outside the UTC day are each rejected
"""

from __future__ import annotations

import os
import random
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import xatu_gossip as xg  # noqa: E402

sys.path.insert(0, str(xg.XATU_PQ_DIR))
import selftest_xatu_pq as stq  # noqa: E402  (shared synthetic page writer)

pq = xg.pq

# --------------------------------------------- minimal thrift compact writer --
# (own writer because the logical-type IntType needs an i8 field)
BOOL, I8, I32, I64, BIN, LIST, STRUCT = "bool", 3, 5, 6, 8, 9, 12


def _val(t, v) -> bytes:
    if t == I8:
        return struct.pack("<b", v)
    if t in (I32, I64):
        return stq.zz(v)
    if t == BIN:
        return stq.uvarint(len(v)) + v
    if t == STRUCT:
        return st(v)
    if t == LIST:
        et, items = v
        n = len(items)
        head = bytes([(n << 4) | et]) if n < 15 else bytes([0xF0 | et]) + stq.uvarint(n)
        return head + b"".join(_val(et, x) for x in items)
    raise AssertionError(t)


def st(fields) -> bytes:
    out = bytearray()
    last = 0
    for fid, t, v in fields:
        delta = fid - last
        assert 0 < delta < 16
        if t == BOOL:
            out.append((delta << 4) | (1 if v else 2))
        else:
            out.append((delta << 4) | t)
            out += _val(t, v)
        last = fid
    out.append(0)
    return bytes(out)


def make_parquet(day, slot, wall, prop, names):
    n = len(slot)
    rng = random.Random(7)
    data = {"slot": (pq.INT32, slot), "wallclock_slot": (pq.INT32, wall),
            "propagation_slot_start_diff": (pq.INT32, prop), "meta_client_name": (pq.BYTE_ARRAY, names)}
    body = bytearray(b"PAR1")
    chunks = {}
    for name in xg.FETCH:
        ptype, vals = data[name]
        ch = stq.build_chunk(ptype, vals, rng)
        chunks[name] = (ptype, len(body), len(ch))
        body += ch
    schema = [[(4, BIN, b"schema"), (5, I32, len(xg.COLUMNS))]]
    for name in xg.COLUMNS:
        if name in xg.UINT32_COLS:
            schema.append([(1, I32, pq.INT32), (3, I32, 0), (4, BIN, name.encode()), (6, I32, 13),
                           (10, STRUCT, [(10, STRUCT, [(1, I8, 32), (2, BOOL, False)])])])
        else:
            schema.append([(1, I32, pq.BYTE_ARRAY), (3, I32, 0), (4, BIN, name.encode())])
    cc = []
    for name in xg.FETCH:
        ptype, start, length = chunks[name]
        md = [(1, I32, ptype), (2, LIST, (I32, [0, 3, 8])), (3, LIST, (BIN, [name.encode()])), (4, I32, 6),
              (5, I64, n), (6, I64, length * 3), (7, I64, length), (9, I64, start + 1), (11, I64, start)]
        if name == "slot":
            md.append((12, STRUCT, [(3, I64, 0), (5, BIN, struct.pack("<I", max(slot))),
                                    (6, BIN, struct.pack("<I", min(slot)))]))
        cc.append([(2, I64, start), (3, STRUCT, md)])
    rg = [(1, LIST, (STRUCT, cc)), (2, I64, len(body)), (3, I64, n)]
    meta = st([(1, I32, 2), (2, LIST, (STRUCT, schema)), (3, I64, n), (4, LIST, (STRUCT, [rg]))])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body)


def write_day(tmp: Path, blob: bytes, day: str):
    """Mimic download.sh: tail8 -> footer -> plan -> chunk files."""
    d = tmp / day
    d.mkdir(parents=True, exist_ok=True)
    ml = pq.footer_length(blob[-8:])
    footer = blob[-8 - ml:]
    (d / "footer.bin").write_bytes(footer)
    meta = pq.parse_footer(footer)
    nrows = meta[3]
    _, cols = xg.validate_footer(footer, day, len(blob), nrows)
    for name in xg.FETCH:
        c = cols[name]
        (d / f"{name}.bin").write_bytes(blob[c["start"]:c["start"] + c["compressed"]])
    return d, nrows


def expect_reject(label, fn):
    try:
        fn()
    except SystemExit as e:
        if not str(e).startswith("ERROR"):
            raise
        return
    print(f"selftest FAIL: {label} was accepted", file=sys.stderr)
    raise SystemExit(1)


def synth(day, rng):
    lo, hi = xg.day_slot_range(day)
    fleet = [b"xatu-cl-mimicry-sfo3-mainnet-001", b"ethpandaops/mainnet/xatu-cl-mimicry-sfo3-mainnet-002",
             b"xatu-cl-mimicry-syd1-mainnet-001", b"ethpandaops/mainnet/xatu-cl-mimicry-syd1-mainnet-002"]
    slot, wall, prop, names, want = [], [], [], [], []
    s = lo
    special = [0, 11999, 8, 4000]
    while s <= hi and len(slot) < 1500:
        for k, nm in enumerate(fleet):
            r = rng.random()
            if r < 0.08:  # past-slot re-delivery, diff up to millions of ms
                w = s + rng.randrange(1, 900)
                p = (w - s) * 12000 + rng.randrange(0, 12000)
            elif r < 0.11:  # pre-slot reception: UInt32 wrapped, raw INT32 negative
                w = s - 1
                p = -rng.randrange(1, 600)
            else:
                w = s
                p = special.pop() if special else rng.randrange(200, 11999)
                want.append(p)
            slot.append(s); wall.append(w); prop.append(p); names.append(nm)
        s += rng.choice([1, 1, 1, 2])
    return slot, wall, prop, names, want


def main() -> int:
    rng = random.Random(20261223)
    day = "2024-10-15"
    slot, wall, prop, names, want = synth(day, rng)
    assert 0 in want and 11999 in want and any(p < 0 for p in prop) and any(p >= 12000 for p in prop)
    with tempfile.TemporaryDirectory(prefix="selftest_gossip_") as td:
        tmp = Path(td)
        blob = make_parquet(day, slot, wall, prop, names)
        d, nrows = write_day(tmp, blob, day)
        loaded = xg.load_day(d, day, len(blob), nrows)
        assert loaded["slot"] == slot and loaded["wall"] == wall and loaded["prop"] == prop, "decode round trip"
        got = xg.select_inslot(loaded["slot"], loaded["wall"], loaded["prop"], day)
        vals, vblob = xg.verify_day(loaded["slot"], loaded["wall"], loaded["prop"])
        if got != want or vals != want or struct.pack(f"<{len(got)}H", *got) != vblob:
            print("selftest FAIL: in-slot selection differs", file=sys.stderr)
            return 1
        stats = xg.day_stats(loaded, got)
        assert stats["kept"] + stats["past_slot_rows_dropped"] + stats["pre_slot_rows_dropped"] == len(slot)

        def mutated(label, mut, mday=day):
            s2, w2, p2, n2 = list(slot), list(wall), list(prop), list(names)
            mut(s2, w2, p2, n2)
            b2 = make_parquet(mday, s2, w2, p2, n2)
            dd = tmp / label
            dd.mkdir()
            ml = pq.footer_length(b2[-8:])
            (dd / "footer.bin").write_bytes(b2[-8 - ml:])
            cols = pq.row_groups(pq.parse_footer(b2[-8 - ml:]))[0]["columns"]
            for name in xg.FETCH:
                c = cols[name]
                (dd / f"{name}.bin").write_bytes(b2[c["start"]:c["start"] + c["compressed"]])

            def run():
                ld = xg.load_day(dd, mday, len(b2), len(s2))
                xg.select_inslot(ld["slot"], ld["wall"], ld["prop"], mday)
            expect_reject(label, run)

        i_in = next(i for i in range(len(slot)) if slot[i] == wall[i])

        def m12000(s2, w2, p2, n2):
            p2[i_in] = 12000

        def mneg(s2, w2, p2, n2):
            p2[i_in] = -5

        def mname(s2, w2, p2, n2):
            n2[3] = b"xatu-cl-mimicry-ams3-mainnet-001"

        def morder(s2, w2, p2, n2):
            s2[10], s2[-10] = s2[-10], s2[10]
            w2[10], w2[-10] = s2[10], s2[-10]

        mutated("inslot_12000", m12000)
        mutated("inslot_negative", mneg)
        mutated("foreign_client", mname)
        mutated("decreasing_slot", morder)
        mutated("slot_outside_day", lambda *a: None, mday="2024-10-16")
        # verify path rejects an in-slot wrapped value on its own
        expect_reject("verify_day wrapped", lambda: xg.verify_day([5], [5], [-1]))
    print(f"selftest_gossip=ok rows={len(slot)} inslot={len(want)} past={stats['past_slot_rows_dropped']} "
          f"pre={stats['pre_slot_rows_dropped']} pages={loaded['pages']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
