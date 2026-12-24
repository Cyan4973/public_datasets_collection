#!/usr/bin/env python3
"""In-memory self-test on synthetic BARREL-USPC-shaped CDF v3 files.

Builds little-endian (IBMPC, encoding 6), row-major, uncompressed-container
CDFs with:

* ``Counts`` CDF_UINT1 [30], per-variable GZIP (CPR type 5), whose records
  span FOUR leaves reached through a VXRnext chain and a nested VXR
  (VXR1 -> [CVVR0, VXRn -> [VVR1 (uncompressed, mixed in), CVVR2]],
  VXR2 -> [CVVR3]), with FILLVAL 255 / VALIDMIN 0 / VALIDMAX 100 /
  DEPEND_0 / DEPEND_1 / UNITS;
* ``EPOCH`` CDF_TIME_TT2000 over two raw VVRs, FILLVAL int64 min;
* ``energy`` CDF_UINT2 [30] (one CVVR), ``channel`` and ``HalfAccumTime``
  (non-record-varying);
* the global attributes barrel_uspc.py pins.

The valid file carries records for each drop reason (Counts 255, Counts 120,
both -> counts_fill, EPOCH fill + 255 -> epoch_fill). Checks byte-exact uint8
output on both paths (barrel_uspc.decode_file and the independent
verify_samples.rederive), the drop counts, the day policy (constant stream,
too few records), and rejections: non-GZIP CPR, sparse records, pad/virtual
records beyond the last block (MaxRec too large), CDF_UINT2 Counts, [31]
channels, truncated gzip, pinned-record mismatch, and (build path) changed
Logical_file_id / FILLVAL / HalfAccumTime; plus the S3 ETag check (single and
multipart). Exits non-zero on any mismatch.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import barrel_uspc as B  # noqa: E402
import cdf3  # noqa: E402
import verify_samples as V  # noqa: E402

PAYLOAD, DATE = "4e", "20160825"
NCH = 30


def name256(text: str) -> bytes:
    return text.encode().ljust(256, b"\x00")


def make_cdf(counts_recs, epochs, *, ctype=5, srecords=0, maxrec_extra=0, counts_dtype=11, nch=NCH,
             lfid=None, fillval=255, half_accum=5000000, gz_trunc=0) -> bytes:
    n = len(counts_recs)
    buf = bytearray(struct.pack(">II", 0xCDF30001, 0x0000FFFF))

    def add(payload: bytes) -> int:
        off = len(buf)
        buf.extend(payload)
        return off

    def pq(off: int, v: int) -> None:
        struct.pack_into(">q", buf, off, v)

    cdr = add(struct.pack(">qiqiiiiiiiii", 312, 1, 0, 3, 8, 6, 3, 0, 0, 0, 1, -1) + b"\x00" * 256)
    gdr = add(struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, 0, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0, -1))
    pq(cdr + 12, gdr)
    if counts_dtype == 11:
        c_bytes = [bytes(r) for r in counts_recs]
    else:
        c_bytes = [struct.pack(f"<{len(r)}H", *r) for r in counts_recs]
    energy = [struct.pack(f"<{nch}H", *[57 + 10 * j + (r % 3) for j in range(nch)]) for r in range(n)]
    # name, dtype, dims, compressed, record_varies, record bytes
    specs = [
        ("EPOCH", 33, [], False, True, [struct.pack("<q", t) for t in epochs]),
        ("Counts", counts_dtype, [nch], True, True, c_bytes),
        ("channel", 11, [nch], False, False, [bytes(range(nch))]),
        ("energy", 12, [nch], True, True, energy),
        ("HalfAccumTime", 14, [], False, False, [struct.pack("<I", half_accum)]),
    ]
    vdrs, prev = [], None
    for num, (name, dtype, dims, comp, varies, recs_b) in enumerate(specs):
        flags_v = (1 if varies else 0) | 2 | (4 if comp else 0)
        cpr_off = add(struct.pack(">qiiiii", 28, 11, ctype if name == "Counts" else 5, 0, 1, 6)) if comp else -1
        nd = len(dims)
        maxrec = len(recs_b) - 1 + (maxrec_extra if varies else 0)
        rec = (struct.pack(">qiqiiqqiiiiiiiqi256si", 344 + 8 * nd, 8, 0, dtype, maxrec, 0, 0, flags_v,
                           srecords if name == "Counts" else 0, 0, 0, -1, 1, num, cpr_off, 0, name256(name), nd)
               + struct.pack(f">{nd}i", *dims) + struct.pack(f">{nd}i", *([-1] * nd)))
        off = add(rec)
        vdrs.append(off)
        if prev is None:
            pq(gdr + 20, off)
        else:
            pq(prev + 12, off)
        prev = off

    def leaf(recs_b, first, last, compressed, trunc=0):
        data = b"".join(recs_b[first:last + 1])
        if compressed:
            gz = gzip.compress(data, compresslevel=6, mtime=0)
            gz = gz[:len(gz) - trunc]
            return add(struct.pack(">qiiq", 24 + len(gz), 13, 0, len(gz)) + gz)
        return add(struct.pack(">qi", 12 + len(data), 7) + data)

    def vxr(entries, n_entries=None):
        n_entries = n_entries or len(entries)
        pad = n_entries - len(entries)
        return add(struct.pack(">qiqii", 28 + 16 * n_entries, 6, 0, n_entries, len(entries))
                   + struct.pack(f">{n_entries}i", *([e[0] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}i", *([e[1] for e in entries] + [-1] * pad))
                   + struct.pack(f">{n_entries}q", *([e[2] for e in entries] + [-1] * pad)))

    for (name, _dt, _dims, comp, _vary, recs_b), vdr in zip(specs, vdrs):
        m = len(recs_b)
        if name == "Counts":
            a, b, c = m // 5, m // 2, (3 * m) // 4
            l0 = leaf(recs_b, 0, a - 1, True)
            l1 = leaf(recs_b, a, b - 1, False)   # uncompressed VVR mixed among CVVRs
            l2 = leaf(recs_b, b, c - 1, True)
            l3 = leaf(recs_b, c, m - 1, True, gz_trunc)
            nested = vxr([(a, b - 1, l1), (b, c - 1, l2)], n_entries=3)
            v1 = vxr([(0, a - 1, l0), (a, c - 1, nested)], n_entries=4)
            v2 = vxr([(c, m - 1, l3)])
            pq(v1 + 12, v2)
            head, tail = v1, v2
        elif name == "EPOCH":
            h = m // 3
            l0 = leaf(recs_b, 0, h - 1, False)
            l1 = leaf(recs_b, h, m - 1, False)
            head = tail = vxr([(0, h - 1, l0), (h, m - 1, l1)])
        else:
            l0 = leaf(recs_b, 0, m - 1, comp)
            head = tail = vxr([(0, m - 1, l0)])
        pq(vdr + 28, head)
        pq(vdr + 36, tail)

    def aedr(rtype, attr_num, dtype, entry, value_bytes, nelems):
        return add(struct.pack(">qiqiiiiiiiii", 56 + len(value_bytes), rtype, 0, attr_num, dtype,
                               entry, nelems, 0, 0, 0, 0, 0) + value_bytes)

    P = PAYLOAD.upper()
    globals_ = {
        "Logical_source": f"bar_{P}_l2_uspc",
        "Logical_file_id": lfid or f"bar_{P}_l2_uspc_{DATE}_V10",
        "Source_name": f"bar_{P}",
        "Data_version": "10",
        "Mission_group": "BARREL",
        "Time_resolution": "10ms",
        "Descriptor": "USPC>Ulta Fast Spectra",
        "Data_type": "l2>Level-2",
        "Rules_of_use": "BARREL will make all its scientific data products quickly and publicly available.",
        "TEXT": "Bremsstrahlung X-ray spectra. Each record is a 10ms accumulation.",
    }
    # variable attributes: name -> list of (variable number, dtype, value)
    var_attrs = {
        "FILLVAL": [(1, 11, fillval), (0, 33, -(1 << 63))],
        "VALIDMIN": [(1, 11, 0)],
        "VALIDMAX": [(1, 11, 100)],
        "DEPEND_0": [(1, 51, "EPOCH")],
        "DEPEND_1": [(1, 51, "energy")],
        "UNITS": [(1, 51, "counts/(channel-10ms)")],
    }
    codes = {11: "<B", 33: "<q"}
    prev_adr, attr_num = None, 0
    for name, value in list(globals_.items()) + list(var_attrs.items()):
        scope = 1 if name in globals_ else 2
        adr = add(struct.pack(">qiqqiiiiiqiii256s", 324, 4, 0, 0, scope, attr_num, 0, -1, 0, 0, 0, -1, 0,
                              name256(name)))
        if prev_adr is None:
            pq(gdr + 28, adr)
        else:
            pq(prev_adr + 12, adr)
        prev_adr = adr
        if scope == 1:
            vb = value.encode()
            pq(adr + 20, aedr(5, attr_num, 51, 0, vb, len(vb)))
        else:
            prev_e = None
            for varnum, dtype, v in value:
                vb = v.encode() if dtype == 51 else struct.pack(codes[dtype], v)
                e = aedr(9, attr_num, dtype, varnum, vb, len(vb) if dtype == 51 else 1)
                if prev_e is None:
                    pq(adr + 48, e)
                else:
                    pq(prev_e + 12, e)
                prev_e = e
        attr_num += 1
    struct.pack_into(">i", buf, gdr + 48, attr_num)
    struct.pack_into(">i", buf, gdr + 60, len(specs))
    pq(gdr + 36, len(buf))
    return bytes(buf)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest FAILED: {msg}")


def synth(nrec: int, rng: random.Random, specials=True, constant=False):
    recs, epochs, want = [], [], bytearray()
    drops = {k: 0 for k in B.REASONS}
    t0 = 524401069342000000
    for r in range(nrec):
        rec = bytearray(NCH)
        if not constant:
            for j in range(NCH):
                mean = 1.0 / (1 + j / 6)
                k = 0
                while rng.random() < mean / (1 + mean) and k < 12:
                    k += 1
                rec[j] = k
            rec[r % NCH] = min(rec[r % NCH] + (r % 7), 100)  # channel/record-dependent pattern
        t = t0 + r * 10_000_000
        reason = None
        if specials:
            if r == 5:
                rec[3] = 255
                reason = "counts_fill"
            elif r == 9:
                rec[29] = 120
                reason = "counts_above_validmax"
            elif r == 12:
                rec[0], rec[1] = 120, 255
                reason = "counts_fill"
            elif r == 15:
                rec[7] = 255
                t = -(1 << 63)
                reason = "epoch_fill"
            elif r == 1000:
                rec[2] = 101
                reason = "counts_above_validmax"
        recs.append(bytes(rec))
        epochs.append(t)
        if reason:
            drops[reason] += 1
        else:
            want += rec
    return recs, epochs, bytes(want), drops


def outcome_build(raw: bytes, records: int):
    try:
        out, st = B.decode_file(raw, PAYLOAD, DATE, records)
        return ("ok", out, st)
    except (B.RecipeError, cdf3.CDFError, struct.error) as exc:
        return ("error", str(exc), None)


def outcome_verify(raw: bytes, records: int):
    try:
        kept, drops, _ = V.rederive(raw, records)
        return ("ok", kept, drops)
    except (V.VerifyError, OSError, ValueError, gzip.BadGzipFile, EOFError, IndexError) as exc:
        return ("error", str(exc), None)


def main() -> None:
    rng = random.Random(20161225)
    n = 1300
    recs, epochs, want, drops = synth(n, rng)
    check(sum(drops.values()) == 5 and drops["counts_fill"] == 2, f"synthetic drop setup {drops}")
    raw = make_cdf(recs, epochs)

    st, out, info = outcome_build(raw, n)
    check(st == "ok", f"build path rejected the valid file: {out}")
    check(out == want, "build path payload differs from expected bytes")
    check(info["records_dropped"] == drops, f"build drops {info['records_dropped']} != {drops}")
    check(info["cvvr_blocks"] == 3 and info["vvr_blocks"] == 1, f"leaf counts {info}")
    check(info["max"] <= 100 and "255" not in info["histogram"], "fill survived in build path")
    st, kept, vdrops = outcome_verify(raw, n)
    check(st == "ok", f"verify path rejected the valid file: {kept}")
    check(kept == want, "verify path payload differs from expected bytes")
    check(vdrops == drops, f"verify drops {vdrops} != {drops}")

    # day policy: constant stream and too few records -> day dropped (no error)
    recs_c, ep_c, _, _ = synth(n, rng, specials=False, constant=True)
    st, out, info = outcome_build(make_cdf(recs_c, ep_c), n)
    check(st == "ok" and out is None and info["day_drop_reason"] == "fewer_than_3_distinct_values",
          f"constant day not dropped: {st} {info and info['day_drop_reason']}")
    recs_s, ep_s, _, _ = synth(600, rng, specials=False)
    st, out, info = outcome_build(make_cdf(recs_s, ep_s), 600)
    check(st == "ok" and out is None and info["day_drop_reason"] == "too_few_records", "short day not dropped")

    # rejections on both paths
    both = {
        "non-GZIP CPR (RLE)": (make_cdf(recs, epochs, ctype=1), n),
        "sparse records": (make_cdf(recs, epochs, srecords=1), n),
        "pad records beyond last block": (make_cdf(recs, epochs, maxrec_extra=3), n + 3),
        "CDF_UINT2 Counts": (make_cdf(recs, epochs, counts_dtype=12), n),
        "31 channels": (make_cdf([r + b"\x00" for r in recs], epochs, nch=31), n),
        "pinned record mismatch": (raw, n + 1),
    }
    both["truncated gzip in a Counts CVVR"] = (make_cdf(recs, epochs, gz_trunc=6), n)
    for label, (bad, nrec) in both.items():
        sb = outcome_build(bad, nrec)
        sv = outcome_verify(bad, nrec)
        check(sb[0] == "error", f"build path accepted: {label}")
        check(sv[0] == "error", f"verify path accepted: {label}")
        print(f"selftest: rejected ({label}): build={sb[1][:70]!r} verify={sv[1][:70]!r}")
    build_only = {
        "changed Logical_file_id": make_cdf(recs, epochs, lfid="bar_4E_l2_uspc_20160826_V10"),
        "Counts FILLVAL 0": make_cdf(recs, epochs, fillval=0),
        "HalfAccumTime 50 ms": make_cdf(recs, epochs, half_accum=25000000),
    }
    for label, bad in build_only.items():
        sb = outcome_build(bad, n)
        check(sb[0] == "error", f"build path accepted: {label}")
        print(f"selftest: rejected ({label}): {sb[1][:70]!r}")

    # S3 ETag check: single part and multipart (8 MiB parts)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "blob"
        data = os.urandom(17 * 1024 * 1024 + 123)
        p.write_bytes(data)
        parts = [data[i:i + 8 * 1024 * 1024] for i in range(0, len(data), 8 * 1024 * 1024)]
        multi = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + f"-{len(parts)}"
        check(B.s3_etag_ok(p, multi), "multipart ETag not accepted")
        check(not B.s3_etag_ok(p, multi[:-1] + "4"), "wrong part count accepted")
        check(B.s3_etag_ok(p, hashlib.md5(data).hexdigest()), "single-part ETag not accepted")
        check(not B.s3_etag_ok(p, "0" * 32), "wrong single-part ETag accepted")
    print(f"selftest OK: {n} synthetic records, {len(want)} expected bytes, drops {drops}; "
          f"{len(both)} two-path and {len(build_only)} build-path rejections; ETag checks")


if __name__ == "__main__":
    main()
