#!/usr/bin/env python3
"""LifeTrack White Stork Bavaria (Movebank, CC0) e-obs GPS fixes -> per-deployment float64 lon / lat tracks.

Subcommands (all local, no network):
  check-meta   validate item/bundle JSON and README (license, DOI, pinned bitstream identity, attribute text)
  check-zip    validate the GPS zip: single member, deflate, pinned header, first rows, full CRC-checked stream
  selftest     synthetic end-to-end test of build ingest + verify ingest + output checks (incl. negative tests)
  build        zipfile + csv.reader parse, float() conversion; one lon and one lat sample per deployment
  verify       independent parse (hand-parsed central directory + raw zlib inflate with CRC check, coordinates
               converted from the decimal lattice as exact int / 10**k); re-derive every byte and index statistic,
               floors, degeneracy, manifest totals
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
import re
import struct
import sys
import tempfile
import tomllib
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "movebank_lifetrack_white_stork_eobs_gps_lonlat_f64"
SERIES_LON = "eobs_gps_location_long_f64"
SERIES_LAT = "eobs_gps_location_lat_f64"
ITEM_UUID = "0a3ec70a-967c-432a-99b6-794c4f6b63f0"
HANDLE = "10255/move.1686"
DOI = "doi:10.5441/001/1.v1cs4nn0_2"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
ZIP_UUID = "f308f190-7496-413d-9771-2c79f5e5eb35"
README_UUID = "73ca4166-b722-4f94-92e3-f7da130991ee"
PINNED_BITSTREAMS = {
    # uuid: (name, sizeBytes, md5)  -- ORIGINAL bundle
    ZIP_UUID: ("LifeTrack White Stork Bavaria_2014-2023-gps.csv.zip", 196267588,
               "45adf2ec7b0d89e168ae39c02d8fd655"),
    README_UUID: ("README.txt", 32405, "02a996a27c2e863af2ac88a41d535482"),
}
CSV_MEMBER = "LifeTrack White Stork Bavaria_2014-2023-gps.csv"
# Member CRC32 / uncompressed size, pinned from the first full download (2026-12-16).
CSV_CRC: int | None = 0x51B5E5E4
CSV_USIZE: int | None = 1319748482
HEADER = [
    "event-id", "visible", "timestamp", "location-long", "location-lat", "algorithm-marked-outlier",
    "data-decoding-software", "eobs:activity", "eobs:activity-samples", "eobs:battery-voltage",
    "eobs:fix-battery-voltage", "eobs:horizontal-accuracy-estimate", "eobs:key-bin-checksum",
    "eobs:speed-accuracy-estimate", "eobs:start-timestamp", "eobs:status", "eobs:temperature",
    "eobs:type-of-fix", "eobs:used-time-to-get-fix", "gps:dop", "gps:satellite-count", "ground-speed",
    "heading", "height-above-ellipsoid", "import-marked-outlier", "manually-marked-outlier",
    "sensor-type", "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
NCOL = len(HEADER)
I_EVENT, I_VIS, I_TS, I_LON, I_LAT, I_ALG = 0, 1, 2, 3, 4, 5
I_STATUS = HEADER.index("eobs:status")
I_IMP = HEADER.index("import-marked-outlier")
I_MAN = HEADER.index("manually-marked-outlier")
I_SENSOR = HEADER.index("sensor-type")
I_TAXON = HEADER.index("individual-taxon-canonical-name")
I_TAG = HEADER.index("tag-local-identifier")
I_IND = HEADER.index("individual-local-identifier")
I_STUDY = HEADER.index("study-name")
STUDY_NAME = "LifeTrack White Stork Bavaria"
TAXON = "Ciconia ciconia"
SENSOR = "gps"
KEEP_STATUS = ("A", "")          # e-obs status A = position and time within accuracy masks
LATTICE_DECIMALS = 7             # Movebank prints e-obs coordinates on a 1e-7 degree lattice (trailing zeros stripped)
MIN_SHARE_FULL_DECIMALS = 0.85   # expected ~0.90 (a trailing zero is stripped 1 time in 10)
MIN_FIXES = 1000
MIN_DEPLOYMENTS = 5
MIN_TOTAL_VALUES = 10000
MIN_DISTINCT = 10
FILL_FLAG_SHARE = 0.80
MAX_MALFORMED_SHARE = 0.001
MAX_DUP_SHARE = 0.05
COORD_RE = re.compile(r"-?(\d{1,3})(?:\.(\d{1,7}))?")
# Movebank exports through Java Double.toString, which switches to computerized scientific notation for
# |x| < 1e-3 (e.g. '-9.951E-4', '4.76E-5', '1.0E-5'); such tokens are accepted when their exact decimal
# expansion still lies on the 1e-7 lattice. Seen only for longitudes next to Greenwich.
COORD_EXP_RE = re.compile(r"-?([1-9])(?:\.(\d{1,16}))?E-([1-9])")
SLUG_RE = re.compile(r"[^A-Za-z0-9]+")


class Fatal(Exception):
    pass


def paths(data_root: Path) -> dict:
    d = data_root / "downloads" / DATASET_ID
    return {
        "dl": d,
        "item": d / "item.json",
        "bundles": d / "bundles.json",
        "readme": d / "README.txt",
        "zip": d / "gps.csv.zip",
        "samples": data_root / "samples" / DATASET_ID,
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


def ts_ms_verify(ts: str) -> int:
    if len(ts) != 23 or ts[4] != "-" or ts[7] != "-" or ts[10] != " " or ts[13] != ":" \
            or ts[16] != ":" or ts[19] != ".":
        raise ValueError(ts)
    y, mo, d = int(ts[0:4]), int(ts[5:7]), int(ts[8:10])
    h, mi, s, ms = int(ts[11:13]), int(ts[14:16]), int(ts[17:19]), int(ts[20:23])
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        raise ValueError(ts)
    return ((_days_from_civil(y, mo, d) * 24 + h) * 60 + mi) * 60000 + s * 1000 + ms


def iso_ms(t: int) -> str:
    return datetime.datetime.fromtimestamp(t / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


# --------------------------------------------------------------------------- coordinate parsing

def coord_build(tok: str, lim: float) -> tuple[float, int]:
    """float() parse of a plain decimal token (<= 7 fractional digits); returns (value, decimals).

    Fatal on exponent notation, > 7 decimals, out-of-range values, or a double that does not print back
    to the token at the token's own decimal count."""
    m = COORD_RE.fullmatch(tok)
    if m is None:
        me = COORD_EXP_RE.fullmatch(tok)
        if me is None:
            raise Fatal(f"coordinate token {tok!r} is not a plain decimal with <= {LATTICE_DECIMALS} decimals")
        dec = decimal.Decimal(tok)
        nd = len((me.group(2) or "").rstrip("0")) + int(me.group(3))
        if nd > LATTICE_DECIMALS:
            raise Fatal(f"coordinate token {tok!r} is off the 1e-{LATTICE_DECIMALS} lattice")
        v = float(tok)
        if format(v, f".{nd}f") != format(dec, f".{nd}f"):
            raise Fatal(f"coordinate {tok!r} does not round-trip")
        return v, nd
    nd = len(m.group(2)) if m.group(2) is not None else 0
    v = float(tok)
    if not -lim <= v <= lim:
        raise Fatal(f"coordinate {tok!r} outside +-{lim}")
    if format(v, f".{nd}f") != tok:
        raise Fatal(f"coordinate {tok!r} does not round-trip (got {format(v, f'.{nd}f')!r})")
    return v, nd


def coord_verify(tok: str, lim_int: int) -> tuple[float, int]:
    """Exact lattice conversion: sign * int(digits) / 10**k (CPython int true division is correctly rounded)."""
    neg = tok.startswith("-")
    body = tok[1:] if neg else tok
    body, e_mark, e_part = body.partition("E")
    if e_mark:
        # Java scientific form for |x| < 1e-3: d[.ddd]E-n, one nonzero leading digit, negative exponent
        if not (e_part[:1] == "-" and e_part[1:].isdigit() and e_part[1:].isascii() and len(e_part) == 2
                and e_part[1] != "0" and len(body) >= 1 and body[0] in "123456789"
                and (len(body) == 1 or (body[1] == "." and len(body) > 2 and body[2:].isdigit()
                                        and body[2:].isascii()))):
            raise Fatal(f"verify: coordinate token {tok!r} is not a Java scientific lattice token")
        e = int(e_part[1:])
        fp = body[2:]
        k_exact = len(fp) + e
        k = len(fp.rstrip("0")) + e
        if k > LATTICE_DECIMALS:
            raise Fatal(f"verify: coordinate token {tok!r} is off the lattice")
        n = int(body[0] + fp)
        v = (-n if neg else n) / (10 ** k_exact)
        return v, k
    ip, dot, fp = body.partition(".")
    if not ip.isdigit() or not ip.isascii() or len(ip) > 3 or (dot and (not fp.isdigit() or not fp.isascii()
                                                                     or not 1 <= len(fp) <= LATTICE_DECIMALS)):
        raise Fatal(f"verify: coordinate token {tok!r} is not a plain lattice decimal")
    k = len(fp)
    n = int(ip + fp)
    if n > lim_int * 10 ** k:
        raise Fatal(f"verify: coordinate {tok!r} out of range")
    v = (-n if neg else n) / (10 ** k)
    return v, k


# --------------------------------------------------------------------------- metadata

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
    for needle in (
        "This data file is licensed by the Creative Commons Zero (CC0 1.0) license.",
        "LifeTrack White Stork Bavaria_2014-2023-gps.csv.zip",
        "location long: The geographic longitude of the location as estimated by the sensor.",
        "location lat: The geographic latitude of the location as estimated by the sensor.",
        "Units: decimal degrees, WGS84 reference system",
        "A = position and time within accuracy masks;",
    ):
        if needle not in flat:
            raise Fatal(f"README statement not found: {needle!r}")
    log(f"check-meta ok: {RIGHTS} ({RIGHTS_URI}), {DOI}, handle {HANDLE}, {len(seen)} ORIGINAL bitstreams, "
        f"pinned GPS zip + README identity")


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
    log(f"zip member {member!r}: CRC {info.CRC:#010x}, compressed {info.compress_size}, "
        f"uncompressed {info.file_size}")
    return zf, zf.open(info)


def cmd_check_zip(data_root: Path) -> None:
    p = paths(data_root)
    zf, raw = open_member_build(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE)
    with zf, raw:
        fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        reader = csv.reader(fh)
        header = next(reader)
        if header != HEADER:
            raise Fatal(f"GPS header {header} != {HEADER}")
        n = 0
        for row in reader:
            n += 1
            if len(row) != NCOL or row[I_SENSOR] != SENSOR or row[I_STUDY] != STUDY_NAME \
                    or row[I_TAXON] != TAXON:
                raise Fatal(f"GPS row {n} unexpected: {row}")
            ts_ms_build(row[I_TS])
            if row[I_LON]:
                coord_build(row[I_LON], 180.0)
            if row[I_LAT]:
                coord_build(row[I_LAT], 90.0)
            if n >= 20000:
                break
        # drain the rest: zipfile raises BadZipFile on a CRC mismatch at end of stream
        fh.detach()
        total = 0
        while True:
            chunk = raw.read(1 << 22)
            if not chunk:
                break
            total += len(chunk)
    log(f"check-zip ok: single CSV member, CRC verified on the full stream, pinned 31-column header, "
        f"first {n} rows are {SENSOR} rows of {STUDY_NAME} / {TAXON} with lattice coordinates")


# --------------------------------------------------------------------------- per-deployment accumulation

class Dep:
    __slots__ = ("t", "e", "lon", "lat", "nd", "drops", "status")

    def __init__(self):
        self.t = array.array("q")
        self.e = array.array("q")
        self.lon = array.array("d")
        self.lat = array.array("d")
        self.nd = [collections.Counter(), collections.Counter()]   # decimals histogram for lon, lat
        self.drops = collections.Counter()
        self.status = collections.Counter()


def new_counters() -> dict:
    return {"rows": 0, "malformed": 0, "kept": 0, "drop_invisible": 0, "drop_empty_coord": 0,
            "drop_half_empty_coord": 0, "drop_status_not_A": 0, "drop_null_island": 0,
            "visible_true_with_outlier_flag": 0, "kept_exponent_form_tokens": 0}


def ingest_build(text_fh) -> tuple[dict, dict]:
    """csv.reader over the decoded member; returns ({(tag, individual): Dep}, counters)."""
    reader = csv.reader(text_fh)
    header = next(reader)
    if header != HEADER:
        raise Fatal(f"GPS header {header} != {HEADER}")
    deps: dict = {}
    c = new_counters()
    seen_events = set()
    for row in reader:
        c["rows"] += 1
        if len(row) != NCOL:
            c["malformed"] += 1
            continue
        if row[I_SENSOR] != SENSOR or row[I_STUDY] != STUDY_NAME or row[I_TAXON] != TAXON:
            raise Fatal(f"unexpected sensor/study/taxon in row {c['rows']}: {row}")
        try:
            ev = int(row[I_EVENT])
            t = ts_ms_build(row[I_TS])
        except ValueError:
            c["malformed"] += 1
            continue
        if ev in seen_events:
            raise Fatal(f"repeated event-id {ev}")
        seen_events.add(ev)
        key = (row[I_TAG], row[I_IND])
        if not key[0] or not key[1]:
            raise Fatal(f"row {c['rows']}: empty tag or individual identifier")
        dep = deps.get(key)
        if dep is None:
            dep = deps[key] = Dep()
        vis = row[I_VIS]
        if vis == "false":
            c["drop_invisible"] += 1
            dep.drops["invisible"] += 1
            continue
        if vis != "true":
            raise Fatal(f"visible={vis!r} in row {c['rows']}")
        lon_t, lat_t = row[I_LON], row[I_LAT]
        if not lon_t or not lat_t:
            if lon_t or lat_t:
                c["drop_half_empty_coord"] += 1
                dep.drops["half_empty_coord"] += 1
            else:
                c["drop_empty_coord"] += 1
                dep.drops["empty_coord"] += 1
            continue
        st = row[I_STATUS]
        if st not in KEEP_STATUS:
            c["drop_status_not_A"] += 1
            dep.drops["status_not_A"] += 1
            continue
        lon, ndl = coord_build(lon_t, 180.0)
        lat, nda = coord_build(lat_t, 90.0)
        if lon == 0.0 and lat == 0.0:
            c["drop_null_island"] += 1
            dep.drops["null_island"] += 1
            continue
        if "true" in (row[I_ALG], row[I_IMP], row[I_MAN]):
            c["visible_true_with_outlier_flag"] += 1
        c["kept_exponent_form_tokens"] += ("E" in lon_t) + ("E" in lat_t)
        c["kept"] += 1
        dep.t.append(t)
        dep.e.append(ev)
        dep.lon.append(lon)
        dep.lat.append(lat)
        dep.nd[0][ndl] += 1
        dep.nd[1][nda] += 1
        dep.status[st] += 1
    if c["rows"] == 0 or c["malformed"] > MAX_MALFORMED_SHARE * c["rows"]:
        raise Fatal(f"malformed rows {c['malformed']} of {c['rows']}")
    return deps, c


def iter_member_lines_raw(zip_path: Path, member: str, crc: int | None, usize: int | None):
    """Hand-parse the central directory (zip64 aware), raw-inflate the member from its local header,
    check CRC32 and size, and yield decoded text lines (newline kept)."""
    with open(zip_path, "rb") as f:
        f.seek(0, 2)
        fsize = f.tell()
        tail_len = min(fsize, 65536 + 22 + 20 + 56)
        f.seek(fsize - tail_len)
        tail = f.read(tail_len)
        eo = tail.rfind(b"PK\x05\x06")
        if eo < 0:
            raise Fatal("verify: no end-of-central-directory record")
        _, _, _, _, nent, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", tail[eo:eo + 22])
        if nent == 0xFFFF or cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            lo = tail.rfind(b"PK\x06\x07", 0, eo)
            if lo < 0:
                raise Fatal("verify: zip64 locator missing")
            z64_off = struct.unpack("<IIQI", tail[lo:lo + 20])[2]
            f.seek(z64_off)
            z = f.read(56)
            if z[:4] != b"PK\x06\x06":
                raise Fatal("verify: bad zip64 EOCD")
            nent, cd_size, cd_off = struct.unpack("<QQQ", z[32:56])
        f.seek(cd_off)
        cd = f.read(cd_size)
        pos = 0
        found = None
        names = []
        for _ in range(nent):
            if cd[pos:pos + 4] != b"PK\x01\x02":
                raise Fatal("verify: bad central directory entry")
            (meth, ecrc, csize, usz, nlen, elen, clen, lho) = struct.unpack(
                "<H4xIIIHHH8xI", cd[pos + 10:pos + 46])
            name = cd[pos + 46:pos + 46 + nlen].decode("utf-8")
            extra = cd[pos + 46 + nlen:pos + 46 + nlen + elen]
            if usz == 0xFFFFFFFF or csize == 0xFFFFFFFF or lho == 0xFFFFFFFF:
                ep = 0
                while ep + 4 <= len(extra):
                    hid, hlen = struct.unpack("<HH", extra[ep:ep + 4])
                    if hid == 0x0001:
                        vals = list(struct.unpack(f"<{hlen // 8}Q", extra[ep + 4:ep + 4 + (hlen // 8) * 8]))
                        if usz == 0xFFFFFFFF:
                            usz = vals.pop(0)
                        if csize == 0xFFFFFFFF:
                            csize = vals.pop(0)
                        if lho == 0xFFFFFFFF:
                            lho = vals.pop(0)
                    ep += 4 + hlen
            pos += 46 + nlen + elen + clen
            if not name.startswith("__MACOSX/"):
                names.append(name)
            if name == member:
                found = (meth, ecrc, csize, usz, lho)
        if names != [member] or found is None:
            raise Fatal(f"verify: zip entries {names} != [{member!r}]")
        meth, ecrc, csize, usz, lho = found
        if meth != 8:
            raise Fatal(f"verify: member method {meth} != 8")
        if crc is not None and (ecrc != crc or usz != usize):
            raise Fatal(f"verify: member CRC/size {ecrc:#x}/{usz} != pinned {crc:#x}/{usize}")
        f.seek(lho)
        lh = f.read(30)
        if lh[:4] != b"PK\x03\x04":
            raise Fatal("verify: bad local header")
        nl, el = struct.unpack("<HH", lh[26:30])
        f.seek(lho + 30 + nl + el)
        dec = zlib.decompressobj(-15)
        remaining = csize
        run_crc = 0
        total = 0
        buf = b""
        while remaining > 0:
            chunk = f.read(min(1 << 22, remaining))
            if not chunk:
                raise Fatal("verify: truncated member data")
            remaining -= len(chunk)
            out = dec.decompress(chunk)
            run_crc = zlib.crc32(out, run_crc)
            total += len(out)
            buf += out
            lines = buf.split(b"\n")
            buf = lines.pop()
            for ln in lines:
                yield ln.decode("utf-8") + "\n"
        out = dec.flush()
        run_crc = zlib.crc32(out, run_crc)
        total += len(out)
        buf += out
        lines = buf.split(b"\n")
        buf = lines.pop()
        for ln in lines:
            yield ln.decode("utf-8") + "\n"
        if buf:
            yield buf.decode("utf-8")
        if run_crc != ecrc or total != usz or not dec.eof:
            raise Fatal(f"verify: member CRC/size mismatch ({run_crc:#x}/{total} vs {ecrc:#x}/{usz})")


def ingest_verify(lines) -> tuple[dict, dict]:
    """Independent row pass (same rules, exact lattice conversion, Hinnant dates)."""
    reader = csv.reader(lines)
    if next(reader) != HEADER:
        raise Fatal("verify: header mismatch")
    acc: dict = {}
    c = new_counters()
    events = set()
    for row in reader:
        c["rows"] += 1
        if len(row) != NCOL:
            c["malformed"] += 1
            continue
        if (row[I_SENSOR], row[I_STUDY], row[I_TAXON]) != (SENSOR, STUDY_NAME, TAXON):
            raise Fatal(f"verify: unexpected sensor/study/taxon row {c['rows']}")
        ev_s, ts_s = row[I_EVENT], row[I_TS]
        if not ev_s.isdigit():
            c["malformed"] += 1
            continue
        try:
            t = ts_ms_verify(ts_s)
        except ValueError:
            c["malformed"] += 1
            continue
        ev = int(ev_s)
        if ev in events:
            raise Fatal(f"verify: repeated event-id {ev}")
        events.add(ev)
        key = (row[I_TAG], row[I_IND])
        d = acc.setdefault(key, {"rows": [], "nd": [collections.Counter(), collections.Counter()],
                                 "drops": collections.Counter()})
        if row[I_VIS] != "true":
            if row[I_VIS] != "false":
                raise Fatal("verify: bad visible value")
            c["drop_invisible"] += 1
            d["drops"]["invisible"] += 1
            continue
        lo_t, la_t = row[I_LON], row[I_LAT]
        if lo_t == "" or la_t == "":
            k = "empty_coord" if lo_t == la_t else "half_empty_coord"
            c["drop_" + k] += 1
            d["drops"][k] += 1
            continue
        if row[I_STATUS] not in KEEP_STATUS:
            c["drop_status_not_A"] += 1
            d["drops"]["status_not_A"] += 1
            continue
        lo, kl = coord_verify(lo_t, 180)
        la, ka = coord_verify(la_t, 90)
        if lo == 0 and la == 0:
            c["drop_null_island"] += 1
            d["drops"]["null_island"] += 1
            continue
        if row[I_ALG] == "true" or row[I_IMP] == "true" or row[I_MAN] == "true":
            c["visible_true_with_outlier_flag"] += 1
        for t_ in (lo_t, la_t):
            if t_.find("E") >= 0:
                c["kept_exponent_form_tokens"] += 1
        c["kept"] += 1
        d["rows"].append((t, ev, lo, la))
        d["nd"][0][kl] += 1
        d["nd"][1][ka] += 1
    if c["rows"] == 0 or c["malformed"] > MAX_MALFORMED_SHARE * c["rows"]:
        raise Fatal(f"verify: malformed rows {c['malformed']} of {c['rows']}")
    return acc, c


# --------------------------------------------------------------------------- finalize / select

def finalize_build(dep: Dep) -> tuple[array.array, array.array, array.array, dict]:
    """Sort by (timestamp, event-id); keep the lowest event-id per timestamp; count duplicates."""
    t, e = dep.t, dep.e
    n = len(t)
    order = sorted(range(n), key=lambda i: (t[i], e[i]))
    ot, olon, olat = array.array("q"), array.array("d"), array.array("d")
    dup_same = dup_conf = 0
    last_t = None
    for i in order:
        if t[i] == last_t:
            if dep.lon[i] == olon[-1] and dep.lat[i] == olat[-1]:
                dup_same += 1
            else:
                dup_conf += 1
            continue
        last_t = t[i]
        ot.append(t[i])
        olon.append(dep.lon[i])
        olat.append(dep.lat[i])
    return ot, olon, olat, {"dup_same_coord": dup_same, "dup_conflicting": dup_conf}


def finalize_verify(rows: list) -> tuple[list, list, list, dict]:
    rows.sort(key=lambda r: (r[0], r[1]))
    ts, lo, la = [], [], []
    ds = dc = 0
    for r in rows:
        if ts and r[0] == ts[-1]:
            if (r[2], r[3]) == (lo[-1], la[-1]):
                ds += 1
            else:
                dc += 1
            continue
        ts.append(r[0])
        lo.append(r[2])
        la.append(r[3])
    return ts, lo, la, {"dup_same_coord": ds, "dup_conflicting": dc}


def selection_reason(n_kept: int, n_raw: int, nd_lon: collections.Counter, nd_lat: collections.Counter,
                     distinct_lon: int, distinct_lat: int, dups: dict) -> str | None:
    """None = included; otherwise the exclusion reason (recorded, never silently mixed)."""
    if n_kept < MIN_FIXES:
        return f"fewer_than_{MIN_FIXES}_fixes"
    if (dups["dup_same_coord"] + dups["dup_conflicting"]) > MAX_DUP_SHARE * n_raw:
        raise Fatal(f"duplicate timestamps above {MAX_DUP_SHARE:.0%}: {dups} of {n_raw}")
    for nd in (nd_lon, nd_lat):
        if max(nd) != LATTICE_DECIMALS:
            return f"coarser_lattice_max_{max(nd)}_decimals"
        if nd[LATTICE_DECIMALS] < MIN_SHARE_FULL_DECIMALS * sum(nd.values()):
            return "mixed_lattice_share_7_decimals_below_0.85"
    if min(distinct_lon, distinct_lat) < MIN_DISTINCT:
        return "degenerate_fewer_than_10_distinct"
    return None


def sample_name(key) -> str:
    tag, ind = key
    return f"tag{SLUG_RE.sub('_', tag).strip('_')}__{SLUG_RE.sub('_', ind).strip('_')}"


def le_bytes(values) -> bytes:
    a = array.array("d", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def series_stats(vals, nd: collections.Counter) -> dict:
    cnt = collections.Counter(vals)
    mode_v, mode_n = cnt.most_common(1)[0]
    n = len(vals)
    return {
        "min": min(vals), "max": max(vals), "distinct_values": len(cnt),
        "mode_value": mode_v, "mode_share": round(mode_n / n, 6), "fill_flag": mode_n >= FILL_FLAG_SHARE * n,
        "max_decimals": max(nd), "share_7_decimals": round(nd[LATTICE_DECIMALS] / sum(nd.values()), 6),
    }


def time_stats(ts) -> dict:
    steps = sorted((ts[i + 1] - ts[i]) / 1000 for i in range(len(ts) - 1))
    m = len(steps)
    return {
        "first_timestamp": iso_ms(ts[0]), "last_timestamp": iso_ms(ts[-1]),
        "span_days": round((ts[-1] - ts[0]) / 86400000, 3),
        "step_s_p10": steps[m // 10], "step_s_median": steps[m // 2], "step_s_p90": steps[(9 * m) // 10],
        "share_steps_le_60s": round(sum(1 for s in steps if s <= 60) / m, 6),
        "max_gap_days": round(steps[-1] / 86400, 3),
    }


def assemble(per_key: dict) -> tuple[list, dict]:
    """per_key: {key: (ts, lon, lat, nd_lon, nd_lat, dups, drops, n_raw)} -> (included rows, excluded)."""
    included, excluded = [], {}
    names = set()
    for key in sorted(per_key):
        ts, lon, lat, ndl, nda, dups, drops, n_raw = per_key[key]
        if not ts:
            excluded["|".join(key)] = {"reason": "no_kept_fixes", "drops": dict(drops)}
            continue
        reason = selection_reason(len(ts), n_raw, ndl, nda, len(set(lon)), len(set(lat)), dups)
        if reason is not None:
            excluded["|".join(key)] = {"reason": reason, "fixes": len(ts), "max_decimals_lon": max(ndl),
                                       "max_decimals_lat": max(nda), "drops": dict(drops)}
            continue
        name = sample_name(key)
        if name in names:
            raise Fatal(f"sample name collision {name}")
        names.add(name)
        included.append((key, name, ts, lon, lat, ndl, nda, dups, drops))
    return included, excluded


def index_rows(included: list) -> tuple[list, dict]:
    rows, blobs = [], {}
    for key, name, ts, lon, lat, ndl, nda, dups, drops in included:
        common = {"tag_local_identifier": key[0], "individual_local_identifier": key[1],
                  **time_stats(ts), **dups, **{f"drop_{k}": v for k, v in sorted(drops.items())}}
        for sid, vals, nd in ((SERIES_LON, lon, ndl), (SERIES_LAT, lat, nda)):
            b = le_bytes(vals)
            rel = f"samples/{DATASET_ID}/{sid}/{name}.bin"
            blobs[rel] = b
            st = series_stats(list(array.array("d", vals)), nd)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(b), "value_count": len(vals),
                **st, **common, "sha256": hashlib.sha256(b).hexdigest(),
            })
    return rows, blobs


def build_from_deps(deps: dict) -> dict:
    per_key = {}
    for key, dep in deps.items():
        ts, lon, lat, dups = finalize_build(dep)
        per_key[key] = (ts, lon, lat, dep.nd[0], dep.nd[1], dups, dep.drops, len(dep.t))
    return per_key


def verify_from_acc(acc: dict) -> dict:
    per_key = {}
    for key, d in acc.items():
        n_raw = len(d["rows"])
        ts, lo, la, dups = finalize_verify(d["rows"])
        per_key[key] = (ts, lo, la, d["nd"][0], d["nd"][1], dups, d["drops"], n_raw)
    return per_key


def write_outputs(data_root: Path, per_key: dict, counters: dict, source_label: str) -> None:
    p = paths(data_root)
    included, excluded = assemble(per_key)
    if len(included) < MIN_DEPLOYMENTS:
        raise Fatal(f"only {len(included)} deployments pass the selection rules")
    rows, blobs = index_rows(included)
    for sid in (SERIES_LON, SERIES_LAT):
        d = p["samples"] / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    for rel, b in blobs.items():
        (data_root / rel).write_bytes(b)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    with open(p["index"], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=False) + "\n")
    reasons = collections.Counter(v["reason"] for v in excluded.values())
    stats = {"source": source_label, "counters": counters, "deployments_seen": len(per_key),
             "deployments_included": len(included), "excluded_by_reason": dict(reasons), "excluded": excluded}
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    nvals = sum(len(x[2]) for x in included)
    sizes = sorted(len(x[2]) for x in included)
    flagged = sum(1 for r in rows if r["fill_flag"])
    log(f"build: rows={counters['rows']} kept={counters['kept']} {json.dumps(counters)}")
    log(f"build: deployments seen={len(per_key)} included={len(included)} excluded={dict(reasons)}")
    log(f"build: {len(rows)} samples ({len(included)} per series), {nvals} fixes per series, "
        f"{nvals * 8} bytes per series, fixes per deployment min={sizes[0]} median={sizes[len(sizes) // 2]} "
        f"max={sizes[-1]}, fill-flagged series={flagged}")


def cmd_build(data_root: Path) -> None:
    p = paths(data_root)
    zf, raw = open_member_build(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE)
    with zf, raw:
        fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        deps, counters = ingest_build(fh)
    write_outputs(data_root, build_from_deps(deps), counters, "zipfile+csv.reader+float()")


# --------------------------------------------------------------------------- verify

def verify_outputs(data_root: Path, per_key: dict, manifest: dict | None) -> None:
    p = paths(data_root)
    included, excluded = assemble(per_key)
    exp_rows, blobs = index_rows(included)
    got_rows = [json.loads(ln) for ln in p["index"].read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(got_rows) != len(exp_rows):
        raise Fatal(f"verify: index has {len(got_rows)} rows, re-derived {len(exp_rows)}")
    for g, e in zip(got_rows, exp_rows):
        if g != e:
            diff = {k: (g.get(k), e.get(k)) for k in set(g) | set(e) if g.get(k) != e.get(k)}
            raise Fatal(f"verify: index row {e['sample_path']} differs: {diff}")
    on_disk = {f"samples/{DATASET_ID}/{sid}/{f.name}" for sid in (SERIES_LON, SERIES_LAT)
               for f in (p["samples"] / sid).glob("*")}
    if on_disk != set(blobs):
        raise Fatal(f"verify: sample files on disk differ from re-derived set "
                    f"(extra {sorted(on_disk - set(blobs))[:3]}, missing {sorted(set(blobs) - on_disk)[:3]})")
    for rel, b in blobs.items():
        if (data_root / rel).read_bytes() != b:
            raise Fatal(f"verify: bytes of {rel} differ from the independent re-derivation")
    per_series = collections.defaultdict(lambda: [0, 0, []])
    for r in exp_rows:
        if r["distinct_values"] < MIN_DISTINCT or r["min"] == r["max"]:
            raise Fatal(f"verify: degenerate series {r['sample_path']}")
        s = per_series[r["series_id"]]
        s[0] += 1
        s[1] += r["sample_size_bytes"]
        s[2].append(r["value_count"])
    total_vals = 0
    for sid, (n, size, counts) in per_series.items():
        counts.sort()
        med = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
        if med < 1000:
            raise Fatal(f"verify: {sid} median sample {med} < 1000 values")
        total_vals += sum(counts)
        log(f"verify: {sid}: {n} samples, {size} bytes, {sum(counts)} values, median {med}")
    if total_vals < MIN_TOTAL_VALUES:
        raise Fatal("verify: below the 10,000-value floor")
    lon_rows = [r for r in exp_rows if r["series_id"] == SERIES_LON]
    lat_rows = [r for r in exp_rows if r["series_id"] == SERIES_LAT]
    if [r["value_count"] for r in lon_rows] != [r["value_count"] for r in lat_rows]:
        raise Fatal("verify: lon/lat samples are not paired")
    total_bytes = sum(s[1] for s in per_series.values())
    if total_bytes > 1_000_000_000:
        raise Fatal("verify: primary output above 1 GB")
    if manifest is not None:
        ms = {s["id"]: s for s in manifest["series"]}
        for sid, (n, size, _) in per_series.items():
            m = ms.get(sid)
            if m is None or m["sample_count"] != n or m["total_size_bytes"] != size:
                raise Fatal(f"verify: manifest {sid} sample_count/total_size_bytes "
                            f"{(m or {}).get('sample_count')}/{(m or {}).get('total_size_bytes')} != {n}/{size}")
        if set(ms) != set(per_series):
            raise Fatal(f"verify: manifest series {sorted(ms)} != {sorted(per_series)}")
    stats = json.loads(p["stats"].read_text(encoding="utf-8"))
    if stats.get("deployments_included") != len(included) or set(stats.get("excluded", {})) != set(excluded):
        raise Fatal("verify: ingest_stats inclusion/exclusion sets differ from re-derivation")
    log(f"verify ok: {len(exp_rows)} samples byte-identical to the independent re-derivation; "
        f"{len(included)} deployments included, {len(excluded)} excluded "
        f"({dict(collections.Counter(v['reason'] for v in excluded.values()))})")


def cmd_verify(data_root: Path, manifest_path: Path) -> None:
    p = paths(data_root)
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    acc, counters = ingest_verify(iter_member_lines_raw(p["zip"], CSV_MEMBER, CSV_CRC, CSV_USIZE))
    stats = json.loads(p["stats"].read_text(encoding="utf-8"))
    if stats["counters"] != counters:
        raise Fatal(f"verify: row counters differ: build {stats['counters']} verify {counters}")
    log(f"verify: row counters match build: {json.dumps(counters)}")
    verify_from = verify_from_acc(acc)
    verify_outputs(data_root, verify_from, manifest)


# --------------------------------------------------------------------------- selftest

def cmd_selftest() -> None:
    global MIN_DEPLOYMENTS, MIN_TOTAL_VALUES
    import random
    MIN_DEPLOYMENTS, MIN_TOTAL_VALUES = 2, 1000
    rng = random.Random(1234)

    def tok(v: float, nd: int) -> str:
        s = f"{v:.{nd}f}".rstrip("0")
        s = s + "0" if s.endswith(".") else s
        d = decimal.Decimal(s)
        if d != 0 and abs(d) < decimal.Decimal("0.001"):     # Java Double.toString scientific form
            sign, digs, exp = d.normalize().as_tuple()
            mant = str(digs[0]) + "." + ("".join(map(str, digs[1:])) or "0")
            s = ("-" if sign else "") + mant + "E" + str(exp + len(digs) - 1)
        return s

    def row(ev, vis, ts_ms, lon, lat, status, tag, ind, alg=""):
        ts = datetime.datetime.fromtimestamp(ts_ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        r = [""] * NCOL
        r[I_EVENT], r[I_VIS], r[I_TS], r[I_LON], r[I_LAT] = str(ev), vis, ts, lon, lat
        r[I_ALG], r[I_STATUS], r[I_SENSOR], r[I_TAXON] = alg, status, SENSOR, TAXON
        r[I_TAG], r[I_IND], r[I_STUDY] = tag, ind, STUDY_NAME
        return r

    rows = []
    ev = 1000
    t0 = 1403507108000
    expected = {}
    for tag, ind, n, nd in (("3946", "Aldo +  / DER AT881 (eobs 3946)", 1300, 7),
                            ("4001", "Berta, juv / DER A1234", 1100, 7),
                            ("4002", "Coarse / DER X", 1200, 5),
                            ("4003", "Small", 400, 7)):
        lon, lat = 10.84 + rng.random(), 49.82 + rng.random()
        if tag == "4001":
            lon = 0.0004                      # straddles Greenwich: exercises the exponent form
        kept = []
        for i in range(n):
            ev += 1
            lon += rng.uniform(-1e-3, 1e-3)
            lat += rng.uniform(-1e-3, 1e-3)
            lt, at = tok(lon, nd), tok(lat, nd)
            ts = t0 + i * 300000
            kind = i % 97
            if kind == 5:
                rows.append(row(ev, "false", ts, lt, at, "A", tag, ind, alg="true"))
            elif kind == 7:
                rows.append(row(ev, "true", ts, "", "", "B", tag, ind))
            elif kind == 9:
                rows.append(row(ev, "true", ts, lt, at, "C", tag, ind))
            else:
                rows.append(row(ev, "true", ts, lt, at, "A", tag, ind))
                kept.append((ts, float(lt), float(at)))
                if kind == 11:   # duplicate timestamp, higher event-id: dropped
                    ev += 1
                    rows.append(row(ev, "true", ts, tok(lon + 1e-4, nd), at, "A", tag, ind))
        expected[(tag, ind)] = kept
    rows.insert(5, rows.pop(40))       # out-of-order rows
    rows.append(row(ev + 1, "true", t0, "0", "0", "A", "4001", "Berta, juv / DER A1234"))  # null island

    def render(rws) -> bytes:
        sio = io.StringIO()
        w = csv.writer(sio, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
        w.writerow(HEADER)
        for r in rws:
            w.writerow(r)
        return sio.getvalue().encode("utf-8")

    with tempfile.TemporaryDirectory(prefix="stork_selftest_") as td:
        root = Path(td)
        zp = paths(root)["zip"]
        zp.parent.mkdir(parents=True)
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(CSV_MEMBER, render(rows))
        zf2, raw = open_member_build(zp, CSV_MEMBER, None, None)
        with zf2, raw:
            deps, cb = ingest_build(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
        write_outputs(root, build_from_deps(deps), cb, "selftest")
        acc, cv = ingest_verify(iter_member_lines_raw(zp, CSV_MEMBER, None, None))
        if cb != cv:
            raise Fatal(f"selftest: counters differ {cb} vs {cv}")
        verify_outputs(root, verify_from_acc(acc), None)
        st = json.loads(paths(root)["stats"].read_text())
        if st["deployments_included"] != 2 or st["excluded_by_reason"] != {
                "coarser_lattice_max_5_decimals": 1, f"fewer_than_{MIN_FIXES}_fixes": 1}:
            raise Fatal(f"selftest: unexpected selection {st['excluded_by_reason']}")
        if cb["drop_null_island"] != 1 or cb["drop_status_not_A"] == 0 or cb["drop_empty_coord"] == 0 \
                or cb["kept_exponent_form_tokens"] == 0:
            raise Fatal(f"selftest: unexpected counters {cb}")
        for key in (("3946", "Aldo +  / DER AT881 (eobs 3946)"), ("4001", "Berta, juv / DER A1234")):
            exp = sorted(expected[key])
            name = sample_name(key)
            for sid, col in ((SERIES_LON, 1), (SERIES_LAT, 2)):
                got = array.array("d")
                got.frombytes((root / "samples" / DATASET_ID / sid / f"{name}.bin").read_bytes())
                if sys.byteorder != "little":
                    got.byteswap()
                if list(got) != [x[col] for x in exp]:
                    raise Fatal(f"selftest: {sid} {name} values differ from expectation")
        # exact-lattice converter agrees with float() on hard tokens
        for t_ in ("-0.0000001", "179.9999999", "-89.1234567", "10.1", "49.8238361", "0.5", "12",
                   "-9.951E-4", "4.76E-5", "1.0E-5", "1.0E-7", "-9.999E-4", "3.3E-6", "9.9E-4"):
            if coord_verify(t_, 180)[0] != coord_build(t_, 180.0)[0]:
                raise Fatal(f"selftest: converter mismatch on {t_}")
        for bad in ("1e-5", "10.12345678", "1234.5", "nan", " 10.1", "10.", "1.2E-7", "1.23456E-3",
                    "1E5", "0.5E-4", "1.E-4", "1.0E+4", "1.0E-10", "-9.999999E-4"):
            for fn, lim in ((coord_build, 180.0), (coord_verify, 180)):
                try:
                    fn(bad, lim)
                except Fatal:
                    continue
                raise Fatal(f"selftest: {fn.__name__} accepted bad token {bad!r}")
        # negative test: a corrupted sample byte must fail verification
        victim = next((root / "samples" / DATASET_ID / SERIES_LAT).glob("*.bin"))
        b = bytearray(victim.read_bytes())
        b[17] ^= 1
        victim.write_bytes(bytes(b))
        try:
            verify_outputs(root, verify_from_acc(ingest_verify(iter_member_lines_raw(zp, CSV_MEMBER, None, None))[0]), None)
        except Fatal:
            pass
        else:
            raise Fatal("selftest: corrupted sample passed verification")
    log("selftest ok: build/verify agree on synthetic deployments (visibility, empty coords, status, null island, "
        "duplicates, ordering, coarse-lattice and small-deployment exclusion, quoted commas, corruption detection)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
