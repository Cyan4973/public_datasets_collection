"""Self-test of the build parser/QC, the verify QC and the decoders on synthetic input.

usage: selftest.py <work dir>

1. Synthesizes one daily member CSV (CRLF, real header) with mainline loops
   that exercise every QC branch plus a non-mainline loop, zips it with
   method 8 (Deflate), streams it back through `unzip -p` exactly as build.py
   does, and checks the build-side reasons and values.
   The same-day selection (build.select_day: byte-identical and
   same-cabinet/direction partial-copy rejection) runs on a synthetic
   cabinet/direction map.
2. Runs verify.py's independent qc() and select_day() on the same rows and
   requires the same kept set and identical little-endian bytes.
3. Checks deflate64.inflate on a raw zlib (wbits=-15) stream in plain DEFLATE
   mode, and pins.time_grid() endpoints.
"""

import csv
import io
import os
import random
import struct
import subprocess
import sys
import zipfile
import zlib
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import deflate64  # noqa: E402
import loopday  # noqa: E402
import pins  # noqa: E402
import verify  # noqa: E402

N = pins.ROWS_PER_DAY
DATE = "20111026"
GRID = pins.time_grid()


def traffic(rng, lattice3=False):
    out = []
    for i in range(N):
        hour = i * 20 / 3600
        # smooth (uniform) non-zero values over 1..200: no edge inside the
        # dip-test window 10..60
        base = 0 if 1 <= hour < 4 and rng.random() < 0.5 else 1 + int(200 * rng.random())
        if lattice3 and base:
            base = 3 * (base // 3) if rng.random() < 0.85 else base
        elif base and base % 3 == 0 and rng.random() < 0.7:
            base += 1
        out.append(min(base, 1200))
    return out


def coarse(rng, k, share=None):
    """Non-zero values (all >= 64) mostly off the 3-lattice; a share sits on a coarse lattice:
    k=21 -> multiples of 21 (default 30 %), k=7 -> 7j or 7j+1 off the 3-lattice
    (default 60 %). Remaining values avoid multiples of 3 and v % 7 in {0, 1}."""
    share = (0.30 if k == 21 else 0.60) if share is None else share
    out = []
    for i in range(N):
        if rng.random() < share:
            while True:
                v = 21 * rng.randint(4, 9) if k == 21 else 7 * rng.randint(10, 28) + rng.randint(0, 1)
                if k == 21 or v % 3:
                    break
        else:
            while True:
                # all values >= 64 so no dip-test window (10..60 +- 3) is eligible
                v = rng.randint(64, 200)
                if v % 3 and v % 7 > 1:
                    break
        out.append(v)
    return out


def lattice115(rng):
    """~11.5-scan lattice (loops 1316/1317/1777/1778 shape): non-zero values
    round(11.5*k), k=1..30, +-1 jitter on ~10 % of values."""
    out = []
    for i in range(N):
        hour = i * 20 / 3600
        if 1 <= hour < 4 and rng.random() < 0.5:
            out.append(0)
            continue
        v = round(11.5 * rng.randint(1, 30))
        if rng.random() < 0.10:
            v += rng.choice((-1, 1))
        out.append(v)
    return out


def fine_comb(rng):
    """Fine comb (loops 2923-2961 shape): non-zero values round(1.171875*k),
    k=9..170, i.e. one integer missing about every 7."""
    out = []
    for i in range(N):
        hour = i * 20 / 3600
        if 1 <= hour < 4 and rng.random() < 0.5:
            out.append(0)
        else:
            out.append(round(1.171875 * rng.randint(9, 170)))
    return out


def copy_of(rng, base, frac):
    """Copy `base` at about `frac` of positions, otherwise a different value."""
    out = []
    for v in base:
        if rng.random() < frac:
            out.append(v)
        else:
            w = 1 + int(200 * rng.random())
            out.append(w if w != v else w + 1)
    return out


def rows_for(lid, vals, flags=None, has=None, drop=None):
    lines = []
    for i, v in enumerate(vals):
        if drop is not None and i == drop:
            continue
        f = flags[i] if flags else 0
        h = has[i] if has else 1
        lines.append("%d,%s,%s,%d,%s,%d,%d" % (lid, GRID[i], DATE, h, v, f, 3))
    return lines


def main():
    work = sys.argv[1]
    os.makedirs(work, exist_ok=True)
    rng = random.Random(1234)
    good = traffic(rng)
    cases = {}
    cases[1] = ("kept", rows_for(1, good))
    lat = traffic(rng, lattice3=True)
    cases[2] = ("lattice3_class", rows_for(2, lat))
    fl = [0] * N
    for i in range(0, 40):
        fl[i * 7] = 3
    fl[999] = 1
    fl[1500] = 2
    fl[2000] = 3
    cases[3] = ("kept", rows_for(3, traffic(rng), flags=fl))           # 43 soft flags <= 43
    fl2 = [0] * N
    for i in range(0, 44):
        fl2[i * 7] = 3
    cases[4] = ("flag_share", rows_for(4, traffic(rng), flags=fl2))
    fl3 = [0] * N
    fl3[100] = 7
    cases[5] = ("hard_flag", rows_for(5, traffic(rng), flags=fl3))
    v6 = traffic(rng)
    v6[50] = 1218
    cases[6] = ("out_of_range", rows_for(6, v6))
    cases[7] = ("time_grid", rows_for(7, traffic(rng), drop=10))
    cases[8] = ("fill", rows_for(8, [0] * (N - 100) + traffic(rng)[:100]))
    v9 = traffic(rng)
    v9[2000:2200] = [77] * 200
    cases[9] = ("stuck", rows_for(9, v9))
    v10 = [(i % 40) + 1 for i in range(N)]
    v10 = [v if v % 3 else v + 1 for v in v10]
    cases[10] = ("low_distinct", rows_for(10, v10))
    h11 = [1] * N
    h11[5] = 0
    cases[11] = ("no_data", rows_for(11, traffic(rng), has=h11))
    cases[12] = ("duplicate_of_lower_loopid", rows_for(12, good))  # same bytes as loop 1
    cases[13] = ("coarse_lattice", rows_for(13, coarse(rng, 21)))   # 30 % multiples of 21
    cases[14] = ("coarse_lattice", rows_for(14, coarse(rng, 7)))    # 60 % at 7k / 7k+1
    cases[19] = ("kept", rows_for(19, coarse(rng, 7, share=0.45)))  # 45 % at 7k / 7k+1 stays
    cases[20] = ("coarse_lattice", rows_for(20, lattice115(rng)))   # dip test only
    cases[21] = ("kept", rows_for(21, fine_comb(rng)))              # fine comb stays
    # same-cabinet/direction partial copies (cabinet CABX): 15 is the original
    base = traffic(rng)
    cases[15] = ("kept", rows_for(15, base))
    v16 = copy_of(rng, base, 0.40)
    cases[16] = ("near_duplicate_of_lower_loopid", rows_for(16, v16))
    cases[17] = ("kept", rows_for(17, copy_of(rng, base, 0.10)))    # below threshold
    cases[18] = ("kept", rows_for(18, copy_of(rng, base, 0.40)))    # other direction
    nonmain = rows_for(999, traffic(rng))
    mainline = {str(k) for k in cases}

    text = "\r\n".join([pins.CSV_HEADER] + sum((c[1] for c in cases.values()), []) + nonmain) + "\r\n"
    zpath = os.path.join(work, "selftest_member.zip")
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("WSDOT_20Sec-2011-10-26.csv", text)
    proc = subprocess.Popen(["unzip", "-p", zpath, "WSDOT_20Sec-2011-10-26.csv"], stdout=subprocess.PIPE)
    loops, st = loopday.parse_member(proc.stdout, DATE, mainline)
    proc.stdout.close()
    assert proc.wait() == 0
    assert st["lines"] == len(text.split("\r\n")) - 2, st
    assert set(loops) == set(cases), sorted(loops)

    # synthetic cabinet/direction map: 15-17 share CABX/NB, 18 is CABX/SB,
    # every other loop has its own cabinet
    cab_dir = {lid: ("C%d" % lid, "NB") for lid in cases}
    cab_dir.update({15: ("CABX", "NB"), 16: ("CABX", "NB"), 17: ("CABX", "NB"), 18: ("CABX", "SB")})
    info = {str(lid): {"cabinet": c, "direction": d} for lid, (c, d) in cab_dir.items()}

    post_eval = {"duplicate_of_lower_loopid", "near_duplicate_of_lower_loopid"}
    dip_seen = {}
    for lid in sorted(loops):
        reason, m = loopday.evaluate(loops[lid])
        want = cases[lid][0]
        got = reason or "kept"
        if want in post_eval:
            want = "kept"
        assert got == want, "build evaluate loop %d: got %s want %s (%r)" % (lid, got, want, m)
        if "dip_fraction" in m:
            dip_seen[lid] = m
    # case 20 passes mult3 / mult21 / mod7 and is rejected by the dip test alone
    m20 = dip_seen[20]
    assert m20["mult3_share_nonzero"] <= pins.MAX_MULT3_SHARE, m20
    assert m20["mult21_share_nonzero"] <= pins.MAX_MULT21_SHARE, m20
    assert m20["mod7_01_share_nonzero"] <= pins.MAX_MOD7_01_SHARE, m20
    assert m20["dip_fraction"] > pins.MAX_DIP_NUM / pins.MAX_DIP_DEN, m20
    m21 = dip_seen[21]
    assert 0.05 < m21["dip_fraction"] <= pins.MAX_DIP_NUM / pins.MAX_DIP_DEN and m21["dip_eligible"] > 40, m21
    for lid, c in cases.items():
        if c[0] == "kept":
            assert dip_seen[lid]["dip_eligible"] > 0 or lid == 19, (lid, dip_seen[lid])
    vals20 = [int(r.split(",")[4]) for r in cases[20][1]]
    vals21 = [int(r.split(",")[4]) for r in cases[21][1]]
    assert verify.dip_rejects(vals20) and not verify.dip_rejects(vals21)
    stats = build.new_stats()
    reasons = Counter()
    build_kept = {lid: blob for (lid, _ld, _m, blob, _d) in
                  build.select_day(DATE, loops, info, stats, reasons)}
    want_kept = {lid for lid, c in cases.items() if c[0] == "kept"}
    assert set(build_kept) == want_kept, (sorted(build_kept), sorted(want_kept))
    assert reasons == Counter(c[0] for c in cases.values() if c[0] != "kept"), reasons
    assert build_kept[1] == struct.pack("<%dH" % N, *good)
    nd = stats["near_dups"]
    assert [(d["loop_id"], d["of_loop_id"]) for d in nd] == [(16, 15)] and 0.3 < nd[0]["share"] < 0.5, nd
    assert stats["max_kept_near_dup_share"]["loop_id"] == 17, stats["max_kept_near_dup_share"]
    assert 0.05 < stats["max_kept_near_dup_share"]["share"] < 0.2

    per = {}
    for row in csv.reader(io.StringIO(text, newline="")):
        if row and row[0] in mainline:
            per.setdefault(int(row[0]), []).append(row)
    for lid in sorted(per):
        ok, res = verify.qc(per[lid], DATE)
        want = cases[lid][0]
        if (want in ("kept",) or want in post_eval) != ok or (not ok and res != want):
            raise AssertionError("verify qc loop %d: got %s want %s" % (lid, res if not ok else "kept", want))
    ver_kept = {lid: struct.pack("<%dH" % N, *v)
                for lid, v in verify.select_day(per, DATE, cab_dir).items()}
    assert ver_kept == build_kept, (sorted(ver_kept), sorted(build_kept))

    raw = text.encode()
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    out, info = deflate64.inflate(comp, deflate64=False)
    assert info["complete"] and bytes(out) == raw
    assert GRID[0] == "000000" and GRID[1] == "000020" and GRID[-1] == "235940" and len(GRID) == N
    assert pins.member_date("WSDOT_20Sec-2011-10-26.csv") == "20111026"
    os.remove(zpath)
    print("selftest ok cases=%d kept=%s" % (len(cases), sorted(build_kept)))


if __name__ == "__main__":
    main()
