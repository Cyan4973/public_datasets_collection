#!/usr/bin/env python3
"""Gulf of California sperm whale MK10 1-Hz barometric dive depth -> int16 samples.

Subcommands (all local, no network):
  check-meta   validate item/bundle JSON, README and reference data (license, DOI, pins, tag model)
  check-zip    validate the accessory zip: entries, pinned CRC/sizes, full CRC-checked stream,
               CSV header and the first rows (semantic payload check)
  selftest     synthetic end-to-end test of build ingest + verify ingest + output checks
  build        zipfile + csv.reader parse, one int16 sample per deployment, samples.jsonl, ingest_stats.json
  verify       independent parse (raw zlib inflate from the local header + byte split tokenizer);
               re-derive every byte and index statistic; floors; manifest totals
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime
import hashlib
import io
import json
import math
import struct
import sys
import tempfile
import tomllib
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "movebank_gulfcal_sperm_whale_mk10_dive_depth_i16"
SERIES_ID = "mk10_barometric_depth_1hz_i16"
ITEM_UUID = "4c7988df-b55e-48f9-b227-46fbc0004fc8"
DOI = "doi:10.5441/001/1.rj857167"
HANDLE = "10255/move.940"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
ZIP_UUID = "a5dc3831-4e4e-44b3-b02b-a7caa129af9e"
PINNED_BITSTREAMS = {
    # uuid: (name, sizeBytes, md5)
    ZIP_UUID: ("Sperm whales Gulf of California 2007-2008-accessory.csv.zip", 46329250,
               "2076f8136d3e4c18c84ba221508fa939"),
    "c1081457-feb3-4caf-8c21-6ca0d9efd8bd": ("Sperm whales Gulf of California 2007-2008-reference-data.csv",
                                             5177, "e16b1f0dfedb9ce57c722bb0bce2eb82"),
    "d9aab70e-a3cf-4c9a-9ce4-71dc148ce94a": ("README.txt", 10153, "224ca728348e1a95bc1ae09afe050a99"),
}
CSV_MEMBER = "Sperm whales Gulf of California 2007-2008-accessory.csv"
CSV_CRC = 0x47AE8998
CSV_CSIZE = 46328212
CSV_USIZE = 1094356440
HEADER = ["event-id", "visible", "timestamp", "bar:barometric-depth", "sensor-type",
          "individual-taxon-canonical-name", "tag-local-identifier",
          "individual-local-identifier", "study-name"]
STUDY_NAME = "Sperm whales Gulf of California 2007-2008"
SENSOR = "accessory-measurements"
TAXON = "Physeter macrocephalus"
TAG_MODEL = "MK10 PAT"
TAG_MAKER = "Wildlife Computers"
EXPECTED_REFERENCE_ROWS = 27
# Only 10 of the 27 reference deployments carry accessory (depth) rows in the published CSV; the
# other 17 have none at all (realized on the first build, 2026-12-16). The set is pinned exactly.
MIN_DEPLOYMENTS = 10
EXPECTED_DEPLOYMENTS_WITH_DATA = frozenset({
    ("2007MX-MK10-00829", "4400829"), ("2007MX-MK10-00837", "4400837"),
    ("2007MX-MK10-05841", "4405841"), ("2007MX-MK10-05843", "4405843"),
    ("2007MX-MK10-05883", "4405883"), ("2007MX-MK10-05910", "4405910"),
    ("2007MX-MK10-05922", "4405922"), ("2007MX-MK10-05963", "4405963"),
    ("2008MX-MK10-00837", "4700837"), ("2008MX-MK10-10843", "4810843"),
})
STEP_MS = 1000
MIN_VALUES = 1000
MIN_DISTINCT = 10
FILL_FLAG_SHARE = 0.80
MAX_MALFORMED_SHARE = 0.01
MAX_DUP_SHARE = 0.01
I16_MIN, I16_MAX = -32768, 32767


class Fatal(Exception):
    pass


def paths(data_root: Path) -> dict:
    d = data_root / "downloads" / DATASET_ID
    return {
        "dl": d,
        "item": d / "item.json",
        "bundles": d / "bundles.json",
        "readme": d / "README.txt",
        "ref": d / "reference-data.csv",
        "zip": d / "accessory.csv.zip",
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- timestamps

_DAY_CACHE: dict[str, int] = {}


def ts_ms_build(ts: str) -> int:
    """'YYYY-MM-DD HH:MM:SS.fff' (UTC) -> epoch milliseconds (datetime-based day cache)."""
    if len(ts) != 23 or ts[4] != "-" or ts[7] != "-" or ts[10] != " " or ts[13] != ":" \
            or ts[16] != ":" or ts[19] != ".":
        raise ValueError(f"bad timestamp {ts!r}")
    day = ts[:10]
    base = _DAY_CACHE.get(day)
    if base is None:
        d = datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
        base = int(d.timestamp()) * 1000
        _DAY_CACHE[day] = base
    hh, mm, ss, fff = ts[11:13], ts[14:16], ts[17:19], ts[20:23]
    if not (hh.isdigit() and mm.isdigit() and ss.isdigit() and fff.isdigit()):
        raise ValueError(f"bad timestamp {ts!r}")
    h, m, s = int(hh), int(mm), int(ss)
    if h > 23 or m > 59 or s > 59:
        raise ValueError(f"bad timestamp {ts!r}")
    return base + ((h * 60 + m) * 60 + s) * 1000 + int(fff)


def _days_from_civil(y: int, m: int, d: int) -> int:
    # Howard Hinnant's algorithm (proleptic Gregorian), independent of the datetime module.
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def ts_ms_verify(ts: bytes) -> int:
    if len(ts) != 23:
        raise ValueError(ts)
    y, mo, d = int(ts[0:4]), int(ts[5:7]), int(ts[8:10])
    h, mi, s, ms = int(ts[11:13]), int(ts[14:16]), int(ts[17:19]), int(ts[20:23])
    if ts[4:5] != b"-" or ts[7:8] != b"-" or ts[10:11] != b" " or ts[19:20] != b"." \
            or not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        raise ValueError(ts)
    return ((_days_from_civil(y, mo, d) * 24 + h) * 60 + mi) * 60000 + s * 1000 + ms


def iso_ms(t: int) -> str:
    return datetime.datetime.fromtimestamp(t / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


# --------------------------------------------------------------------------- depth parsing

def depth_build(raw: str) -> int:
    """float parse; must be a plain decimal with an integral value inside int16 (no rescaling)."""
    body = raw[1:] if raw.startswith("-") else raw
    if not body.replace(".", "", 1).isdigit() or not body.split(".")[0].isdigit():
        raise Fatal(f"non-numeric depth {raw!r}")
    v = float(raw)
    if not math.isfinite(v) or v != int(v):
        raise Fatal(f"fractional depth {raw!r} (refusing to rescale)")
    iv = int(v)
    if not I16_MIN <= iv <= I16_MAX:
        raise Fatal(f"depth {raw!r} outside int16")
    return iv


def depth_verify(raw: bytes) -> int:
    neg = raw[:1] == b"-"
    body = raw[1:] if neg else raw
    ip, dot, fp = body.partition(b".")
    if not ip.isdigit() or (fp and (not fp.isdigit() or fp.strip(b"0") != b"")):
        raise Fatal(f"verify: depth {raw!r} is not an integral plain decimal")
    iv = -int(ip) if neg else int(ip)
    if not I16_MIN <= iv <= I16_MAX:
        raise Fatal(f"verify: depth {raw!r} outside int16")
    return iv


# --------------------------------------------------------------------------- metadata

def load_reference(ref_path: Path, expected_rows: int = EXPECTED_REFERENCE_ROWS) -> dict:
    """Return {(tag_id, animal_id): {...deploy window...}} after validating maker, model and taxon."""
    with open(ref_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != expected_rows:
        raise Fatal(f"reference-data has {len(rows)} rows, expected {expected_rows}")
    out = {}
    for r in rows:
        if r["tag-model"] != TAG_MODEL or r["tag-manufacturer-name"] != TAG_MAKER:
            raise Fatal(f"reference row {r['tag-id']}: tag {r['tag-manufacturer-name']!r} {r['tag-model']!r}")
        if r["animal-taxon"] != TAXON:
            raise Fatal(f"reference row {r['tag-id']}: taxon {r['animal-taxon']!r}")
        key = (r["tag-id"], r["animal-id"])
        if key in out:
            raise Fatal(f"duplicate reference deployment {key}")
        out[key] = {
            "deploy_on": r["deploy-on-date"],
            "deploy_off": r["deploy-off-date"],
            "deploy_on_ms": ts_ms_build(r["deploy-on-date"]),
            "deploy_off_ms": ts_ms_build(r["deploy-off-date"]),
        }
    return out


def cmd_check_meta(data_root: Path) -> None:
    p = paths(data_root)
    item = json.loads(p["item"].read_text(encoding="utf-8"))
    md = item.get("metadata", {})

    def mv(key):
        return [x["value"] for x in md.get(key, [])]

    if item.get("uuid") != ITEM_UUID or item.get("handle") != HANDLE:
        raise Fatal(f"item uuid/handle mismatch: {item.get('uuid')} {item.get('handle')}")
    if mv("dc.rights") != [RIGHTS] or mv("dc.rights.uri") != [RIGHTS_URI]:
        raise Fatal(f"license changed: {mv('dc.rights')} {mv('dc.rights.uri')}")
    if mv("dc.identifier.doi") != [DOI]:
        raise Fatal(f"DOI changed: {mv('dc.identifier.doi')}")
    bundles = json.loads(p["bundles"].read_text(encoding="utf-8"))
    seen = {}
    for bu in bundles["_embedded"]["bundles"]:
        if bu.get("name") != "ORIGINAL":
            continue
        for bs in bu["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            seen[bs["uuid"]] = (bs["name"], bs["sizeBytes"], bs["checkSum"]["value"])
    for uuid, pin in PINNED_BITSTREAMS.items():
        if seen.get(uuid) != pin:
            raise Fatal(f"bitstream {uuid} changed: {seen.get(uuid)} != {pin}")
    flat = " ".join(p["readme"].read_text(encoding="utf-8").split())
    for needle in ("This data file is licensed by the Creative Commons Zero (CC0 1.0) license.",
                   "This file contains time-depth recordings.",
                   "barometric depth: The barometric water pressure depth. example: -11 units: m"):
        if needle not in flat:
            raise Fatal(f"README statement not found: {needle!r}")
    ref = load_reference(p["ref"])
    log(f"check-meta ok: {RIGHTS} ({RIGHTS_URI}), {DOI}, {len(seen)} ORIGINAL bitstreams, "
        f"{len(ref)} reference deployments all {TAG_MAKER} {TAG_MODEL} on {TAXON}")


def open_member_build(zip_path: Path, member: str, crc: int | None, usize: int | None):
    zf = zipfile.ZipFile(zip_path)
    names = [i.filename for i in zf.infolist() if not i.filename.startswith("__MACOSX/")]
    if names != [member]:
        raise Fatal(f"zip entries {names} != [{member!r}] (besides __MACOSX)")
    info = zf.getinfo(member)
    if info.compress_type != zipfile.ZIP_DEFLATED:
        raise Fatal(f"member compression {info.compress_type} != deflate")
    if crc is not None and (info.CRC != crc or info.file_size != usize):
        raise Fatal(f"member CRC/size {info.CRC:#x}/{info.file_size} != pinned {crc:#x}/{usize}")
    return zf, zf.open(info)


def cmd_check_zip(data_root: Path) -> None:
    p = paths(data_root)
    zf, raw = open_member_build(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE)
    with zf, raw:
        fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        reader = csv.reader(fh)
        header = next(reader)
        if header != HEADER:
            raise Fatal(f"accessory header {header} != {HEADER}")
        n = 0
        for row in reader:
            n += 1
            if len(row) != len(HEADER) or row[4] != SENSOR or row[8] != STUDY_NAME or row[5] != TAXON:
                raise Fatal(f"accessory row {n} unexpected: {row}")
            depth_build(row[3])
            ts_ms_build(row[2])
            if n >= 20000:
                break
        # drain the rest: zipfile raises BadZipFile on a CRC mismatch at end of stream
        total = 0
        while True:
            chunk = raw.read(1 << 22)
            if not chunk:
                break
            total += len(chunk)
    log(f"check-zip ok: single CSV member (CRC {CSV_CRC:#x}, {CSV_USIZE} bytes, CRC verified on full stream), "
        f"pinned header, first {n} rows are {SENSOR} integral depths in int16")


# --------------------------------------------------------------------------- per-deployment assembly

class Dep:
    __slots__ = ("t", "e", "v")

    def __init__(self):
        self.t = array.array("q")
        self.e = array.array("q")
        self.v = array.array("h")


def finalize(dep: Dep) -> tuple[array.array, array.array, dict]:
    """Sort by (timestamp, event-id); keep the lowest event-id per timestamp; count duplicates."""
    t, e, v = dep.t, dep.e, dep.v
    n = len(t)
    in_order = all((t[i], e[i]) < (t[i + 1], e[i + 1]) for i in range(n - 1))
    order = range(n) if in_order else sorted(range(n), key=lambda i: (t[i], e[i]))
    ot = array.array("q")
    ov = array.array("h")
    dup_same = dup_conflict = 0
    last_t = None
    last_v = None
    for i in order:
        ti = t[i]
        if ti == last_t:
            if v[i] == last_v:
                dup_same += 1
            else:
                dup_conflict += 1
            continue
        ot.append(ti)
        ov.append(v[i])
        last_t, last_v = ti, v[i]
    return ov, ot, {"dup_same_dropped": dup_same, "dup_conflict_dropped": dup_conflict,
                    "source_order_sorted": bool(in_order)}


# --------------------------------------------------------------------------- build ingest (zipfile + csv)

def ingest_build(text_fh, ref: dict) -> tuple[dict, dict]:
    reader = csv.reader(text_fh)
    header = next(reader)
    if header != HEADER:
        raise Fatal(f"header {header} != {HEADER}")
    st = collections.Counter()
    per_dep = collections.defaultdict(collections.Counter)
    deps: dict = collections.defaultdict(Dep)
    for row in reader:
        st["rows"] += 1
        if len(row) != 9:
            st["malformed"] += 1
            continue
        eid_s, vis, ts, raw, sensor, taxon, tag, ind, study = row
        if sensor != SENSOR:
            st["other_sensor"] += 1
            continue
        if study != STUDY_NAME or taxon != TAXON or not eid_s.isdigit():
            st["malformed"] += 1
            continue
        try:
            t = ts_ms_build(ts)
        except ValueError:
            st["malformed"] += 1
            continue
        key = (tag, ind)
        r = ref.get(key)
        if r is None:
            raise Fatal(f"deployment {key} not in reference data")
        if vis == "false":
            per_dep[key]["dropped_invisible"] += 1
            st["invisible"] += 1
            continue
        if vis != "true":
            st["malformed"] += 1
            continue
        if raw == "":
            per_dep[key]["dropped_empty"] += 1
            st["empty"] += 1
            continue
        try:
            v = depth_build(raw)
        except Fatal as exc:
            raise Fatal(f"event {eid_s}: {exc}")
        if not r["deploy_on_ms"] <= t <= r["deploy_off_ms"]:
            per_dep[key]["dropped_out_of_window"] += 1
            st["out_of_window"] += 1
            continue
        d = deps[key]
        d.t.append(t)
        d.e.append(int(eid_s))
        d.v.append(v)
    if st["rows"] and st["malformed"] > MAX_MALFORMED_SHARE * st["rows"]:
        raise Fatal(f"{st['malformed']} malformed rows of {st['rows']}")
    out = {}
    for key, d in deps.items():
        if len(set(d.e)) != len(d.e):
            raise Fatal(f"repeated event-id in {key}")
        vals, times, dst = finalize(d)
        per_dep[key].update({k: v for k, v in dst.items() if k != "source_order_sorted"})
        per_dep[key]["source_order_sorted"] = int(dst["source_order_sorted"])
        st["dup_same_dropped"] += dst["dup_same_dropped"]
        st["dup_conflict_dropped"] += dst["dup_conflict_dropped"]
        out[key] = (vals, times)
    stats = {"global": dict(st), "per_deployment": {"|".join(k): dict(v) for k, v in per_dep.items()}}
    return out, stats


# --------------------------------------------------------------------------- verify ingest (raw inflate + byte split)

def iter_member_lines_raw(zip_path: Path, member: str, crc: int | None, usize: int | None):
    """Independent of zipfile: parse EOCD/central directory by hand, raw-inflate the member from its
    local header, yield lines (bytes, CR/LF stripped), then check CRC32 and size."""
    data = zip_path.read_bytes() if zip_path.stat().st_size < (1 << 31) else None
    if data is None:
        raise Fatal("verify: zip unexpectedly large")
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if eocd < 0:
        raise Fatal("verify: no end-of-central-directory record")
    _, _, _, _, n_entries, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", data[eocd:eocd + 22])
    pos = cd_off
    entry = None
    for _ in range(n_entries):
        if data[pos:pos + 4] != b"PK\x01\x02":
            raise Fatal("verify: bad central directory entry")
        f = struct.unpack("<IHHHHHHIIIHHHHHII", data[pos:pos + 46])
        name = data[pos + 46:pos + 46 + f[10]].decode("utf-8")
        if name == member:
            entry = {"method": f[4], "crc": f[7], "csize": f[8], "usize": f[9], "off": f[16]}
        pos += 46 + f[10] + f[11] + f[12]
    if entry is None or entry["method"] != 8:
        raise Fatal(f"verify: member {member!r} missing or not deflate: {entry}")
    if crc is not None and (entry["crc"] != crc or entry["usize"] != usize):
        raise Fatal(f"verify: member CRC/size {entry} != pinned")
    lo = entry["off"]
    if data[lo:lo + 4] != b"PK\x03\x04":
        raise Fatal("verify: bad local header")
    nl, xl = struct.unpack("<HH", data[lo + 26:lo + 30])
    start = lo + 30 + nl + xl
    comp = memoryview(data)[start:start + entry["csize"]]
    dec = zlib.decompressobj(-15)
    crc_acc = 0
    total = 0
    pending = b""
    step = 1 << 20
    for i in range(0, len(comp), step):
        chunk = dec.decompress(comp[i:i + step])
        crc_acc = zlib.crc32(chunk, crc_acc)
        total += len(chunk)
        buf = pending + chunk
        lines = buf.split(b"\n")
        pending = lines.pop()
        for ln in lines:
            yield ln[:-1] if ln.endswith(b"\r") else ln
    tail = dec.flush()
    crc_acc = zlib.crc32(tail, crc_acc)
    total += len(tail)
    pending += tail
    if not dec.eof:
        raise Fatal("verify: deflate stream truncated")
    if pending:
        yield pending[:-1] if pending.endswith(b"\r") else pending
    if crc_acc != entry["crc"] or total != entry["usize"]:
        raise Fatal(f"verify: inflated CRC/size {crc_acc:#x}/{total} != central directory {entry['crc']:#x}/{entry['usize']}")


def _unq(s: bytes) -> bytes:
    if len(s) >= 2 and s[:1] == b'"' and s[-1:] == b'"':
        return s[1:-1]
    return s


def ingest_verify(lines, ref: dict) -> tuple[dict, dict]:
    """Plain split on ',' (no field of this table contains a comma or an embedded quote)."""
    first = next(lines)
    if [_unq(x).decode() for x in first.split(b",")] != HEADER:
        raise Fatal(f"verify: header mismatch {first!r}")
    win = {(k[0].encode(), k[1].encode()): (r["deploy_on_ms"], r["deploy_off_ms"]) for k, r in ref.items()}
    sensor_b, study_b, taxon_b = SENSOR.encode(), STUDY_NAME.encode(), TAXON.encode()
    acc: dict = {}
    drops = collections.Counter()
    rows = malformed = 0
    for line in lines:
        rows += 1
        f = line.split(b",")
        if len(f) != 9:
            malformed += 1
            continue
        eid_s, vis, ts, raw, sensor, taxon, tag, ind, study = (_unq(x) for x in f)
        if sensor != sensor_b:
            drops["other_sensor"] += 1
            continue
        if study != study_b or taxon != taxon_b or not eid_s.isdigit():
            malformed += 1
            continue
        try:
            t = ts_ms_verify(ts)
        except ValueError:
            malformed += 1
            continue
        key = (tag, ind)
        w = win.get(key)
        if w is None:
            raise Fatal(f"verify: deployment {key} not in reference data")
        if vis == b"false":
            drops["invisible"] += 1
            continue
        if vis != b"true":
            malformed += 1
            continue
        if raw == b"":
            drops["empty"] += 1
            continue
        v = depth_verify(raw)
        if t < w[0] or t > w[1]:
            drops["out_of_window"] += 1
            continue
        d = acc.get(key)
        if d is None:
            d = acc[key] = (array.array("q"), array.array("q"), array.array("h"))
        d[0].append(t)
        d[1].append(int(eid_s))
        d[2].append(v)
    if rows and malformed > MAX_MALFORMED_SHARE * rows:
        raise Fatal(f"verify: {malformed} malformed rows of {rows}")
    out = {}
    dups_by_key = {}
    for kb, (t, e, v) in acc.items():
        key = (kb[0].decode(), kb[1].decode())
        if len(set(e)) != len(e):
            raise Fatal(f"verify: repeated event-id in {key}")
        idx = sorted(range(len(t)), key=lambda i: (t[i], e[i]))
        keep_t, keep_v = array.array("q"), array.array("h")
        dups = 0
        for i in idx:
            if keep_t and keep_t[-1] == t[i]:
                dups += 1
                continue
            keep_t.append(t[i])
            keep_v.append(v[i])
        drops["duplicates_dropped"] += dups
        dups_by_key[key] = dups
        out[key] = (keep_v, keep_t)
    return out, {"rows": rows, "malformed": malformed, **drops, "dups_by_key": dups_by_key}


# --------------------------------------------------------------------------- stats, checks, outputs

def series_stats(values: array.array, times: array.array) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = collections.Counter(times[i + 1] - times[i] for i in range(n - 1))
    modal_step = max(steps.items(), key=lambda kv: (kv[1], -kv[0]))[0] if steps else 0
    gaps = {s: c for s, c in steps.items() if s > STEP_MS}
    blob = values.tobytes() if sys.byteorder == "little" else _swapped(values)
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "fill_flag": mode_count / n >= FILL_FLAG_SHARE,
        "share_nonnegative": round(sum(c for x, c in counts.items() if x >= 0) / n, 6),
        "share_below_minus_100m": round(sum(c for x, c in counts.items() if x < -100) / n, 6),
        "modal_step_ms": modal_step,
        "non_modal_steps": sum(c for s, c in steps.items() if s != modal_step),
        "gaps_over_1s": sum(gaps.values()),
        "gap_total_missing_s": sum((s - STEP_MS) * c for s, c in gaps.items()) // 1000,
        "max_step_ms": max(steps) if steps else 0,
        "min_step_ms": min(steps) if steps else 0,
        "first_timestamp": iso_ms(times[0]),
        "last_timestamp": iso_ms(times[-1]),
        "sha256": hashlib.sha256(blob).hexdigest(),
    }


def _swapped(values: array.array) -> bytes:
    c = array.array("h", values)
    c.byteswap()
    return c.tobytes()


def le_bytes(values: array.array) -> bytes:
    return values.tobytes() if sys.byteorder == "little" else _swapped(values)


def check_deployment(key, st: dict, dup_total: int) -> None:
    if st["value_count"] < MIN_VALUES:
        raise Fatal(f"deployment {key}: only {st['value_count']} values (< {MIN_VALUES})")
    if st["distinct_values"] < MIN_DISTINCT:
        raise Fatal(f"deployment {key}: only {st['distinct_values']} distinct values (degenerate)")
    if st["modal_step_ms"] != STEP_MS:
        raise Fatal(f"deployment {key}: modal step {st['modal_step_ms']} ms != declared {STEP_MS} ms")
    if st["min_step_ms"] <= 0:
        raise Fatal(f"deployment {key}: non-increasing timestamps after de-duplication")
    if dup_total > MAX_DUP_SHARE * st["value_count"]:
        raise Fatal(f"deployment {key}: {dup_total} duplicate-timestamp rows (> {MAX_DUP_SHARE:.0%})")


def sample_name(key) -> str:
    tag, ind = key
    for s in (tag, ind):
        if not s or any(not (c.isalnum() or c in "_-") for c in s):
            raise Fatal(f"unsafe identifier {s!r}")
    return f"{tag}__{ind}.bin"


def write_outputs(data_root: Path, deps: dict, ref: dict, stats: dict, source_label: str,
                  min_deployments: int = MIN_DEPLOYMENTS) -> list[dict]:
    p = paths(data_root)
    if len(deps) < min_deployments:
        raise Fatal(f"only {len(deps)} deployments with data (< {min_deployments})")
    missing = sorted(set(ref) - set(deps))
    sdir = p["samples"]
    sdir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".build_", dir=sdir.parent))
    rows = []
    for key in sorted(deps):
        values, times = deps[key]
        st = series_stats(values, times)
        pd = stats["per_deployment"].get("|".join(key), {})
        dup_total = pd.get("dup_same_dropped", 0) + pd.get("dup_conflict_dropped", 0)
        check_deployment(key, st, dup_total)
        name = sample_name(key)
        (tmp / name).write_bytes(le_bytes(values))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 2 * len(values),
            "tag_local_identifier": key[0],
            "individual_local_identifier": key[1],
            "deploy_on": ref[key]["deploy_on"],
            "deploy_off": ref[key]["deploy_off"],
            "dropped_invisible": pd.get("dropped_invisible", 0),
            "dropped_empty": pd.get("dropped_empty", 0),
            "dropped_out_of_window": pd.get("dropped_out_of_window", 0),
            "dup_same_dropped": pd.get("dup_same_dropped", 0),
            "dup_conflict_dropped": pd.get("dup_conflict_dropped", 0),
            "source": source_label,
            "source_doi": DOI,
            **st,
        }
        rows.append(row)
        flag = " FILL_FLAG(>=80% one value)" if st["fill_flag"] else ""
        log(f"  {name}: n={st['value_count']} range={st['min']}..{st['max']} distinct={st['distinct_values']} "
            f"mode={st['mode_value']}@{st['mode_share']:.3f} nonneg={st['share_nonnegative']:.3f} "
            f"<-100m={st['share_below_minus_100m']:.3f} step={st['modal_step_ms']}ms "
            f"nonmodal={st['non_modal_steps']} gaps={st['gaps_over_1s']} missing={st['gap_total_missing_s']}s "
            f"maxstep={st['max_step_ms']}ms drops(inv/empty/win/dup=/dup!=)={row['dropped_invisible']}/"
            f"{row['dropped_empty']}/{row['dropped_out_of_window']}/{row['dup_same_dropped']}/"
            f"{row['dup_conflict_dropped']} {st['first_timestamp']}..{st['last_timestamp']}{flag}")
    if sdir.exists():
        for f in sdir.iterdir():
            f.unlink()
        sdir.rmdir()
    tmp.rename(sdir)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    with open(p["index"], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    total = sum(r["value_count"] for r in rows)
    stats["realized"] = {"samples": len(rows), "values": total, "bytes": 2 * total,
                         "reference_deployments_without_data": ["|".join(k) for k in missing]}
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    log(f"build: {len(rows)} samples, {total} values, {2 * total} bytes; reference deployments without "
        f"depth data: {['|'.join(k) for k in missing]}; global {stats['global']}")
    return rows


def check_expected_keys(deps: dict) -> None:
    got = frozenset(deps)
    if got != EXPECTED_DEPLOYMENTS_WITH_DATA:
        raise Fatal(f"deployments with depth data changed: extra {sorted(got - EXPECTED_DEPLOYMENTS_WITH_DATA)}, "
                    f"missing {sorted(EXPECTED_DEPLOYMENTS_WITH_DATA - got)}")


def cmd_build(data_root: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    zf, raw = open_member_build(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE)
    with zf, raw:
        deps, stats = ingest_build(io.TextIOWrapper(raw, encoding="utf-8", newline=""), ref)
    check_expected_keys(deps)
    write_outputs(data_root, deps, ref, stats, CSV_MEMBER)


def verify_outputs(data_root: Path, deps: dict, manifest: dict | None, dups_by_key: dict,
                   min_deployments: int = MIN_DEPLOYMENTS) -> None:
    p = paths(data_root)
    rows = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(deps) or len(rows) < min_deployments:
        raise Fatal(f"verify: index has {len(rows)} rows, re-derived {len(deps)} deployments")
    on_disk = sorted(f.name for f in p["samples"].iterdir())
    expected_names = sorted(sample_name(k) for k in deps)
    if on_disk != expected_names:
        raise Fatal(f"verify: sample files {on_disk} != {expected_names}")
    by_name = {Path(r["sample_path"]).name: r for r in rows}
    total_bytes = 0
    counts = []
    for key in sorted(deps):
        values, times = deps[key]
        name = sample_name(key)
        r = by_name.get(name)
        if r is None:
            raise Fatal(f"verify: no index row for {name}")
        blob = (data_root / r["sample_path"]).read_bytes()
        if blob != le_bytes(values):
            raise Fatal(f"verify: {name} bytes differ from re-derived series")
        decoded = array.array("h")
        decoded.frombytes(blob)
        if sys.byteorder != "little":
            decoded.byteswap()
        st = series_stats(decoded, times)
        dups = dups_by_key.get(key, 0)
        if r.get("dup_same_dropped", 0) + r.get("dup_conflict_dropped", 0) != dups:
            raise Fatal(f"verify: {name} index duplicate counts != re-derived {dups}")
        check_deployment(key, st, dups)
        for k, v in st.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != re-derived {v!r}")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                 "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
                 "value_count": len(blob) // 2, "tag_local_identifier": key[0],
                 "individual_local_identifier": key[1],
                 "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}"}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != {v!r}")
        if st["min"] == st["max"]:
            raise Fatal(f"verify: {name} constant")
        total_bytes += len(blob)
        counts.append(len(values))
    counts.sort()
    med = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if sum(counts) < 10000 or med < 1000:
        raise Fatal(f"verify: floors failed values={sum(counts)} median={med}")
    if manifest is not None:
        ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(ser) != 1:
            raise Fatal("verify: manifest series missing")
        if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
            raise Fatal(f"verify: manifest sample_count/total_size_bytes {ser[0]['sample_count']}/"
                        f"{ser[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    log(f"verify ok: {len(rows)} samples, {sum(counts)} values, {total_bytes} bytes, median {med:.0f} values")


def cmd_verify(data_root: Path, manifest_path: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    deps, drops = ingest_verify(iter_member_lines_raw(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE), ref)
    dups_by_key = drops.pop("dups_by_key")
    log(f"verify re-parse: {drops}")
    check_expected_keys(deps)
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    verify_outputs(data_root, deps, manifest, dups_by_key)


# --------------------------------------------------------------------------- selftest

def cmd_selftest() -> None:
    import random
    rng = random.Random(11)
    n_dep = 4
    ref_hdr = ("tag-id,animal-id,animal-taxon,deploy-on-date,deploy-off-date,animal-life-stage,attachment-type,"
               "deploy-on-latitude,deploy-on-longitude,deployment-id,manipulation-type,tag-manufacturer-name,"
               "tag-model,tag-readout-method\n")
    tags = [(f"2007MX-MK10-0{i}83{i}", f"44{i}083{i}") for i in range(n_dep)]
    ref_txt = ref_hdr + "".join(
        f"{t},{a},{TAXON},2007-03-31 23:59:00.000,2007-04-02 00:00:00.000,adult,implant,28.2,-112.2,"
        f"x{t},none,{TAG_MAKER},{TAG_MODEL},satellite\n" for t, a in tags)
    base = ts_ms_build("2007-04-01 00:00:00.000")
    lines = []
    expect = {}
    eid = 11871732298
    for k, (t, a) in enumerate(tags):
        rows = []
        n = 3000 + 101 * k
        tt = base + 1000 * k
        depth = 3
        for j in range(n):
            depth = max(-1900, min(5, depth + rng.choice([-3, -2, -1, 0, 0, 1, 2, 3])))
            tt += STEP_MS if j != 1500 else 40 * STEP_MS  # one gap, kept unfilled
            ts = datetime.datetime.fromtimestamp(tt / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")
            rows.append((tt, eid, depth))
            lines.append((eid, "true", ts, f"{depth}.0", t, a))
            eid += 1
        # duplicate timestamps: same value and conflicting value (higher event-id, dropped)
        dts = datetime.datetime.fromtimestamp(rows[10][0] / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")
        lines.append((eid, "true", dts, f"{rows[10][2]}.0", t, a)); eid += 1
        lines.append((eid, "true", dts, f"{rows[10][2] - 7}.0", t, a)); eid += 1
        # invisible, empty and out-of-window rows: dropped
        lines.append((eid, "false", "2007-04-01 12:00:00.500", "-13.0", t, a)); eid += 1
        lines.append((eid, "true", "2007-04-01 12:00:01.000", "", t, a)); eid += 1
        lines.append((eid, "true", "2007-04-03 00:00:00.000", "-50.0", t, a)); eid += 1
        expect[(t, a)] = array.array("h", (d for _, _, d in rows))
    rng.shuffle(lines)

    def render(lns) -> bytes:
        out = io.StringIO()
        out.write(",".join(HEADER) + "\r\n")
        for e, vis, ts, v, t, a in lns:
            out.write(f'{e},{vis},{ts},{v},"{SENSOR}","{TAXON}","{t}","{a}","{STUDY_NAME}"\r\n')
        return out.getvalue().encode("utf-8")

    def make_zip(path: Path, payload: bytes) -> None:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("synthetic.csv", payload)
            zf.writestr("__MACOSX/._synthetic.csv", b"junk")

    def run_build(zp: Path, ref):
        zf, raw = open_member_build(zp, "synthetic.csv", None, None)
        with zf, raw:
            return ingest_build(io.TextIOWrapper(raw, encoding="utf-8", newline=""), ref)

    def run_verify(zp: Path, ref):
        return ingest_verify(iter_member_lines_raw(zp, "synthetic.csv", None, None), ref)

    # parser unit checks
    for good, val in (("-64.0", -64), ("3.0", 3), ("-0.0", 0), ("12", 12), ("-1999.00", -1999)):
        assert depth_build(good) == val and depth_verify(good.encode()) == val, good
    for bad in ("-12.5", "40000.0", "-40000", "1e3", "nan", "inf", "--3", "3.", "", "0x10"):
        for fn, arg in ((depth_build, bad), (depth_verify, bad.encode())):
            try:
                r = fn(arg)
                if bad == "3.":  # '3.' is an integral plain decimal in both parsers
                    assert r == 3
                    continue
                raise AssertionError(f"bad depth {bad!r} accepted by {fn.__name__}")
            except Fatal:
                pass
    for ts in ("2007-04-02 20:23:00.000", "2008-02-29 23:59:59.999", "1999-12-31 00:00:00.000"):
        assert ts_ms_build(ts) == ts_ms_verify(ts.encode()), ts

    with tempfile.TemporaryDirectory(prefix="divedepth_selftest_") as td:
        root = Path(td)
        p = paths(root)
        p["dl"].mkdir(parents=True)
        p["ref"].write_text(ref_txt, encoding="utf-8")
        ref = load_reference(p["ref"], expected_rows=n_dep)
        zp = p["dl"] / "synthetic.zip"
        make_zip(zp, render(lines))
        deps_b, stats = run_build(zp, ref)
        deps_v, drops = run_verify(zp, ref)
        for key, exp in expect.items():
            assert deps_b[key][0] == exp, f"build ingest mismatch {key}"
            assert deps_v[key][0] == exp, f"verify ingest mismatch {key}"
            assert deps_b[key][1] == deps_v[key][1]
        g = stats["global"]
        assert g["invisible"] == drops["invisible"] == n_dep
        assert g["empty"] == drops["empty"] == n_dep
        assert g["out_of_window"] == drops["out_of_window"] == n_dep
        assert g["dup_same_dropped"] == g["dup_conflict_dropped"] == n_dep
        assert drops["duplicates_dropped"] == 2 * n_dep
        rows = write_outputs(root, deps_b, ref, stats, "synthetic", min_deployments=n_dep)
        assert all(r["gaps_over_1s"] == 1 and r["max_step_ms"] == 40 * STEP_MS
                   and r["gap_total_missing_s"] == 39 for r in rows), rows[0]
        verify_outputs(root, deps_v, None, drops["dups_by_key"], min_deployments=n_dep)
        # tamper detection: change one int16 value
        victim = root / rows[0]["sample_path"]
        b = bytearray(victim.read_bytes()); b[10] ^= 0x01; victim.write_bytes(bytes(b))
        try:
            verify_outputs(root, deps_v, None, drops["dups_by_key"], min_deployments=n_dep)
            raise AssertionError("tamper not detected")
        except Fatal:
            pass
        # corrupted compressed payload must fail the independent inflate (CRC or stream error)
        zb = bytearray(zp.read_bytes()); zb[200] ^= 0xFF
        zbad = p["dl"] / "corrupt.zip"; zbad.write_bytes(bytes(zb))
        try:
            run_verify(zbad, ref)
            raise AssertionError("corrupt zip accepted by verify")
        except (Fatal, zlib.error):
            pass
        # fractional / out-of-range depth must be fatal in both parsers
        for bad in ("-12.5", "40000.0"):
            zb2 = p["dl"] / "bad.zip"
            make_zip(zb2, render(lines[:50] + [(1, "true", "2007-04-01 06:00:00.000", bad, tags[0][0], tags[0][1])]))
            for fn in (run_build, run_verify):
                try:
                    fn(zb2, ref)
                    raise AssertionError(f"bad depth {bad} accepted")
                except Fatal:
                    pass
        # unknown deployment must be fatal
        make_zip(zb2, render(lines[:50] + [(2, "true", "2007-04-01 06:00:00.000", "-5.0", "X", "Y")]))
        for fn in (run_build, run_verify):
            try:
                fn(zb2, ref)
                raise AssertionError("unknown deployment accepted")
            except Fatal:
                pass
        # too few deployments must be fatal
        try:
            write_outputs(root, dict(list(deps_b.items())[1:]), ref, stats, "synthetic", min_deployments=n_dep)
            raise AssertionError("missing deployment accepted")
        except Fatal:
            pass
        # constant / non-1-Hz deployments must be fatal
        k0 = next(iter(deps_b))
        for vals, times in ((array.array("h", [3] * 2000), array.array("q", range(0, 2000000, 1000))),
                            (expect[k0][:2000], array.array("q", range(0, 4000000, 2000)))):
            try:
                check_deployment(k0, series_stats(vals, times), 0)
                raise AssertionError("degenerate deployment accepted")
            except Fatal:
                pass
    log("selftest ok: CRLF quoted CSV in a deflate zip with __MACOSX junk, shuffled rows, invisible/empty/"
        "out-of-window drops, duplicate-timestamp policy, unfilled gap, tamper, corrupt deflate, fractional and "
        "out-of-int16 depth, unknown and missing deployment, constant and non-1-Hz detection")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check-meta", "check-zip", "selftest", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            cmd_selftest()
        elif a.cmd == "check-meta":
            cmd_check_meta(a.data_root)
        elif a.cmd == "check-zip":
            cmd_check_zip(a.data_root)
        elif a.cmd == "build":
            cmd_build(a.data_root)
        elif a.cmd == "verify":
            cmd_verify(a.data_root, a.manifest)
    except (Fatal, zipfile.BadZipFile) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
