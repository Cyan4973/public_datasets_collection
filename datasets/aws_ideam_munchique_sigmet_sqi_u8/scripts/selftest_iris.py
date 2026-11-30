"""Synthetic self-test for iris_raw: builds a fake IRIS RAW file with an
independent run-length encoder, splits the sweep payloads across 6144-byte
records (so literal runs straddle record boundaries), includes missing and
short rays, and checks the decoder reproduces the expected bytes."""
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iris_raw as ir  # noqa: E402


def encode_ray(words):
    """Independent IRIS-style RLE encoder (zero runs + literal runs + end)."""
    out = []
    i = 0
    n = len(words)
    while i < n:
        if words[i] == 0:
            j = i
            while j < n and words[j] == 0 and j - i < 0x7FFF:
                j += 1
            run = j - i
            if run == 1:
                out += [0x8001, 0]  # a single zero must be a literal (w==1 is end-of-ray)
            else:
                out.append(run)
            i = j
        else:
            j = i
            while j < n and j - i < 0x7FFF and not (words[j] == 0 and j + 1 < n and words[j + 1] == 0):
                j += 1
            out.append(0x8000 | (j - i))
            out += words[i:j]
            i = j
    out.append(1)
    return out


def make_file(rng, nsweeps, nrays, nbins, types, sqi_index):
    expected = []
    sweep_payloads = []
    for s in range(nsweeps):
        hdrs = b""
        for dt in types:
            h = bytearray(76)
            struct.pack_into("<h", h, 0, 24)
            struct.pack_into("<hhhhhH", h, 24, s + 1, nrays, 0, nrays, nrays, 1000 * (s + 1))
            struct.pack_into("<hH", h, 36, 8, dt)
            hdrs += bytes(h)
        words = []
        exp = bytearray()
        for r in range(nrays):
            for ti, dt in enumerate(types):
                kind = rng.random()
                if kind < 0.05:
                    vals = None  # missing ray
                    nb = 0
                elif kind < 0.10:
                    nb = rng.randrange(1, nbins)
                    vals = bytes(rng.choice([0, 0, 0, rng.randrange(256)]) for _ in range(nb))
                else:
                    nb = nbins
                    vals = bytes(rng.choice([0, 0, rng.randrange(256)]) for _ in range(nb))
                if vals is None:
                    words += [1]
                    if ti == sqi_index:
                        exp += bytes(nbins)
                    continue
                body = vals + (b"\x00" if nb % 2 else b"")
                data = list(struct.unpack("<%dH" % (len(body) // 2), body))
                ray = [rng.randrange(65536), 100, rng.randrange(65536), 100, nb, r] + data
                words += encode_ray(ray)
                if ti == sqi_index:
                    exp += vals + bytes(nbins - nb)
        sweep_payloads.append(hdrs + struct.pack("<%dH" % len(words), *words))
        expected.append(bytes(exp))
    recs = [bytearray(ir.REC), bytearray(ir.REC)]
    struct.pack_into("<hhi", recs[0], 0, 27, 8, 0)
    struct.pack_into("<h", recs[1], 0, 23)
    recno = 2
    for s, p in enumerate(sweep_payloads):
        step = ir.REC - ir.BHDR
        for off in range(0, len(p), step):
            rec = bytearray(ir.REC)
            struct.pack_into("<hhhhH", rec, 0, recno, s + 1, 0, 0, 0)
            chunk = p[off:off + step]
            rec[ir.BHDR:ir.BHDR + len(chunk)] = chunk
            recs.append(rec)
            recno += 1
    return b"".join(bytes(r) for r in recs), b"".join(expected)


def main():
    rng = random.Random(20261130)
    # RLE round trip on edge cases
    for case in ([0], [5], [0, 0], [0, 7, 0], [1, 0, 1], [0] * 40000, list(range(1, 33000))):
        rays, trailing = ir.decode_rle(encode_ray(case))
        assert rays == [case] and trailing == 0, case
    total = 0
    for trial in range(6):
        types = [1, 2, 18, 19, 55]
        rng.shuffle(types)
        nbins = rng.choice([747, 11, 12, 300])
        data, exp = make_file(rng, rng.randrange(1, 4), rng.randrange(3, 40), nbins, types, types.index(18))
        # derive nrays from expected size: exp = nsweeps * nrays * nbins
        sweeps = sum(1 for _ in ir.iter_sweeps(data))
        nrays = len(exp) // nbins // sweeps
        got, stats = ir.extract_type8(data, 18, nbins, nrays)
        assert got == exp, f"trial {trial}: mismatch"
        total += len(got)
    # a wrong ray count must be rejected
    data, exp = make_file(rng, 1, 10, 20, [18, 2], 0)
    try:
        ir.extract_type8(data, 18, 20, 11)
        raise AssertionError("ray-count check did not fire")
    except ValueError:
        pass
    print(f"iris_raw selftest OK ({total} synthetic values)")


if __name__ == "__main__":
    main()
