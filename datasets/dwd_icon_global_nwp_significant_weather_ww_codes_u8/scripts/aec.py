"""Pure-stdlib CCSDS 121.0-B (libaec-compatible) adaptive Rice decoder and a test encoder.

Scope: unsigned samples of 9..16 bits (option id length 4), preprocessing on
(unit-delay predictor + CCSDS mapping, one reference sample per RSI), no
restricted mode, no RSI byte padding, MSB-first bit order. This is exactly
the GRIB2 data representation template 5.42 configuration DWD uses for the
ICON global WW field (ccsdsFlags 0x0e, block size 32, RSI 128 blocks, 16 bits).

Bitstream semantics (libaec decode.c):
  * every block starts with a 4-bit option id;
  * id 0 = low entropy: one more bit, 0 -> zero-block run, 1 -> second extension;
  * id 15 = uncompressed: block_size raw values of n bits;
  * id 1..14 = split sample, k = id - 1: (block_size - ref) fundamental
    sequences (FS: count of 0-bits terminated by a 1-bit), then the same number
    of k-bit LSB parts;
  * the first block of every RSI carries the reference sample (n raw bits)
    right after the complete option id (after the extra low-entropy bit); it
    occupies slot 0 of the block. In an uncompressed block slot 0 is the raw
    reference itself;
  * zero-block run length = FS + 1; FS + 1 == 5 means ROS (rest of the
    64-block segment or of the RSI, whichever ends first); FS + 1 > 5 is
    decremented by one;
  * second extension: FS values m are pair indices gamma = (a+b)(a+b+1)/2 + b;
    with a reference the first pair only yields b (slot 1);
  * no byte alignment between RSIs (AEC_PAD_RSI off); the stream ends with
    zero padding to a byte boundary.
After decoding, every RSI is post-processed: x0 = ref, then x_i is recovered
from the mapped residual d_i with theta = min(x_{i-1}, xmax - x_{i-1}).
"""

ROS = 5
SE_MAX = 90


def _se_table():
    tab = []
    for m in range(SE_MAX + 1):
        beta = 0
        while (beta + 1) * (beta + 2) // 2 <= m:
            beta += 1
        tab.append((beta, beta * (beta + 1) // 2))
    return tab


SE_TABLE = _se_table()


class AecError(ValueError):
    pass


def decode(payload, nsamples, nbits=16, block_size=32, rsi=128):
    """Decode the whole payload; return a list of nsamples unsigned ints."""
    if not 8 < nbits <= 16:
        raise AecError("only 9..16-bit samples supported")
    rsi_samples = rsi * block_size
    if nsamples <= 0 or nsamples % rsi_samples:
        raise AecError("sample count %d not a multiple of RSI size %d" % (nsamples, rsi_samples))
    nrsi = nsamples // rsi_samples
    xmax = (1 << nbits) - 1
    half = (xmax + 1) >> 1
    id_uncomp = 15
    # Bit string with a sentinel 1 so leading zeros survive; s[pos] is bit pos.
    s = bin(int.from_bytes(b"\x01" + payload, "big"))[3:]
    nbits_total = len(s)
    find = s.find
    out = []
    pos = 0
    se = SE_TABLE
    for _r in range(nrsi):
        vals = []
        b = 0
        ref = 0
        while b < rsi:
            isref = 1 if b == 0 else 0
            opt = int(s[pos:pos + 4], 2)
            pos += 4
            if opt == 0:
                sel = s[pos]
                pos += 1
                if isref:
                    ref = int(s[pos:pos + nbits], 2)
                    pos += nbits
                    vals.append(0)
                if sel == "0":
                    j = find("1", pos)
                    if j < 0:
                        raise AecError("truncated FS (zero block)")
                    zb = j - pos + 1
                    pos = j + 1
                    if zb == ROS:
                        zb = min(rsi - b, 64 - (b % 64))
                    elif zb > ROS:
                        zb -= 1
                    if b + zb > rsi:
                        raise AecError("zero-block run crosses RSI end")
                    vals.extend([0] * (zb * block_size - isref))
                    b += zb
                    continue
                i = isref
                while i < block_size:
                    j = find("1", pos)
                    if j < 0:
                        raise AecError("truncated FS (second extension)")
                    m = j - pos
                    pos = j + 1
                    if m > SE_MAX:
                        raise AecError("second-extension index %d > %d" % (m, SE_MAX))
                    beta, ms = se[m]
                    d1 = m - ms
                    if not i & 1:
                        vals.append(beta - d1)
                        i += 1
                    vals.append(d1)
                    i += 1
                b += 1
                continue
            if opt == id_uncomp:
                for _ in range(block_size):
                    vals.append(int(s[pos:pos + nbits], 2))
                    pos += nbits
                if isref:
                    ref = vals[-block_size]
                    vals[-block_size] = 0
                b += 1
                continue
            k = opt - 1
            if isref:
                ref = int(s[pos:pos + nbits], 2)
                pos += nbits
                vals.append(0)
            cnt = block_size - isref
            fs = []
            for _ in range(cnt):
                j = find("1", pos)
                if j < 0:
                    raise AecError("truncated FS (split)")
                fs.append(j - pos)
                pos = j + 1
            if k:
                end = pos + k * cnt
                vals.extend([(f << k) | int(s[p:p + k], 2) for f, p in zip(fs, range(pos, end, k))])
                pos = end
            else:
                vals.extend(fs)
            b += 1
        if pos > nbits_total:
            raise AecError("bitstream overrun")
        if len(vals) != rsi_samples:
            raise AecError("RSI produced %d samples" % len(vals))
        # inverse preprocessing (unit-delay predictor, CCSDS mapping)
        x = ref
        out.append(x)
        app = out.append
        for d in vals[1:]:
            t = x if x < half else xmax - x
            if d <= t + t:
                if d & 1:
                    x -= (d + 1) >> 1
                else:
                    x += d >> 1
            elif x < half:
                x = d
            else:
                x = xmax - d
            if x < 0 or x > xmax:
                raise AecError("sample out of range")
            app(x)
    rest = nbits_total - pos
    if rest < 0 or rest >= 8:
        raise AecError("%d trailing bits after %d RSIs (expected < 8)" % (rest, nrsi))
    if rest and "1" in s[pos:]:
        raise AecError("non-zero padding bits at stream end")
    return out


# --------------------------------------------------------------------------
# Test encoder (self-test only). Chooses block options from a deterministic
# schedule so that every option type, every k, zero runs with explicit counts
# and ROS at both segment and RSI ends are exercised.
# --------------------------------------------------------------------------

class _BitWriter:
    def __init__(self):
        self.parts = []

    def bits(self, v, n):
        if n:
            if v < 0 or v >> n:
                raise ValueError("value does not fit")
            self.parts.append(format(v, "0%db" % n))

    def fs(self, m):
        self.parts.append("0" * m + "1")

    def tobytes(self):
        s = "".join(self.parts)
        s += "0" * (-len(s) % 8)
        return int("1" + s, 2).to_bytes(len(s) // 8 + 1, "big")[1:] if s else b""


def _map(samples, nbits):
    xmax = (1 << nbits) - 1
    d = [0]
    for i in range(1, len(samples)):
        p = samples[i - 1]
        x = samples[i]
        theta = min(p, xmax - p)
        delta = x - p
        if 0 <= delta <= theta:
            d.append(2 * delta)
        elif -theta <= delta < 0:
            d.append(-2 * delta - 1)
        else:
            d.append(theta + abs(delta))
    return d


def encode(samples, nbits=16, block_size=32, rsi=128, seed=1):
    import random
    rng = random.Random(seed)
    rs = rsi * block_size
    assert len(samples) % rs == 0
    w = _BitWriter()
    counter = 0
    for r0 in range(0, len(samples), rs):
        chunk = samples[r0:r0 + rs]
        ref = chunk[0]
        d = _map(chunk, nbits)
        blocks = [d[i:i + block_size] for i in range(0, rs, block_size)]
        b = 0
        while b < rsi:
            isref = b == 0
            blk = blocks[b]
            body = blk[1:] if isref else blk
            if all(v == 0 for v in body) and rng.random() < 0.9:
                # zero run within the current 64-block segment
                seg_end = min(rsi, (b // 64 + 1) * 64)
                run = 1
                while b + run < seg_end and all(v == 0 for v in blocks[b + run]):
                    run += 1
                # sometimes cut the run short to exercise explicit counts
                if run > 1 and rng.random() < 0.3:
                    run = rng.randint(1, run)
                at_boundary = b + run == seg_end
                w.bits(0, 4)
                w.bits(0, 1)
                if isref:
                    w.bits(ref, nbits)
                if at_boundary and (run >= 5 or rng.random() < 0.5):
                    w.fs(ROS - 1)
                elif run >= 5:
                    w.fs(run)
                else:
                    w.fs(run - 1)
                b += run
                continue
            counter += 1
            choice = counter % 18
            se_ok = True
            pairs = []
            vals = [0] + body if isref else list(body)
            for i in range(0, block_size, 2):
                a, c = vals[i], vals[i + 1]
                g = (a + c) * (a + c + 1) // 2 + c
                if g > SE_MAX:
                    se_ok = False
                pairs.append(g)
            if choice == 0 or (choice == 1 and se_ok):
                choice = 15 if choice == 0 else -1
            if choice == -1:
                w.bits(0, 4)
                w.bits(1, 1)
                if isref:
                    w.bits(ref, nbits)
                for pi, g in enumerate(pairs):
                    if isref and pi == 0:
                        # first pair (ref slot = 0, d1) is coded by d1 alone
                        g = vals[1] * (vals[1] + 1) // 2 + vals[1]
                    w.fs(g)
                b += 1
                continue
            if choice == 15:
                w.bits(15, 4)
                for i, v in enumerate(blk):
                    w.bits(ref if (isref and i == 0) else v, nbits)
                b += 1
                continue
            # split sample: pick k from the schedule, raised until FS stay short
            k = (choice - 2) % 14
            while k < 13 and max(body) >> k > 300:
                k += 1
            w.bits(k + 1, 4)
            if isref:
                w.bits(ref, nbits)
            for v in body:
                w.fs(v >> k)
            for v in body:
                w.bits(v & ((1 << k) - 1), k)
            b += 1
    return w.tobytes()


def selftest():
    import random
    rng = random.Random(42)
    nbits, bs, rsi = 16, 32, 128
    rs = bs * rsi
    tests = []
    # 1) categorical-like: multiples of 512 in long runs (like the WW field)
    codes = [0, 1, 2, 3, 45, 48, 51, 61, 63, 71, 80, 95, 99]
    v = []
    while len(v) < 3 * rs:
        c = rng.choice(codes) if rng.random() < 0.7 else 0
        v.extend([c * 512] * rng.choice([1, 2, 3, 17, 64, 300, 2000]))
    tests.append(v[:3 * rs])
    # 2) constant over whole RSIs -> ROS at segment and RSI ends, plus a constant
    #    run ending exactly at block 64 and at block 128
    v = [7 * 512] * rs + [0] * (64 * bs) + [513 + i % 5 for i in range(64 * bs)] + [65535] * rs
    tests.append(v)
    # 3) full-range random (uncompressed / large k, both theta branches)
    tests.append([rng.randrange(65536) for _ in range(2 * rs)])
    # 4) small random walk near both ends of the range
    v = []
    x = 3
    for i in range(2 * rs):
        x = min(65535, max(0, x + rng.randint(-3, 3)))
        if i == rs:
            x = 65530
        v.append(x)
    tests.append(v)
    # 5) mixture with tiny residuals (second extension) and zero blocks
    v = []
    for i in range(3 * rs):
        v.append(1000 + (rng.random() < 0.05) * rng.randint(-2, 2) if (i // 500) % 2 else 1000)
    tests.append(v)
    seen = {}
    for ti, samples in enumerate(tests):
        for seed in range(3):
            payload = encode(samples, nbits, bs, rsi, seed=seed + 10 * ti)
            got = decode(payload, len(samples), nbits, bs, rsi)
            if got != samples:
                bad = next(i for i in range(len(samples)) if got[i] != samples[i])
                raise AssertionError("AEC self-test %d/%d mismatch at sample %d" % (ti, seed, bad))
            for o, cnt in option_census(payload, len(samples)).items():
                seen[o] = seen.get(o, 0) + cnt
    need = ["zero_explicit", "zero_ros_segment", "zero_ros_rsi", "se", "uncomp"] + ["k%d" % k for k in range(14)]
    missing = [n for n in need if not seen.get(n)]
    if missing:
        raise AssertionError("self-test did not cover options: %s" % missing)
    # corruption must be detected: flip bits in an encoded stream
    payload = bytearray(encode(tests[0], nbits, bs, rsi, seed=5))
    detected = 0
    for trial in range(20):
        p = bytearray(payload)
        p[rng.randrange(len(p))] ^= 1 << rng.randrange(8)
        try:
            if decode(bytes(p), len(tests[0]), nbits, bs, rsi) != tests[0]:
                detected += 1
        except AecError:
            detected += 1
    if detected < 20:
        raise AssertionError("corruption went unnoticed in %d/20 trials" % (20 - detected))
    return seen


def option_census(payload, nsamples, nbits=16, block_size=32, rsi=128):
    """Walk the stream once more and count option types (diagnostics)."""
    s = bin(int.from_bytes(b"\x01" + payload, "big"))[3:]
    pos = 0
    c = {}

    def inc(key, n=1):
        c[key] = c.get(key, 0) + n

    for _r in range(nsamples // (rsi * block_size)):
        b = 0
        while b < rsi:
            isref = b == 0
            opt = int(s[pos:pos + 4], 2)
            pos += 4
            if opt == 0:
                sel = s[pos]
                pos += 1
                if isref:
                    pos += nbits
                j = s.find("1", pos)
                if sel == "0":
                    zb = j - pos + 1
                    pos = j + 1
                    if zb == ROS:
                        zb = min(rsi - b, 64 - (b % 64))
                        inc("zero_ros_rsi" if b + zb == rsi else "zero_ros_segment")
                    else:
                        zb = zb - 1 if zb > ROS else zb
                        inc("zero_explicit")
                    inc("zero_blocks", zb)
                    b += zb
                    continue
                i = 1 if isref else 0
                while i < block_size:
                    j = s.find("1", pos)
                    pos = j + 1
                    i += 1 if (i & 1) else 2
                inc("se")
            elif opt == 15:
                pos += nbits * block_size
                inc("uncomp")
            else:
                k = opt - 1
                if isref:
                    pos += nbits
                cnt = block_size - (1 if isref else 0)
                for _ in range(cnt):
                    pos = s.find("1", pos) + 1
                pos += k * cnt
                inc("k%d" % k)
            b += 1
    return c


if __name__ == "__main__":
    print(selftest())
