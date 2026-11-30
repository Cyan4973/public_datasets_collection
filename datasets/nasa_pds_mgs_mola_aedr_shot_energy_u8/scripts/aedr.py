"""Pure-stdlib decoder for MGS MOLA AEDR (MGS-M-MOLA-1-AEDR-L0-V1.0) science packets.

Layout (label/molasci.fmt, molascfr.fmt, molascct.fmt; 1-based START_BYTE in
the labels, 0-based offsets here):

* every record is 1230 bytes; the first LABEL_RECORDS records hold the SFDU
  wrapper and the attached PDS3 label
* bytes 0..149   PACKET_CHDO (JPL compressed header data object)
* bytes 150..155 CCSDS primary header; byte 151 = 0x23 (MOLA APID low byte),
  bytes 154..155 = packet length 1073 (MSB)
* bytes 156..159 COARSE_TIME (MSB u32, seconds), byte 161 PACKET_TYPE
  (0 = science mode)
* bytes 292 + 134*f .. for frame f = 0..6 (FRAME_STRUCTURE, molascfr.fmt):
    - +0..79  : 20 x COUNTS container (molascct.fmt), 4 bytes per shot:
                RANGE_TO_SURFACE_TIU_CNTS (MSB u16), FIRST_CH_RCVD_PULSE_ENRGY
                (u8), CHANNEL_NUMBER_PULSE_WIDTH (u8)
    - +80..99 : SHOT_n_LASER_TRANSMITTER_POWR, labelled in swapped pair order
                (shot 2, shot 1, shot 4, shot 3, ...)

The COUNTS container is declared with REPETITIONS = 20 and no swap; the
recipe verified on real packets that its shots are already in time order
(signed shot-to-shot range differences are identical within and across
stored pairs), so energies are emitted in stored order.
"""
from __future__ import annotations

import re

RECORD_BYTES = 1230
FRAME_OFFSET = 292
FRAME_BYTES = 134
FRAMES = 7
SHOTS = 20
SHOTS_PER_PACKET = FRAMES * SHOTS
PACKET_LENGTH_FIELD = 1073
APID_LOW_BYTE = 0x23
LZ_MIN = 40
LZ_MAX = 220

# Day-level acceptance rule (shared with verify.sh, which re-implements it).
MAX_SATURATED_SHARE = 0.50  # energy code 255
MAX_NO_TRIGGER_SHARE = 0.20  # energy code 0
MIN_KEPT_PACKETS = 3000


def parse_label(data: bytes) -> dict:
    head = data[: 8 * RECORD_BYTES].decode("latin-1")
    if not head.startswith("CCSD"):
        raise ValueError("missing SFDU wrapper at file start")
    out = {}
    for key in ("RECORD_BYTES", "LABEL_RECORDS"):
        m = re.search(r"(?m)^\s*%s\s*=\s*(\d+)" % key, head)
        if not m:
            raise ValueError(f"label lacks {key}")
        out[key] = int(m.group(1))
    for key in ("PRODUCT_ID", "MISSION_PHASE_NAME", "DATA_SET_ID", "FILE_NAME"):
        m = re.search(r'(?m)^\s*%s\s*=\s*"?([^"\r\n]+?)"?\s*$' % key, head)
        out[key] = m.group(1).strip() if m else None
    for key in ("START_TIME", "STOP_TIME"):
        m = re.search(r"(?m)^\s*%s\s*=\s*(\S+)" % key, head)
        out[key] = m.group(1) if m else None
    return out


def packet_status(pkt: bytes) -> str:
    """Return 'ok' or a rejection reason for one 1230-byte record."""
    if pkt[161] != 0:
        return "not_science"
    if pkt[151] != APID_LOW_BYTE or int.from_bytes(pkt[154:156], "big") != PACKET_LENGTH_FIELD:
        return "bad_header"
    for f in range(FRAMES):
        base = FRAME_OFFSET + f * FRAME_BYTES + 80
        lz = pkt[base : base + SHOTS]
        if min(lz) < LZ_MIN or max(lz) > LZ_MAX:
            return "laser_power_implausible"
    return "ok"


def packet_energies(pkt: bytes) -> bytes:
    """140 FIRST_CH_RCVD_PULSE_ENRGY bytes, time order (stored order)."""
    out = bytearray(SHOTS_PER_PACKET)
    k = 0
    for f in range(FRAMES):
        base = FRAME_OFFSET + f * FRAME_BYTES
        out[k : k + SHOTS] = pkt[base + 2 : base + 80 : 4]
        k += SHOTS
    return bytes(out)


def packet_ranges(pkt: bytes) -> list[int]:
    out = []
    for f in range(FRAMES):
        base = FRAME_OFFSET + f * FRAME_BYTES
        for s in range(SHOTS):
            out.append(int.from_bytes(pkt[base + 4 * s : base + 4 * s + 2], "big"))
    return out


def pair_order_stats(pkts) -> tuple[float, float, int]:
    """Mean absolute range step within stored pairs vs across pairs.

    For time-ordered shots both means are equal (ratio ~1.0 on real data); a
    pair-swapped layout gives |slope| within pairs and ~3|slope| across
    (ratio ~2.4 when real packets are artificially swapped).
    Returns (mean_within, mean_across, n).
    """
    w = a = 0
    nw = na = 0
    for pkt in pkts:
        r = packet_ranges(pkt)
        for f in range(FRAMES):
            fr = r[f * SHOTS : (f + 1) * SHOTS]
            for k in range(SHOTS - 1):
                if fr[k] and fr[k + 1]:
                    d = abs(((fr[k + 1] - fr[k] + 32768) % 65536) - 32768)
                    if d < 200:
                        if k % 2 == 0:
                            w += d
                            nw += 1
                        else:
                            a += d
                            na += 1
    return (w / nw if nw else 0.0, a / na if na else 0.0, nw + na)


def decode_file(data: bytes):
    """Decode one AEDR file.

    Returns (label, energies bytes, stats dict, kept packet list sample).
    """
    if len(data) % RECORD_BYTES:
        raise ValueError(f"size {len(data)} not a multiple of {RECORD_BYTES}")
    label = parse_label(data)
    if label["RECORD_BYTES"] != RECORD_BYTES:
        raise ValueError("label RECORD_BYTES != 1230")
    nrec = len(data) // RECORD_BYTES
    stats = {"records": nrec, "label_records": label["LABEL_RECORDS"], "kept_packets": 0,
             "not_science": 0, "bad_header": 0, "laser_power_implausible": 0, "non_increasing_time": 0}
    out = bytearray()
    last_time = -1
    probe = []
    for i in range(label["LABEL_RECORDS"], nrec):
        pkt = data[i * RECORD_BYTES : (i + 1) * RECORD_BYTES]
        st = packet_status(pkt)
        if st != "ok":
            stats[st] += 1
            continue
        t = int.from_bytes(pkt[156:160], "big")
        if t <= last_time:
            stats["non_increasing_time"] += 1
            continue
        last_time = t
        out += packet_energies(pkt)
        stats["kept_packets"] += 1
        if stats["kept_packets"] % 20 == 1:
            probe.append(pkt)
    return label, bytes(out), stats, probe


def day_rule(energies: bytes, kept_packets: int) -> tuple[bool, dict]:
    n = len(energies)
    sat = energies.count(255) / n if n else 1.0
    zero = energies.count(0) / n if n else 1.0
    ok = n > 0 and sat <= MAX_SATURATED_SHARE and zero <= MAX_NO_TRIGGER_SHARE and kept_packets >= MIN_KEPT_PACKETS
    return ok, {"share_255": round(sat, 6), "share_0": round(zero, 6)}
