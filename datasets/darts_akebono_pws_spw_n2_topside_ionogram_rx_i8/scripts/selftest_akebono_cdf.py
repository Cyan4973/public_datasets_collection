"""Synthetic self-test for the CDF v3 readers (build: akebono_cdf + akebono_n2,
verify: verify_akebono) and the keep rule. Writes no files.

The synthetic file mimics the real n2 layout features: IBM-PC (little-endian)
encoding, row-major, Frequency REAL4 x256, Gain INT1 stored in a 512-record
pre-allocated VVR (VXR Last > MaxRec), RX INT1[128] split over several VVRs
reached through a next-chained VXR and a nested VXR, ADR/AzEDR attributes, and
padding to the real 73,055-byte file size.
"""

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import akebono_cdf  # noqa: E402
import akebono_n2  # noqa: E402
import verify_akebono  # noqa: E402

NREC, ND = 256, 128


def name256(s):
    return s.encode().ljust(256, b"\0")


def build_cdf(rx, gains, freq, *, magic2=0x0000FFFF, cvvr=False, gap=False,
              vdr_compress=False, truncate=None, version=3, pad=73055):
    recs = []  # (key, size, fn(offs)->bytes)

    def add(key, size, fn):
        recs.append((key, size, fn))

    add("CDR", 312, lambda o: struct.pack(">qiqiiiiiiiii", 312, 1, o["GDR"], version, 7, 6, 3,
                                          0, 0, 0, 0, 0) + name256("synthetic"))
    add("GDR", 84, lambda o: struct.pack(">qiqqqqiiiiiqiii", 84, 2, 0, o["VDR0"], o["ADR"],
                                         o["EOF"], 0, 1, -1, 0, 3, 0, 0, 0, 0))

    def vdr(i, name, dtype, maxrec, dims, nxt_key, flags=1):
        nd = len(dims)
        size = 344 + 8 * nd
        add(f"VDR{i}", size, lambda o: struct.pack(
            ">qiqiiqqiiiiiiiqi", size, 8, o[nxt_key] if nxt_key else 0, dtype, maxrec,
            o[f"VXR{i}"], o[f"VXR{i}"], flags | (4 if (vdr_compress and name == "RX") else 0),
            0, 0, 0, 0, 1, i, 0, 0)
            + name256(name) + struct.pack(f">i{nd}i{nd}i", nd, *dims, *([-1] * nd)))

    vdr(0, "Frequency", 21, 255, [], "VDR1")
    vdr(1, "Gain", 1, 255, [], "VDR2")
    vdr(2, "RX", 1, 255, [ND], None)

    def vxr(key, entries, nxt_key=None, nent=7):
        # entries: [(first, last, child_key)]
        size = 28 + 16 * nent

        def fn(o):
            f = [e[0] for e in entries] + [-1] * (nent - len(entries))
            l = [e[1] for e in entries] + [-1] * (nent - len(entries))
            off = [o[e[2]] for e in entries] + [-1] * (nent - len(entries))
            return struct.pack(f">qiqii{nent}i{nent}i{nent}q", size, 6,
                               o[nxt_key] if nxt_key else 0, nent, len(entries), *f, *l, *off)
        add(key, size, fn)

    def vvr(key, payload, rtype=7):
        if rtype == 13:
            size = 24 + len(payload)
            add(key, size, lambda o: struct.pack(">qiiq", size, 13, 0, len(payload)) + payload)
        else:
            size = 12 + len(payload)
            add(key, size, lambda o: struct.pack(">qi", size, 7) + payload)

    fbytes = struct.pack(f"<{NREC}f", *freq)
    vxr("VXR0", [(0, 255, "F0")])
    vvr("F0", fbytes)
    vxr("VXR1", [(0, 511, "G0")])
    vvr("G0", struct.pack("256b", *gains) + bytes([99]) * 256)  # pre-allocated tail
    rxb = bytes(v & 0xFF for v in rx)
    # RX: VXR2 -> (0..3 VVR), (4..63 nested VXR3 -> 4..40, 41..63); next VXR4 -> 64..255
    vxr("VXR2", [(0, 3, "R0"), (4, 63, "VXR3")], nxt_key="VXR4")
    vvr("R0", rxb[0:4 * ND])
    vxr("VXR3", [(4, 40, "R1"), (41, 63, "R2")], nent=2)
    vvr("R1", rxb[4 * ND:41 * ND])
    vvr("R2", rxb[41 * ND:64 * ND])
    vxr("VXR4", [(65 if gap else 64, 255, "R3")])
    vvr("R3", rxb[(65 if gap else 64) * ND:], rtype=13 if cvvr else 7)
    # one variable-scope attribute UNITS with entries for Gain (1) and RX (2)
    add("ADR", 324, lambda o: struct.pack(">qiqqiiiiiqiii", 324, 4, 0, 0, 1, 0, 0, -1, 0,
                                          o["AZ1"], 2, 2, 0) + name256("UNITS"))
    for k, (vnum, txt, nxt) in enumerate([(1, b"dB", "AZ2"), (2, b"dB", None)], start=1):
        add(f"AZ{k}", 56 + len(txt), (lambda vnum, txt, nxt: lambda o: struct.pack(
            ">qiqiiiiiiiii", 56 + len(txt), 9, o[nxt] if nxt else 0, 0, 51, vnum, len(txt),
            0, 0, 0, 0, 0) + txt)(vnum, txt, nxt))
    offs = {}
    pos = 8
    for key, size, _ in recs:
        offs[key] = pos
        pos += size
    offs["EOF"] = pos
    out = bytearray(struct.pack(">II", 0xCDF30001, magic2))
    for key, size, fn in recs:
        blob = fn(offs)
        assert len(blob) == size, (key, len(blob), size)
        out += blob
    if pad and len(out) < pad:
        out += bytes(pad - len(out))
    if truncate:
        out = out[:truncate]
    return bytes(out)


def expect(exc, fn, label):
    try:
        fn()
    except exc:
        return
    except Exception as e:  # wrong exception type
        raise AssertionError(f"{label}: expected {exc.__name__}, got {type(e).__name__}: {e}")
    raise AssertionError(f"{label}: expected {exc.__name__}, nothing raised")


def main():
    rnd = random.Random(1234)
    # smooth per-row random walk on the 25..75 lattice (real ionogram-like),
    # with a strong delay-0 transmitter-pulse column
    rx = []
    for r in range(NREC):
        v = rnd.choice(range(25, 80, 5))
        row = [75]
        for j in range(1, ND):
            v = min(75, max(25, v + rnd.choice((-5, 0, 0, 5))))
            row.append(v)
        rx += row
    rx[0:ND] = [0] * ND  # one dropout row (null code)
    gains = [-20] * NREC
    lo, hi = 20468.75, 890000.0
    freq = [hi - (hi - lo) * i / 255 for i in range(NREC)]
    freq = list(struct.unpack(f"<{NREC}f", struct.pack(f"<{NREC}f", *freq)))
    assert freq[0] == hi and freq[-1] == lo
    good = build_cdf(rx, gains, freq)
    assert len(good) == 73055
    rxb = bytes(v & 0xFF for v in rx)

    c = akebono_cdf.CDF(good)
    assert list(c.zvars) == ["Frequency", "Gain", "RX"]
    assert c.values("Gain") == gains, "Gain clip to MaxRec"
    assert c.values("Frequency") == freq, "REAL4 little-endian decode"
    assert c.var_attrs("RX") == {"UNITS": "dB"}, c.var_attrs("RX")
    got_rx, got_g = akebono_n2.decode(good)
    assert got_rx == rxb and got_g == gains, "build decode"
    v_rx, v_g = verify_akebono.independent_rx_gain(good)
    assert v_rx == rxb and v_g == gains, "verify decode"
    assert akebono_n2.magic_ok(good)

    # deliberate refusals -> CDFUnsupported (skip-and-log, never guessed)
    expect(akebono_cdf.CDFUnsupported, lambda: akebono_n2.decode(build_cdf(rx, gains, freq, cvvr=True)), "CVVR")
    expect(akebono_cdf.CDFUnsupported, lambda: akebono_n2.decode(build_cdf(rx, gains, freq, vdr_compress=True)), "VDR compression flag")
    expect(akebono_cdf.CDFUnsupported, lambda: akebono_cdf.CDF(build_cdf(rx, gains, freq, magic2=0xCCCC0001)), "CCR")
    expect(akebono_cdf.CDFUnsupported, lambda: akebono_cdf.CDF(build_cdf(rx, gains, freq, version=2)), "version")
    expect(verify_akebono.Bad, lambda: verify_akebono.independent_rx_gain(build_cdf(rx, gains, freq, cvvr=True)), "verify CVVR")
    # structural errors -> CDFError (fatal)
    expect(akebono_cdf.CDFError, lambda: akebono_n2.decode(build_cdf(rx, gains, freq, gap=True)), "record gap")
    expect(verify_akebono.Bad, lambda: verify_akebono.independent_rx_gain(build_cdf(rx, gains, freq, gap=True)), "verify gap")
    expect(akebono_cdf.CDFError, lambda: akebono_cdf.CDF(b"<!DOCTYPE HTML PUBLIC" + bytes(400)), "HTML body")
    assert not akebono_n2.magic_ok(b"<html>   ")
    expect(akebono_cdf.CDFError, lambda: akebono_n2.decode(good[:60000]), "truncated / wrong size")
    expect(akebono_cdf.CDFError, lambda: akebono_cdf.CDF(build_cdf(rx, gains, freq, pad=0, truncate=9000)), "truncated records")
    bad_freq = list(freq)
    bad_freq[0] = 300000.0
    expect(akebono_cdf.CDFError, lambda: akebono_n2.decode(build_cdf(rx, gains, bad_freq)), "non-n2 sweep")

    # keep rule (build and verify agree)
    def both(vals):
        b = bytes(v & 0xFF for v in vals)
        d1, s1 = akebono_n2.keep_rule(b)
        d2, _, n2 = verify_akebono.rule(b)
        assert d1 == d2 and s1["big_jump_pairs"] == n2, (d1, d2, s1["big_jump_pairs"], n2)
        return d1
    assert both(rx) == "keep"
    # transmit-pulse column only: 75 at delay 0, a flat 30..45 level elsewhere -> 45-dB jump on every row, kept
    tx = []
    for r in range(NREC):
        tx += [75] + [30 + 5 * (r % 4)] * (ND - 1)
    tx[ND + 5] = 35
    assert both(tx) == "keep"
    assert akebono_n2.keep_rule(bytes(tx))[1]["big_jump_pairs"] == 0
    # telemetry-corruption signature: alternating 20/70 in delay columns 32..127
    bad = list(rx)
    for r in range(NREC):
        for j in range(32, ND):
            bad[r * ND + j] = 20 if j % 2 == 0 else 70
    assert both(bad) == "drop:corrupt_frame"
    # threshold: exactly 1000 big jumps kept, 1001 dropped
    def with_jumps(k):
        vals = []
        for r in range(NREC):
            vals += [75] + [30 + 5 * (r % 4)] * (ND - 1)
        left = k
        for r in range(NREC):
            for j in range(2, ND - 1, 2):  # spikes at even delays 2..126: 2 pairs each
                if left >= 2:
                    vals[r * ND + j] = 70
                    left -= 2
        if left:  # odd remainder: spike in last delay column (one pair, 126-127)
            for r in range(NREC):
                if vals[r * ND + 126] < 70:
                    vals[r * ND + 127] = 70
                    break
        return vals
    assert akebono_n2.keep_rule(bytes(with_jumps(1000)))[1]["big_jump_pairs"] == 1000
    assert akebono_n2.keep_rule(bytes(with_jumps(1001)))[1]["big_jump_pairs"] == 1001
    assert both(with_jumps(1000)) == "keep"
    assert both(with_jumps(1001)) == "drop:corrupt_frame"
    assert both([0] * (NREC * ND // 4 + 1) + [50] * (NREC * ND * 3 // 4 - 1)) == "drop:mostly_null"
    assert both([0] * (NREC * ND // 4) + [50] * (NREC * ND * 3 // 4)) == "keep"
    assert both([75] * 26215 + [30] * (NREC * ND - 26215)) == "drop:dominant_value"  # 80.002%
    assert both([75] * 26214 + [30] * (NREC * ND - 26214)) == "keep"  # 79.999%
    off = list(rx)
    off[5] = 33
    expect(akebono_cdf.CDFError, lambda: akebono_n2.keep_rule(bytes(v & 0xFF for v in off)), "off-lattice build")
    expect(verify_akebono.Bad, lambda: verify_akebono.rule(bytes(v & 0xFF for v in off)), "off-lattice verify")
    print("selftest OK")


if __name__ == "__main__":
    main()
