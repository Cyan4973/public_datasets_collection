#!/usr/bin/env python3
"""Coats Island thick-billed murre Lotek LAT2800S external temperature -> int16 centi-degC samples.

Subcommands (all local, no network):
  check-meta   validate item / bundle JSON (license, DOI, pinned bitstreams), the README and the
               reference data (52 Lotek LAT2800S leg-band deployments on Uria lomvia)
  check-zip    validate the four winter-half zips: magic, single CSV member with pinned CRC/size,
               full CRC-checked stream, pinned CSV header and the first rows (semantic check)
  selftest     synthetic end-to-end test of build ingest + verify ingest + output checks
  build        zipfile + csv.reader + Decimal parse; one int16 sample per deployment x winter
  verify       independent parse (hand-parsed central directory, raw zlib inflate with CRC check,
               byte split tokenizer, integer string parse); re-derive every byte and index statistic
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime
import decimal
import hashlib
import io
import json
import struct
import sys
import tempfile
import tomllib
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "movebank_coats_murre_lotek_lat2800_external_temp_centi_i16"
SERIES_ID = "lat2800s_external_temperature_10s_centi_degc_i16"
API = "https://datarepository.movebank.org/server/api/core"
ITEM_UUID = "2667cfef-68b0-43b7-9fd7-c6aedddcf936"
HANDLE = "10255/move.1543"
DOI = "doi:10.5441/001/1.81bs0nf7"
REF_ITEM_UUID = "ff5ef373-0787-40ff-a896-c389dd1e8e42"
REF_HANDLE = "10255/move.1570"
REF_DOI = "doi:10.5441/001/1.81bs0nf7/5"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
STUDY_NAME = "Thick-billed murre Patterson Coats meps13890"
TAXON = "Uria lomvia"
SENSOR = "solar-geolocator-raw"
TAG_MAKER = "Lotek"
TAG_MODEL = "LAT2800S"
ATTACHMENT = "leg-band"
DUTY_CYCLE = "light, temp, depth, wet/dry state recorded every 10 sec"
EXPECTED_REFERENCE_ROWS = 52

_P = "Thick-billed murre Patterson Coats meps13890_part-"
# Winter halves in processing order. (winter, local file, bitstream uuid, DSpace name, size, md5,
# CSV member, member CRC32, member uncompressed size) -- from the DSpace bundle listing and the zip
# central directories (range probe 2026-12-21).
ZIPS = [
    (2018, "part-20180101-20180214.csv.zip", "bcd21e80-68e7-4d65-9f84-2be7fc83999e",
     _P + "20180101-20180214.csv.zip", 128636311, "e3d22b899acf132b5a5a434d512c6546",
     _P + "20180101-20180214.csv", 0x51AE7D14, 2394028486),
    (2018, "part-20180215-20180331.csv.zip", "e22cb159-14be-40ad-a11a-934a975c77af",
     _P + "20180215-20180331.csv.zip", 132703542, "777101604568150aec768dbffa16b9d2",
     _P + "20180215-20180331.csv", 0x40B7252C, 2376394358),
    (2019, "part-20190101-20190214.csv.zip", "084b0f1f-c9e5-4f93-b6bd-98b1816de44e",
     _P + "20190101-20190214.csv.zip", 70077353, "eed2bec1ed8f8a10bde103c55ddac6b7",
     _P + "20190101-20190214.csv", 0x97DA21C4, 1267553504),
    (2019, "part-20190215-20190331.csv.zip", "2de38237-f5df-46c3-8e5f-e6a96196d2e7",
     _P + "20190215-20190331.csv.zip", 71277987, "69045982e92fdc538ef3e29a6bdb3d40",
     _P + "20190215-20190331.csv", 0xE43234C0, 1231811524),
]
README_PIN = ("9986af9c-4873-4b3f-ac8d-0a762b41676a", "README.txt", 20341, "b71d49fae7ffc74d5e8f0e1ebcbe8d85")
REF_PIN = ("5efc726d-31a6-477d-aa4f-df411444efe8", _P + "reference-data.csv", 20756,
           "44fa0b6e73b3ab675b74ac8061d1c7be")
WINTER_WINDOWS = {2018: ("2018-01-01 00:00:00.000", "2018-03-31 23:59:59.999"),
                  2019: ("2019-01-01 00:00:00.000", "2019-03-31 23:59:59.999")}
HEADER = ["event-id", "visible", "timestamp", "bar:barometric-depth", "bar:barometric-pressure",
          "behavioural-classification", "external-temperature", "gls:light-level", "wet", "sensor-type",
          "individual-taxon-canonical-name", "tag-local-identifier", "individual-local-identifier",
          "study-name"]
COL_TEMP = 6
COL_WET = 8
STEP_MS = 10000
MIN_VALUES = 1000
MIN_DISTINCT = 10
STUCK_SHARE = 0.80
MAX_MALFORMED_SHARE = 0.01
MAX_DUP_SHARE = 0.01
MIN_SAMPLES = 30
I16_MIN, I16_MAX = -32768, 32767
# Publisher-side duplicate deployment-winters (found by the acceptance judge's cross-sample byte scan,
# 2026-12-21): {excluded label: (kept partner label, lag in values, pinned overlap length)}. Tag 687 was
# recovered from bird 99696848 on 2018-07-13 and redeployed on bird 99696840 on 2018-08-01; the 2019 file
# of the second deployment replays the first deployment's memory with a +392-day clock shift, so
# excluded[lag:] == partner[:overlap] (27 days = 233,280 steps of 10 s). The evidence is re-checked on
# every build and verify (fatal if it no longer holds).
DUPLICATE_EXCLUSIONS = {"2019|687|99696840": ("2018|687|99696848", 233280, 544320)}
MIN_DUP_OVERLAP = 500000
# generic cross-sample duplicate guard in verify (seeded 64-value windows searched in every other sample)
GUARD_WINDOWS = 20
GUARD_WIDTH = 64
GUARD_MIN_DISTINCT = 20
GUARD_SEED = 20261221


class Fatal(Exception):
    pass


def paths(data_root: Path) -> dict:
    d = data_root / "downloads" / DATASET_ID
    return {
        "dl": d,
        "item": d / "item.json",
        "bundles": d / "bundles.json",
        "ref_item": d / "reference_item.json",
        "readme": d / "README.txt",
        "ref": d / "reference-data.csv",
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
    if ts[4:5] != b"-" or ts[7:8] != b"-" or ts[10:11] != b" " or ts[13:14] != b":" \
            or ts[16:17] != b":" or ts[19:20] != b".":
        raise ValueError(ts)
    y, mo, d = int(ts[0:4]), int(ts[5:7]), int(ts[8:10])
    h, mi, s, ms = int(ts[11:13]), int(ts[14:16]), int(ts[17:19]), int(ts[20:23])
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        raise ValueError(ts)
    return ((_days_from_civil(y, mo, d) * 24 + h) * 60 + mi) * 60000 + s * 1000 + ms


def iso_ms(t: int) -> str:
    return datetime.datetime.fromtimestamp(t / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


# --------------------------------------------------------------------------- temperature parsing

_HUNDRED = decimal.Decimal(100)


def temp_build(raw: str) -> int:
    """Decimal parse of a plain decimal degC token -> exact centi-degC integer (fatal if not exact)."""
    body = raw[1:] if raw.startswith("-") else raw
    ip, dot, fp = body.partition(".")
    if not ip.isdigit() or (dot and not fp.isdigit()):
        raise Fatal(f"non-numeric external-temperature {raw!r}")
    c = decimal.Decimal(raw) * _HUNDRED
    if c != c.to_integral_value():
        raise Fatal(f"external-temperature {raw!r} is not on the 0.01 degC grid (refusing to round)")
    iv = int(c)
    if not I16_MIN <= iv <= I16_MAX:
        raise Fatal(f"external-temperature {raw!r} outside int16 centi-degC")
    return iv


def temp_verify(raw: bytes) -> int:
    neg = raw[:1] == b"-"
    body = raw[1:] if neg else raw
    ip, dot, fp = body.partition(b".")
    if not ip.isdigit() or (dot and not fp.isdigit()):
        raise Fatal(f"verify: external-temperature {raw!r} is not a plain decimal")
    if fp[2:].strip(b"0"):
        raise Fatal(f"verify: external-temperature {raw!r} has sub-0.01 digits")
    iv = int(ip) * 100 + int((fp + b"00")[:2])
    iv = -iv if neg else iv
    if not I16_MIN <= iv <= I16_MAX:
        raise Fatal(f"verify: external-temperature {raw!r} outside int16")
    return iv


# --------------------------------------------------------------------------- metadata

def load_reference(ref_path: Path, expected_rows: int = EXPECTED_REFERENCE_ROWS) -> dict:
    """Return {(tag_id, animal_id): {...}} after validating maker, model, attachment, duty cycle, taxon."""
    with open(ref_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != expected_rows:
        raise Fatal(f"reference-data has {len(rows)} rows, expected {expected_rows}")
    out = {}
    for r in rows:
        if (r["tag-manufacturer-name"], r["tag-model"], r["attachment-type"], r["duty-cycle"], r["animal-taxon"]) \
                != (TAG_MAKER, TAG_MODEL, ATTACHMENT, DUTY_CYCLE, TAXON):
            raise Fatal(f"reference row {r['tag-id']}|{r['animal-id']}: unexpected tag/attachment/duty/taxon")
        key = (r["tag-id"], r["animal-id"])
        if key in out:
            raise Fatal(f"duplicate reference deployment {key}")
        out[key] = {"deploy_on": r["deploy-on-date"], "deploy_off": r["deploy-off-date"],
                    "deploy_on_ms": ts_ms_build(r["deploy-on-date"]),
                    "deploy_off_ms": ts_ms_build(r["deploy-off-date"])}
    return out


def _md(item: dict, key: str) -> list:
    return [x["value"] for x in item.get("metadata", {}).get(key, [])]


def cmd_check_meta(data_root: Path) -> None:
    p = paths(data_root)
    item = json.loads(p["item"].read_text(encoding="utf-8"))
    if item.get("uuid") != ITEM_UUID or item.get("handle") != HANDLE:
        raise Fatal(f"item uuid/handle mismatch: {item.get('uuid')} {item.get('handle')}")
    if _md(item, "dc.rights") != [RIGHTS] or _md(item, "dc.rights.uri") != [RIGHTS_URI]:
        raise Fatal(f"license changed: {_md(item, 'dc.rights')} {_md(item, 'dc.rights.uri')}")
    if _md(item, "dc.identifier.doi") != [DOI]:
        raise Fatal(f"DOI changed: {_md(item, 'dc.identifier.doi')}")
    ref_item = json.loads(p["ref_item"].read_text(encoding="utf-8"))
    if ref_item.get("uuid") != REF_ITEM_UUID or ref_item.get("handle") != REF_HANDLE:
        raise Fatal(f"reference item uuid/handle mismatch: {ref_item.get('uuid')} {ref_item.get('handle')}")
    if _md(ref_item, "dc.rights") != [RIGHTS] or _md(ref_item, "dc.rights.uri") != [RIGHTS_URI] \
            or _md(ref_item, "dc.identifier.doi") != [REF_DOI]:
        raise Fatal("reference item license/DOI changed")
    bundles = json.loads(p["bundles"].read_text(encoding="utf-8"))
    seen = {}
    for bu in bundles["_embedded"]["bundles"]:
        if bu.get("name") != "ORIGINAL":
            continue
        for bs in bu["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            seen[bs["uuid"]] = (bs["name"], bs["sizeBytes"], bs["checkSum"]["value"])
    pins = {z[2]: (z[3], z[4], z[5]) for z in ZIPS}
    pins[README_PIN[0]] = README_PIN[1:]
    if seen != pins:
        raise Fatal(f"ORIGINAL bitstreams changed: {seen} != {pins}")
    flat = " ".join(p["readme"].read_text(encoding="utf-8").split())
    for needle in ("This data file is licensed by the Creative Commons Zero (CC0 1.0) license.",
                   "external temperature: The temperature measured by the tag (different from ambient "
                   "temperature or internal body temperature of the animal). example: 32.1 units: degrees Celsius",
                   "Thick-billed murre Patterson Coats meps13890_part-reference-data.csv"):
        if needle not in flat:
            raise Fatal(f"README statement not found: {needle!r}")
    ref = load_reference(p["ref"])
    log(f"check-meta ok: {RIGHTS} ({RIGHTS_URI}) on {DOI} and {REF_DOI}, {len(seen)} pinned ORIGINAL "
        f"bitstreams, {len(ref)} reference deployments all {TAG_MAKER} {TAG_MODEL} {ATTACHMENT} on {TAXON}")


def open_member_build(zip_path: Path, member: str, crc: int | None, usize: int | None):
    with open(zip_path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            raise Fatal(f"{zip_path.name}: not a zip (bad magic)")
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
    for winter, fname, *_rest, member, crc, usize in ZIPS:
        zf, raw = open_member_build(p["dl"] / fname, member, crc, usize)
        with zf, raw:
            fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
            reader = csv.reader(fh)
            header = next(reader)
            if header != HEADER:
                raise Fatal(f"{fname}: header {header} != {HEADER}")
            n = 0
            for row in reader:
                n += 1
                if len(row) != len(HEADER) or row[9] != SENSOR or row[13] != STUDY_NAME or row[10] != TAXON \
                        or row[1] not in ("true", "false"):
                    raise Fatal(f"{fname}: row {n} unexpected: {row}")
                if row[COL_TEMP]:
                    temp_build(row[COL_TEMP])
                ts_ms_build(row[2])
                if not row[2].startswith(str(winter)):
                    raise Fatal(f"{fname}: row {n} timestamp {row[2]!r} outside winter {winter}")
                if n >= 20000:
                    break
            # drain the rest: zipfile raises BadZipFile on a CRC mismatch at end of stream
            while raw.read(1 << 22):
                pass
        log(f"check-zip ok: {fname}: single CSV member (CRC {crc:#x}, {usize} bytes, CRC verified on full "
            f"stream), pinned header, first {n} rows parse as {SENSOR} centi-degC temperatures of winter {winter}")


# --------------------------------------------------------------------------- per-deployment assembly

class Dep:
    __slots__ = ("t", "e", "v", "wet_false")

    def __init__(self):
        self.t = array.array("q")
        self.e = array.array("q")
        self.v = array.array("h")
        self.wet_false = 0


def finalize(t: array.array, e: array.array, v: array.array) -> tuple[array.array, array.array, dict]:
    """Sort by (timestamp, event-id); keep the lowest event-id per timestamp; count duplicates."""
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
                    "source_order_sorted": int(in_order)}


# --------------------------------------------------------------------------- build ingest (zipfile + csv)

def ingest_build(text_fhs, winter: int, ref: dict) -> tuple[dict, dict]:
    """Ingest the halves of one winter (in order). Returns {(winter, tag, ind): (values, times)}, stats."""
    w_lo, w_hi = (ts_ms_build(x) for x in WINTER_WINDOWS[winter])
    st = collections.Counter()
    per_dep = collections.defaultdict(collections.Counter)
    deps: dict = collections.defaultdict(Dep)
    for text_fh in text_fhs:
        reader = csv.reader(text_fh)
        header = next(reader)
        if header != HEADER:
            raise Fatal(f"header {header} != {HEADER}")
        for row in reader:
            st["rows"] += 1
            if len(row) != 14:
                st["malformed"] += 1
                continue
            eid_s, vis, ts = row[0], row[1], row[2]
            raw, wet, sensor, taxon, tag, ind, study = row[6], row[8], row[9], row[10], row[11], row[12], row[13]
            if sensor != SENSOR:
                st["other_sensor"] += 1
                if raw:
                    st["other_sensor_with_temperature"] += 1
                continue
            if study != STUDY_NAME or taxon != TAXON or not eid_s.isdigit():
                st["malformed"] += 1
                continue
            try:
                t = ts_ms_build(ts)
            except ValueError:
                st["malformed"] += 1
                continue
            if not w_lo <= t <= w_hi:
                raise Fatal(f"event {eid_s}: timestamp {ts} outside winter {winter}")
            key = (tag, ind)
            r = ref.get(key)
            if r is None:
                raise Fatal(f"deployment {key} not in reference data")
            dkey = (winter, tag, ind)
            if vis == "false":
                per_dep[dkey]["dropped_invisible"] += 1
                st["invisible"] += 1
                continue
            if vis != "true":
                st["malformed"] += 1
                continue
            if raw == "":
                per_dep[dkey]["dropped_empty"] += 1
                st["empty"] += 1
                continue
            try:
                v = temp_build(raw)
            except Fatal as exc:
                raise Fatal(f"event {eid_s}: {exc}")
            if not r["deploy_on_ms"] <= t <= r["deploy_off_ms"]:
                per_dep[dkey]["dropped_out_of_window"] += 1
                st["out_of_window"] += 1
                continue
            if ts[19:] != ".000":
                st["subsecond_timestamps"] += 1
            d = deps[dkey]
            d.t.append(t)
            d.e.append(int(eid_s))
            d.v.append(v)
            if wet == "false":
                d.wet_false += 1
    if st["rows"] and st["malformed"] > MAX_MALFORMED_SHARE * st["rows"]:
        raise Fatal(f"{st['malformed']} malformed rows of {st['rows']}")
    out = {}
    for dkey in list(deps):
        d = deps.pop(dkey)
        if len(set(d.e)) != len(d.e):
            raise Fatal(f"repeated event-id in {dkey}")
        vals, times, dst = finalize(d.t, d.e, d.v)
        per_dep[dkey].update(dst)
        per_dep[dkey]["kept_wet_false"] = d.wet_false
        st["dup_same_dropped"] += dst["dup_same_dropped"]
        st["dup_conflict_dropped"] += dst["dup_conflict_dropped"]
        out[dkey] = (vals, times)
    return out, {"global": dict(st), "per_sample": {key_label(k): dict(v) for k, v in per_dep.items()}}


# --------------------------------------------------------------------------- verify ingest (raw inflate + byte split)

def iter_member_lines_raw(zip_path: Path, member: str, crc: int | None, usize: int | None):
    """Independent of zipfile: parse EOCD/central directory by hand, raw-inflate the member from its
    local header (streamed from disk), yield lines (CR/LF stripped), then check CRC32 and size."""
    size = zip_path.stat().st_size
    with open(zip_path, "rb") as fh:
        fh.seek(max(0, size - 65557))
        tail = fh.read()
        tail_off = max(0, size - 65557)
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            raise Fatal("verify: no end-of-central-directory record")
        _, _, _, _, n_entries, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", tail[eocd:eocd + 22])
        fh.seek(cd_off)
        cd = fh.read(cd_size)
        pos = 0
        entry = None
        for _ in range(n_entries):
            if cd[pos:pos + 4] != b"PK\x01\x02":
                raise Fatal("verify: bad central directory entry")
            f = struct.unpack("<IHHHHHHIIIHHHHHII", cd[pos:pos + 46])
            name = cd[pos + 46:pos + 46 + f[10]].decode("utf-8")
            if name == member:
                entry = {"method": f[4], "crc": f[7], "csize": f[8], "usize": f[9], "off": f[16]}
            pos += 46 + f[10] + f[11] + f[12]
        if entry is None or entry["method"] != 8:
            raise Fatal(f"verify: member {member!r} missing or not deflate: {entry}")
        if 0xFFFFFFFF in (entry["csize"], entry["usize"], entry["off"]):
            raise Fatal("verify: zip64 member not expected")
        if crc is not None and (entry["crc"] != crc or entry["usize"] != usize):
            raise Fatal(f"verify: member CRC/size {entry} != pinned")
        del tail, tail_off, cd
        fh.seek(entry["off"])
        lh = fh.read(30)
        if lh[:4] != b"PK\x03\x04":
            raise Fatal("verify: bad local header")
        nl, xl = struct.unpack("<HH", lh[26:30])
        fh.seek(entry["off"] + 30 + nl + xl)
        remaining = entry["csize"]
        dec = zlib.decompressobj(-15)
        crc_acc = 0
        total = 0
        pending = b""
        while remaining > 0:
            comp = fh.read(min(1 << 20, remaining))
            if not comp:
                raise Fatal("verify: compressed member truncated")
            remaining -= len(comp)
            chunk = dec.decompress(comp)
            crc_acc = zlib.crc32(chunk, crc_acc)
            total += len(chunk)
            buf = pending + chunk
            lines = buf.split(b"\n")
            pending = lines.pop()
            for ln in lines:
                yield ln[:-1] if ln.endswith(b"\r") else ln
        tailb = dec.flush()
        crc_acc = zlib.crc32(tailb, crc_acc)
        total += len(tailb)
        pending += tailb
        if not dec.eof:
            raise Fatal("verify: deflate stream truncated")
        if pending:
            yield pending[:-1] if pending.endswith(b"\r") else pending
        if crc_acc != entry["crc"] or total != entry["usize"]:
            raise Fatal(f"verify: inflated CRC/size {crc_acc:#x}/{total} != central directory "
                        f"{entry['crc']:#x}/{entry['usize']}")


def _unq(s: bytes) -> bytes:
    if len(s) >= 2 and s[:1] == b'"' and s[-1:] == b'"':
        return s[1:-1]
    return s


def ingest_verify(line_iters, winter: int, ref: dict) -> tuple[dict, dict]:
    """Left split for the 3 leading unquoted fields, right split for the 8 trailing fields, so a comma
    inside the quoted behavioural-classification (column 6) cannot shift the temperature column."""
    w_lo, w_hi = (ts_ms_verify(x.encode()) for x in WINTER_WINDOWS[winter])
    win = {(k[0].encode(), k[1].encode()): (r["deploy_on_ms"], r["deploy_off_ms"]) for k, r in ref.items()}
    sensor_b, study_b, taxon_b = SENSOR.encode(), STUDY_NAME.encode(), TAXON.encode()
    acc: dict = {}
    drops = collections.Counter()
    rows = malformed = 0
    for lines in line_iters:
        first = next(lines)
        if [_unq(x).decode() for x in first.split(b",")] != HEADER:
            raise Fatal(f"verify: header mismatch {first!r}")
        for line in lines:
            rows += 1
            left = line.split(b",", 3)
            right = line.rsplit(b",", 8)
            if len(left) != 4 or len(right) != 9:
                malformed += 1
                continue
            eid_s, vis, ts = left[0], left[1], left[2]
            raw, sensor, taxon, tag, ind, study = (right[1], _unq(right[4]), _unq(right[5]), _unq(right[6]),
                                                   _unq(right[7]), _unq(right[8]))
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
            if t < w_lo or t > w_hi:
                raise Fatal(f"verify: timestamp {ts!r} outside winter {winter}")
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
            v = temp_verify(raw)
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
    for kb in list(acc):
        t, e, v = acc.pop(kb)
        dkey = (winter, kb[0].decode(), kb[1].decode())
        if len(set(e)) != len(e):
            raise Fatal(f"verify: repeated event-id in {dkey}")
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
        dups_by_key[dkey] = dups
        out[dkey] = (keep_v, keep_t)
    return out, {"rows": rows, "malformed": malformed, **drops, "dups_by_key": dups_by_key}


# --------------------------------------------------------------------------- stats, checks, outputs

def series_stats(values: array.array, times: array.array) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = collections.Counter(times[i + 1] - times[i] for i in range(n - 1))
    modal_step = max(steps.items(), key=lambda kv: (kv[1], -kv[0]))[0] if steps else 0
    gaps = {s: c for s, c in steps.items() if s > STEP_MS}
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "off_lattice_values": sum(c for x, c in counts.items() if x % 2),
        "share_le_3degc": round(sum(c for x, c in counts.items() if x <= 300) / n, 6),
        "share_ge_10degc": round(sum(c for x, c in counts.items() if x >= 1000) / n, 6),
        "modal_step_ms": modal_step,
        "steps_not_10s": sum(c for s, c in steps.items() if s != STEP_MS),
        "gaps_over_10s": sum(gaps.values()),
        "gap_missing_steps": sum(((s // STEP_MS) - 1) * c for s, c in gaps.items() if s % STEP_MS == 0),
        "max_step_ms": max(steps) if steps else 0,
        "min_step_ms": min(steps) if steps else 0,
        "first_timestamp": iso_ms(times[0]),
        "last_timestamp": iso_ms(times[-1]),
        "sha256": hashlib.sha256(le_bytes(values)).hexdigest(),
    }


def le_bytes(values: array.array) -> bytes:
    if sys.byteorder == "little":
        return values.tobytes()
    c = array.array("h", values)
    c.byteswap()
    return c.tobytes()


def exclusion_reason(st: dict) -> str | None:
    """Deterministic deployment-winter exclusion rules (shared by build and verify)."""
    if st["value_count"] < MIN_VALUES:
        return f"fewer than {MIN_VALUES} values ({st['value_count']})"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"constant/failed sensor: {st['distinct_values']} distinct values"
    if st["mode_share"] >= STUCK_SHARE:
        return f"stuck sensor: one value ({st['mode_value']}) is {st['mode_share']:.1%} of the record"
    return None


def check_sample(key, st: dict, dup_total: int) -> None:
    if st["off_lattice_values"]:
        raise Fatal(f"{key_label(key)}: {st['off_lattice_values']} values off the 0.02 degC lattice "
                    f"(T*50 not an integer)")
    if st["modal_step_ms"] != STEP_MS:
        raise Fatal(f"{key_label(key)}: modal step {st['modal_step_ms']} ms != declared {STEP_MS} ms")
    if st["min_step_ms"] <= 0:
        raise Fatal(f"{key_label(key)}: non-increasing timestamps after de-duplication")
    if dup_total > MAX_DUP_SHARE * st["value_count"]:
        raise Fatal(f"{key_label(key)}: {dup_total} duplicate-timestamp rows (> {MAX_DUP_SHARE:.0%})")
    if st["min"] == st["max"]:
        raise Fatal(f"{key_label(key)}: constant")


def key_label(key) -> str:
    return "|".join(str(x) for x in key)


def sample_name(key) -> str:
    winter, tag, ind = key
    for s in (tag, ind):
        if not s or any(not (c.isalnum() or c in "_-") for c in s):
            raise Fatal(f"unsafe identifier {s!r}")
    return f"{winter}__{tag}__{ind}.bin"


def duplicate_reason(label: str, deps_by_label: dict, dup_exclusions: dict, min_overlap: int) -> str:
    """Re-check the pinned evidence for a publisher-side duplicate; fatal if it does not hold."""
    partner, lag, overlap = dup_exclusions[label]
    if label not in deps_by_label or partner not in deps_by_label:
        raise Fatal(f"duplicate exclusion {label} -> {partner}: sample or partner missing (source changed?)")
    ex = deps_by_label[label][0]
    kp = deps_by_label[partner][0]
    n = len(ex) - lag
    if n != overlap or n < min_overlap or len(kp) < n:
        raise Fatal(f"duplicate exclusion {label}: overlap {n} != pinned {overlap} (min {min_overlap}, "
                    f"partner length {len(kp)})")
    if ex[lag:] != kp[:n]:
        raise Fatal(f"duplicate exclusion {label}: values [{lag}:] no longer equal {partner} [:{n}] "
                    f"(evidence failed; refusing to exclude)")
    return (f"publisher-side duplicate of {partner}: values [{lag}:{lag + n}] are byte-identical to "
            f"{partner} [0:{n}] ({n} values, constant lag {lag} steps = {lag * STEP_MS // 86400000} days)")


def select_samples(deps: dict, dup_exclusions: dict | None = None,
                   min_overlap: int = MIN_DUP_OVERLAP) -> tuple[dict, dict]:
    """Split into kept samples and {label: reason} exclusions; returns kept {key: (values, times, stats)}."""
    dup_exclusions = DUPLICATE_EXCLUSIONS if dup_exclusions is None else dup_exclusions
    by_label = {key_label(k): v for k, v in deps.items()}
    kept, excluded = {}, {}
    for key in sorted(deps):
        values, times = deps[key]
        label = key_label(key)
        st = series_stats(values, times)
        why = exclusion_reason(st)
        if label in dup_exclusions:  # evidence is re-checked even if another rule also applies
            dup_why = duplicate_reason(label, by_label, dup_exclusions, min_overlap)
            why = why or dup_why
        if why:
            excluded[label] = why
        else:
            kept[key] = (values, times, st)
    for label, (partner, _lag, _n) in dup_exclusions.items():
        if label not in excluded or partner in excluded:
            raise Fatal(f"duplicate exclusion {label}: not applied or partner {partner} excluded too")
    return kept, excluded


def cross_sample_duplicate_guard(blobs: dict, windows: int = GUARD_WINDOWS, width: int = GUARD_WIDTH,
                                 min_distinct: int = GUARD_MIN_DISTINCT, seed: int = GUARD_SEED) -> int:
    """Fail if a seeded informative window of one kept sample occurs (int16-aligned) in another one."""
    import random
    labels = sorted(blobs)
    probes = 0
    for lab in labels:
        blob = blobs[lab]
        n = len(blob) // 2
        rng = random.Random(f"{seed}|{lab}")
        found = 0
        for _attempt in range(5000):
            if found >= windows or n <= width:
                break
            i = rng.randrange(0, n - width)
            w = blob[2 * i:2 * (i + width)]
            if len(set(struct.unpack(f"<{width}h", w))) < min_distinct:
                continue
            found += 1
            for other in labels:
                if other == lab:
                    continue
                ob = blobs[other]
                pos = ob.find(w)
                while pos >= 0:
                    if pos % 2 == 0:
                        raise Fatal(f"verify: cross-sample duplicate: {lab} values [{i}:{i + width}] occur in "
                                    f"{other} at value offset {pos // 2}")
                    pos = ob.find(w, pos + 1)
        if found < windows:
            raise Fatal(f"verify: duplicate guard found only {found} informative windows in {lab}")
        probes += found
    return probes


def write_outputs(data_root: Path, deps: dict, ref: dict, stats: dict,
                  min_samples: int = MIN_SAMPLES, dup_exclusions: dict | None = None,
                  min_overlap: int = MIN_DUP_OVERLAP) -> list[dict]:
    p = paths(data_root)
    kept, excluded = select_samples(deps, dup_exclusions, min_overlap)
    if len(kept) < min_samples:
        raise Fatal(f"only {len(kept)} usable deployment-winters (< {min_samples}); excluded {excluded}")
    sdir = p["samples"]
    sdir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".build_", dir=sdir.parent))
    rows = []
    for key in sorted(kept):
        values, times, st = kept[key]
        pd = stats["per_sample"].get(key_label(key), {})
        dup_total = pd.get("dup_same_dropped", 0) + pd.get("dup_conflict_dropped", 0)
        check_sample(key, st, dup_total)
        name = sample_name(key)
        (tmp / name).write_bytes(le_bytes(values))
        winter, tag, ind = key
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 2 * len(values),
            "unit": "centi-degC (value / 100 = degC; source step 0.02 degC, so every code is even)",
            "winter": winter,
            "tag_local_identifier": tag,
            "individual_local_identifier": ind,
            "deploy_on": ref[(tag, ind)]["deploy_on"],
            "deploy_off": ref[(tag, ind)]["deploy_off"],
            "dropped_invisible": pd.get("dropped_invisible", 0),
            "dropped_empty": pd.get("dropped_empty", 0),
            "dropped_out_of_window": pd.get("dropped_out_of_window", 0),
            "dup_same_dropped": pd.get("dup_same_dropped", 0),
            "dup_conflict_dropped": pd.get("dup_conflict_dropped", 0),
            "source_order_sorted": pd.get("source_order_sorted", 1),
            "kept_wet_false_share": round(pd.get("kept_wet_false", 0) / len(values), 6),
            "source_doi": DOI,
            **st,
        }
        rows.append(row)
        log(f"  {name}: n={st['value_count']} range={st['min']}..{st['max']} distinct={st['distinct_values']} "
            f"mode={st['mode_value']}@{st['mode_share']:.3f} <=3C={st['share_le_3degc']:.3f} "
            f">=10C={st['share_ge_10degc']:.3f} wet=false={row['kept_wet_false_share']:.3f} "
            f"steps!=10s={st['steps_not_10s']} gaps={st['gaps_over_10s']} missing={st['gap_missing_steps']} "
            f"maxstep={st['max_step_ms']}ms drops(inv/empty/win/dup=/dup!=)={row['dropped_invisible']}/"
            f"{row['dropped_empty']}/{row['dropped_out_of_window']}/{row['dup_same_dropped']}/"
            f"{row['dup_conflict_dropped']} sorted={row['source_order_sorted']} "
            f"{st['first_timestamp']}..{st['last_timestamp']}")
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
    with_data = {(k[1], k[2]) for k in deps}
    stats["realized"] = {
        "samples": len(rows), "values": total, "bytes": 2 * total,
        "samples_per_winter": dict(collections.Counter(str(k[0]) for k in kept)),
        "excluded_deployment_winters": excluded,
        "reference_deployments_without_rows": sorted(key_label(k) for k in set(ref) - with_data),
        "steps_not_10s_total": sum(r["steps_not_10s"] for r in rows),
    }
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    log(f"build: {len(rows)} samples, {total} values, {2 * total} bytes; per winter "
        f"{stats['realized']['samples_per_winter']}; excluded {excluded}; reference deployments without rows "
        f"{stats['realized']['reference_deployments_without_rows']}; steps != 10 s in kept samples: "
        f"{stats['realized']['steps_not_10s_total']}")
    return rows


def cmd_build(data_root: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    all_deps: dict = {}
    stats = {"global": {}, "per_sample": {}}
    for winter in sorted(WINTER_WINDOWS):
        halves = [z for z in ZIPS if z[0] == winter]
        handles = []
        try:
            fhs = []
            for _w, fname, *_r, member, crc, usize in halves:
                zf, raw = open_member_build(p["dl"] / fname, member, crc, usize)
                handles += [raw, zf]
                fhs.append(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            deps, st = ingest_build(fhs, winter, ref)
        finally:
            for h in handles:
                h.close()
        log(f"winter {winter}: {len(deps)} deployments with rows; {st['global']}")
        stats["global"][str(winter)] = st["global"]
        stats["per_sample"].update(st["per_sample"])
        all_deps.update(deps)
    write_outputs(data_root, all_deps, ref, stats)


def verify_outputs(data_root: Path, deps: dict, manifest: dict | None, dups_by_key: dict,
                   min_samples: int = MIN_SAMPLES, dup_exclusions: dict | None = None,
                   min_overlap: int = MIN_DUP_OVERLAP) -> None:
    p = paths(data_root)
    kept, excluded = select_samples(deps, dup_exclusions, min_overlap)
    rows = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(kept) or len(rows) < min_samples:
        raise Fatal(f"verify: index has {len(rows)} rows, re-derived {len(kept)} kept samples")
    on_disk = sorted(f.name for f in p["samples"].iterdir())
    expected_names = sorted(sample_name(k) for k in kept)
    if on_disk != expected_names:
        raise Fatal(f"verify: sample files {on_disk} != {expected_names}")
    by_name = {Path(r["sample_path"]).name: r for r in rows}
    total_bytes = 0
    counts = []
    blobs = {}
    for key in sorted(kept):
        values, times, _ = kept[key]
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
        if exclusion_reason(st):
            raise Fatal(f"verify: {name} meets an exclusion rule: {exclusion_reason(st)}")
        check_sample(key, st, dups)
        for k, v in st.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != re-derived {v!r}")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                 "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
                 "value_count": len(blob) // 2, "winter": key[0], "tag_local_identifier": key[1],
                 "individual_local_identifier": key[2],
                 "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}"}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != {v!r}")
        total_bytes += len(blob)
        counts.append(len(values))
        blobs[key_label(key)] = blob
    probes = cross_sample_duplicate_guard(blobs)
    log(f"verify: cross-sample duplicate guard ok ({probes} seeded {GUARD_WIDTH}-value windows, none found "
        f"int16-aligned in another kept sample)")
    del blobs
    counts.sort()
    med = (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2
    if sum(counts) < 10000 or med < 1000:
        raise Fatal(f"verify: floors failed values={sum(counts)} median={med}")
    stats_path = p["stats"]
    if stats_path.exists() and manifest is not None:
        realized = json.loads(stats_path.read_text(encoding="utf-8")).get("realized", {})
        if realized.get("excluded_deployment_winters") != excluded:
            raise Fatal(f"verify: excluded set {excluded} != build {realized.get('excluded_deployment_winters')}")
    if manifest is not None:
        ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(ser) != 1:
            raise Fatal("verify: manifest series missing")
        if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
            raise Fatal(f"verify: manifest sample_count/total_size_bytes {ser[0]['sample_count']}/"
                        f"{ser[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    log(f"verify ok: {len(rows)} samples, {sum(counts)} values, {total_bytes} bytes, median {med:.0f} values; "
        f"excluded {excluded}")


def cmd_verify(data_root: Path, manifest_path: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    deps_all: dict = {}
    dups_all: dict = {}
    for winter in sorted(WINTER_WINDOWS):
        iters = [iter_member_lines_raw(p["dl"] / z[1], z[6], z[7], z[8]) for z in ZIPS if z[0] == winter]
        deps, drops = ingest_verify(iters, winter, ref)
        dups_all.update(drops.pop("dups_by_key"))
        log(f"verify re-parse winter {winter}: {len(deps)} deployments with rows; {drops}")
        deps_all.update(deps)
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    verify_outputs(data_root, deps_all, manifest, dups_all)


# --------------------------------------------------------------------------- selftest

def cmd_selftest() -> None:
    import random
    rng = random.Random(7)
    ref_hdr = ("tag-id,animal-id,animal-taxon,deploy-on-date,deploy-off-date,attachment-type,duty-cycle,"
               "tag-manufacturer-name,tag-model\n")
    # deployments: A,B winter 2018 only; C spans both winters; D too short (excluded); E stuck (excluded)
    deps_def = {"A": ("101", "9001", "2017-07-18 17:00:00.000", "2018-07-30 04:00:00.000"),
                "B": ("102", "9002", "2017-07-19 00:00:00.000", "2018-02-20 00:00:00.000"),
                "C": ("103", "9003", "2017-07-20 00:00:00.000", "2019-07-01 00:00:00.000"),
                "D": ("104", "9004", "2017-07-20 00:00:00.000", "2018-07-01 00:00:00.000"),
                "E": ("105", "9005", "2018-07-20 00:00:00.000", "2019-07-01 00:00:00.000")}
    ref_txt = ref_hdr + "".join(
        f'{t},{a},{TAXON},{on},{off},{ATTACHMENT},"{DUTY_CYCLE}",{TAG_MAKER},{TAG_MODEL}\n'
        for t, a, on, off in deps_def.values())

    def fmt_temp(code: int) -> str:
        s = f"{abs(code) // 100}.{abs(code) % 100:02d}".rstrip("0")
        s = s + "0" if s.endswith(".") else s
        return ("-" if code < 0 else "") + s

    def fmt_ts(tt: int) -> str:
        return datetime.datetime.fromtimestamp(tt / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")

    halves = {(2018, 0): [], (2018, 1): [], (2019, 0): [], (2019, 1): []}
    expect = {}
    eid = [22890480280]

    def add(winter, label, n, start, stuck=False):
        tag, ind = deps_def[label][:2]
        split = ts_ms_build(f"{winter}-02-15 00:00:00.000")
        tt = ts_ms_build(start)
        code = 120
        vals = []
        for j in range(n):
            if stuck:
                code = 50 if j % 20 else 52
            else:
                code = max(-1500, min(2300, code + rng.choice([-4, -2, 0, 0, 0, 2, 4, 40 if j % 97 == 0 else 0])))
            tt += STEP_MS if j != 700 else 13 * STEP_MS  # one gap, kept unfilled
            beh = '"Swimming, near surface"' if j % 50 == 0 else '"Diving"'
            wet = "false" if j % 8 == 0 else "true"
            row = (eid[0], "true", fmt_ts(tt), beh, fmt_temp(code), wet, tag, ind)
            eid[0] += 3
            halves[(winter, 0 if tt < split else 1)].append(row)
            vals.append(code)
        expect[(winter, tag, ind)] = array.array("h", vals)
        return tt

    add(2018, "A", 4000, "2018-02-14 23:30:00.000")   # crosses the half boundary
    add(2018, "B", 3000, "2018-01-03 00:00:00.000")
    add(2018, "C", 2200, "2018-03-01 00:00:00.000")
    add(2019, "C", 1600, "2019-02-14 23:00:00.000")   # crosses the boundary; second half is shuffled
    add(2018, "D", 500, "2018-01-20 00:00:00.000")
    add(2019, "E", 3000, "2019-02-01 00:00:00.000", stuck=True)
    # invisible / empty / out-of-window / duplicate rows (all in the first 2018 half)
    a_tag, a_ind = deps_def["A"][:2]
    b_tag, b_ind = deps_def["B"][:2]
    h = halves[(2018, 0)]
    first_b = next(r for r in h if r[6] == b_tag)
    h.append((eid[0], "false", "2018-01-05 00:00:05.000", '"Diving"', "1.5", "true", b_tag, b_ind)); eid[0] += 1
    h.append((eid[0], "true", "2018-01-05 00:00:15.000", '"Diving"', "", "true", b_tag, b_ind)); eid[0] += 1
    h.append((eid[0], "true", first_b[2], '"Diving"', first_b[4], "true", b_tag, b_ind)); eid[0] += 1
    h.append((eid[0], "true", first_b[2], '"Diving"', "3.02", "true", b_tag, b_ind)); eid[0] += 1
    h2 = halves[(2018, 1)]
    h2.append((eid[0], "true", "2018-03-20 00:00:00.000", '"Diving"', "2.5", "true", b_tag, b_ind)); eid[0] += 1
    # shuffle the order of one half (source order is not trusted)
    rng.shuffle(halves[(2019, 1)])

    def render(lns) -> bytes:
        out = io.StringIO()
        out.write(",".join(HEADER) + "\r\n")
        for e, vis, ts, beh, temp, wet, t, a in lns:
            out.write(f'{e},{vis},{ts},0.0,-45.0,{beh},{temp},35.0,{wet},"{SENSOR}","{TAXON}","{t}","{a}",'
                      f'"{STUDY_NAME}"\r\n')
        return out.getvalue().encode("utf-8")

    def make_zip(path: Path, payload: bytes, member: str) -> None:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(member, payload)
            zf.writestr("__MACOSX/._" + member, b"junk")

    # parser unit checks
    for good, val in (("2.06", 206), ("-0.7", -70), ("14.0", 1400), ("-0.0", 0), ("12", 1200),
                      ("-14.74", -1474), ("0.500", 50), ("20.46", 2046)):
        assert temp_build(good) == val and temp_verify(good.encode()) == val, good
    for bad in ("2.061", "400.0", "-400", "1e3", "nan", "inf", "--3", "", "0x10", "1.2.3", " 1.0"):
        for fn, arg in ((temp_build, bad), (temp_verify, bad.encode())):
            try:
                fn(arg)
                raise AssertionError(f"bad temperature {bad!r} accepted by {fn.__name__}")
            except Fatal:
                pass
    for ts in ("2018-02-14 23:59:50.000", "2016-02-29 23:59:59.999", "2019-03-31 00:00:00.000"):
        assert ts_ms_build(ts) == ts_ms_verify(ts.encode()), ts

    with tempfile.TemporaryDirectory(prefix="murre_selftest_") as td:
        root = Path(td)
        p = paths(root)
        p["dl"].mkdir(parents=True)
        p["ref"].write_text(ref_txt, encoding="utf-8")
        ref = load_reference(p["ref"], expected_rows=len(deps_def))
        zpaths = {}
        for (winter, part), lns in halves.items():
            zp = p["dl"] / f"syn_{winter}_{part}.zip"
            make_zip(zp, render(lns), f"syn_{winter}_{part}.csv")
            zpaths[(winter, part)] = zp

        def run_build(winter, zps=None):
            handles, fhs = [], []
            for part in (0, 1):
                zp = (zps or zpaths)[(winter, part)]
                zf, raw = open_member_build(zp, zp.stem + ".csv" if zps is None else "syn.csv", None, None)
                handles += [raw, zf]
                fhs.append(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            try:
                return ingest_build(fhs, winter, ref)
            finally:
                for x in handles:
                    x.close()

        def run_verify(winter, zps=None):
            its = []
            for part in (0, 1):
                zp = (zps or zpaths)[(winter, part)]
                its.append(iter_member_lines_raw(zp, zp.stem + ".csv" if zps is None else "syn.csv", None, None))
            return ingest_verify(its, winter, ref)

        deps_b, stats = {}, {"global": {}, "per_sample": {}}
        deps_v, dups = {}, {}
        for winter in (2018, 2019):
            d, st = run_build(winter)
            deps_b.update(d)
            stats["global"][str(winter)] = st["global"]
            stats["per_sample"].update(st["per_sample"])
            dv, dr = run_verify(winter)
            dups.update(dr.pop("dups_by_key"))
            deps_v.update(dv)
            if winter == 2018:
                g = st["global"]
                assert g["invisible"] == dr["invisible"] == 1, (g, dr)
                assert g["empty"] == dr["empty"] == 1
                assert g["out_of_window"] == dr["out_of_window"] == 1
                assert g["dup_same_dropped"] == g["dup_conflict_dropped"] == 1
                assert dr["duplicates_dropped"] == 2
        for key, exp in expect.items():
            assert deps_b[key][0] == exp, f"build ingest mismatch {key}"
            assert deps_v[key][0] == exp, f"verify ingest mismatch {key}"
            assert deps_b[key][1] == deps_v[key][1]
        assert stats["per_sample"]["2019|103|9003"]["source_order_sorted"] == 0
        rows = write_outputs(root, deps_b, ref, stats, min_samples=4, dup_exclusions={})
        assert len(rows) == 4, [r["sample_path"] for r in rows]
        excl = stats["realized"]["excluded_deployment_winters"]
        assert set(excl) == {"2018|104|9004", "2019|105|9005"}, excl
        assert all(r["gaps_over_10s"] == 1 and r["max_step_ms"] == 13 * STEP_MS
                   and r["gap_missing_steps"] == 12 and r["steps_not_10s"] == 1 for r in rows), rows[0]
        assert all(abs(r["kept_wet_false_share"] - 0.125) < 0.01 for r in rows)
        verify_outputs(root, deps_v, None, dups, min_samples=4, dup_exclusions={})
        # pinned real exclusion must be fatal when its samples are absent (evidence cannot be re-checked)
        try:
            select_samples(deps_b)
            raise AssertionError("missing pinned duplicate pair accepted")
        except Fatal:
            pass
        # publisher-side duplicate: a 2019 record replaying 2018 A with a 500-step lag
        a_key = (2018, deps_def["A"][0], deps_def["A"][1])
        a_vals = deps_b[a_key][0]
        dup_key = (2019, deps_def["A"][0], deps_def["A"][1])
        dup_vals = array.array("h", [((j * 7) % 50) * 2 for j in range(500)]) + a_vals[:3500]
        dup_times = array.array("q", range(0, 4000 * STEP_MS, STEP_MS))
        rule = {"2019|101|9001": ("2018|101|9001", 500, 3500)}
        deps_dup = dict(deps_b)
        deps_dup[dup_key] = (dup_vals, dup_times)
        kept_d, excl_d = select_samples(deps_dup, rule, 3000)
        assert excl_d["2019|101|9001"].startswith("publisher-side duplicate of 2018|101|9001"), excl_d
        assert a_key in kept_d and dup_key not in kept_d
        for bad_rule, mutate in ((rule, True), ({"2019|101|9001": ("2018|101|9001", 499, 3501)}, False),
                                 ({"2019|101|9001": ("2018|101|9001", 500, 3500)}, None)):
            vv = array.array("h", dup_vals)
            if mutate:
                vv[2000] += 2
            try:
                select_samples({**deps_b, dup_key: (vv, dup_times)}, bad_rule, 3000 if mutate is not None else 3600)
                raise AssertionError(f"broken duplicate evidence accepted {bad_rule} {mutate}")
            except Fatal:
                pass
        # generic guard: catches the replay, ignores odd-aligned byte matches, passes clean samples
        clean = {key_label(k): le_bytes(v[0]) for k, v in select_samples(deps_b, {})[0].items()}
        assert cross_sample_duplicate_guard(clean, windows=5, min_distinct=8) > 0
        try:
            cross_sample_duplicate_guard({**clean, "dup": le_bytes(dup_vals)}, windows=5, min_distinct=8)
            raise AssertionError("cross-sample replay not detected by guard")
        except Fatal:
            pass
        a_lab = key_label(a_key)
        cross_sample_duplicate_guard({a_lab: clean[a_lab], "odd": b"\x00" + clean[a_lab] + b"\x00"},
                                     windows=5, min_distinct=8)
        # tamper detection: change one int16 value
        victim = root / rows[0]["sample_path"]
        b = bytearray(victim.read_bytes()); b[10] ^= 0x02; victim.write_bytes(bytes(b))
        try:
            verify_outputs(root, deps_v, None, dups, min_samples=4, dup_exclusions={})
            raise AssertionError("tamper not detected")
        except Fatal:
            pass
        # corrupted compressed payload must fail the independent inflate (CRC or stream error)
        zb = bytearray(zpaths[(2018, 0)].read_bytes()); zb[300] ^= 0xFF
        zbad = p["dl"] / "corrupt.zip"; zbad.write_bytes(bytes(zb))
        try:
            for _ in iter_member_lines_raw(zbad, "syn_2018_0.csv", None, None):
                pass
            raise AssertionError("corrupt zip accepted by verify")
        except (Fatal, zlib.error):
            pass
        # off-lattice (odd centi code), sub-centi, unknown deployment, out-of-winter must be fatal
        base = halves[(2018, 0)][:50]
        cases = [
            [(1, "true", "2018-01-02 06:00:00.000", '"Diving"', "2.07", "true", a_tag, a_ind)] * 1,
            [(2, "true", "2018-01-02 06:00:00.000", '"Diving"', "2.065", "true", a_tag, a_ind)],
            [(3, "true", "2018-01-02 06:00:00.000", '"Diving"', "2.06", "true", "X", "Y")],
            [(4, "true", "2018-04-02 06:00:00.000", '"Diving"', "2.06", "true", a_tag, a_ind)],
        ]
        for i, extra in enumerate(cases):
            zps = {}
            for part in (0, 1):
                zp = p["dl"] / f"bad{i}_{part}.zip"
                make_zip(zp, render(base + extra if part == 0 else []), "syn.csv")
                zps[(2018, part)] = zp
            for fn in (run_build, run_verify):
                try:
                    out, _ = fn(2018, zps)
                    if i == 0:  # odd code passes ingest but must fail the per-sample lattice check
                        k = (2018, a_tag, a_ind)
                        v, t = out[k]
                        check_sample(k, series_stats(v, t), 0)
                    raise AssertionError(f"bad case {i} accepted by {fn.__name__}")
                except Fatal:
                    pass
        # exclusion rules and degenerate checks
        k0 = (2018, a_tag, a_ind)
        assert exclusion_reason(series_stats(array.array("h", [2] * 999 + [4]),
                                             array.array("q", range(0, 10000000, 10000))))
        try:
            check_sample(k0, series_stats(expect[k0][:2000], array.array("q", range(0, 40000000, 20000))), 0)
            raise AssertionError("non-10-s deployment accepted")
        except Fatal:
            pass
        try:
            write_outputs(root, deps_b, ref, stats, min_samples=5, dup_exclusions={})
            raise AssertionError("too few samples accepted")
        except Fatal:
            pass
    log("selftest ok: two winters x two halves of CRLF quoted CSV in deflate zips with __MACOSX junk, half-boundary "
        "join, two-winter deployment, shuffled half, comma inside a quoted field, invisible/empty/out-of-window drops, "
        "duplicate-timestamp policy, unfilled gap, wet=false kept, short and stuck exclusions, pinned "
        "duplicate exclusion with evidence re-check, cross-sample duplicate guard, tamper, corrupt deflate, odd centi code, sub-centi digits, unknown deployment, out-of-winter timestamp, non-10-s detection")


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
