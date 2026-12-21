"""Self-test of the segment-store CDF v2.6 walker and the RPI record rules on
synthetic CDF files (run from an empty temporary directory by build.sh).

Covers: CDR/GDR/zVDR chain, VXR tree nested two levels deep with a next-VXR
chain, one VVR per Amplitude record interleaved with unrelated bytes that must
never be fetched, a pre-allocated VVR block extending past MaxRec, plan-mode
convergence by simulated range fetches, exact value round trips, the
trim/keep rules, and hard failures on missing segments, truncated segments,
record gaps, bad record types, wrong EOF, wrong version and non-fill bytes
outside the sounded extent.
"""

import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpi_cdf  # noqa: E402
import rpi_k0  # noqa: E402
from rpi_cdf import CDFError  # noqa: E402

NF, NR = 256, 128


def be(fmt, *v):
    return struct.pack(">" + fmt, *v)


class Writer:
    """Append-only CDF v2.6 writer with patchable offsets."""

    def __init__(self):
        self.buf = bytearray()

    def at(self):
        return len(self.buf)

    def put(self, b):
        off = len(self.buf)
        self.buf += b
        return off

    def patch(self, off, fmt, *v):
        struct.pack_into(">" + fmt, self.buf, off, *v)


def vxr(first, last, offs, nxt=0, spare=1):
    nent = len(first) + spare
    first = list(first) + [-1] * spare
    last = list(last) + [-1] * spare
    offs = list(offs) + [-1] * spare
    rs = 20 + 12 * nent
    return be("5i", rs, 6, nxt, nent, nent - spare) + be("%di" % nent, *first) + \
        be("%di" % nent, *last) + be("%di" % nent, *offs)


def make_cdf(nrec, nf, nr, amp_records, freq, rng, epoch, version=(2, 6),
             bad_eof=False, gap=False, bad_child_type=False):
    w = Writer()
    w.put(be("II", 0xCDF26002, 0x0000FFFF))
    cdr = w.put(be("7i", 56, 1, 0, version[0], version[1], 1, 3) + b"\0" * 28)
    gdr = w.put(be("12i", 60, 2, 0, 0, 0, 0, 0, 0, -1, 0, 6, 0) + b"\0" * 12)
    w.patch(cdr + 8, "i", gdr)
    specs = [  # name, data type, dims, record bytes
        ("Epoch", 31, (), 8), ("NumFreqs", 2, (), 2), ("NumRanges", 11, (), 1),
        ("Frequency", 44, (NF,), 4 * NF), ("Range", 44, (NR,), 4 * NR),
        ("Amplitude", 11, (NF, NR), NF * NR),
    ]
    zoff = []
    for num, (name, dt, dims, _) in enumerate(specs):
        nd = len(dims)
        rs = 132 + 8 * nd
        rec = bytearray(be("16i", rs, 8, 0, dt, nrec - 1, 0, 0, 1, 0, 0, 0, 0, 1, num, -1, 0))
        rec += name.encode().ljust(64, b"\0")
        rec += be("i", nd) + (be("%di" % nd, *dims) + be("%di" % nd, *([-1] * nd)) if nd else b"")
        zoff.append(w.put(bytes(rec)))
    for a, b in zip(zoff, zoff[1:]):
        w.patch(a + 8, "i", b)
    w.patch(gdr + 12, "i", zoff[0])
    w.put(b"\xAA" * 777)  # unrelated bytes, never needed

    def data_for(name):
        if name == "Epoch":
            return [be("d", e) for e in epoch]
        if name == "NumFreqs":
            return [be("h", x) for x in nf]
        if name == "NumRanges":
            return [be("B", x) for x in nr]
        if name == "Frequency":
            return [be("%df" % NF, *freq[i]) for i in range(nrec)]
        if name == "Range":
            return [be("%df" % NR, *rng[i]) for i in range(nrec)]
        return list(amp_records)

    for vi, (name, dt, dims, rsize) in enumerate(specs):
        recs = data_for(name)
        if name == "NumFreqs":
            # One pre-allocated block covering records 0..nrec+9 (blocking).
            payload = b"".join(recs) + b"\0" * (rsize * 10)
            vv = w.put(be("2i", 8 + len(payload), 7) + payload)
            head = w.put(vxr([0], [nrec + 9], [vv]))
        elif name == "Amplitude":
            # One VVR per record, interleaved with junk; leaf VXRs of 2
            # records, grouped under two inner VXRs chained by `next`.
            vvrs = []
            for i, r in enumerate(recs):
                vvrs.append(w.put(be("2i", 8 + len(r), 7) + r))
                w.put(b"\x55" * 5000)
            leaves = []
            for s in range(0, nrec, 2):
                e = min(s + 1, nrec - 1)
                first = list(range(s, e + 1))
                if gap and s == 2:
                    first = [x + 1 for x in first]
                leaves.append((s, e, w.put(vxr(first, list(range(s, e + 1)) if not gap or s != 2 else [x + 1 for x in range(s, e + 1)],
                                               vvrs[s:e + 1]))))
            half = (len(leaves) + 1) // 2
            g2 = leaves[half:]
            inner2 = w.put(vxr([g[0] for g in g2], [g[1] for g in g2], [g[2] for g in g2]))
            g1 = leaves[:half]
            inner1 = w.put(vxr([g[0] for g in g1], [g[1] for g in g1], [g[2] for g in g1]))
            # top: first VXR -> inner1, chained (next) to a second top VXR -> inner2
            top2 = w.put(vxr([g2[0][0]], [g2[-1][1]], [inner2]))
            child1 = inner1
            if bad_child_type:
                child1 = zoff[0]  # points at a zVDR (record type 8)
            head = w.put(vxr([g1[0][0]], [g1[-1][1]], [child1], nxt=top2))
        else:
            split = max(1, nrec // 2)
            a = b"".join(recs[:split])
            b_ = b"".join(recs[split:])
            v1 = w.put(be("2i", 8 + len(a), 7) + a)
            w.put(b"\x77" * 3000)
            v2 = w.put(be("2i", 8 + len(b_), 7) + b_)
            head = w.put(vxr([0, split], [split - 1, nrec - 1], [v1, v2]))
        w.patch(zoff[vi] + 20, "i", head)
    w.put(b"\0" * 100)
    eof = len(w.buf) + (5 if bad_eof else 0)
    w.patch(gdr + 20, "i", eof)
    return bytes(w.buf)


def simulate_download(data, sdir, variables):
    os.makedirs(sdir, exist_ok=True)
    for _ in range(40):
        miss = rpi_cdf.plan_missing(sdir, len(data), variables)
        if not miss:
            return
        for off, n in miss:
            with open(os.path.join(sdir, f"{off}-{n}.bin"), "wb") as fh:
                fh.write(data[off:off + n])
    raise AssertionError("plan did not converge")


def amp_record(nf, nr, fill_inside=0, value=None, outside_bad=False, seed=1):
    rec = bytearray([255]) * (NF * NR)
    x = seed
    for k in range(nf):
        for j in range(nr):
            x = (x * 1103515245 + 12345) & 0x7FFFFFFF
            rec[k * NR + j] = value if value is not None else (x >> 8) % 255
    for k in range(fill_inside):
        for j in range(nr):
            rec[k * NR + j] = 255
    if outside_bad:
        rec[nf * NR + 3] = 7
    return bytes(rec)


def expect_error(fn, what):
    try:
        fn()
    except CDFError:
        return
    raise AssertionError(f"expected CDFError: {what}")


def main():
    tmp = tempfile.mkdtemp(prefix="rpi_selftest_")
    try:
        root = tmp
        n = 7
        nf = [12, 40, 5, 0, 30, 20, 256]
        nr = [102, 61, 3, 50, 10, 128, 26]
        recs = [
            amp_record(12, 102, seed=3),                 # kept
            amp_record(40, 61, fill_inside=5, seed=4),   # kept, 12.5% fill rows
            amp_record(5, 3, value=9),                   # constant
            amp_record(1, 1),                            # bad extent (nf=0)
            amp_record(30, 10, fill_inside=16, seed=5),  # mostly fill (53%)
            amp_record(20, 128, seed=6),                 # axis fill
            amp_record(256, 26, seed=7),                 # kept, full freq axis
        ]
        recs[3] = bytes([255]) * (NF * NR)
        freq = [[-1e31] * NF for _ in range(n)]
        rng = [[-1e31] * NR for _ in range(n)]
        for i in range(n):
            for k in range(max(nf[i], 0)):
                freq[i][k] = 20.0 + 3.5 * k
            for j in range(nr[i]):
                rng[i][j] = 1.2 + 0.04 * j
        freq[5][7] = -1e31
        epoch = [63145526400000.0 + 60000.0 * i for i in range(n)]  # 2001-01-01
        data = make_cdf(n, nf, nr, recs, freq, rng, epoch)
        src = {"date": "20010101", "key": "x", "size": len(data), "records": n}
        sdir = rpi_k0.seg_dir(root, "20010101")
        simulate_download(data, sdir, rpi_k0.VARIABLES)
        fetched = rpi_cdf.SegmentStore(sdir, len(data)).total_bytes()
        assert fetched < len(data), (fetched, len(data))
        d = rpi_k0.decode_day(root, src)
        assert d.nf == nf and d.nr == nr and d.n == n
        assert d.amp == b"".join(recs)
        assert d.epoch == epoch
        assert rpi_k0.epoch_iso(epoch[0]) == "2001-01-01T00:00:00.000", rpi_k0.epoch_iso(epoch[0])
        got = [rpi_k0.classify(d, i)[0] for i in range(n)]
        assert got == ["kept", "kept", "constant", "bad_extent", "mostly_fill",
                       "axis_fill_or_invalid", "kept"], got
        dec, t, fq, rg = rpi_k0.classify(d, 1)
        exp = b"".join(recs[1][k * NR:k * NR + 61] for k in range(40))
        assert t == exp and len(t) == 40 * 61 and t[:61] == bytes([255]) * 61
        assert len(fq) == 40 and abs(fq[1] - 23.5) < 1e-6 and len(rg) == 61
        dec, t, _, _ = rpi_k0.classify(d, 6)
        assert len(t) == 256 * 26 and t == b"".join(recs[6][k * NR:k * NR + 26] for k in range(256))

        # version 2.7 accepted, 3.0 rejected
        d27 = make_cdf(n, nf, nr, recs, freq, rng, epoch, version=(2, 7))
        simulate_download(d27, os.path.join(tmp, "v27"), ["Amplitude"])
        w = rpi_cdf.CDFWalker(rpi_cdf.SegmentStore(os.path.join(tmp, "v27"), len(d27)))
        w.read_header()
        assert w.read_raw("Amplitude")[0] == b"".join(recs)
        d30 = make_cdf(n, nf, nr, recs, freq, rng, epoch, version=(3, 0))
        expect_error(lambda: simulate_download(d30, os.path.join(tmp, "v30"), ["Amplitude"]), "version 3.0")

        # non-fill byte outside the extent is fatal
        bad = list(recs)
        bad[0] = amp_record(12, 102, seed=3, outside_bad=True)
        dbad = make_cdf(n, nf, nr, bad, freq, rng, epoch)
        src_b = dict(src, date="20010102", size=len(dbad))
        simulate_download(dbad, rpi_k0.seg_dir(root, "20010102"), rpi_k0.VARIABLES)
        db = rpi_k0.decode_day(root, src_b)
        expect_error(lambda: rpi_k0.classify(db, 0), "outside-extent byte")

        # pinned record count mismatch
        expect_error(lambda: rpi_k0.decode_day(root, dict(src, records=n + 1)), "record count")

        # missing VVR segment -> strict failure
        names = sorted(os.listdir(sdir), key=lambda s: -int(s.split("-")[1].split(".")[0]))
        victim = os.path.join(sdir, names[0])
        saved = open(victim, "rb").read()
        os.remove(victim)
        expect_error(lambda: rpi_k0.decode_day(root, src), "missing segment")
        # truncated segment file (name/length mismatch)
        with open(victim, "wb") as fh:
            fh.write(saved[:-1])
        expect_error(lambda: rpi_k0.decode_day(root, src), "truncated segment")
        with open(victim, "wb") as fh:
            fh.write(saved)
        rpi_k0.decode_day(root, src)

        # record gap in the VXR tree
        dg = make_cdf(n, nf, nr, recs, freq, rng, epoch, gap=True)
        simulate_download(dg, os.path.join(tmp, "gap"), ["Amplitude"])
        wg = rpi_cdf.CDFWalker(rpi_cdf.SegmentStore(os.path.join(tmp, "gap"), len(dg)))
        wg.read_header()
        expect_error(lambda: wg.read_raw("Amplitude"), "record gap")

        # VXR entry pointing at a non-VXR/VVR record
        dt_ = make_cdf(n, nf, nr, recs, freq, rng, epoch, bad_child_type=True)
        expect_error(lambda: simulate_download(dt_, os.path.join(tmp, "badtype"), ["Amplitude"]), "bad child type")

        # GDR eof disagreeing with the pinned size
        de = make_cdf(n, nf, nr, recs, freq, rng, epoch, bad_eof=True)
        expect_error(lambda: simulate_download(de, os.path.join(tmp, "eof"), ["Amplitude"]), "eof")

        # finalize_parts promotes complete .part files and drops short ones
        pdir = os.path.join(tmp, "parts")
        os.makedirs(pdir)
        open(os.path.join(pdir, "10-4.bin.part"), "wb").write(b"abcd")
        open(os.path.join(pdir, "20-4.bin.part"), "wb").write(b"ab")
        rpi_k0.finalize_parts(pdir)
        assert sorted(os.listdir(pdir)) == ["10-4.bin"], os.listdir(pdir)

        # merge_ranges
        assert rpi_cdf.merge_ranges([(10, 5), (0, 4), (15, 3), (2, 2), (30, 1)]) == [(0, 4), (10, 8), (30, 1)]
        print(f"selftest ok (synthetic file {len(data)} bytes, fetched {fetched})")
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
