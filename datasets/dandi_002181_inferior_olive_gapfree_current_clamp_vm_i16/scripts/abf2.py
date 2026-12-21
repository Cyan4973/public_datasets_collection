#!/usr/bin/env python3
"""Minimal pure-stdlib Axon Binary Format 2 (ABF2) header reader.

Only what this recipe needs: the 512-byte FileInfo block, the 18-entry section
table at byte 76, the Protocol section (operation mode, sample interval, ADC
range/resolution), the ADC section (128 bytes per entry: gains, scale factor,
string indices) and the Strings section (44-byte 'SSCH' header followed by
NUL-separated strings, addressed with 1-based indices).

Layout follows the public pCLAMP ABF2 structures (ABFFIO "abf2headr.h"),
the same offsets used by pyabf. `selftest()` builds a synthetic ABF2 file and
checks every field round-trips.
"""
import struct

BLOCK = 512
SECTION_NAMES = [
    "Protocol", "ADC", "DAC", "Epoch", "ADCPerDAC", "EpochPerDAC", "UserList",
    "StatsRegion", "Math", "Strings", "Data", "Tag", "Scope", "Delta",
    "VoiceTag", "SynchArray", "Annotation", "Stats",
]
SECTION_TABLE_OFFSET = 76
ADC_ENTRY_BYTES = 128


class ABFError(ValueError):
    pass


def parse_header(buf):
    """Parse an ABF2 header from the first bytes of a file.

    `buf` must hold at least the FileInfo, Protocol, ADC and Strings sections
    (all lie well inside the first 16 KiB for Clampex 10 files). Returns a dict.
    """
    if len(buf) < BLOCK:
        raise ABFError("buffer shorter than one 512-byte block")
    if buf[0:4] != b"ABF2":
        raise ABFError("missing ABF2 signature: %r" % buf[0:4])
    ver = buf[4:8]
    version = "%d.%d.%d.%d" % (ver[3], ver[2], ver[1], ver[0])
    (file_info_size, actual_episodes, start_date, start_time_ms,
     stopwatch) = struct.unpack_from("<IIIII", buf, 8)
    n_file_type, n_data_format, n_simul, n_crc = struct.unpack_from("<hhhh", buf, 28)
    creator_idx, = struct.unpack_from("<I", buf, 60)
    protocol_path_idx, = struct.unpack_from("<I", buf, 72)
    sections = {}
    for i, name in enumerate(SECTION_NAMES):
        blk, nbytes, nent = struct.unpack_from("<IIq", buf, SECTION_TABLE_OFFSET + 16 * i)
        sections[name] = (blk, nbytes, nent)

    def section_bytes(name, entry=0):
        blk, nbytes, nent = sections[name]
        if blk == 0 or nbytes == 0 or nent <= entry:
            raise ABFError("section %s entry %d absent" % (name, entry))
        start = blk * BLOCK + entry * nbytes
        end = start + nbytes
        if end > len(buf):
            raise ABFError("section %s entry %d beyond buffer (%d > %d)" % (name, entry, end, len(buf)))
        return buf[start:end]

    proto = section_bytes("Protocol")
    op_mode, = struct.unpack_from("<h", proto, 0)
    adc_interval_us, = struct.unpack_from("<f", proto, 2)
    adc_range, dac_range = struct.unpack_from("<ff", proto, 110)
    adc_resolution, dac_resolution = struct.unpack_from("<ii", proto, 118)

    # Strings: one entry of nbytes; 'SSCH' header of 44 bytes, then strings.
    sblk, sbytes, scount = sections["Strings"]
    raw = section_bytes("Strings")
    if raw[0:4] != b"SSCH":
        raise ABFError("Strings section lacks SSCH magic")
    n_strings, = struct.unpack_from("<I", raw, 8)
    parts = raw[44:].split(b"\x00")
    strings = [""] + [p.decode("latin-1") for p in parts[:n_strings]]

    def s(idx):
        return strings[idx] if 0 <= idx < len(strings) else ""

    adcs = []
    for k in range(sections["ADC"][2]):
        e = section_bytes("ADC", k)
        (adc_num, tel_enable, tel_instr) = struct.unpack_from("<hhh", e, 0)
        tel_addit_gain, tel_filter, tel_cm = struct.unpack_from("<fff", e, 6)
        tel_mode, = struct.unpack_from("<h", e, 18)
        p2l, seq = struct.unpack_from("<hh", e, 24)
        prog_gain, disp_amp, disp_off, scale, inst_off, sig_gain, sig_off, lp, hp = \
            struct.unpack_from("<fffffffff", e, 28)
        name_idx, units_idx = struct.unpack_from("<ii", e, 74)
        adcs.append({
            "adc_num": adc_num, "telegraph_enable": tel_enable,
            "telegraph_instrument": tel_instr,
            "telegraph_addit_gain": tel_addit_gain, "telegraph_filter": tel_filter,
            "telegraph_mode": tel_mode, "sampling_seq": seq,
            "programmable_gain": prog_gain, "instrument_scale": scale,
            "instrument_offset": inst_off, "signal_gain": sig_gain,
            "signal_offset": sig_off, "name": s(name_idx).strip(),
            "units": s(units_idx).strip(),
        })
    dblk, dbytes, dcount = sections["Data"]
    return {
        "version": version, "file_info_size": file_info_size,
        "actual_episodes": actual_episodes, "start_date": start_date,
        "start_time_ms": start_time_ms, "data_format": n_data_format,
        "operation_mode": op_mode, "adc_interval_us": adc_interval_us,
        "adc_range": adc_range, "adc_resolution": adc_resolution,
        "creator": s(creator_idx), "protocol_path": s(protocol_path_idx),
        "n_adc": len(adcs), "adcs": adcs,
        "data_offset": dblk * BLOCK, "data_elem_bytes": dbytes,
        "data_count": dcount, "sections": sections,
    }


def gain_key(h):
    """The tuple that fixes ADC0's code-to-mV lattice."""
    a = h["adcs"][0]
    return (
        h["adc_range"], h["adc_resolution"], round(a["instrument_scale"], 9),
        a["signal_gain"], a["programmable_gain"], a["telegraph_addit_gain"],
        a["instrument_offset"], a["signal_offset"],
    )


def mv_per_code(h):
    a = h["adcs"][0]
    return (h["adc_range"] / h["adc_resolution"]) / (
        a["instrument_scale"] * a["signal_gain"] * a["programmable_gain"] * a["telegraph_addit_gain"])


# ---------------------------------------------------------------------------
# Synthetic writer for the self-test.

def build_synthetic(adc_specs, data_values, op_mode=3, interval_us=50.0,
                    protocol_path="C:\\x\\dumperModeRecording_ch1_currentClamp.pro"):
    """Return bytes of a small ABF2 file. adc_specs: list of (name, units, scale)."""
    strings = ["Clampex", protocol_path]
    adc_idx = []
    for name, units, _ in adc_specs:
        strings.append(name)
        adc_idx.append((len(strings), None))
        strings.append(units)
        adc_idx[-1] = (adc_idx[-1][0], len(strings))
    sraw = b"SSCH" + struct.pack("<III", 1, len(strings), 0) + b"\x00" * 28
    sraw += b"".join(x.encode("latin-1") + b"\x00" for x in strings)
    blocks = {}
    # block 1 protocol, block 2 ADC, block 3 strings, block 4.. data
    proto = bytearray(512)
    struct.pack_into("<hf", proto, 0, op_mode, interval_us)
    struct.pack_into("<ffii", proto, 110, 10.0, 10.0, 32768, 32768)
    adc = bytearray(ADC_ENTRY_BYTES * len(adc_specs))
    for k, (name, units, scale) in enumerate(adc_specs):
        o = k * ADC_ENTRY_BYTES
        struct.pack_into("<hhh", adc, o, k, 1, 24)
        struct.pack_into("<fff", adc, o + 6, 1.0, 10000.0, 0.0)
        struct.pack_into("<hh", adc, o + 24, k, k)
        struct.pack_into("<fffffffff", adc, o + 28, 1.0, 1.0, 0.0, scale, 0.0, 1.0, 0.0, 10000.0, 0.0)
        struct.pack_into("<ii", adc, o + 74, adc_idx[k][0], adc_idx[k][1])
    blocks[1] = bytes(proto)
    blocks[2] = bytes(adc)
    blocks[3] = sraw
    data = struct.pack("<%dh" % len(data_values), *data_values)
    data_block = 4
    head = bytearray(512)
    head[0:4] = b"ABF2"
    head[4:8] = bytes([0, 0, 6, 2])
    struct.pack_into("<IIIII", head, 8, 512, 0, 20190101, 0, 0)
    struct.pack_into("<hhhh", head, 28, 1, 0, 1, 0)
    struct.pack_into("<I", head, 60, 1)
    struct.pack_into("<I", head, 72, 2)
    table = {
        "Protocol": (1, 512, 1), "ADC": (2, ADC_ENTRY_BYTES, len(adc_specs)),
        "Strings": (3, len(sraw), len(strings)), "Data": (data_block, 2, len(data_values)),
    }
    for i, name in enumerate(SECTION_NAMES):
        blk, nb, ne = table.get(name, (0, 0, 0))
        struct.pack_into("<IIq", head, SECTION_TABLE_OFFSET + 16 * i, blk, nb, ne)
    out = bytearray(head)
    for b in (1, 2, 3):
        chunk = blocks[b]
        chunk += b"\x00" * ((-len(chunk)) % BLOCK)
        out += chunk
    assert len(out) == data_block * BLOCK
    out += data
    out += b"\x00" * ((-len(out)) % BLOCK)
    return bytes(out)


def selftest():
    vals = []
    for k in range(1000):
        vals += [-1500 + (k % 37) - 18, 40 * (k % 5)]
    buf = build_synthetic([("Vm_1_prim", "mV", 0.01), ("Im_1_sec", "pA", 0.0005)], vals)
    h = parse_header(buf)
    assert h["version"] == "2.6.0.0", h["version"]
    assert h["data_format"] == 0 and h["operation_mode"] == 3
    assert abs(h["adc_interval_us"] - 50.0) < 1e-9
    assert h["n_adc"] == 2
    assert h["adcs"][0]["name"] == "Vm_1_prim" and h["adcs"][0]["units"] == "mV"
    assert h["adcs"][1]["name"] == "Im_1_sec" and h["adcs"][1]["units"] == "pA"
    assert abs(h["adcs"][0]["instrument_scale"] - 0.01) < 1e-7
    assert h["creator"] == "Clampex" and "currentClamp" in h["protocol_path"]
    assert h["data_count"] == len(vals) and h["data_elem_bytes"] == 2
    assert h["data_offset"] == 4 * BLOCK
    raw = buf[h["data_offset"]:h["data_offset"] + 2 * h["data_count"]]
    got = struct.unpack("<%dh" % h["data_count"], raw)
    assert list(got[0::2]) == vals[0::2] and list(got[1::2]) == vals[1::2]
    assert abs(mv_per_code(h) - 10.0 / 32768 / 0.01) < 1e-9
    try:
        parse_header(b"ABF " + buf[4:])
    except ABFError:
        pass
    else:
        raise AssertionError("bad signature accepted")
    return True


if __name__ == "__main__":
    selftest()
    print("abf2 selftest ok")
