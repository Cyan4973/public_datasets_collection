#!/usr/bin/env python3
"""Synthetic self-test of the SEM-2 record parsers (builder and verifier).

Builds synthetic 2544-byte archive records with known codes, pad flags,
status bytes and frame counters, then checks that
  * sem2.extract_day / sem2.record_flags (stride slices, offset tables) and
  * verify_samples' arithmetic offsets and record_usable
both reproduce a third, literal transcription of the unpackSem2_v2.c loops
(running mp0/mp90 counters per 8-s block, mdf[jj][k+1] / mdf[jj][k+10]).
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sem2  # noqa: E402
import verify_samples  # noqa: E402

REC = 2544


def make_record(rng, major, year, doy, msec, sat_id, meped_on=1, ifc=0, bad_minor=False, pad_rate=0.0):
    a = bytearray(rng.getrandbits(8) for _ in range(REC))
    a[8:10] = major.to_bytes(2, "big")
    a[10] = meped_on
    a[12] = ifc
    for g, mdf0 in enumerate((260, 464, 668, 872)):
        ih = 216 + 204 * g
        a[ih:ih + 4] = sat_id.to_bytes(4, "big")
        a[ih + 4:ih + 8] = year.to_bytes(4, "big")
        a[ih + 8:ih + 12] = doy.to_bytes(4, "big")
        a[ih + 12:ih + 16] = (msec + 8000 * g).to_bytes(4, "big")
        for i in range(4):
            mn = 20 * (4 * g + i) + (1 if bad_minor and g == 2 and i == 1 else 0)
            a[252 + 204 * g + 2 * i:254 + 204 * g + 2 * i] = mn.to_bytes(2, "big")
        for n in range(160):
            a[mdf0 + n] = 1 if rng.random() < pad_rate else 0
    return bytes(a)


def c_unpack(arc):
    """Literal transcription of unpackSem2_v2.c for mep0/mep90 (raw code instead of cnvrt)."""
    mdf = [[0] * 40 for _ in range(16)]
    for blk, base in enumerate((260, 464, 668, 872)):
        for i in range(4):
            for n in range(39):
                mdf[4 * blk + i][n] = arc[n + 40 * i + base]
    mep0 = [[None] * 9 for _ in range(16)]
    mep90 = [[None] * 9 for _ in range(16)]
    for j, (b0, b90) in enumerate(((1032, 1068), (1184, 1220), (1336, 1372), (1488, 1524))):
        mp0 = mp90 = 0
        for i in range(4):
            jj = j * 4 + i
            for k in range(9):
                mep0[jj][k] = None if mdf[jj][k + 1] == 1 else arc[mp0 + b0]
                mp0 += 1
        for i in range(4):
            jj = j * 4 + i
            for k in range(9):
                mep90[jj][k] = None if mdf[jj][k + 10] == 1 else arc[mp90 + b90]
                mp90 += 1
    return mep0, mep90


def main():
    rng = random.Random(20261216)
    recs = []
    for r in range(40):
        recs.append(make_record(
            rng, major=(r + 3) % 8, year=2005, doy=227, msec=32000 * r, sat_id=7,
            meped_on=0 if r == 5 else 1, ifc=1 if r in (9, 10) else 0, bad_minor=(r == 17),
            pad_rate=0.02 if r % 4 == 0 else 0.0))
    data = b"".join(recs)
    n = len(recs)
    struct_ok, meped_on, ifc, sat_ids, date_ok = sem2.record_flags(data, n, (2005, 227))
    assert struct_ok == [r != 17 for r in range(n)], struct_ok
    assert dict(sat_ids) == {7: n} and all(date_ok)
    keep = [a and b and not c for a, b, c in zip(struct_ok, meped_on, ifc)]
    assert keep == [r not in (5, 9, 10, 17) for r in range(n)]
    for r in range(n):
        assert verify_samples.record_usable(recs[r], 2005, 227) == keep[r], r
    # an mdf byte outside {0,1} makes the record structurally invalid
    bad = bytearray(recs[1])
    bad[464 + 77] = 2
    assert not verify_samples.record_usable(bytes(bad), 2005, 227)
    assert not sem2.record_flags(bytes(bad), 1, (2005, 227))[0][0]

    unpacked = [c_unpack(a) for a in recs]
    total_drops = 0
    for _sid, tel, k in sem2.SERIES + (("all_p4", 0, 3), ("all_p5", 90, 4)):
        expect = bytearray()
        drops = 0
        for r in range(n):
            if not keep[r]:
                continue
            arr = unpacked[r][0 if tel == 0 else 1]
            for jj in range(16):
                if arr[jj][k] is None:
                    drops += 1
                else:
                    expect.append(arr[jj][k])
        got, got_drops = sem2.extract_day(data, n, keep, tel, k)
        assert got == bytes(expect) and got_drops == drops, (tel, k)
        # verifier's arithmetic offsets
        vexp = bytearray()
        for r in range(n):
            if not keep[r]:
                continue
            rec = recs[r]
            for jj in range(16):
                g, i = divmod(jj, 4)
                if rec[260 + 204 * g + 40 * i + (1 if tel == 0 else 10) + k] == 1:
                    continue
                vexp.append(rec[(1032 if tel == 0 else 1068) + 152 * g + 9 * i + k])
        assert bytes(vexp) == bytes(expect), (tel, k)
        total_drops += drops
    assert total_drops > 0, "synthetic pad flags never exercised"
    assert verify_samples.series_spec("meped_tel90_p6_codes_u8") == (90, 5)
    assert verify_samples.series_spec("meped_tel0_e1_codes_u8") == (0, 6)
    print(f"selftest ok: {n} synthetic records, {len(sem2.SERIES) + 2} channels, {total_drops} pad-flag drops")


if __name__ == "__main__":
    main()
