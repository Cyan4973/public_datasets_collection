#!/usr/bin/env python3
"""Extract per-beam bottom-detection soundings from the #MRZ datagrams of the
pinned NOAA Ship Rainier RICHARD2023L4 Kongsberg EM304 raw .kmall files.

Subcommands:
  files     print the pinned "name size etag" table (used by download.sh)
  etag      check the S3 ETag (5 MiB multipart MD5 or plain MD5) of a file
  listing   check an S3 ListObjectsV2 XML page against the pinned file table
  check     validate the complete datagram stream of one downloaded file
  build     emit, per file, four float32 sounding series (z, y, two-way
            travel time, reflectivity1) plus an auxiliary per-swath count
  selftest  run the parser against synthetic KMALL streams

Layout facts follow the public Kongsberg KMALL format specification
(EMdgmHeader, EMdgmMpartition, EMdgmMbody, EMdgmMRZ_pingInfo,
EMdgmMRZ_txSectorInfo, EMdgmMRZ_rxInfo, EMdgmMRZ_extraDetClassInfo,
EMdgmMRZ_sounding). Every variable size (numBytesCmnPart, numBytesInfoData,
numTxSectors x numBytesPerTxSector, numBytesRxInfo, numExtraDetectionClasses x
numBytesPerClass, numBytesPerSounding, SInumSamples) is read from each
datagram; the observed constants (12/152/48/32/120) are never assumed.

Only the standard library is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32"
BUCKET_URL = "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com"
PREFIX = "mb/ships/rainier/RICHARD2023L4/multibeam/data/version1/MB/em304/"
PART_SIZE = 5 * 1024 * 1024  # S3 multipart part size (HEAD ?partNumber=1 -> 5242880)

# All 22 raw EM304 .kmall files of the survey (S3 listing of 2026-11-30,
# objects last modified 2026-06-03). (object name, bytes, S3 ETag).
FILES = [
    ("0001_20230430_170719_S221_EM304_120.kmall", 93056494, "163e150a5bdd46bf273818e45b51e769-18"),
    ("0001_20230501_010159_S221_EM304_121.kmall", 363025872, "f01235de3768bff7977677ec9953a92b-70"),
    ("0002_20230430_173719_S221_EM304_120.kmall", 12323650, "2afd94504f128b7eca1e100fd0b81dc9-3"),
    ("0002_20230501_014336_S221_EM304_121.kmall", 155742674, "48805bc64acaa0b027e7332075fe3a98-30"),
    ("0003_20230430_174942_S221_EM304_120.kmall", 145115118, "77f1a5dcef670979ac00c9a383efdcb4-28"),
    ("0003_20230501_021336_S221_EM304_121.kmall", 202630706, "5b519cd444a07b514bcb8cceb5a724b3-39"),
    ("0004_20230430_181942_S221_EM304_120.kmall", 39879908, "c45278feb9f8fae74d712a90cc5eab5a-8"),
    ("0004_20230501_024336_S221_EM304_121.kmall", 211955754, "0360094aecd339bdf802ef0f85ff975a-41"),
    ("0005_20230430_183549_S221_EM304_120.kmall", 94464800, "e95815692094528ad40f5e5547a866ab-19"),
    ("0005_20230501_031337_S221_EM304_121.kmall", 182990812, "1fe09d106c36eb821372d32d7c1a4f4e-35"),
    ("0006_20230430_192327_S221_EM304_120.kmall", 177964862, "2b64ca40e31a0fee131e9f45996ca02f-34"),
    ("0006_20230501_034337_S221_EM304_121.kmall", 173261446, "09e8719d24fbdcc3942958a1b9093e3f-34"),
    ("0007_20230430_195327_S221_EM304_120.kmall", 29024210, "d23b2b117dd39194d141f6a45f5d5615-6"),
    ("0007_20230501_041337_S221_EM304_121.kmall", 133711528, "57c0773fe316f87ae9d4c85965ee274a-26"),
    ("0008_20230430_200335_S221_EM304_120.kmall", 210803008, "2c43b8ffe1836b9efb00c9eae1a583d7-41"),
    ("0009_20230430_203336_S221_EM304_120.kmall", 316917502, "2d1ae92bb7f1cb54d0267ecac043883f-61"),
    ("0010_20230430_210336_S221_EM304_120.kmall", 233681518, "da35838a25c3861872df993e0601c5b2-45"),
    ("0011_20230430_213513_S221_EM304_120.kmall", 275376716, "e18ef84ff124dff8a1d91cf3ecb93dfc-53"),
    ("0012_20230430_220514_S221_EM304_120.kmall", 213433360, "daf1f8ae881a204d940ce8a1410e75a3-41"),
    ("0013_20230430_222534_S221_EM304_120.kmall", 51007128, "b8bcf32b7e1fc2bfc3b07b698e922e0e-10"),
    ("0014_20230430_223329_S221_EM304_120.kmall", 488735312, "d6428d9078750a38c519e0e4526a6f42-94"),
    ("0015_20230430_230702_S221_EM304_120.kmall", 40279546, "6c43bc79c68a28a70aa43939a95c75e1-8"),
]
# Processing order: chronological by the date_time part of the name (line
# numbers restart at 0001 on day 121).
FILES.sort(key=lambda item: item[0][5:20])

SERIES_Z = "em304_mrz_z_rerefpoint_m_f32"
SERIES_Y = "em304_mrz_y_rerefpoint_m_f32"
SERIES_TWTT = "em304_mrz_two_way_travel_time_s_f32"
SERIES_REFL = "em304_mrz_reflectivity1_db_f32"
SERIES_AUX = "em304_mrz_valid_soundings_per_swath_u16"
PRIMARY = (SERIES_Z, SERIES_Y, SERIES_TWTT, SERIES_REFL)
SOURCE_FIELDS = {
    SERIES_Z: "z_reRefPoint_m",
    SERIES_Y: "y_reRefPoint_m",
    SERIES_TWTT: "twoWayTravelTime_sec",
    SERIES_REFL: "reflectivity1_dB",
}

EXPECTED_ECHOSOUNDER_ID = 304
EXPECTED_MRZ_VERSION = 3
MAX_PRIMARY_BYTES = 1_000_000_000
# Resync tolerance for broken framing (none observed in the probes).
MAX_SKIPPED_FRACTION = 0.001
MIN_SKIPPED_ALLOWANCE = 65536
MAX_RESYNC_EVENTS = 16
# Cross-check against the sonar's own numSoundingsValidMain.
# kept > numSoundingsValidMain ("excess") would mean the policy keeps
# soundings the sonar did not count as valid: allowed on at most this
# fraction of MRZ datagrams (never observed).
MAX_VALID_COUNT_EXCESS_FRACTION = 0.001
# kept < numSoundingsValidMain ("shortfall"): the sonar counted some soundings
# as valid that it then flagged detectionType 2 (rejected). Observed on ~1 %
# of swaths in line 0014; the total shortfall must stay below this fraction
# of sum(numSoundingsValidMain) in each file.
MAX_VALID_COUNT_SHORTFALL_FRACTION = 0.01

HEADER = struct.Struct("<I4sBBHII")  # numBytesDgm, dgmType, dgmVersion, systemID, echoSounderID, time_sec, time_nanosec
PARTITION = struct.Struct("<HH")  # numOfDgms, dgmNum
CMN = struct.Struct("<HHBBBBBBBB")  # numBytesCmnPart, pingCnt, rxFansPerPing, rxFanIndex, swathsPerPing, swathAlongPosition, txTransducerInd, rxTransducerInd, numRxTransducers, algorithmType
RXINFO = struct.Struct("<HHHH")  # numBytesRxInfo, numSoundingsMaxMain, numSoundingsValidMain, numBytesPerSounding
RXEXTRA = struct.Struct("<HHH")  # at +26: numExtraDetections, numExtraDetectionClasses, numBytesPerClass
SOUNDING_MIN_BYTES = 120  # last field used: SInumSamples at +118
_SOUNDING_STRUCTS: dict[int, struct.Struct] = {}


def sounding_struct(size: int) -> struct.Struct:
    """detectionType(+3), detectionMethod(+4), reflectivity1_dB(+48),
    twoWayTravelTime_sec(+80), z_reRefPoint_m(+96), y_reRefPoint_m(+100),
    SInumSamples(+118); trailing bytes of larger structs are skipped."""
    if size not in _SOUNDING_STRUCTS:
        _SOUNDING_STRUCTS[size] = struct.Struct(f"<3xBB43xf28xf12xff14xH{size - SOUNDING_MIN_BYTES}x")
    return _SOUNDING_STRUCTS[size]


class DecodeError(ValueError):
    pass


def etag_matches(path: Path, expected: str) -> bool:
    with path.open("rb") as handle:
        if "-" in expected:
            parts = int(expected.split("-", 1)[1])
            if parts != max(1, -(-path.stat().st_size // PART_SIZE)):
                return False
            digests = [hashlib.md5(block).digest() for block in iter(lambda: handle.read(PART_SIZE), b"")]
            return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}" == expected
        digest = hashlib.md5()
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
        return digest.hexdigest() == expected


def framed_at(raw: bytes, position: int) -> int:
    """End offset of a framed KMALL datagram at position (numBytesDgm at both
    ends, '#' + three upper-case letters/digits type), else -1."""
    total = len(raw)
    if position + HEADER.size + 4 > total:
        return -1
    (length,) = struct.unpack_from("<I", raw, position)
    end = position + length
    if length < HEADER.size + 4 or end > total:
        return -1
    kind = raw[position + 4 : position + 8]
    if kind[0:1] != b"#" or not all(48 <= c <= 57 or 65 <= c <= 90 for c in kind[1:]):
        return -1
    (tail,) = struct.unpack_from("<I", raw, end - 4)
    if tail != length:
        return -1
    return end


def resync(raw: bytes, start: int) -> int:
    probe = start + 4
    while True:
        probe = raw.find(b"#", probe)
        if probe < 0:
            return -1
        if framed_at(raw, probe - 4) > 0:
            return probe - 4
        probe += 1


def iter_datagrams(raw: bytes, events: list):
    position = 0
    total = len(raw)
    while position < total:
        end = framed_at(raw, position)
        if end < 0:
            nxt = resync(raw, position + 1)
            if nxt < 0:
                events.append({"kind": "unframed_tail", "offset": position, "bytes": total - position})
                return
            events.append({"kind": "resync", "offset": position, "bytes": nxt - position})
            position = nxt
            continue
        yield position, end
        position = end


def parse_mrz_body(body: bytes, where: int) -> dict:
    """Parse an MRZ body starting at the common part (EMdgmMbody)."""
    if len(body) < CMN.size:
        raise DecodeError(f"MRZ body too short at byte {where}")
    n_cmn, ping_cnt, fans, fan_index, swaths, swath_pos, _tx, _rx, _nrx, _alg = CMN.unpack_from(body, 0)
    if n_cmn < CMN.size:
        raise DecodeError(f"numBytesCmnPart {n_cmn} < {CMN.size} at byte {where}")
    ping = n_cmn
    (n_info,) = struct.unpack_from("<H", body, ping)
    if n_info < 96:
        raise DecodeError(f"numBytesInfoData {n_info} too small at byte {where}")
    n_tx, n_bytes_tx = struct.unpack_from("<HH", body, ping + 92)
    if n_tx < 1 or n_bytes_tx < 1:
        raise DecodeError(f"bad tx sector layout {n_tx}x{n_bytes_tx} at byte {where}")
    rx = ping + n_info + n_tx * n_bytes_tx
    if rx + 32 > len(body):
        raise DecodeError(f"truncated rxInfo at byte {where}")
    n_rx, n_max, n_valid, n_bytes_snd = RXINFO.unpack_from(body, rx)
    n_extra, n_classes, n_bytes_class = RXEXTRA.unpack_from(body, rx + 26)
    if n_rx < 32 or n_bytes_snd < SOUNDING_MIN_BYTES or n_valid > n_max:
        raise DecodeError(f"bad rxInfo ({n_rx}, {n_max}, {n_valid}, {n_bytes_snd}) at byte {where}")
    start = rx + n_rx + n_classes * n_bytes_class
    count = n_max + n_extra
    stop = start + count * n_bytes_snd
    if stop > len(body):
        raise DecodeError(f"sounding array overruns datagram at byte {where}")
    unpacker = sounding_struct(n_bytes_snd)
    soundings = list(unpacker.iter_unpack(body[start:stop]))
    si_samples = sum(s[6] for s in soundings)
    slack = len(body) - (stop + 2 * si_samples)
    if not 0 <= slack <= 3:
        raise DecodeError(f"MRZ length mismatch (slack {slack}) at byte {where}")
    return {
        "ping_cnt": ping_cnt,
        "fans": fans,
        "fan_index": fan_index,
        "swaths": swaths,
        "swath_pos": swath_pos,
        "n_tx": n_tx,
        "n_bytes_tx": n_bytes_tx,
        "n_info": n_info,
        "n_max": n_max,
        "n_valid": n_valid,
        "n_extra": n_extra,
        "n_bytes_snd": n_bytes_snd,
        "soundings": soundings,
    }


def decode_file(raw: bytes) -> dict:
    """Walk every datagram; reassemble partitioned MRZ; parse every MRZ."""
    events: list = []
    type_counts: dict[str, int] = {}
    type_bytes: dict[str, int] = {}
    swaths = []
    pending = None  # (header tuple, expected parts, list of bodies, first offset)
    for position, end in iter_datagrams(raw, events):
        length, kind, version, system_id, echo_id, t_sec, t_nsec = HEADER.unpack_from(raw, position)
        name = kind.decode("ascii")
        type_counts[name] = type_counts.get(name, 0) + 1
        type_bytes[name] = type_bytes.get(name, 0) + length
        if echo_id != EXPECTED_ECHOSOUNDER_ID:
            raise DecodeError(f"{name} echoSounderID {echo_id} != {EXPECTED_ECHOSOUNDER_ID} at byte {position}")
        if kind != b"#MRZ":
            if pending is not None:
                raise DecodeError(f"partitioned MRZ interrupted by {name} at byte {position}")
            continue
        if version != EXPECTED_MRZ_VERSION:
            raise DecodeError(f"MRZ dgmVersion {version} != {EXPECTED_MRZ_VERSION} at byte {position}")
        n_dgms, dgm_num = PARTITION.unpack_from(raw, position + HEADER.size)
        chunk = raw[position + HEADER.size + PARTITION.size : end - 4]
        if n_dgms < 1 or not 1 <= dgm_num <= n_dgms:
            raise DecodeError(f"bad MRZ partition {dgm_num}/{n_dgms} at byte {position}")
        if pending is None:
            if dgm_num != 1:
                raise DecodeError(f"MRZ partition starts at part {dgm_num} at byte {position}")
            pending = ((t_sec, t_nsec), n_dgms, [chunk], position)
        else:
            stamp, expected, bodies, first = pending
            if (t_sec, t_nsec) != stamp or n_dgms != expected or dgm_num != len(bodies) + 1:
                raise DecodeError(f"MRZ partition sequence broken at byte {position}")
            bodies.append(chunk)
        stamp, expected, bodies, first = pending
        if len(bodies) == expected:
            parsed = parse_mrz_body(b"".join(bodies), first)
            parsed["time"] = stamp
            parsed["offset"] = first
            parsed["parts"] = expected
            swaths.append(parsed)
            pending = None
    if pending is not None:
        raise DecodeError("file ends inside a partitioned MRZ")
    skipped = sum(event["bytes"] for event in events)
    if len(events) > MAX_RESYNC_EVENTS or skipped > max(MAX_SKIPPED_FRACTION * len(raw), MIN_SKIPPED_ALLOWANCE):
        raise DecodeError(f"too much unframed data: {len(events)} events, {skipped} bytes")
    if not swaths:
        raise DecodeError("no MRZ datagrams")
    seen = set()
    decreasing = 0
    previous = None
    for swath in swaths:
        key = (swath["time"], swath["ping_cnt"], swath["fan_index"], swath["swath_pos"])
        if key in seen:
            raise DecodeError(f"duplicate MRZ swath {key}")
        seen.add(key)
        if previous is not None and swath["time"] < previous:
            decreasing += 1
        previous = swath["time"]
    return {
        "type_counts": dict(sorted(type_counts.items())),
        "type_bytes": dict(sorted(type_bytes.items())),
        "events": events,
        "swaths": swaths,
        "decreasing_time_steps": decreasing,
    }


def select_soundings(result: dict) -> dict:
    """Missing-value policy: keep main-swath soundings (index < numSoundingsMaxMain)
    with detectionType == 0 (normal) and detectionMethod in {1 amplitude, 2 phase}.
    Drop rejected detections (detectionType 2; they carry predicted positions
    and the reflectivity sentinel -100 dB), no-detection beams (method 0) and
    extra detections (index >= numSoundingsMaxMain)."""
    z = array("f")
    y = array("f")
    twtt = array("f")
    refl = array("f")
    per_swath = array("H")
    categories: dict[str, int] = {}
    excess = 0
    shortfall_swaths = 0
    shortfall_soundings = 0
    valid_total = 0
    for swath in result["swaths"]:
        kept = 0
        n_max = swath["n_max"]
        for index, (det_type, det_method, r, t, zz, yy, _ns) in enumerate(swath["soundings"]):
            if index >= n_max:
                label = f"extra:type{det_type}:method{det_method}"
                categories[label] = categories.get(label, 0) + 1
                continue
            label = f"main:type{det_type}:method{det_method}"
            categories[label] = categories.get(label, 0) + 1
            if det_type != 0 or det_method not in (1, 2):
                continue
            if not all(math.isfinite(v) for v in (r, t, zz, yy)):
                raise DecodeError(f"non-finite kept sounding in MRZ at byte {swath['offset']}")
            z.append(zz)
            y.append(yy)
            twtt.append(t)
            refl.append(r)
            kept += 1
        valid_total += swath["n_valid"]
        if kept > swath["n_valid"]:
            excess += 1
        elif kept < swath["n_valid"]:
            shortfall_swaths += 1
            shortfall_soundings += swath["n_valid"] - kept
        per_swath.append(kept)
    if excess > MAX_VALID_COUNT_EXCESS_FRACTION * len(result["swaths"]):
        raise DecodeError(f"{excess} MRZ swaths keep more soundings than numSoundingsValidMain")
    if shortfall_soundings > MAX_VALID_COUNT_SHORTFALL_FRACTION * valid_total:
        raise DecodeError(f"kept soundings fall {shortfall_soundings} short of numSoundingsValidMain total {valid_total}")
    for arr in (z, y, twtt, refl, per_swath):
        if sys.byteorder != "little":
            arr.byteswap()
    return {
        SERIES_Z: z,
        SERIES_Y: y,
        SERIES_TWTT: twtt,
        SERIES_REFL: refl,
        SERIES_AUX: per_swath,
        "categories": dict(sorted(categories.items())),
        "valid_count_excess_swaths": excess,
        "valid_count_shortfall_swaths": shortfall_swaths,
        "valid_count_shortfall_soundings": shortfall_soundings,
        "valid_main_total": valid_total,
    }


def float_stats(data: bytes) -> dict:
    values = array("f")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return {
        "minimum": min(values),
        "maximum": max(values),
        "distinct_values": len(set(values)),
        "zero_count": values.count(0.0),
    }


def load_source(download_dir: Path, name: str, size: int, etag: str) -> bytes:
    path = download_dir / name
    if not path.is_file() or path.stat().st_size != size:
        raise SystemExit(f"missing or wrong-size source {path}; run download.sh first")
    if not etag_matches(path, etag):
        raise SystemExit(f"S3 ETag mismatch for {path}")
    return path.read_bytes()


def check_listing(listing: Path) -> None:
    text = listing.read_text(encoding="utf-8")
    if "<IsTruncated>false</IsTruncated>" not in text:
        raise SystemExit("S3 listing is truncated or malformed")
    entries = {}
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>(.*?)</Key>", block)
        size = re.search(r"<Size>(\d+)</Size>", block)
        etag = re.search(r"<ETag>(.*?)</ETag>", block)
        if key and size and etag:
            entries[key.group(1)] = (int(size.group(1)), etag.group(1).replace("&quot;", "").strip('"'))
    raw_files = sorted(k for k in entries if k.startswith(PREFIX) and k.endswith(".kmall") and "/generated/" not in k)
    pinned = {PREFIX + name for name, _s, _e in FILES}
    extra = [k for k in raw_files if k not in pinned]
    if extra:
        print(f"note: {len(extra)} raw .kmall objects listed upstream but not pinned: {extra}")
    for name, size, etag in FILES:
        found = entries.get(PREFIX + name)
        if found is None:
            raise SystemExit(f"pinned object {name} absent from S3 listing")
        if found != (size, etag):
            raise SystemExit(f"pinned object {name} changed upstream: {found} != {(size, etag)}")
    print(f"listing ok: {len(entries)} objects, {len(raw_files)} raw .kmall, {len(FILES)} pinned objects match size and ETag")


def command_check(path: Path) -> None:
    raw = path.read_bytes()
    try:
        result = decode_file(raw)
        selected = select_soundings(result)
    except DecodeError as error:
        raise SystemExit(f"{path.name}: {error}") from error
    kept = len(selected[SERIES_Z])
    if kept < 1000:
        raise SystemExit(f"{path.name}: only {kept} valid soundings")
    print(
        f"{path.name}: datagrams ok {result['type_counts']} mrz_swaths={len(result['swaths'])} "
        f"kept_soundings={kept} categories={selected['categories']} "
        f"valid_main_total={selected['valid_main_total']} shortfall_swaths={selected['valid_count_shortfall_swaths']} "
        f"shortfall_soundings={selected['valid_count_shortfall_soundings']} excess_swaths={selected['valid_count_excess_swaths']} "
        f"unframed_events={result['events']} decreasing_time_steps={result['decreasing_time_steps']}"
    )


def command_build(args: argparse.Namespace) -> None:
    samples_root = args.samples_dir
    if samples_root.exists():
        shutil.rmtree(samples_root)
    for series in PRIMARY + (SERIES_AUX,):
        (samples_root / series).mkdir(parents=True)
    rows = []
    reports = []
    totals = {series: [0, 0] for series in PRIMARY + (SERIES_AUX,)}
    seen_hashes: set[str] = set()
    all_categories: dict[str, int] = {}
    for name, size, etag in FILES:
        raw = load_source(args.download_dir, name, size, etag)
        try:
            result = decode_file(raw)
            selected = select_soundings(result)
        except DecodeError as error:
            raise SystemExit(f"{name}: {error}") from error
        swaths = result["swaths"]
        stem = name.rsplit(".", 1)[0]
        kept = len(selected[SERIES_Z])
        total_main = sum(s["n_max"] for s in swaths)
        for label, count in selected["categories"].items():
            all_categories[label] = all_categories.get(label, 0) + count
        common = {
            "dataset_id": DATASET_ID,
            "source_file": name,
            "source_size_bytes": size,
            "source_s3_etag": etag,
            "mrz_swath_count": len(swaths),
            "first_swath_time": list(swaths[0]["time"]),
            "last_swath_time": list(swaths[-1]["time"]),
            "endianness": "little",
        }
        file_stats = {}
        for series in PRIMARY + (SERIES_AUX,):
            data = selected[series].tobytes()
            path = samples_root / series / f"{stem}.bin"
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            if series in PRIMARY:
                if digest in seen_hashes:
                    raise SystemExit(f"{name}: duplicate {series} payload")
                seen_hashes.add(digest)
                stats = float_stats(data)
                if stats["distinct_values"] < 100 or stats["maximum"] <= stats["minimum"]:
                    raise SystemExit(f"{name}: degenerate {series} payload {stats}")
                file_stats[series] = stats
                extra = {
                    "role": "primary",
                    "numeric_kind": "float",
                    "float_format": "ieee754",
                    "bit_width": 32,
                    "element_size_bytes": 4,
                    "value_count": len(data) // 4,
                    "natural_record_kind": "raw_kmall_file_mrz_valid_soundings",
                    "source_field": SOURCE_FIELDS[series],
                    "sample_axes": ["swath_sounding"],
                    **stats,
                }
            else:
                extra = {
                    "role": "auxiliary",
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "element_size_bytes": 2,
                    "value_count": len(data) // 2,
                    "natural_record_kind": "raw_kmall_file_mrz_swath_layout",
                    "source_field": "count of kept soundings per MRZ datagram",
                    "sample_axes": ["swath"],
                }
            rows.append(
                {
                    **common,
                    "series_id": series,
                    "sample_path": path.relative_to(args.data_root).as_posix(),
                    "sample_size_bytes": len(data),
                    "sample_shape": [extra["value_count"]],
                    "sha256": digest,
                    **extra,
                }
            )
            totals[series][0] += 1
            totals[series][1] += len(data)
        reports.append(
            {
                "source_file": name,
                "size_bytes": size,
                "datagram_type_counts": result["type_counts"],
                "datagram_type_bytes": result["type_bytes"],
                "unframed_events": result["events"],
                "decreasing_time_steps": result["decreasing_time_steps"],
                "partitioned_mrz": sum(1 for s in swaths if s["parts"] > 1),
                "mrz_swaths": len(swaths),
                "main_soundings": total_main,
                "kept_soundings": kept,
                "dropped_fraction_of_main": round(1 - kept / total_main, 6),
                "sounding_categories": selected["categories"],
                "valid_count_excess_swaths": selected["valid_count_excess_swaths"],
                "valid_count_shortfall_swaths": selected["valid_count_shortfall_swaths"],
                "valid_count_shortfall_soundings": selected["valid_count_shortfall_soundings"],
                "valid_main_total": selected["valid_main_total"],
                "layout": sorted({(s["n_info"], s["n_tx"], s["n_bytes_tx"], s["n_max"], s["n_bytes_snd"]) for s in swaths}),
                "series_stats": file_stats,
            }
        )
        print(
            f"{name}: swaths={len(swaths)} kept={kept}/{total_main} ({kept / total_main:.4f}) "
            f"z=[{file_stats[SERIES_Z]['minimum']:.1f},{file_stats[SERIES_Z]['maximum']:.1f}] "
            f"twtt=[{file_stats[SERIES_TWTT]['minimum']:.3f},{file_stats[SERIES_TWTT]['maximum']:.3f}] "
            f"refl=[{file_stats[SERIES_REFL]['minimum']:.1f},{file_stats[SERIES_REFL]['maximum']:.1f}] "
            f"cats={selected['categories']} unframed={len(result['events'])}",
            flush=True,
        )
        del raw, result, selected, swaths
    primary_bytes = sum(totals[s][1] for s in PRIMARY)
    if primary_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {primary_bytes} exceed {MAX_PRIMARY_BYTES}")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    main_total = sum(r["main_soundings"] for r in reports)
    kept_total = sum(r["kept_soundings"] for r in reports)
    summary = {
        "dataset_id": DATASET_ID,
        "source_files": len(FILES),
        "series": {series: {"sample_count": count, "total_size_bytes": size} for series, (count, size) in totals.items()},
        "primary_total_bytes": primary_bytes,
        "main_soundings": main_total,
        "kept_soundings": kept_total,
        "dropped_fraction_of_main": round(1 - kept_total / main_total, 6),
        "sounding_categories": dict(sorted(all_categories.items())),
        "valid_count_shortfall_swaths": sum(r["valid_count_shortfall_swaths"] for r in reports),
        "valid_count_shortfall_soundings": sum(r["valid_count_shortfall_soundings"] for r in reports),
        "valid_count_excess_swaths": sum(r["valid_count_excess_swaths"] for r in reports),
        "valid_main_total": sum(r["valid_main_total"] for r in reports),
        "files": reports,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "files"}, indent=2, sort_keys=True))


# ---------------------------------------------------------------- self-test

def synth_datagram(kind: bytes, body: bytes, version: int = 3, t_sec: int = 1, t_nsec: int = 0, echo: int = 304) -> bytes:
    length = HEADER.size + len(body) + 4
    return HEADER.pack(length, kind, version, 60, echo, t_sec, t_nsec) + body + struct.pack("<I", length)


def synth_mrz_body(ping: int, fan: int, soundings: list, n_extra: int = 0, n_info: int = 160, n_tx: int = 3,
                   n_bytes_tx: int = 52, n_rx: int = 36, n_classes: int = 2, n_bytes_class: int = 6,
                   n_bytes_snd: int = 124, n_valid_delta: int = 0) -> bytes:
    cmn = CMN.pack(14, ping, 2, fan, 2, fan, 0, 0, 1, 0) + b"\xee\xee"  # 2 spare bytes: numBytesCmnPart honoured
    info = bytearray(n_info)
    struct.pack_into("<H", info, 0, n_info)
    struct.pack_into("<HH", info, 92, n_tx, n_bytes_tx)
    tx = b"\xaa" * (n_tx * n_bytes_tx)
    n_main = len(soundings) - n_extra
    n_valid = sum(1 for s in soundings[:n_main] if s[0] == 0 and s[1] in (1, 2)) + n_valid_delta
    rx = bytearray(n_rx)
    struct.pack_into("<HHHH", rx, 0, n_rx, n_main, n_valid, n_bytes_snd)
    struct.pack_into("<HHH", rx, 26, n_extra, n_classes, n_bytes_class)
    classes = b"\xbb" * (n_classes * n_bytes_class)
    snd = bytearray()
    si = bytearray()
    for index, (dtype, method, refl, twtt, z, y, ns) in enumerate(soundings):
        rec = bytearray(b"\xcc" * n_bytes_snd)
        struct.pack_into("<HBBB", rec, 0, index, 0, dtype, method)
        struct.pack_into("<f", rec, 48, refl)
        struct.pack_into("<f", rec, 80, twtt)
        struct.pack_into("<ff", rec, 96, z, y)
        struct.pack_into("<H", rec, 118, ns)
        snd += rec
        si += struct.pack(f"<{ns}h", *range(ns))
    return bytes(cmn + info + tx + rx + classes + snd + si) + b"\x00\x00"  # 2 bytes pad (slack)


def command_selftest() -> None:
    sw1 = [(0, 1, -20.5, 1.25, 900.0, -100.0, 3), (2, 0, -100.0, 1.3, 901.0, -90.0, 0),
           (0, 2, -21.5, 1.26, 902.0, -80.0, 2), (0, 0, 0.0, 0.0, 0.0, 0.0, 0), (1, 2, -5.0, 0.5, 300.0, 1.0, 1)]
    sw2 = [(0, 2, -10.25, 2.5, 1800.0, 50.0, 5), (0, 1, -11.0, 2.6, 1810.0, 60.0, 0)]
    body1 = synth_mrz_body(7, 0, sw1, n_extra=1)
    body2 = synth_mrz_body(7, 1, sw2, n_bytes_snd=120, n_info=152, n_tx=8, n_bytes_tx=48, n_rx=32, n_classes=0)
    stream = bytearray()
    stream += synth_datagram(b"#IIP", b"x" * 33, version=0)
    stream += synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + body1, t_sec=10)
    stream += synth_datagram(b"#SKM", b"y" * 1000, version=1, t_sec=10)
    # second swath split across 3 partitions
    cut1, cut2 = 50, 400
    chunks = [body2[:cut1], body2[cut1:cut2], body2[cut2:]]
    for part, chunk in enumerate(chunks, 1):
        stream += synth_datagram(b"#MRZ", PARTITION.pack(3, part) + chunk, t_sec=10, t_nsec=5)
    stream += synth_datagram(b"#MWC", b"w" * 4096, version=1, t_sec=11)
    raw = bytes(stream)
    result = decode_file(raw)
    assert result["type_counts"] == {"#IIP": 1, "#MRZ": 4, "#MWC": 1, "#SKM": 1}, result["type_counts"]
    assert len(result["swaths"]) == 2 and result["swaths"][1]["parts"] == 3
    selected = select_soundings(result)
    assert list(selected[SERIES_Z]) == [900.0, 902.0, 1800.0, 1810.0], list(selected[SERIES_Z])
    assert list(selected[SERIES_Y]) == [-100.0, -80.0, 50.0, 60.0]
    assert list(selected[SERIES_TWTT]) == list(array("f", [1.25, 1.26, 2.5, 2.6]))
    assert list(selected[SERIES_REFL]) == [-20.5, -21.5, -10.25, -11.0]
    assert list(selected[SERIES_AUX]) == [2, 2]
    assert selected["categories"] == {"extra:type1:method2": 1, "main:type0:method0": 1, "main:type0:method1": 2,
                                      "main:type0:method2": 2, "main:type2:method0": 1}, selected["categories"]
    assert selected["valid_count_excess_swaths"] == 0 and selected["valid_count_shortfall_swaths"] == 0
    # junk between datagrams: resync recovers and records the skipped span
    first = len(synth_datagram(b"#IIP", b"x" * 33, version=0))
    events_result = decode_file(raw[:first] + b"JUNKJUNK" + raw[first:])
    assert len(events_result["events"]) == 1 and events_result["events"][0]["bytes"] == 8
    assert len(events_result["swaths"]) == 2
    # wrong version / echo sounder / truncated body are fatal
    for broken in (
        synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + body1, version=2),
        synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + body1, echo=2040),
        synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + body1[:-40]),
        synth_datagram(b"#MRZ", PARTITION.pack(2, 1) + body1),
    ):
        try:
            decode_file(broken)
        except DecodeError:
            continue
        raise AssertionError("broken stream accepted")
    # numSoundingsValidMain cross-check: a small shortfall is tolerated and
    # counted, an excess (kept > numSoundingsValidMain) is fatal
    many = [(0, 2, -10.0 - k * 0.01, 1.0 + k * 1e-4, 500.0 + k, float(k), 0) for k in range(200)]
    mixed = bytearray()
    for ping in range(10):
        delta = 1 if ping == 3 else 0
        beams = many[:199] + [(2, 0, -100.0, 1.0, 1.0, 1.0, 0)]
        mixed += synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + synth_mrz_body(ping, 0, beams, n_classes=0, n_valid_delta=delta),
                                t_sec=20 + ping)
    short = select_soundings(decode_file(bytes(mixed)))
    assert short["valid_count_shortfall_swaths"] == 1 and short["valid_count_shortfall_soundings"] == 1
    assert short["valid_count_excess_swaths"] == 0 and short["valid_main_total"] == 1991
    big_short = synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + synth_mrz_body(1, 0, many[:150] + [(2, 0, -100.0, 1.0, 1.0, 1.0, 0)] * 50,
                                                                           n_classes=0, n_valid_delta=10), t_sec=5)
    excess = synth_datagram(b"#MRZ", PARTITION.pack(1, 1) + synth_mrz_body(1, 0, many, n_classes=0, n_valid_delta=-1), t_sec=5)
    for broken in (big_short, excess):
        try:
            select_soundings(decode_file(broken))
        except DecodeError:
            continue
        raise AssertionError("valid-count cross-check accepted a bad swath")
    print("selftest ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("files")
    sub.add_parser("selftest")
    etag = sub.add_parser("etag")
    etag.add_argument("path", type=Path)
    etag.add_argument("--expect", required=True)
    listing = sub.add_parser("listing")
    listing.add_argument("path", type=Path)
    check = sub.add_parser("check")
    check.add_argument("path", type=Path)
    build = sub.add_parser("build")
    build.add_argument("--download-dir", type=Path, required=True)
    build.add_argument("--samples-dir", type=Path, required=True)
    build.add_argument("--index", type=Path, required=True)
    build.add_argument("--stats", type=Path, required=True)
    build.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "files":
        for name, size, etag_value in FILES:
            print(f"{name} {size} {etag_value}")
    elif args.command == "selftest":
        command_selftest()
    elif args.command == "etag":
        if not etag_matches(args.path, args.expect):
            raise SystemExit(f"ETag mismatch for {args.path}")
        print(f"etag ok {args.path.name} {args.expect}")
    elif args.command == "listing":
        check_listing(args.path)
    elif args.command == "check":
        command_check(args.path)
    else:
        command_build(args)


if __name__ == "__main__":
    sys.exit(main())
