#!/usr/bin/env python3
"""Siemens TWIX (VD/VE multi-raid .dat) sLASER MRS helper for the
openneuro_ds006812_slaser_mrs_twix_fid_f32 recipe.

Pure standard library. Never touches the network: download.sh fetches byte
ranges with curl and calls the subcommands below to plan and validate them.

TWIX VD/VE layout used here (all little-endian):
  MrParcRaidFileHeader at file offset 0:
    uint32 hdSize (0), uint32 count, then 64 entries of 152 bytes:
    uint32 measId, uint32 fileId, uint64 offset, uint64 length,
    char patName[64], char protName[64]
  Measurement at entry.offset:
    uint32 header_length, uint32 n_buffers, then n_buffers x
    (NUL-terminated name, uint32 length, text) -> readouts start at
    offset + header_length.
  Readout (DMA block):
    192-byte scan MDH: uint32 flags_and_dma_length (dma = low 25 bits),
    int32 measUID, uint32 scan_counter, uint32 timestamp, uint32 pmu,
    uint16 system_type, uint16 ptab_delay, int32 ptab x/y/z, uint32 reserved,
    uint32 eval_info_mask[2] at +40, uint16 samples at +48,
    uint16 channels at +50, 14 x uint16 loop counters at +52
    (Lin Ave Sli Par Eco Phs Rep Set Seg Ida Idb Idc Idd Ide), ...
    then per channel: 32-byte channel header (uint32 type_and_length:
    type = low 8 bits, length = high 24 bits = 32 + samples*8; int32 measUID
    at +4; uint32 scan_counter at +8; uint16 channel_id at +24) followed by
    samples x complex64 (float32 re, float32 im).
"""

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys

DATASET_ID = "openneuro_ds006812_slaser_mrs_twix_fid_f32"
SERIES_ID = "slaser_metab_fid_coil_uncombined_f32"

RAID_FETCH_BYTES = 10240
RAID_ENTRY_BYTES = 152
MDH_BYTES = 192
CHAN_HDR_BYTES = 32
EXPECTED_SAMPLES = 4096
EXPECTED_CHANNELS = 32
CHAN_BLOCK_BYTES = CHAN_HDR_BYTES + EXPECTED_SAMPLES * 8
READOUT_DMA = MDH_BYTES + EXPECTED_CHANNELS * CHAN_BLOCK_BYTES  # 1,049,792
PAYLOAD_BYTES = EXPECTED_CHANNELS * EXPECTED_SAMPLES * 8       # 1,048,576
PAYLOAD_VALUES = PAYLOAD_BYTES // 4                            # 262,144
EXPECTED_TRANSIENTS = 32
SELECTED_AVE = (4, 12, 20, 28)  # centres of four equal 8-transient blocks
LC_NAMES = ("Lin", "Ave", "Sli", "Par", "Eco", "Phs", "Rep", "Set",
            "Seg", "Ida", "Idb", "Idc", "Idd", "Ide")

BIT_ACQEND = 0
BIT_ONLINE = 3
BIT_FIRSTSCANINSLICE = 28
BIT_LASTSCANINSLICE = 29
ALLOWED_METAB_BITS = {BIT_ONLINE, BIT_FIRSTSCANINSLICE, BIT_LASTSCANINSLICE}
ALLOWED_WREF_BITS = {BIT_ONLINE, BIT_FIRSTSCANINSLICE, BIT_LASTSCANINSLICE}

PROTOCOL_PREFIX = "mag_svs_slaser_cu_"
# Water-suppression tag in the BIDS file name -> protocol-name prefix and
# sequence binary (the same CMRR-derived sLASER readout built with VAPOR or
# with the 7-/12-pulse COWS water-suppression module).
SUPPRESSION_PROTOCOL = {
    "vapor7": "mag_svs_slaser_cu_9_vapor_",
    "cows7": "mag_svs_slaser_cu_vesta7_3_",
    "cows12": "mag_svs_slaser_cu_vesta12_",
}
SUPPRESSION_SEQUENCE = {
    "vapor7": "mag_svs_slaser_cu_9",
    "cows7": "mag_svs_slaser_cu_vesta7_3",
    "cows12": "mag_svs_slaser_cu_vesta12",
}
# The measurement header is searched for in [raid offset - LOCATE_BEFORE,
# raid offset]; see cmd_locate.
LOCATE_BEFORE = 4096
LOCATE_AFTER = 16
DESCRIPTION_MD5 = "7559769a72723aa440415f3b68ce2ac2"

# Whitelisted acquisition parameters taken from the MeasYaps buffer. Nothing
# else of the text protocol (which carries patient height/weight/sex) is kept.
YAPS_KEYS = {
    "tSequenceFileName": "str",
    "tProtocolName": "str",
    "lAverages": "int",
    "sTXSPEC.asNucleusInfo[0].lFrequency": "int",
    "sTXSPEC.asNucleusInfo[0].tNucleus": "str",
    "sRXSPEC.alDwellTime[0]": "int",
    "alTR[0]": "int",
    "alTE[0]": "int",
    "sSpecPara.lVectorSize": "int",
    "sSpecPara.lPreparingScans": "int",
    "sSpecPara.ucRemoveOversampling": "hex",
    "sSpecPara.ucSaveSingleAverages": "hex",
    "sSpecPara.lAutoRefScanNo": "int",
    "sSpecPara.sVoI.dThickness": "float",
    "sSpecPara.sVoI.dPhaseFOV": "float",
    "sSpecPara.sVoI.dReadoutFOV": "float",
    "sPrepPulses.ucWaterSat": "hex",
}
EXPECTED_YAPS = {
    "lAverages": 32,
    "sTXSPEC.asNucleusInfo[0].tNucleus": "1H",
    "sRXSPEC.alDwellTime[0]": 125000,
    "alTR[0]": 2000000,
    "alTE[0]": 26000,
    "sSpecPara.lVectorSize": 2048,
    "sSpecPara.lPreparingScans": 4,
    "sSpecPara.lAutoRefScanNo": 1,
    "sPrepPulses.ucWaterSat": 1,
}


def fail(msg):
    raise SystemExit("ERROR: " + msg)


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Parsers
# --------------------------------------------------------------------------

def parse_raid(blob):
    if len(blob) < 8 + 2 * RAID_ENTRY_BYTES:
        fail("raid header too short")
    hd_size, count = struct.unpack_from("<II", blob, 0)
    if hd_size != 0 or not (1 <= count <= 64):
        fail("not a VD/VE multi-raid header (hdSize=%d count=%d)" % (hd_size, count))
    entries = []
    for i in range(count):
        p = 8 + i * RAID_ENTRY_BYTES
        meas_id, file_id, off, length = struct.unpack_from("<IIQQ", blob, p)
        prot = blob[p + 88:p + 152].split(b"\0", 1)[0].decode("latin1")
        entries.append({"meas_id": meas_id, "file_id": file_id, "offset": off,
                        "length": length, "protocol": prot})
    return entries


def select_slaser_entry(entries):
    """Exactly two entries: AdjCoilSens first, the sLASER measurement last."""
    if len(entries) != 2:
        fail("expected 2 raid entries, found %d" % len(entries))
    if entries[0]["protocol"] != "AdjCoilSens":
        fail("raid entry 0 is %r, expected AdjCoilSens" % entries[0]["protocol"])
    last = entries[-1]
    if not last["protocol"].startswith(PROTOCOL_PREFIX):
        fail("last raid entry protocol %r is not sLASER" % last["protocol"])
    if last["offset"] < entries[0]["offset"] + entries[0]["length"]:
        fail("raid entries overlap")
    return last


def parse_meas_header(blob):
    """Return (header_length, {buffer_name: text})."""
    if len(blob) < 8:
        fail("measurement header too short")
    hl, nbuf = struct.unpack_from("<II", blob, 0)
    if not (1 <= nbuf <= 32) or hl > len(blob):
        fail("bad measurement header (len=%d nbuf=%d have=%d)" % (hl, nbuf, len(blob)))
    p = 8
    bufs = {}
    for _ in range(nbuf):
        end = blob.index(b"\0", p)
        name = blob[p:end].decode("latin1")
        p = end + 1
        (ln,) = struct.unpack_from("<I", blob, p)
        p += 4
        if p + ln > hl:
            fail("buffer %s overruns header" % name)
        bufs[name] = blob[p:p + ln].decode("latin1")
        p += ln
    return hl, bufs


def extract_yaps(text):
    out = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if key not in YAPS_KEYS:
            continue
        val = val.strip()
        kind = YAPS_KEYS[key]
        if kind == "str":
            out[key] = val.strip('"')
        elif kind == "int":
            out[key] = int(val)
        elif kind == "hex":
            out[key] = int(val, 16)
        else:
            out[key] = float(val)
    return out


def check_yaps(yaps, suppression):
    for key, want in EXPECTED_YAPS.items():
        if yaps.get(key) != want:
            fail("protocol %s=%r, expected %r" % (key, yaps.get(key), want))
    seq = yaps.get("tSequenceFileName", "")
    want_seq = "%CustomerSeq%\\" + SUPPRESSION_SEQUENCE[suppression]
    if seq != want_seq:
        fail("sequence %r is not %r" % (seq, want_seq))
    if not yaps.get("tProtocolName", "").startswith(SUPPRESSION_PROTOCOL[suppression]):
        fail("protocol name %r does not match %s" % (yaps.get("tProtocolName"), suppression))
    freq = yaps.get("sTXSPEC.asNucleusInfo[0].lFrequency", 0)
    if not (123_000_000 <= freq <= 123_500_000):
        fail("1H frequency %r outside the Prisma 3T band" % freq)


def parse_mdh(blob, pos=0):
    if len(blob) - pos < MDH_BYTES:
        fail("short MDH")
    (flags,) = struct.unpack_from("<I", blob, pos)
    m0, m1 = struct.unpack_from("<II", blob, pos + 40)
    samples, channels = struct.unpack_from("<HH", blob, pos + 48)
    lc = struct.unpack_from("<14H", blob, pos + 52)
    meas_uid, scan_counter = struct.unpack_from("<iI", blob, pos + 4)
    return {
        "dma": flags & 0x1FFFFFF,
        "mask": m0 | (m1 << 32),
        "samples": samples,
        "channels": channels,
        "lc": dict(zip(LC_NAMES, lc)),
        "meas_uid": meas_uid,
        "scan_counter": scan_counter,
    }


def mask_bits(mask):
    return {b for b in range(64) if mask >> b & 1}


def classify(mdh):
    """Classification rule (documented in README):
    - ACQEND: eval bit 0 set.
    - water reference: Phs == 0 (unsuppressed water FID, acquired once
      before the metabolite loop; ~100x the suppressed FID amplitude).
    - metabolite transient: Phs == 1, Ave = transient index 0..31.
    Any readout carrying other eval bits (noise-adjust, PAT reference, sync
    data, RT/HP feedback, ...) or other non-zero loop counters is fatal.
    """
    bits = mask_bits(mdh["mask"])
    if BIT_ACQEND in bits:
        return "acqend"
    lc = mdh["lc"]
    others = {k: v for k, v in lc.items() if k not in ("Ave", "Phs") and v}
    if others:
        fail("unexpected loop counters %r" % others)
    if mdh["samples"] != EXPECTED_SAMPLES or mdh["channels"] != EXPECTED_CHANNELS:
        fail("readout geometry %dx%d" % (mdh["channels"], mdh["samples"]))
    if mdh["dma"] != READOUT_DMA:
        fail("readout DMA length %d" % mdh["dma"])
    if lc["Phs"] == 0:
        if not bits <= ALLOWED_WREF_BITS or BIT_ONLINE not in bits:
            fail("water reference eval mask %#x" % mdh["mask"])
        return "water_reference"
    if lc["Phs"] == 1:
        if not bits <= ALLOWED_METAB_BITS or BIT_ONLINE not in bits:
            fail("metabolite eval mask %#x" % mdh["mask"])
        return "metabolite"
    fail("unexpected Phs counter %d" % lc["Phs"])


def analyse_chain(mdhs, header_length, meas_length):
    """mdhs: list of (relative_offset, mdh) in file order. Validates the DMA
    chain exactly covers [header_length, meas_length) and classifies it."""
    pos = header_length
    out = []
    for i, (rel, m) in enumerate(mdhs):
        if rel != pos:
            fail("MDH %d at %d, chain expects %d" % (i, rel, pos))
        kind = classify(m)
        if m["scan_counter"] != i + 1:
            fail("scan counter %d at readout %d" % (m["scan_counter"], i))
        out.append((rel, kind, m))
        pos += m["dma"]
        if kind == "acqend":
            if i != len(mdhs) - 1:
                fail("ACQEND before end of chain")
    if not out or out[-1][1] != "acqend":
        fail("chain does not end with ACQEND")
    if pos != meas_length:
        fail("DMA chain ends at %d, measurement length %d" % (pos, meas_length))
    metab = [(rel, m) for rel, k, m in out if k == "metabolite"]
    wref = [(rel, m) for rel, k, m in out if k == "water_reference"]
    aves = [m["lc"]["Ave"] for _, m in metab]
    if aves != list(range(EXPECTED_TRANSIENTS)):
        fail("metabolite Ave counters %r, expected 0..31 in order" % aves)
    if len(wref) != 1:
        fail("expected exactly 1 water-reference readout, found %d" % len(wref))
    if wref[0][0] > metab[0][0]:
        fail("water reference does not precede the metabolite loop")
    uids = {m["meas_uid"] for _, _, m in out}
    if len(uids) != 1:
        fail("mixed measUIDs in chain")
    return {"metabolite": metab, "water_reference": wref, "n_mdh": len(out)}


def decode_readout(blob, expect_mdh=None):
    """Validate one readout DMA block and return (mdh, channel_ids, payload)
    where payload is the 32 x 4096 complex64 samples without any header."""
    if len(blob) != READOUT_DMA:
        fail("readout block is %d bytes, expected %d" % (len(blob), READOUT_DMA))
    m = parse_mdh(blob, 0)
    if classify(m) != "metabolite":
        fail("readout is not a metabolite transient")
    if expect_mdh is not None and blob[:MDH_BYTES] != expect_mdh:
        fail("readout MDH differs from the scanned MDH")
    chans = []
    parts = []
    for c in range(EXPECTED_CHANNELS):
        p = MDH_BYTES + c * CHAN_BLOCK_BYTES
        (tl,) = struct.unpack_from("<I", blob, p)
        uid, sc = struct.unpack_from("<iI", blob, p + 4)
        (chid,) = struct.unpack_from("<H", blob, p + 24)
        if tl >> 8 != CHAN_BLOCK_BYTES:
            fail("channel %d length field %d" % (c, tl >> 8))
        if uid != m["meas_uid"] or sc != m["scan_counter"]:
            fail("channel %d header does not match the MDH" % c)
        chans.append(chid)
        parts.append(blob[p + CHAN_HDR_BYTES:p + CHAN_BLOCK_BYTES])
    if len(set(chans)) != EXPECTED_CHANNELS:
        fail("duplicate channel ids %r" % chans)
    return m, chans, b"".join(parts)


def payload_stats(payload):
    vals = struct.unpack("<%df" % (len(payload) // 4), payload)
    for v in vals:
        if not math.isfinite(v):
            fail("non-finite sample value")
    per_chan = EXPECTED_SAMPLES * 2
    for c in range(EXPECTED_CHANNELS):
        ch = vals[c * per_chan:(c + 1) * per_chan]
        if len(set(ch)) < 1000:
            fail("channel %d has only %d distinct values" % (c, len(set(ch))))
        if max(ch) - min(ch) <= 0:
            fail("channel %d is constant" % c)
    distinct = len(set(vals))
    zeros = sum(1 for v in vals if v == 0.0)
    return {
        "min": min(vals), "max": max(vals), "distinct": distinct,
        "zero_fraction": zeros / len(vals),
        "mean_abs": sum(abs(v) for v in vals) / len(vals),
    }


# --------------------------------------------------------------------------
# Selection table
# --------------------------------------------------------------------------

def read_selection(path):
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    for r in rows:
        if "_metab_" not in r["key"] or not r["key"].endswith(".dat"):
            fail("selection row is not a metabolite .dat: %s" % r["key"])
    if len(rows) != 90:
        fail("selection.tsv lists %d files, expected 90" % len(rows))
    return rows


def stem_of(key):
    return os.path.basename(key)[:-4]


def file_tags(key):
    m = re.match(r"(sub-\d+)_(acq-\d+)_svs_slaser_(vapor7|cows7|cows12)_metab_(\w+)$",
                 stem_of(key))
    if not m:
        fail("unexpected file name %s" % key)
    return {"subject": m.group(1), "acquisition": m.group(2),
            "suppression": m.group(3), "region": m.group(4)}


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------

def cmd_check_description(a):
    if md5_file(a.path) != DESCRIPTION_MD5:
        fail("dataset_description.json MD5 mismatch")
    d = json.load(open(a.path))
    if d.get("License") != "CC0":
        fail("License is %r" % d.get("License"))
    if d.get("DatasetDOI") != "doi:10.18112/openneuro.ds006812.v1.0.1":
        fail("DatasetDOI is %r" % d.get("DatasetDOI"))
    print("description ok: License=CC0 DOI=%s" % d["DatasetDOI"])


def cmd_raid(a):
    blob = open(a.raid, "rb").read()
    if len(blob) != RAID_FETCH_BYTES:
        fail("raid header fetch is %d bytes" % len(blob))
    e = select_slaser_entry(parse_raid(blob))
    tags = file_tags(a.key)
    if not e["protocol"].startswith(SUPPRESSION_PROTOCOL[tags["suppression"]]):
        fail("protocol %r does not match suppression tag %s" % (e["protocol"], tags["suppression"]))
    if e["offset"] < LOCATE_BEFORE or e["offset"] + LOCATE_AFTER > a.file_size:
        fail("raid offset outside the object")
    print("%d\t%d\t%s" % (e["offset"], e["length"], e["protocol"]))


def locate_header(window, window_start, raid_offset, meas_length, file_size):
    """Return (meas_offset, header_length).

    The measurement normally starts exactly at the raid-entry offset. In one
    upstream object (sub-01 acq-06 Occipital) de-identification shortened the
    preceding AdjCoilSens block by 516 bytes without updating the raid table,
    so the header is searched for in a bounded window before the declared
    offset. A position qualifies when it holds a plausible
    (header_length, n_buffers) pair followed by the first buffer name
    'Config\\0', and the declared measurement length minus header_length is a
    whole number of fixed-size readouts plus a final ACQEND block. The raid
    offset wins when it qualifies; otherwise exactly one candidate must exist.
    The full MDH chain scan later re-validates the choice end to end."""
    cands = []
    for i in range(0, len(window) - 15):
        hl, nbuf = struct.unpack_from("<II", window, i)
        if not (1 <= nbuf <= 32 and 64 <= hl <= 4_000_000):
            continue
        if window[i + 8:i + 15] != b"Config\0":
            continue
        rest = (meas_length - hl) % READOUT_DMA
        if meas_length <= hl or not (MDH_BYTES <= rest < READOUT_DMA):
            continue
        cands.append((window_start + i, hl))
    exact = [c for c in cands if c[0] == raid_offset]
    if exact:
        chosen = exact[0]
    elif len(cands) == 1:
        chosen = cands[0]
    else:
        fail("cannot locate measurement header near %d (candidates %r)" % (raid_offset, cands))
    if chosen[0] + meas_length > file_size:
        fail("located measurement exceeds the object size")
    return chosen


def cmd_locate(a):
    window = open(a.window, "rb").read()
    if len(window) != LOCATE_BEFORE + LOCATE_AFTER:
        fail("locate window is %d bytes" % len(window))
    off, hl = locate_header(window, a.raid_offset - LOCATE_BEFORE, a.raid_offset,
                            a.meas_length, a.file_size)
    print("%d\t%d\t%d" % (off, hl, off - a.raid_offset))


def cmd_header(a):
    """Parse a fetched measurement header, keep only whitelisted acquisition
    parameters plus readout geometry, then the caller deletes the header."""
    blob = open(a.header, "rb").read()
    hl, bufs = parse_meas_header(blob)
    if hl != a.header_length or len(blob) != hl + MDH_BYTES:
        fail("header blob length %d, expected %d + MDH" % (len(blob), a.header_length))
    if "MeasYaps" not in bufs:
        fail("MeasYaps buffer missing")
    yaps = extract_yaps(bufs["MeasYaps"])
    check_yaps(yaps, file_tags(a.key)["suppression"])
    if not a.protocol.startswith(SUPPRESSION_PROTOCOL[file_tags(a.key)["suppression"]]):
        fail("protocol %r does not match the file name" % a.protocol)
    if yaps.get("tProtocolName") != a.protocol:
        fail("MeasYaps protocol %r differs from raid entry %r" % (yaps.get("tProtocolName"), a.protocol))
    first = parse_mdh(blob, hl)
    if classify(first) not in ("water_reference", "metabolite"):
        fail("first readout is not an MRS readout")
    region = a.meas_length - hl
    # Readout chain: n fixed-size readouts then one ACQEND block.
    n, rest = divmod(region, READOUT_DMA)
    if n < EXPECTED_TRANSIENTS + 1 or rest < MDH_BYTES:
        fail("readout region %d does not fit %d-byte readouts + ACQEND" % (region, READOUT_DMA))
    meta = {
        "key": a.key,
        "version_id": a.version_id,
        "raid_offset": a.raid_offset,
        "meas_offset": a.meas_offset,
        "offset_correction": a.meas_offset - a.raid_offset,
        "meas_length": a.meas_length,
        "header_length": hl,
        "protocol": a.protocol,
        "n_readouts_predicted": n,
        "acqend_dma_predicted": rest,
        "yaps": yaps,
    }
    with open(a.out, "w") as f:
        json.dump(meta, f, indent=1, sort_keys=True)
    # Predicted MDH positions (absolute file offsets) for the chain scan.
    with open(a.mdh_plan, "w") as f:
        for i in range(n + 1):
            rel = hl + i * READOUT_DMA
            f.write("%d\t%d\t%d\n" % (i, a.meas_offset + rel, MDH_BYTES))
    print("header ok: hl=%d protocol=%s readouts=%d acqend=%d" % (hl, a.protocol, n, rest))


def load_chain(meta, mdh_path):
    blob = open(mdh_path, "rb").read()
    n = meta["n_readouts_predicted"] + 1
    if len(blob) != n * MDH_BYTES:
        fail("MDH scan file %s has %d bytes, expected %d" % (mdh_path, len(blob), n * MDH_BYTES))
    mdhs = []
    for i in range(n):
        rel = meta["header_length"] + i * READOUT_DMA
        mdhs.append((rel, parse_mdh(blob, i * MDH_BYTES)))
    return blob, analyse_chain(mdhs, meta["header_length"], meta["meas_length"])


def selected_readouts(meta, chain):
    sel = []
    for rel, m in chain["metabolite"]:
        if m["lc"]["Ave"] in SELECTED_AVE:
            sel.append((m["lc"]["Ave"], meta["meas_offset"] + rel, m))
    if [s[0] for s in sel] != list(SELECTED_AVE):
        fail("selected transients missing")
    return sel


def cmd_chain(a):
    meta = json.load(open(a.meta))
    blob, chain = load_chain(meta, a.mdh)
    with open(a.plan, "w") as f:
        for ave, start, _ in selected_readouts(meta, chain):
            f.write("%d\t%d\t%d\n" % (ave, start, READOUT_DMA))
    print("chain ok: %d MDHs, 1 water reference, %d metabolite transients" %
          (chain["n_mdh"], len(chain["metabolite"])))


def cmd_check_readout(a):
    meta = json.load(open(a.meta))
    mdh_blob, chain = load_chain(meta, a.mdh)
    want = {ave: (start, m) for ave, start, m in selected_readouts(meta, chain)}
    start, m = want[a.ave]
    idx = (start - meta["meas_offset"] - meta["header_length"]) // READOUT_DMA
    blob = open(a.path, "rb").read()
    mm, chans, payload = decode_readout(blob, mdh_blob[idx * MDH_BYTES:(idx + 1) * MDH_BYTES])
    st = payload_stats(payload)
    print("readout ok: ave=%d channels=%d min=%.3g max=%.3g distinct=%d" %
          (a.ave, len(chans), st["min"], st["max"], st["distinct"]))


def iter_plan(selection, download_dir):
    for r in read_selection(selection):
        stem = stem_of(r["key"])
        meta_path = os.path.join(download_dir, "meta", stem + ".json")
        mdh_path = os.path.join(download_dir, "mdh", stem + ".mdh")
        yield r, stem, meta_path, mdh_path


def cmd_audit(a):
    n = 0
    hashes = {}
    for r, stem, meta_path, mdh_path in iter_plan(a.selection, a.download_dir):
        meta = json.load(open(meta_path))
        if meta["key"] != r["key"]:
            fail("meta key mismatch for %s" % stem)
        check_yaps(meta["yaps"], file_tags(r["key"])["suppression"])
        mdh_blob, chain = load_chain(meta, mdh_path)
        for ave, start, m in selected_readouts(meta, chain):
            path = os.path.join(a.download_dir, "readouts", "%s_ave%02d.twixro" % (stem, ave))
            blob = open(path, "rb").read()
            idx = (start - meta["meas_offset"] - meta["header_length"]) // READOUT_DMA
            _, _, payload = decode_readout(blob, mdh_blob[idx * MDH_BYTES:(idx + 1) * MDH_BYTES])
            h = hashlib.sha256(payload).hexdigest()
            if h in hashes:
                fail("duplicate payload %s and %s" % (hashes[h], path))
            hashes[h] = path
            n += 1
    if n != 90 * len(SELECTED_AVE):
        fail("audited %d readouts, expected %d" % (n, 90 * len(SELECTED_AVE)))
    # The text protocol header must not survive in the download cache.
    leftovers = [f for f in os.listdir(os.path.join(a.download_dir, "tmp"))] \
        if os.path.isdir(os.path.join(a.download_dir, "tmp")) else []
    if leftovers:
        fail("protocol header leftovers in tmp/: %r" % leftovers[:3])
    print("audit ok: %d readouts from 90 files, all distinct" % n)


def cmd_build(a):
    samples_root = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(samples_root, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    rows = []
    channel_orders = set()
    gmin, gmax = float("inf"), float("-inf")
    for r, stem, meta_path, mdh_path in iter_plan(a.selection, a.download_dir):
        meta = json.load(open(meta_path))
        check_yaps(meta["yaps"], file_tags(r["key"])["suppression"])
        tags = file_tags(r["key"])
        mdh_blob, chain = load_chain(meta, mdh_path)
        for ave, start, m in selected_readouts(meta, chain):
            src = os.path.join(a.download_dir, "readouts", "%s_ave%02d.twixro" % (stem, ave))
            blob = open(src, "rb").read()
            idx = (start - meta["meas_offset"] - meta["header_length"]) // READOUT_DMA
            mm, chans, payload = decode_readout(blob, mdh_blob[idx * MDH_BYTES:(idx + 1) * MDH_BYTES])
            st = payload_stats(payload)
            channel_orders.add(tuple(chans))
            name = "%s_ave%02d.f32" % (stem, ave)
            out = os.path.join(samples_root, name)
            tmp = out + ".tmp"
            with open(tmp, "wb") as f:
                f.write(payload)
            os.replace(tmp, out)
            gmin = min(gmin, st["min"])
            gmax = max(gmax, st["max"])
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(out, a.data_root),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": PAYLOAD_BYTES,
                "value_count": PAYLOAD_VALUES,
                "shape": [EXPECTED_CHANNELS, EXPECTED_SAMPLES, 2],
                "axes": ["receive_channel", "fid_time_sample", "re_im"],
                "source_key": r["key"],
                "source_version_id": r["version_id"],
                "source_byte_offset": start,
                "transient_index": ave,
                "scan_counter": mm["scan_counter"],
                "channel_ids": chans,
                "subject": tags["subject"],
                "acquisition": tags["acquisition"],
                "suppression": tags["suppression"],
                "region": tags["region"],
                "sha256": hashlib.sha256(payload).hexdigest(),
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct"],
                "zero_fraction": st["zero_fraction"],
            })
    if len(rows) != 90 * len(SELECTED_AVE):
        fail("built %d samples" % len(rows))
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate payloads")
    tmp = a.index + ".tmp"
    with open(tmp, "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, a.index)
    stats = {
        "samples": len(rows),
        "total_bytes": len(rows) * PAYLOAD_BYTES,
        "total_values": len(rows) * PAYLOAD_VALUES,
        "files": 90,
        "transients_per_file": list(SELECTED_AVE),
        "channel_orders": [list(c) for c in sorted(channel_orders)],
        "min": gmin,
        "max": gmax,
    }
    with open(a.stats, "w") as f:
        json.dump(stats, f, indent=1)
    print("build ok: %d samples, %d bytes, range [%.4g, %.4g], %d channel order(s)" %
          (len(rows), stats["total_bytes"], gmin, gmax, len(channel_orders)))


# --------------------------------------------------------------------------
# Synthetic self-test
# --------------------------------------------------------------------------

def _synthetic_twix(n_metab=EXPECTED_TRANSIENTS, wref=True, bad_bits=0, fill=True, shift=0):
    import random
    rng = random.Random(1234)
    yaps = "\n".join([
        'tSequenceFileName\t = \t"%CustomerSeq%\\mag_svs_slaser_cu_vesta7_3"',
        "sSpecPara.lPreparingScans\t = \t4", "sSpecPara.lAutoRefScanNo\t = \t1",
        "sPrepPulses.ucWaterSat\t = \t0x1",
        'tProtocolName\t = \t"mag_svs_slaser_cu_vesta7_3_TEST"',
        "lAverages\t = \t32",
        "sTXSPEC.asNucleusInfo[0].lFrequency\t = \t123259459",
        'sTXSPEC.asNucleusInfo[0].tNucleus\t = \t"1H"',
        "sRXSPEC.alDwellTime[0]\t = \t125000",
        "alTR[0]\t = \t2000000", "alTE[0]\t = \t26000",
        "sSpecPara.lVectorSize\t = \t2048",
        "sSpecPara.ucSaveSingleAverages\t = \t0x1",
        "flPatientHeight = 1234.0",
    ]).encode()
    bufs = [(b"Config", b"x" * 100), (b"MeasYaps", yaps), (b"Phoenix", b"y" * 50)]
    body = b"".join(n + b"\0" + struct.pack("<I", len(t)) + t for n, t in bufs)
    hl = 8 + len(body) + 13  # some padding, like the real header
    header = struct.pack("<II", hl, len(bufs)) + body + b"\0" * 13
    readouts = []
    payloads = []
    sc = 1
    plan = ([("w", 0)] if wref else []) + [("m", i) for i in range(n_metab)]
    for kind, ave in plan:
        mdh = bytearray(MDH_BYTES)
        struct.pack_into("<I", mdh, 0, READOUT_DMA)
        struct.pack_into("<iI", mdh, 4, 777, sc)
        mask = 1 << BIT_ONLINE
        if kind == "m" and ave == 0:
            mask |= 1 << BIT_FIRSTSCANINSLICE
        if kind == "m" and ave == n_metab - 1:
            mask |= 1 << BIT_LASTSCANINSLICE | bad_bits
        struct.pack_into("<II", mdh, 40, mask & 0xFFFFFFFF, mask >> 32)
        struct.pack_into("<HH", mdh, 48, EXPECTED_SAMPLES, EXPECTED_CHANNELS)
        lc = [0] * 14
        lc[1] = ave
        lc[5] = 0 if kind == "w" else 1
        struct.pack_into("<14H", mdh, 52, *lc)
        blk = bytearray(mdh)
        pay = bytearray()
        for c in range(EXPECTED_CHANNELS):
            ch = bytearray(CHAN_HDR_BYTES)
            struct.pack_into("<I", ch, 0, (CHAN_BLOCK_BYTES << 8) | 2)
            struct.pack_into("<iI", ch, 4, 777, sc)
            struct.pack_into("<H", ch, 24, [0, 1, 4, 5][c % 4] + 8 * (c // 4))
            if fill and (kind == "m" and ave in SELECTED_AVE):
                data = struct.pack("<%df" % (EXPECTED_SAMPLES * 2),
                                   *[rng.gauss(0, 1e-6) for _ in range(EXPECTED_SAMPLES * 2)])
            else:
                data = bytes(EXPECTED_SAMPLES * 8)
            blk += ch + data
            pay += data
        readouts.append(bytes(blk))
        payloads.append((kind, ave, bytes(pay)))
        sc += 1
    acq = bytearray(352)
    struct.pack_into("<I", acq, 0, 352)
    struct.pack_into("<iI", acq, 4, 777, sc)
    struct.pack_into("<II", acq, 40, 1, 0)
    meas = header + b"".join(readouts) + bytes(acq)
    adj = b"A" * 4096
    raid = bytearray(RAID_FETCH_BYTES)
    struct.pack_into("<II", raid, 0, 0, 2)
    off0 = RAID_FETCH_BYTES
    off1 = off0 + len(adj) + shift  # declared offset; shift>0 mimics the stale raid table
    for i, (off, ln, prot) in enumerate([(off0, len(adj), b"AdjCoilSens"),
                                         (off1, len(meas), b"mag_svs_slaser_cu_vesta7_3_TEST")]):
        p = 8 + i * RAID_ENTRY_BYTES
        struct.pack_into("<IIQQ", raid, p, 400 + i, 30000 + i, off, ln)
        raid[p + 24:p + 24 + 4] = b"xxxx"
        raid[p + 88:p + 88 + len(prot)] = prot
    return bytes(raid) + adj + meas, hl, payloads


def _selftest_pipeline(shift):
    import tempfile
    key = "ds006812/sub-99/mrs/sourcedata/sub-99_acq-03_svs_slaser_cows7_metab_PFL.dat"
    blob, hl_true, payloads = _synthetic_twix(shift=shift)
    blob += b"\0" * shift  # keep the object long enough for the declared extent
    e = select_slaser_entry(parse_raid(blob[:RAID_FETCH_BYTES]))
    with tempfile.TemporaryDirectory() as td:
        rp = os.path.join(td, "r.bin")
        open(rp, "wb").write(blob[:RAID_FETCH_BYTES])
        cmd_raid(argparse.Namespace(raid=rp, key=key, file_size=len(blob)))
        ro = e["offset"]
        window = blob[ro - LOCATE_BEFORE:ro + LOCATE_AFTER]
        off, hl = locate_header(window, ro - LOCATE_BEFORE, ro, e["length"], len(blob))
        assert off == ro - shift and hl == hl_true, (off, ro, shift)
        ln = e["length"]
        hl2, bufs = parse_meas_header(blob[off:off + hl])
        assert hl2 == hl and set(bufs) == {"Config", "MeasYaps", "Phoenix"}
        yaps = extract_yaps(bufs["MeasYaps"])
        check_yaps(yaps, "cows7")
        assert "flPatientHeight" not in yaps
        hp = os.path.join(td, "h.bin")
        open(hp, "wb").write(blob[off:off + hl + MDH_BYTES])
        ns = argparse.Namespace(header=hp, header_length=hl, key=key, version_id="v",
                                raid_offset=ro, meas_offset=off, meas_length=ln,
                                protocol=e["protocol"], out=os.path.join(td, "m.json"),
                                mdh_plan=os.path.join(td, "p.tsv"))
        cmd_header(ns)
        meta = json.load(open(ns.out))
        assert meta["offset_correction"] == -shift
        plan = [l.split("\t") for l in open(ns.mdh_plan).read().splitlines()]
        mdh_blob = b"".join(blob[int(s):int(s) + int(n)] for _, s, n in plan)
        mp = os.path.join(td, "x.mdh")
        open(mp, "wb").write(mdh_blob)
        _, chain = load_chain(meta, mp)
        assert len(chain["metabolite"]) == 32 and len(chain["water_reference"]) == 1
        sel = selected_readouts(meta, chain)
        assert [s[0] for s in sel] == list(SELECTED_AVE)
        for ave, start, m in sel:
            ro_blob = blob[start:start + READOUT_DMA]
            idx = (start - off - hl) // READOUT_DMA
            _, chans, pay = decode_readout(ro_blob, mdh_blob[idx * MDH_BYTES:(idx + 1) * MDH_BYTES])
            want = [p for k, a, p in payloads if k == "m" and a == ave][0]
            assert pay == want, "payload mismatch"
            assert len(pay) == PAYLOAD_BYTES
            payload_stats(pay)
        # The water reference must be rejected as a sample.
        wstart = off + hl
        try:
            decode_readout(blob[wstart:wstart + READOUT_DMA])
            raise AssertionError("water reference accepted")
        except SystemExit:
            pass
        # A wrong suppression tag must be rejected.
        try:
            cmd_raid(argparse.Namespace(raid=rp, key=key.replace("cows7", "vapor7"),
                                        file_size=len(blob)))
            raise AssertionError("suppression/protocol mismatch accepted")
        except SystemExit:
            pass


def cmd_selftest(_a):
    _selftest_pipeline(0)
    _selftest_pipeline(516)
    # Negative cases: 31 transients, missing water reference, noise-adjust bit.
    for kwargs in ({"n_metab": 31}, {"wref": False}, {"bad_bits": 1 << 25}):
        b2, h2, _ = _synthetic_twix(fill=False, **kwargs)
        e2 = select_slaser_entry(parse_raid(b2[:RAID_FETCH_BYTES]))
        o2, l2 = e2["offset"], e2["length"]
        n = (l2 - h2) // READOUT_DMA
        mdhs = [(h2 + i * READOUT_DMA, parse_mdh(b2, o2 + h2 + i * READOUT_DMA)) for i in range(n + 1)]
        try:
            analyse_chain(mdhs, h2, l2)
            raise AssertionError("bad synthetic chain accepted: %r" % kwargs)
        except SystemExit:
            pass
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-description"); p.add_argument("--path", required=True)
    p = sub.add_parser("raid")
    p.add_argument("--raid", required=True); p.add_argument("--key", required=True)
    p.add_argument("--file-size", type=int, required=True)
    p = sub.add_parser("locate")
    p.add_argument("--window", required=True)
    for k in ("raid_offset", "meas_length", "file_size"):
        p.add_argument("--" + k.replace("_", "-"), dest=k, type=int, required=True)
    p = sub.add_parser("header")
    for k in ("header", "key", "version_id", "protocol", "out", "mdh_plan"):
        p.add_argument("--" + k.replace("_", "-"), dest=k, required=True)
    for k in ("header_length", "raid_offset", "meas_offset", "meas_length"):
        p.add_argument("--" + k.replace("_", "-"), dest=k, type=int, required=True)
    p = sub.add_parser("chain")
    p.add_argument("--meta", required=True); p.add_argument("--mdh", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check-readout")
    p.add_argument("--meta", required=True); p.add_argument("--mdh", required=True)
    p.add_argument("--path", required=True); p.add_argument("--ave", type=int, required=True)
    p = sub.add_parser("audit")
    p.add_argument("--selection", required=True); p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    for k in ("selection", "download_dir", "samples_dir", "index", "stats", "data_root"):
        p.add_argument("--" + k.replace("_", "-"), dest=k, required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-description": cmd_check_description, "raid": cmd_raid,
     "locate": cmd_locate,
     "header": cmd_header, "chain": cmd_chain, "check-readout": cmd_check_readout,
     "audit": cmd_audit, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
