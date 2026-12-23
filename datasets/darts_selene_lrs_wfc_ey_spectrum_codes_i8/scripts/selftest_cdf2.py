"""Synthetic self-test for both CDF v2 readers (cdf2.py used by build,
verify_selene.py's independent walker) and the keep rule.

Writes a small CDF 2.7 file by hand (CDR, GDR, 8 zVDRs, ADRs + AzEDRs, a
next-chained and nested VXR tree, VVRs, a UIR filler record) with record gaps,
other receiver states, a PostGap error, out-of-range and FILLVAL rows, then
checks that both readers return identical record maps, counts and kept rows,
and that refused / corrupt inputs are rejected. Run from an empty directory.
"""

import collections
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdf2  # noqa: E402
import selene_wfc  # noqa: E402
import verify_selene  # noqa: E402

I = lambda *v: struct.pack(f">{len(v)}i", *v)  # noqa: E731


def name64(s):
    return s.encode().ljust(64, b"\0")


class Builder:
    def __init__(self):
        self.recs = []  # (key, type, payload_fn(offsets) -> bytes, size)

    def add(self, key, typ, size, fn):
        self.recs.append((key, typ, size, fn))

    def build(self):
        off = 8
        offs = {}
        for key, typ, size, fn in self.recs:
            offs[key] = off
            off += size
        self.eof = off
        out = bytearray(bytes.fromhex("cdf260020000ffff"))
        for key, typ, size, fn in self.recs:
            body = fn(offs)
            rec = I(size, typ) + body
            assert len(rec) == size, (key, len(rec), size)
            out += rec
        return bytes(out)


def make_cdf(ey_rows, aux, freq, mode_flags=1):
    """ey_rows: {rec: bytes(351)}; aux: {var: {rec: value}} (Mode/Gain/PostGap
    uint8, Epoch float64). Ey is stored as two runs in VVRs reached through a
    nested VXR (head VXR -> sub VXR -> VVR A) plus a next-chained VXR (VVR B)."""
    b = Builder()
    varorder = ["Ex", "Ey", "Frequency", "Epoch", "PDC-TI", "Mode", "Gain", "PostGap"]
    spec = {"Ex": (1, [351], 1), "Ey": (1, [351], 1), "Frequency": (44, [351], 4),
            "Epoch": (31, [], 8), "PDC-TI": (12, [3], 2), "Mode": (11, [], 1),
            "Gain": (11, [], 1), "PostGap": (11, [], 1)}
    ey_keys = sorted(ey_rows)
    runs = []
    for r in ey_keys:
        if runs and runs[-1][-1] == r - 1:
            runs[-1].append(r)
        else:
            runs.append([r])
    assert len(runs) == 2

    b.add("cdr", 1, 304, lambda o: I(o["gdr"], 2, 7, 6, 3, 0, 0, 0, -1, -1) + b"\0" * 256)
    b.add("gdr", 2, 60, lambda o: I(0, o["vdr_Ex"], o["adr0"], b.eof, 0, 5, -1, 0, 8, 0, 0, 0, -1))

    def vdr_fn(i, name):
        dt, dims, es = spec[name]
        def fn(o):
            nxt = o[f"vdr_{varorder[i + 1]}"] if i + 1 < len(varorder) else 0
            if name == "Ey":
                maxrec, vh, vt = ey_keys[-1], o["vxr_ey1"], o["vxr_ey2"]
            elif name == "Frequency":
                maxrec, vh, vt = 0, o["vxr_Frequency"], o["vxr_Frequency"]
            elif name in aux:
                maxrec, vh, vt = max(aux[name]), o[f"vxr_{name}"], o[f"vxr_{name}"]
            else:
                maxrec, vh, vt = -1, 0, 0
            flags = 0 if name == "Frequency" else (mode_flags if name != "Ey" else mode_flags | 2)
            nd = len(dims)
            pad = b"\0" * (es * (1 if nd == 0 else 1))
            return (I(nxt, dt, maxrec, vh, vt, flags, 1, 0, -1, -1, 1, i, -1, 0)
                    + name64(name) + I(nd) + I(*dims) + I(*([-1] * nd)) + pad)
        return fn

    for i, name in enumerate(varorder):
        dt, dims, es = spec[name]
        size = 8 + 56 + 64 + 4 + 8 * len(dims) + es
        b.add(f"vdr_{name}", 8, size, vdr_fn(i, name))

    # attributes: FILLVAL, VALIDMIN, VALIDMAX (INT1 for Ey), UNITS, DEPEND_1 (CHAR)
    attrs = [("FILLVAL", 1, struct.pack("b", -100)), ("VALIDMIN", 1, struct.pack("b", -80)),
             ("VALIDMAX", 1, struct.pack("b", 80)), ("UNITS", 51, b"dB"),
             ("DEPEND_1", 51, b"Frequency")]
    for k, (an, dt, val) in enumerate(attrs):
        def adr_fn(o, k=k, an=an):
            nxt = o[f"adr{k + 1}"] if k + 1 < len(attrs) else 0
            return I(nxt, 0, 2, k, 0, -1, 0, o[f"aedr{k}"], 1, 1, -1) + name64(an)
        b.add(f"adr{k}", 4, 116, adr_fn)
        n = len(val)
        b.add(f"aedr{k}", 9, 48 + n,
              lambda o, k=k, dt=dt, val=val: I(0, k, dt, 1, len(val), 0, 0, 0, 0, 0) + val)

    # Ey VXR tree: vxr_ey1 -> entry 0: sub VXR -> VVR A ; next -> vxr_ey2 -> VVR B
    ra, rb = runs
    b.add("vxr_ey1", 6, 20 + 12 * 2,
          lambda o: I(o["vxr_ey2"], 2, 1, ra[0], 0, ra[-1], 0, o["vxr_eysub"], 0))
    b.add("uir", -1, 16, lambda o: I(0, 0))
    b.add("vxr_eysub", 6, 20 + 12, lambda o: I(0, 1, 1, ra[0], ra[-1], o["vvr_eyA"]))
    b.add("vvr_eyA", 7, 8 + 351 * len(ra), lambda o: b"".join(ey_rows[r] for r in ra))
    b.add("vxr_ey2", 6, 20 + 12, lambda o: I(0, 1, 1, rb[0], rb[-1], o["vvr_eyB"]))
    b.add("vvr_eyB", 7, 8 + 351 * len(rb), lambda o: b"".join(ey_rows[r] for r in rb))
    fbytes = struct.pack("<351f", *freq)
    b.add("vxr_Frequency", 6, 32, lambda o: I(0, 1, 1, 0, 0, o["vvr_Frequency"]))
    b.add("vvr_Frequency", 7, 8 + len(fbytes), lambda o: fbytes)
    for name, vals in aux.items():
        ks = sorted(vals)
        # one VVR per contiguous run, listed in a single VXR
        rr = []
        for r in ks:
            if rr and rr[-1][-1] == r - 1:
                rr[-1].append(r)
            else:
                rr.append([r])
        fmt = "<d" if name == "Epoch" else "B"
        n = len(rr)
        b.add(f"vxr_{name}", 6, 20 + 12 * n,
              lambda o, name=name, rr=rr, n=n: I(0, n, n, *[x[0] for x in rr], *[x[-1] for x in rr],
                                                  *[o[f"vvr_{name}_{j}"] for j in range(n)]))
        for j, run in enumerate(rr):
            payload = b"".join(struct.pack(fmt, vals[r]) for r in run)
            b.add(f"vvr_{name}_{j}", 7, 8 + len(payload), lambda o, p=payload: p)
    return b.build()


def expect_fail(fn, exc, what):
    try:
        fn()
    except exc:
        return
    except Exception as e:  # noqa: BLE001
        sys.exit(f"selftest: {what}: raised {type(e).__name__}: {e}, expected {exc}")
    sys.exit(f"selftest: {what}: no error raised")


def main():
    rng = random.Random(7)
    ey = {}
    for r in list(range(0, 30)) + list(range(40, 70)):
        ey[r] = struct.pack("351b", *[rng.randint(-30, 50) for _ in range(351)])
    ey[27] = ey[27][:350] + struct.pack("b", 90)     # out of valid range
    ey[28] = struct.pack("b", -100) + ey[28][1:]     # FILLVAL cell
    mode = {r: 30 for r in range(70) if r != 5}       # record 5 missing
    for r in range(10, 15):
        mode[r] = 15
    gain = {r: 24 for r in range(70)}
    gain[20] = 58
    pg = {r: 64 for r in range(70)}
    pg[25] = 32
    epoch = {r: 63372758400000.0 + 8000.0 * r for r in range(70)}
    freq = [0.0769 * i for i in range(351)]
    data = make_cdf(ey, {"Epoch": epoch, "Mode": mode, "Gain": gain, "PostGap": pg}, freq)

    import hashlib
    fsha = hashlib.sha256(struct.pack("<351f", *freq)).hexdigest()
    selene_wfc.FREQ_SHA256 = fsha
    verify_selene.FREQ_SHA256 = fsha

    c = cdf2.CDF2(data)
    selene_wfc.check_structure(c)
    recs, size = c.records("Ey")
    assert size == 351 and sorted(recs) == sorted(ey), sorted(recs)
    assert all(recs[r] == ey[r] for r in ey)
    assert c.scalar_records("Mode") == mode
    assert c.var_attrs("Ey")["FILLVAL"] == -100
    kept, cnt, epochs = selene_wfc.extract(c)
    want = {"ey_records": 60, "missing_aux": 1, "other_state": 6, "postgap_error": 1,
            "out_of_valid_range": 2, "kept": 50}
    assert dict(cnt) == want, dict(cnt)
    want_keep = [r for r in sorted(ey) if r not in (5, 10, 11, 12, 13, 14, 20, 25, 27, 28)]
    assert [r for r, _ in kept] == want_keep
    assert epochs[0] == epoch[0]
    assert selene_wfc.epoch_iso(63372758400000.0) == "2008-03-15T00:00:00", selene_wfc.epoch_iso(63372758400000.0)

    rows, vcnt, dec = verify_selene.derive(data)
    assert {k: v for k, v in vcnt.items() if v} == want, dict(vcnt)
    assert rows == [ey[r] for r in want_keep]
    assert dec == "kept"   # exactly MIN_ROWS = 50 rows

    # one fewer valid row -> few_rows
    gain2 = dict(gain)
    gain2[0] = 48
    d2 = make_cdf(ey, {"Epoch": epoch, "Mode": mode, "Gain": gain2, "PostGap": pg}, freq)
    assert verify_selene.derive(d2)[2] == "few_rows"
    assert selene_wfc.extract(cdf2.CDF2(d2))[1]["kept"] == 49

    # refused / corrupt inputs
    ccr = data[:4] + bytes.fromhex("cccc0001") + data[8:]
    expect_fail(lambda: cdf2.CDF2(ccr), cdf2.CDFUnsupported, "CCR (cdf2)")
    expect_fail(lambda: verify_selene.derive(ccr), verify_selene.Unsupported, "CCR (verify)")
    v3 = bytes.fromhex("cdf30001") + data[4:]
    expect_fail(lambda: cdf2.CDF2(v3), cdf2.CDFError, "v3 magic (cdf2)")
    expect_fail(lambda: verify_selene.derive(v3), verify_selene.Bad, "v3 magic (verify)")
    trunc = data[:len(data) - 500]
    expect_fail(lambda: selene_wfc.extract(cdf2.CDF2(trunc)), cdf2.CDFError, "truncated (cdf2)")
    expect_fail(lambda: verify_selene.derive(trunc), verify_selene.Bad, "truncated (verify)")
    comp = make_cdf(ey, {"Epoch": epoch, "Mode": mode, "Gain": gain, "PostGap": pg}, freq, mode_flags=5)
    expect_fail(lambda: cdf2.CDF2(comp).records("Ey"), cdf2.CDFUnsupported, "compressed var (cdf2)")
    expect_fail(lambda: verify_selene.derive(comp), verify_selene.Unsupported, "compressed var (verify)")
    badfreq = make_cdf(ey, {"Epoch": epoch, "Mode": mode, "Gain": gain, "PostGap": pg},
                       [x + 1 for x in freq])
    expect_fail(lambda: selene_wfc.check_structure(cdf2.CDF2(badfreq)), cdf2.CDFError, "freq grid (cdf2)")
    expect_fail(lambda: verify_selene.derive(badfreq), verify_selene.Bad, "freq grid (verify)")
    print("selftest OK: synthetic CDF 2.7 (nested + chained VXR, record gaps, UIR), "
          f"keep counts {dict(cnt)}")


if __name__ == "__main__":
    main()
