#!/usr/bin/env python3
"""Synthetic self-test for s5p_qa.py (run by build.sh before decoding).

Covers: the HDF5 Fletcher-32 implementation against an independent modular
formulation (even/odd lengths, >360-word blocks, all-0xFF data), the chunk
unfilter path (fletcher32 trailer check, deflate, size check) on synthetic
chunks including corrupted ones, the sparse byte-range source imported from
the HCHO recipe, the content-rule boundaries, the strict RPRO/020400 key
filter and the slot / candidate-order rule.
"""
from __future__ import annotations

import random
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import s5p_qa as Q  # noqa: E402

h5lite = Q.h5lite


def fletcher_mod(data: bytes) -> tuple[int, int]:
    """Plain modular Fletcher-32 over big-endian 16-bit words (residues)."""
    if len(data) % 2:
        data = data + b"\x00"
    s1 = s2 = 0
    for i in range(0, len(data), 2):
        s1 = (s1 + ((data[i] << 8) | data[i + 1])) % 65535
        s2 = (s2 + s1) % 65535
    return s1, s2


def expect_error(fn, *args) -> None:
    try:
        fn(*args)
    except h5lite.H5Error:
        return
    raise AssertionError(f"{fn.__name__} did not raise")


def test_fletcher(rng: random.Random) -> None:
    cases = [b"", b"\x01", b"\x01\x02", b"\xff" * 1001, b"\xff" * 2000, b"\x00" * 77]
    cases += [bytes(rng.getrandbits(8) for _ in range(n)) for n in (3, 359 * 2, 720, 721, 722, 5000, 12345)]
    for data in cases:
        f = Q.fletcher32(data)
        s1, s2 = f & 0xFFFF, f >> 16
        assert (s1 % 65535, s2 % 65535) == fletcher_mod(data), len(data)
    # HDF5 reference: the 2018-06-15 probe chunk trailer d9be4c50 is checked on
    # real data by check-downloads; here a fixed small vector pins byte order.
    assert Q.fletcher32(b"\x01\x02\x03\x04") == ((0x0102 + (0x0102 + 0x0304)) << 16) | (0x0102 + 0x0304)


def make_chunk(values: bytes, level: int = 3) -> bytes:
    body = zlib.compress(values, level)
    return body + Q.fletcher32(body).to_bytes(4, "little")


def test_unfilter(rng: random.Random) -> None:
    rows = 7
    vals = bytes(rng.choice((0, 0, 100, 74, 73, 255)) for _ in range(rows * Q.NCOLS))
    chunk = make_chunk(vals)
    assert Q.unfilter_chunk(chunk, rows * Q.NCOLS) == vals
    expect_error(Q.unfilter_chunk, chunk, rows * Q.NCOLS + 1)  # size check
    bad = bytearray(chunk)
    bad[10] ^= 0x01
    expect_error(Q.unfilter_chunk, bytes(bad), rows * Q.NCOLS)  # fletcher mismatch
    bad = bytearray(chunk)
    bad[-1] ^= 0x80
    expect_error(Q.unfilter_chunk, bytes(bad), rows * Q.NCOLS)  # trailer corrupted
    big_endian_trailer = chunk[:-4] + chunk[-4:][::-1]
    if big_endian_trailer != chunk:
        expect_error(Q.unfilter_chunk, big_endian_trailer, rows * Q.NCOLS)


def test_sparse() -> None:
    blob = bytes(range(256)) * 4
    src = Q.SparseSource(len(blob), segments=[(0, blob[:100]), (512, blob[512:700])])
    assert src.read(10, 20) == blob[10:20]
    assert src.read(600, 700) == blob[600:700]
    assert src[515] == blob[515]
    expect_error(src.read, 90, 110)
    expect_error(src.read, 300, 301)
    # h5lite's struct shim reads through the sparse view
    assert h5lite.struct.unpack_from("<I", src, 4) == (int.from_bytes(blob[4:8], "little"),)


def prof_of(values: bytes) -> dict:
    return Q.profile(values)


def test_content_rule() -> None:
    base = bytes(range(0, 20)) * 5  # 100 codes, 20 distinct
    good = base + bytes([100] * 60)
    assert Q.content_problems(prof_of(good)) == []
    # modal share exactly 0.80 fails, just below passes
    n = 1000
    vals = bytes([100] * 800) + bytes(i % 20 + 1 for i in range(200))
    assert any("modal" in p for p in Q.content_problems(prof_of(vals)))
    vals = bytes([100] * 799) + bytes(i % 20 + 1 for i in range(201))
    assert Q.content_problems(prof_of(vals)) == [], Q.content_problems(prof_of(vals))
    assert len(vals) == n
    # out-of-range code (101..254) fails; 255 fill is allowed up to 10%
    assert any("outside" in p for p in Q.content_problems(prof_of(good + bytes([101]))))
    with_fill = good + bytes([255] * 10)
    assert Q.content_problems(prof_of(with_fill)) == []
    assert any("fill" in p for p in Q.content_problems(prof_of(good + bytes([255] * 30))))
    # too few distinct codes
    assert any("distinct" in p for p in Q.content_problems(prof_of(bytes([0, 100, 74]) * 100)))
    # mostly zeros
    zeros = bytes([0] * 790) + bytes(i % 20 + 1 for i in range(210))
    assert Q.content_problems(prof_of(zeros)) == []
    zeros = bytes([0] * 780) + bytes([255] * 50) + bytes(i % 20 + 1 for i in range(170))
    assert any("1..100" in p for p in Q.content_problems(prof_of(zeros)))
    p = prof_of(with_fill)
    assert p["fill_count"] == 10 and p["zero_count"] == 5 and p["max_non_fill"] == 100


def test_keys_and_slots() -> None:
    day = "RPRO/L2__NO2___/2018/05/01/"
    ok = day + "S5P_RPRO_L2__NO2____20180501T100953_20180501T115123_02838_03_020400_20221208T153406.nc"
    assert Q.KEY_RE.match(ok)
    for bad in (
        day + "S5P_RPRO_L2__NO2____20180501T100854_20180501T115222_02838_01_010202_20190201T182725.nc",
        "RPRO/L2__NO2___/2024/01/27/S5P_RPRO_L2__NO2____20240127T011200_20240127T025528_32584_03_020600_20240403T153451.nc",
        "OFFL/L2__NO2___/2022/08/01/S5P_OFFL_L2__NO2____20220801T100953_20220801T115123_24860_03_020400_20220803T153406.nc",
        day + "S5P_RPRO_L2__HCHO___20180501T100953_20180501T115123_02838_03_020400_20221208T153406.nc",
        ok + ".cdl",
    ):
        assert not Q.KEY_RE.match(bad), bad

    def entry(key, size=1, etag="e-2"):
        return f"<Contents><Key>{key}</Key><ETag>&quot;{etag}&quot;</ETag><Size>{size}</Size></Contents>"

    k1 = day + "S5P_RPRO_L2__NO2____20180501T082823_20180501T100953_02837_03_020400_20221208T153349.nc"
    k2 = ok
    k3 = day + "S5P_RPRO_L2__NO2____20180430T235953_20180501T014321_02832_03_020400_20190201T165108.nc"
    k4 = day + "S5P_RPRO_L2__NO2____20180501T100854_20180501T115222_02838_01_010202_20190201T182725.nc"
    xml = "<ListBucketResult><IsTruncated>false</IsTruncated>" + "".join(
        entry(k) for k in (k1, k3, k4, k2)) + "</ListBucketResult>"
    cands = Q.parse_listing(xml, day)
    # k3 starts the previous day, k4 is processor 010202: both dropped;
    # 10:09:53 is closer to 10:00 than 08:28:23
    assert [c["key"] for c in cands] == [k2, k1], [c["key"] for c in cands]
    assert cands[0]["etag"] == "e-2" and cands[0]["start_time"] == "100953"
    try:
        Q.parse_listing(xml.replace("false", "true"), day)
    except SystemExit:
        pass
    else:
        raise AssertionError("truncated listing accepted")
    days = Q.slot_days()
    assert len(days) == Q.SAMPLE_COUNT == 129
    assert days[0] == Q.FIRST_DAY and days[-1] <= Q.LAST_DAY < days[-1] + Q.dt.timedelta(days=Q.STEP_DAYS)
    assert Q.SWITCH_DAY not in days
    assert Q.era_for("20190805") == "7km" and Q.era_for("20190806") == "5.5km"


def main(quiet: bool = False) -> None:
    rng = random.Random(20261224)
    test_fletcher(rng)
    test_unfilter(rng)
    test_sparse()
    test_content_rule()
    test_keys_and_slots()
    if not quiet:
        print("selftest_s5p_qa: ok")
    else:
        print("selftest_s5p_qa: ok (fletcher32, unfilter, sparse view, content rule, keys/slots)")


if __name__ == "__main__":
    main()
