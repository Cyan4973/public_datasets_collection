"""Synthetic self-test of the pieces this recipe adds on top of xatu_pq.py (no network).

1. OPTIONAL BYTE_ARRAY column chunk (the nullable `error` column): a PLAIN dictionary page,
   DATA_PAGE v1 with RLE definition levels and dictionary indices (bit-packed and RLE runs),
   an all-null v1 page, a v1 PLAIN page, and a DATA_PAGE v2 page with uncompressed level
   section, all ZSTD. read_optional_chunk must return the exact None/bytes sequence.
2. REQUIRED FLBA(5) DECIMAL column (latency_milliseconds) decoded with xatu_pq.read_chunk,
   then converted by both the build path (int.from_bytes big-endian signed) and the verify
   path (sign-extended '>q'), including 0, 1, 2^32-1 and a negative value.
3. A corrupted chunk must be rejected.

The Thrift / page writers are imported from the accepted recipe's own self-test
(datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/selftest_xatu_pq.py).
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import xatu_status as xs  # noqa: E402  (also puts the shared xatu_pq directory on sys.path)
import selftest_xatu_pq as w  # noqa: E402
from compression import zstd  # noqa: E402

pq = xs.pq


def v1_optional(levels, enc, value_body):
    lv = w.rle_hybrid(levels, 1, "bp" if len(levels) % 3 else "rle")
    body = struct.pack("<I", len(lv)) + lv + value_body
    return w.page(0, body, 5, [(1, w.I32, len(levels)), (2, w.I32, enc), (3, w.I32, 3), (4, w.I32, 3)])


def v2_optional(levels, enc, value_body):
    lv = w.rle_hybrid(levels, 1, "rle")
    comp = zstd.compress(value_body)
    hdr = [(1, w.I32, len(levels)), (2, w.I32, len(levels) - sum(levels)), (3, w.I32, len(levels)),
           (4, w.I32, enc), (5, w.I32, len(lv)), (6, w.I32, 0), (7, "bool", True)]
    ph = w.enc_struct([(1, w.I32, 3), (2, w.I32, len(lv) + len(value_body)), (3, w.I32, len(lv) + len(comp)),
                       (8, w.STRUCT, hdr)])
    return ph + lv + comp


def main() -> int:
    rng = random.Random(20261216)
    msgs = [b"read status data from delegate: read request data *eth.Status: EOF",
            b"write mirrored status response to delegate: write success response code: stream reset",
            b"respond status to upstream: write success response code: i/o deadline exceeded"]
    n_parts = [300, 64, 200, 120, 317]
    parts = []
    for i, n in enumerate(n_parts):
        if i == 1:
            parts.append([None] * n)  # all-null page
        else:
            parts.append([rng.choice(msgs) if rng.random() < 0.08 else None for _ in range(n)])
    errors = [x for p in parts for x in p]
    dictionary = msgs
    pos = {m: i for i, m in enumerate(dictionary)}
    chunk = w.page(2, w.plain(pq.BYTE_ARRAY, dictionary), 7, [(1, w.I32, len(dictionary)), (2, w.I32, 0)])

    def dict_body(vals, mode):
        idx = [pos[v] for v in vals]
        return bytes([2]) + w.rle_hybrid(idx, 2, mode) if idx else bytes([2])

    for k, p in enumerate(parts):
        levels = [0 if v is None else 1 for v in p]
        present = [v for v in p if v is not None]
        if k in (0, 1):
            chunk += v1_optional(levels, 8, dict_body(present, "bp"))
        elif k == 2:
            chunk += v1_optional(levels, 8, dict_body(present, "rle"))
        elif k == 3:
            chunk += v1_optional(levels, 0, w.plain(pq.BYTE_ARRAY, present))
        else:
            chunk += v2_optional(levels, 8, dict_body(present, "bp"))
    n = len(errors)
    col = {"path": "error", "type": pq.BYTE_ARRAY, "codec": 6, "num_values": n, "compressed": len(chunk)}
    stats: dict = {}
    got = xs.read_optional_chunk(chunk, col, {1: pq.BYTE_ARRAY, 3: 1}, stats)
    if got != errors:
        print("selftest FAIL: optional error column decoded differently", file=sys.stderr)
        return 1
    for need in ("dictionary", "v1_dict", "v1_plain", "v2_dict"):
        if not stats.get(need):
            print(f"selftest FAIL: page kind {need} not exercised: {stats}", file=sys.stderr)
            return 1
    bad = bytearray(chunk)
    bad[-2] ^= 0xFF
    try:
        xs.read_optional_chunk(bytes(bad), col, {1: pq.BYTE_ARRAY, 3: 1})
    except Exception:
        pass
    else:
        print("selftest FAIL: corrupted optional chunk accepted", file=sys.stderr)
        return 1

    # FLBA(5) DECIMAL(10,3), big-endian two's complement unscaled microseconds
    lat = [0, 1, 999, 1000, 65535, 65536, 253_788, 5_000_000, 57_077_187, (1 << 32) - 1, -5]
    lat += [rng.randrange(0, 60_000_000) for _ in range(500)]
    flba = [v.to_bytes(5, "big", signed=True) for v in lat]
    lchunk = w.build_chunk(pq.FLBA, flba, rng)
    lcol = {"path": "latency_milliseconds", "type": pq.FLBA, "codec": 6, "num_values": len(flba),
            "compressed": len(lchunk)}
    raw = pq.read_chunk(lchunk, lcol, {1: pq.FLBA, 2: 5, 3: 0})
    if raw != flba or [xs.be_signed(b) for b in raw] != lat:
        print("selftest FAIL: FLBA(5) decimal round trip", file=sys.stderr)
        return 1
    # build vs verify conversion on the non-negative rows with a synthetic error mask
    mask = [None if i % 7 else b"x" for i in range(len(lat))]
    ok_rows = [(b, e) for b, e in zip(raw, mask) if xs.be_signed(b) >= 0]
    day = {"latency": [xs.be_signed(b) for b, _ in ok_rows], "error": [e for _, e in ok_rows]}
    kept_b, blob_b = xs.build_day(day)
    kept_v, blob_v = xs.verify_day({"raw_latency": [b for b, _ in ok_rows], "error": day["error"]})
    if kept_b != kept_v or blob_b != blob_v or len(blob_b) != 4 * len(kept_b):
        print("selftest FAIL: build and verify conversions disagree", file=sys.stderr)
        return 1
    if struct.unpack(f"<{len(kept_b)}I", blob_b) != tuple(kept_b) or (1 << 32) - 1 not in kept_b:
        print("selftest FAIL: uint32 packing", file=sys.stderr)
        return 1
    # sentry-name pattern
    for name, ok in ((b"xatu-cl-mimicry-sfo3-mainnet-001", True),
                     (b"ethpandaops/mainnet/xatu-cl-mimicry-syd1-mainnet-002", True),
                     (b"ethpandaops/mainnet/xatu-cl-mimicry-ams3-mainnet-001", False),
                     (b"ethpandaops/mainnet/xatu-tysm-syd1-mainnet-005-subnets-0-1", False)):
        if bool(xs.SENTRY_RE.match(name)) != ok:
            print(f"selftest FAIL: sentry pattern on {name!r}", file=sys.stderr)
            return 1
    print(f"selftest_status=ok optional_rows={n} nulls={errors.count(None)} pages={stats} flba_rows={len(flba)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
