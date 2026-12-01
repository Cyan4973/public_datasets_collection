#!/usr/bin/env python3
"""Self-test of both byte-offset decoders and the gzip/tar/CBF path on synthetic input.

Usage: python3 -I selftest.py WORKDIR   (writes only under WORKDIR)

1. Decoder unit test: a value list whose deltas hit every escape class at its
   exact boundaries (int8 +-127; -128 and +128 -> int16; +-32767 int16;
   -32768 -> int32; 2**31-1 int32; -2**31 and beyond -> int64). Both decoders
   must reproduce it; truncation, trailing bytes and int32 overflow must fail.
2. Pipeline test: a full-size synthetic 2463x2527 frame (gap lattice -1, a few
   -2, Poisson-like background, spots up to 1e6, every escape class) in a CBF
   member with the pinned regime header, inside a gzip tar that has a './'
   directory, a symlink, a regular non-CBF file and a GNU long-name ('L')
   .cbf member. build's extract_frame and verify's read_member/parse_header/
   decoder must agree byte-exactly; a truncated prefix must report
   "incomplete" (build) / fail (verify); a corrupted binary must fail the
   Content-MD5 check.
"""
from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import io
import struct
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import irrmc_cbf as m  # noqa: E402
import verify_frames as v  # noqa: E402


def encode(values: list[int]) -> bytes:
    out = bytearray()
    prev = 0
    for x in values:
        d = x - prev
        prev = x
        if -127 <= d <= 127:
            out += struct.pack("<b", d)
        elif -32767 <= d <= 32767:
            out += b"\x80" + struct.pack("<h", d)
        elif -2147483647 <= d <= 2147483647:
            out += b"\x80\x00\x80" + struct.pack("<i", d)
        else:
            out += b"\x80\x00\x80\x00\x00\x00\x80" + struct.pack("<q", d)
    return bytes(out)


def expect_fail(fn, label: str) -> None:
    try:
        with contextlib.redirect_stderr(io.StringIO()):   # verify's expected failure message
            fn()
    except (m.SourceError, SystemExit):
        print(f"  ok: {label} rejected")
        return
    raise AssertionError(f"{label} was not rejected")


def unit_test() -> None:
    values = [0, 5, 2, 129, 2, -126, 2, 302, -32465, 302, -32466, 302, 100302, 302,
              2147483647, -1, 2147483647, -2147483648, 0, -2, 7]
    deltas = [b - a for a, b in zip([0] + values, values)]
    for want in (127, -127, -128, 128, 32767, -32767, -32768, 32768, -2147483648, 2147483648, -4294967295):
        assert want in deltas, want
    enc = encode(values)
    assert enc.count(b"\x80\x00\x80\x00\x00\x00\x80") >= 3
    got = m.decode_byte_offset(enc, 0, len(enc), len(values))
    assert list(got) == values, (list(got), values)
    assert v.byte_offset_decode(enc, len(values)) == values
    print("  ok: both decoders reproduce all escape classes")
    expect_fail(lambda: m.decode_byte_offset(enc[:-1], 0, len(enc), len(values)), "build: truncated stream")
    expect_fail(lambda: m.decode_byte_offset(enc + b"\x01", 0, len(enc) + 1, len(values)), "build: trailing byte")
    expect_fail(lambda: m.decode_byte_offset(enc, 0, len(enc), len(values) + 1), "build: count mismatch")
    over = encode([2147483647]) + b"\x01"          # 2**31 - 1 + 1 leaves int32
    expect_fail(lambda: m.decode_byte_offset(over, 0, len(over), 2), "build: int32 overflow")
    expect_fail(lambda: v.byte_offset_decode(enc[:-1], len(values)), "verify: truncated stream")
    expect_fail(lambda: v.byte_offset_decode(enc + b"\x01", len(values)), "verify: trailing byte")
    expect_fail(lambda: v.byte_offset_decode(over, 2), "verify: int32 overflow")


def synthetic_frame() -> list[int]:
    col_gap, row_gap = m.gap_masks()
    vals = []
    state = 12345
    for y in range(m.SLOW):
        for x in range(m.FAST):
            if row_gap[y] or col_gap[x]:
                vals.append(-1)
                continue
            state = (state * 1103515245 + 12345) & 0x7FFFFFFF
            r = state >> 16
            if r % 4001 == 0:
                vals.append(-2)
            elif r % 997 == 0:
                vals.append(1000 + (state % 900000))  # spots, some above 65535 (int32 escape)
            else:
                vals.append(r % 13)                  # Poisson-like background
    # force every escape class somewhere in an active area
    vals[0:6] = [5, 200, -1 + 0, 40000, 900000, 3]
    return vals


HEADER_TEMPLATE = (
    "###CBF: VERSION 1.5, CBFlib v0.7.8 - SLS/DECTRIS PILATUS detectors\r\n\r\n"
    "data_synthetic_00001\r\n\r\n"
    '_array_data.header_convention "SLS_1.0"\r\n'
    "_array_data.header_contents\r\n;\r\n"
    "# Detector: PILATUS 6M, S/N 60-0101 SSRL\r\n"
    "# 2012/May/30 18:23:33.826\r\n"
    "# Pixel_size 172e-6 m x 172e-6 m\r\n"
    "# Silicon sensor, thickness 0.000320 m\r\n"
    "# Exposure_time 0.197700 s\r\n"
    "# Exposure_period 0.200000 s\r\n"
    "# Tau = 110.0e-09 s\r\n"
    "# Count_cutoff 898626 counts\r\n"
    "# Threshold_setting 6000 eV\r\n"
    "# N_excluded_pixels = 1685\r\n"
    "# Excluded_pixels: badpix_mask.tif\r\n"
    "# Flat_field: (nil)\r\n"
    "# Trim_directory: p6m0101_T8p0_vrf_m0p3_090729\r\n"
    "# Wavelength 0.8265 A\r\n"
    "# Energy_range (0, 0) eV\r\n"
    "# Detector_distance 0.20000 m\r\n"
    "# Detector_Voffset 0.00000 m\r\n"
    "# Beam_xy (1231.50, 1263.50) pixels\r\n"
    "# Flux 0.0000 ph/s\r\n"
    "# Filter_transmission 1.0000\r\n"
    "# Start_angle 158.7700 deg.\r\n"
    "# Angle_increment 1.0000 deg.\r\n"
    "# Detector_2theta 0.0000 deg.\r\n"
    "# Polarization 0.990\r\n"
    "# Alpha 0.0000 deg.\r\n"
    "# Kappa 0.0000 deg.\r\n"
    "# Phi 190.0000 deg.\r\n"
    "# Chi 0.0000 deg.\r\n"
    "# Oscillation_axis X, CW\r\n"
    "# N_oscillations 1\r\n;\r\n\r\n"
    "_array_data.data\r\n;\r\n"
    "--CIF-BINARY-FORMAT-SECTION--\r\n"
    "Content-Type: application/octet-stream;\r\n"
    '     conversions="x-CBF_BYTE_OFFSET"\r\n'
    "Content-Transfer-Encoding: BINARY\r\n"
    "X-Binary-Size: {size}\r\n"
    "X-Binary-ID: 1\r\n"
    'X-Binary-Element-Type: "signed 32-bit integer"\r\n'
    "X-Binary-Element-Byte-Order: LITTLE_ENDIAN\r\n"
    "Content-MD5: {md5}\r\n"
    "X-Binary-Number-of-Elements: 6224001\r\n"
    "X-Binary-Size-Fastest-Dimension: 2463\r\n"
    "X-Binary-Size-Second-Dimension: 2527\r\n"
    "X-Binary-Size-Padding: 4095\r\n\r\n"
)


def make_member(binary: bytes) -> tuple[bytes, str]:
    md5 = base64.b64encode(hashlib.md5(binary).digest()).decode()
    head = HEADER_TEMPLATE.format(size=len(binary), md5=md5).encode("ascii")
    tail = b"\0" * 4095 + b"\r\n--CIF-BINARY-FORMAT-SECTION----\r\n;\r\n\r\n"
    return head + m.BINARY_MARKER + binary + tail, md5


def make_tgz(member_name: str, member: bytes) -> bytes:
    bio = io.BytesIO()
    with gzip.GzipFile(fileobj=bio, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar:
            d = tarfile.TarInfo("./"); d.type = tarfile.DIRTYPE; d.mode = 0o755; tar.addfile(d)
            s = tarfile.TarInfo("./latest.cbf"); s.type = tarfile.SYMTYPE; s.linkname = "x.cbf"; tar.addfile(s)
            f = tarfile.TarInfo("./.IsUploaded"); f.size = 3; tar.addfile(f, io.BytesIO(b"yes"))
            ti = tarfile.TarInfo(member_name); ti.size = len(member); tar.addfile(ti, io.BytesIO(member))
            g = tarfile.TarInfo("./next.cbf"); g.size = 4; tar.addfile(g, io.BytesIO(b"next"))
    return bio.getvalue()


def pipeline_test(work: Path) -> None:
    vals = synthetic_frame()
    binary = encode(vals)
    member, md5 = make_member(binary)
    name = "./" + "long_directory_name_" * 6 + "/synthetic_1_00001.cbf"
    assert len(name) > 100
    tgz = make_tgz(name, member)
    raw_tar = gzip.decompress(tgz)
    assert b"././@LongLink" in raw_tar, "GNU long-name header not exercised"
    expected = b"".join(x.to_bytes(4, "little", signed=True) for x in vals)
    pin = {
        "project": "SYN00001_0abc", "url": "https://example.invalid/x.tz", "archive_size": str(len(tgz)),
        "doi": "10.18430/x", "member": name, "member_size": str(len(member)),
        "cbf_timestamp": "2012/May/30 18:23:33.826", "exposure_s": "0.197700", "exposure_period_s": "0.200000",
        "count_cutoff": "898626", "n_excluded_pixels": "1685", "wavelength_a": "0.8265", "distance_m": "0.20000",
        "beam_xy_px": "1231.50, 1263.50", "start_angle_deg": "158.7700", "angle_increment_deg": "1.0000",
        "binary_size": str(len(binary)), "content_md5": md5,
    }
    m.load_pins = lambda: [pin]  # type: ignore[assignment]

    pixels, report = m.extract_frame(pin["project"], tgz)
    assert pixels == expected, "build pixels differ"
    print(f"  ok: build extract_frame byte-exact ({len(tgz)} B tgz, gzip members {report['gzip_members_completed']})")
    st = m.frame_stats(pixels)
    m.check_stats(st, "synthetic")
    assert st["gap_pixels_not_minus1"] == 0 and st["pixels_gt_65535"] > 0 and st["count_minus2"] > 0
    print(f"  ok: build stats {st['min']}..{st['max']} -2={st['count_minus2']} >65535={st['pixels_gt_65535']}")

    half = tgz[: len(tgz) // 2]
    got, _ = m.extract_frame(pin["project"], half)
    assert got is None, "truncated prefix not reported incomplete"
    print("  ok: build reports a truncated prefix as incomplete")
    tiny = tgz[:200]
    got, _ = m.extract_frame(pin["project"], tiny)
    assert got is None
    print("  ok: build reports a prefix before the first member as incomplete")

    bad = bytearray(member)
    pos = member.index(m.BINARY_MARKER) + 4 + 1000
    bad[pos] ^= 0x01
    expect_fail(lambda: m.extract_frame(pin["project"], make_tgz(name, bytes(bad))), "build: corrupted binary (Content-MD5)")
    wrong = member.replace(b"S/N 60-0101 SSRL", b"S/N 60-0113 SSRL")
    expect_fail(lambda: m.extract_frame(pin["project"], make_tgz(name, wrong)), "build: other detector serial")

    work.mkdir(parents=True, exist_ok=True)
    full = work / "SYN.tgz.prefix"
    full.write_bytes(tgz)
    vm = v.read_member(full, name, len(member))
    off, nbytes, vmd5 = v.parse_header(vm, pin)
    vals2 = v.byte_offset_decode(vm[off:off + nbytes], v.NPIX)
    assert vals2 == vals, "verify decode differs"
    vst = v.stats_of(vals2)
    assert vst["m1"] == st["count_minus1"] and vst["m2"] == st["count_minus2"] and vst["bad_gap"] == 0
    assert vst["median_active"] == st["median_active"] and vst["gt65535"] == st["pixels_gt_65535"]
    print("  ok: verify path (GzipFile + tarfile + own decoder) byte-exact, stats agree")
    trunc = work / "SYN_trunc.tgz.prefix"
    trunc.write_bytes(half)
    expect_fail(lambda: v.read_member(trunc, name, len(member)), "verify: truncated prefix")


def main() -> int:
    work = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/autocollect/irrmc_cbf_selftest")
    print("unit test")
    unit_test()
    print("pipeline test")
    pipeline_test(work)
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
