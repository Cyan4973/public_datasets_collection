#!/usr/bin/env python3
"""Pure-stdlib reader for Axon Binary Format version 1 (ABF 1.8x) headers and
gap-free int16 data, plus the selection rule used by this recipe.

Only the fields this recipe needs are decoded. Offsets follow the Axon
"ABF File Support Pack" ABFHEADER layout for format 1.8 (6144-byte header):

    0    lFileSignature        char[4]  b"ABF "
    4    fFileVersionNumber    float32
    8    nOperationMode        int16    (3 = gap-free)
    10   lActualAcqLength      int32    total ADC samples (all channels)
    16   lActualEpisodes       int32
    36   nFileType             int16    (1 = ABF)
    38   nMSBinFormat          int16    (0 = IEEE floats)
    40   lDataSectionPtr       int32    data offset in 512-byte blocks
    44   lTagSectionPtr        int32    (blocks)
    48   lNumTagEntries        int32
    52   lScopeConfigPtr       int32
    60   lDeltaArrayPtr        int32
    64   lNumDeltas            int32
    68   lVoiceTagPtr          int32
    92   lSynchArrayPtr        int32
    96   lSynchArraySize       int32
    100  nDataFormat           int16    (0 = int16, 1 = float32)
    120  nADCNumChannels       int16
    122  fADCSampleInterval    float32  microseconds (per sample, all channels)
    244  fADCRange             float32  volts
    252  lADCResolution        int32    codes per fADCRange
    378  nADCPtoLChannelMap    int16[16]
    410  nADCSamplingSeq       int16[16]
    442  sADCChannelName       char[16][10]  indexed by physical channel
    602  sADCUnits             char[16][8]
    730  fADCProgrammableGain  float32[16]
    922  fInstrumentScaleFactor float32[16]
    986  fInstrumentOffset     float32[16]
    1050 fSignalGain           float32[16]
    1114 fSignalOffset         float32[16]
    4512 nTelegraphEnable      int16[16]
    4576 fTelegraphAdditGain   float32[16]
    4640 fTelegraphFilter      float32[16]  amplifier lowpass cutoff, Hz

The physical-unit scale is (pyabf convention) pA/code =
    fADCRange / lADCResolution /
    (fInstrumentScaleFactor * fSignalGain * fADCProgrammableGain * addGain)
with addGain = fTelegraphAdditGain when nTelegraphEnable else 1. The recipe
never applies it; it only logs it and uses it as a homogeneity check.
"""
import math
import struct
import sys

HEADER_BYTES = 6144
BLOCK = 512


def _f(b, off):
    return struct.unpack_from("<f", b, off)[0]


def _i16(b, off):
    return struct.unpack_from("<h", b, off)[0]


def _i32(b, off):
    return struct.unpack_from("<i", b, off)[0]


def _s(b, off, n):
    return b[off:off + n].decode("latin-1").strip(" \x00")


def parse_header(b):
    """Parse the first 6144 bytes of an ABF1 file into a dict.

    Raises ValueError when the bytes are not an ABF1 header."""
    if len(b) < HEADER_BYTES:
        raise ValueError("short header: %d bytes" % len(b))
    sig = b[0:4]
    if sig != b"ABF ":
        raise ValueError("not ABF1 (signature %r)" % sig)
    h = {
        "signature": sig.decode("latin-1"),
        "file_version": round(_f(b, 4), 4),
        "operation_mode": _i16(b, 8),
        "actual_acq_length": _i32(b, 10),
        "actual_episodes": _i32(b, 16),
        "file_type": _i16(b, 36),
        "ms_bin_format": _i16(b, 38),
        "data_section_ptr": _i32(b, 40),
        "tag_section_ptr": _i32(b, 44),
        "num_tag_entries": _i32(b, 48),
        "scope_config_ptr": _i32(b, 52),
        "delta_array_ptr": _i32(b, 60),
        "num_deltas": _i32(b, 64),
        "voice_tag_ptr": _i32(b, 68),
        "synch_array_ptr": _i32(b, 92),
        "synch_array_size": _i32(b, 96),
        "data_format": _i16(b, 100),
        "adc_num_channels": _i16(b, 120),
        "adc_sample_interval_us": round(_f(b, 122), 4),
        "adc_range_v": round(_f(b, 244), 6),
        "adc_resolution": _i32(b, 252),
    }
    seq = [_i16(b, 410 + 2 * i) for i in range(16)]
    h["adc_sampling_seq"] = seq
    phys = seq[0]
    if not 0 <= phys < 16:
        raise ValueError("bad physical channel %d" % phys)
    h["physical_channel"] = phys
    h["channel_name"] = _s(b, 442 + 10 * phys, 10)
    h["channel_units"] = _s(b, 602 + 8 * phys, 8)
    h["adc_programmable_gain"] = _f(b, 730 + 4 * phys)
    h["instrument_scale_factor"] = _f(b, 922 + 4 * phys)
    h["instrument_offset"] = _f(b, 986 + 4 * phys)
    h["signal_gain"] = _f(b, 1050 + 4 * phys)
    h["signal_offset"] = _f(b, 1114 + 4 * phys)
    h["telegraph_enable"] = _i16(b, 4512 + 2 * phys)
    h["telegraph_addit_gain"] = _f(b, 4576 + 4 * phys)
    h["telegraph_filter_hz"] = _f(b, 4640 + 4 * phys)
    add = h["telegraph_addit_gain"] if h["telegraph_enable"] else 1.0
    denom = (h["instrument_scale_factor"] * h["signal_gain"]
             * h["adc_programmable_gain"] * add)
    if denom and h["adc_resolution"]:
        h["units_per_code"] = h["adc_range_v"] / h["adc_resolution"] / denom
    else:
        h["units_per_code"] = float("nan")
    h["data_offset_bytes"] = h["data_section_ptr"] * BLOCK
    h["data_bytes"] = h["actual_acq_length"] * 2
    h["data_end_bytes"] = h["data_offset_bytes"] + h["data_bytes"]
    return h


def scale_key(h):
    """Rounded pA-per-code value used to group files into gain regimes."""
    u = h["units_per_code"]
    return "%.6g" % u if math.isfinite(u) else "nan"


def selection_failures(h, file_size=None):
    """Return the list of reasons a header fails the recipe's filter."""
    bad = []
    if h["file_version"] not in (1.83, 1.84):
        bad.append("file_version=%s" % h["file_version"])
    if h["operation_mode"] != 3:
        bad.append("operation_mode=%d" % h["operation_mode"])
    if h["file_type"] != 1:
        bad.append("file_type=%d" % h["file_type"])
    if h["ms_bin_format"] != 0:
        bad.append("ms_bin_format=%d" % h["ms_bin_format"])
    if h["data_format"] != 0:
        bad.append("data_format=%d" % h["data_format"])
    if h["adc_num_channels"] != 1:
        bad.append("adc_num_channels=%d" % h["adc_num_channels"])
    if abs(h["adc_sample_interval_us"] - 100.0) > 1e-3:
        bad.append("adc_sample_interval_us=%s" % h["adc_sample_interval_us"])
    if not h["channel_name"].startswith("Im_prim"):
        bad.append("channel_name=%r" % h["channel_name"])
    if h["channel_units"] != "pA":
        bad.append("channel_units=%r" % h["channel_units"])
    if h["actual_acq_length"] <= 0:
        bad.append("actual_acq_length=%d" % h["actual_acq_length"])
    if h["data_offset_bytes"] < HEADER_BYTES:
        bad.append("data_offset_bytes=%d" % h["data_offset_bytes"])
    # Every other section must start at or after the end of the data.
    for key in ("tag_section_ptr", "scope_config_ptr", "delta_array_ptr",
                "voice_tag_ptr", "synch_array_ptr"):
        p = h[key]
        if p and p * BLOCK < h["data_end_bytes"]:
            bad.append("%s overlaps data" % key)
    if h["synch_array_ptr"] or h["synch_array_size"]:
        bad.append("synch_array present")
    if file_size is not None and file_size < h["data_end_bytes"]:
        bad.append("file_size %d < data_end %d" % (file_size, h["data_end_bytes"]))
    return bad


def read_codes(path, h):
    """Return the raw int16 data section bytes (little-endian) of a gap-free file."""
    with open(path, "rb") as fh:
        fh.seek(h["data_offset_bytes"])
        raw = fh.read(h["data_bytes"])
    if len(raw) != h["data_bytes"]:
        raise ValueError("truncated data section in %s" % path)
    return raw


def make_synthetic(codes, name="Im_primary", units="pA", version=1.84,
                   opmode=3, nchan=1, interval=100.0, dataformat=0,
                   phys=0, ptr_blocks=12, trailer=b"", tag_after=True):
    """Build a synthetic ABF1 file (bytes) for self-tests."""
    b = bytearray(HEADER_BYTES)
    b[0:4] = b"ABF "
    struct.pack_into("<f", b, 4, version)
    struct.pack_into("<h", b, 8, opmode)
    struct.pack_into("<i", b, 10, len(codes))
    struct.pack_into("<f", b, 32, version)
    struct.pack_into("<h", b, 36, 1)
    struct.pack_into("<i", b, 40, ptr_blocks)
    data_end = ptr_blocks * BLOCK + 2 * len(codes)
    if tag_after and trailer:
        struct.pack_into("<i", b, 44, (data_end + BLOCK - 1) // BLOCK)
        struct.pack_into("<i", b, 48, 1)
    struct.pack_into("<h", b, 100, dataformat)
    struct.pack_into("<h", b, 120, nchan)
    struct.pack_into("<f", b, 122, interval)
    struct.pack_into("<f", b, 244, 10.0)
    struct.pack_into("<i", b, 252, 32768)
    seq = [phys] + [-1] * 15
    struct.pack_into("<16h", b, 410, *seq)
    nm = name.encode("latin-1")[:10].ljust(10, b" ")
    b[442 + 10 * phys:452 + 10 * phys] = nm
    un = units.encode("latin-1")[:8].ljust(8, b" ")
    b[602 + 8 * phys:610 + 8 * phys] = un
    struct.pack_into("<f", b, 730 + 4 * phys, 1.0)
    struct.pack_into("<f", b, 922 + 4 * phys, 0.0005)
    struct.pack_into("<f", b, 1050 + 4 * phys, 1.0)
    struct.pack_into("<h", b, 4512 + 2 * phys, 1)
    struct.pack_into("<f", b, 4576 + 4 * phys, 10.0)
    struct.pack_into("<f", b, 4640 + 4 * phys, 3000.0)
    body = bytearray(b)
    body += b"\x00" * (ptr_blocks * BLOCK - HEADER_BYTES)
    body += struct.pack("<%dh" % len(codes), *codes)
    if trailer:
        body += b"\x00" * ((-len(body)) % BLOCK)
        body += trailer
    return bytes(body)


def selftest(tmpdir=None):
    import os
    import tempfile
    codes = [((i * 37) % 4001) - 2000 for i in range(5000)] + [-32768, 32767]
    blob = make_synthetic(codes, trailer=b"TAGS" * 16)
    h = parse_header(blob[:HEADER_BYTES])
    assert h["file_version"] == 1.84, h
    assert h["operation_mode"] == 3 and h["actual_acq_length"] == len(codes)
    assert h["channel_name"] == "Im_primary" and h["channel_units"] == "pA"
    assert h["data_offset_bytes"] == 6144
    assert h["telegraph_filter_hz"] == 3000.0, h["telegraph_filter_hz"]
    expect = 10.0 / 32768 / (0.0005 * 10.0)
    assert abs(h["units_per_code"] / expect - 1.0) < 1e-6, h["units_per_code"]
    assert selection_failures(h, len(blob)) == [], selection_failures(h, len(blob))
    d = tempfile.mkdtemp(dir=tmpdir)
    p = os.path.join(d, "syn.abf")
    with open(p, "wb") as fh:
        fh.write(blob)
    raw = read_codes(p, h)
    assert list(struct.unpack("<%dh" % len(codes), raw)) == codes
    # physical channel 3 indexing
    h3 = parse_header(make_synthetic(codes[:100], phys=3)[:HEADER_BYTES])
    assert h3["physical_channel"] == 3 and h3["channel_name"] == "Im_primary"
    # rejections
    assert "channel_units='mV'" in selection_failures(
        parse_header(make_synthetic(codes, units="mV")[:HEADER_BYTES]))
    assert any(s.startswith("operation_mode") for s in selection_failures(
        parse_header(make_synthetic(codes, opmode=5)[:HEADER_BYTES])))
    assert any(s.startswith("adc_sample_interval") for s in selection_failures(
        parse_header(make_synthetic(codes, interval=200.0)[:HEADER_BYTES])))
    assert any(s.startswith("adc_num_channels") for s in selection_failures(
        parse_header(make_synthetic(codes, nchan=2)[:HEADER_BYTES])))
    assert any(s.startswith("channel_name") for s in selection_failures(
        parse_header(make_synthetic(codes, name="Vm_prime")[:HEADER_BYTES])))
    assert any(s.startswith("file_size") for s in selection_failures(h, len(blob) - 4000))
    try:
        parse_header(b"ABF2" + b"\x00" * 6140)
    except ValueError:
        pass
    else:
        raise AssertionError("ABF2 accepted")
    os.remove(p)
    os.rmdir(d)
    print("abf1 selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
    else:
        import json
        for path in sys.argv[1:]:
            with open(path, "rb") as fh:
                hb = fh.read(HEADER_BYTES)
            try:
                print(json.dumps({"path": path, **parse_header(hb)}))
            except ValueError as e:
                print(json.dumps({"path": path, "error": str(e)}))
