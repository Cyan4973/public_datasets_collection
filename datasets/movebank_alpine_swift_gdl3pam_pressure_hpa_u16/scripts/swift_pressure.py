#!/usr/bin/env python3
"""Alpine swift (Apus melba) SOI-GDL3pam barometric pressure -> one uint16 sample per tag deployment.

Nine CC0 Movebank Data Repository packages (Meier et al. 2020, Swiss Ornithological Institute), one per
breeding colony. Every package ships a '<study>-barometer.csv' (bar:barometric-pressure, hPa) and a
'<study>-reference-data.csv' (one row per deployment, with tag-model).

Subcommands (all local, no network):
  plan        print the pinned download plan (one line per site) for download.sh
  check-meta  validate item/bundle JSON, README and reference data of one site (license, DOI, pins)
  check-csv   validate a downloaded barometer CSV: pinned header, first rows and last row semantics
  selftest    synthetic end-to-end test of build ingest + verify ingest + policy + output checks
  build       csv.reader parse, one uint16 sample per kept deployment, samples.jsonl, ingest_stats.json
  verify      independent parse (bytes split tokenizer, own reference parser, own timestamp and
              decimal parsers); re-derive every byte, every index statistic and every exclusion;
              floors; manifest totals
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
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

DATASET_ID = "movebank_alpine_swift_gdl3pam_pressure_hpa_u16"
SERIES_ID = "gdl3pam_barometric_pressure_hpa_u16"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
API = "https://datarepository.movebank.org/server/api/core"

HEADER = ["event-id", "visible", "timestamp", "bar:barometric-pressure", "sensor-type",
          "individual-taxon-canonical-name", "tag-local-identifier", "individual-local-identifier",
          "study-name"]
REF_HEADER = ["tag-id", "animal-id", "animal-taxon", "deploy-on-date", "deploy-off-date", "animal-life-stage",
              "animal-mass", "animal-reproductive-condition", "animal-ring-id", "animal-sex",
              "animal-taxon-detail", "attachment-type", "data-processing-software", "deploy-off-latitude",
              "deploy-off-longitude", "deploy-on-latitude", "deploy-on-longitude", "deployment-end-type",
              "deployment-id", "duty-cycle", "geolocator-calibration", "geolocator-light-threshold",
              "location-accuracy-comments", "manipulation-type", "study-site", "tag-manufacturer-name",
              "tag-mass", "tag-model", "tag-readout-method"]
SENSOR = "barometer"
TAXON = "Apus melba"
TAG_MAKER = "Swiss Ornithological Institute"
TAG_MODEL = "GDL3pam"
README_NEEDLES = (
    "This data file is licensed by the Creative Commons Zero (CC0 1.0) license.",
    "License description: http://creativecommons.org/publicdomain/zero/1.0",
    "barometric pressure: The barometric air or water pressure. example: 32536.0 units: mbar (hPa)",
)

P_MIN, P_MAX = 450, 1100          # plausible hPa for a bird-borne sensor (450 hPa ~ 6.3 km; the realized
                                   # flight tail is continuous down to ~510 hPa); outside -> dropped and counted
                                   # (the logger writes "-2.0" during sensor failures, with 2..321 hPa transients)
MIN_VALUES = 1000                 # deployments below this are excluded and logged (never padded)
MIN_DISTINCT = 10                 # fewer distinct values -> degenerate logger, excluded and logged
MAX_OUT_OF_RANGE_SHARE = 0.05     # more dropped implausible values -> malfunctioning logger, excluded
MAX_DUP_CONFLICT_SHARE = 0.01     # more conflicting duplicate timestamps -> excluded
MAX_MALFORMED_SHARE = 0.01        # per file, fatal
FILL_FLAG_SHARE = 0.80
MIN_DEPLOYMENTS = 50              # fatal below


@dataclass(frozen=True)
class Site:
    slug: str
    handle: str
    item: str
    doi: str
    study: str
    authors: str
    baro: tuple          # (uuid, sizeBytes, md5)
    ref: tuple           # (uuid, sizeBytes, md5, sha256)
    readme: tuple        # (uuid, sizeBytes, md5, sha256)
    ref_rows: int
    gdl3pam_rows: int


def _s(slug, handle, item, doi, place, authors, baro, ref, readme, ref_rows, gdl3pam_rows):
    return Site(slug, handle, item, doi,
                f"{place} - Long term study on migratory movement of Alpine swifts (Apus melba)",
                authors, baro, ref, readme, ref_rows, gdl3pam_rows)


SITES = [
    _s("sofia", "10255/move.1154", "753e8a8c-a125-44c0-8d61-89049cb5ea9b", "doi:10.5441/001/1.7kd62k00",
       "Bulgaria Sofia", "Meier CM, Peev SG, Liechti F",
       ("9e25ceb7-21ce-4158-8229-09c376736ff9", 104764743, "83dfdc29413f6970e5ec06ce7a1c9029"),
       ("dfccf127-f917-40fd-b983-72700c3b75cc", 13663, "a625c0b08235c7178f8e4fd925f2bfb3",
        "20945803e1f66c0f02e4b9fc3d03a5033d3a98a37f78ab390e3759c0ef51a2f0"),
       ("05f9151a-7240-489f-8acc-81d09b6ae248", 17653, "4768f3a0b3f7078946c7e9caca4a91e6",
        "981104f755f706f1840eec75f159f8486eb32982b27e401aa50ca0bb41f06313"), 27, 27),
    _s("pirasali", "10255/move.1160", "ecf286d0-8636-44ce-b569-2bc9141c3380", "doi:10.5441/001/1.34k562m5",
       "Turkey Pirasali", "Meier CM, Karaardıç H, Liechti F",
       ("080b5500-381c-492c-8249-a53d6fdfe8d5", 167030922, "890571f4b9fca064877ae5c63bb60f3e"),
       ("aea4daa2-f5d3-45f8-be43-ce697229a953", 30753, "e83c712c27b5c337a9161357e8b1ed5e",
        "e4308248b7bd87c2c4b1ffdeeb9fd07ffbecc4f22f24ffe8801833bc23b99a55"),
       ("49384f43-c0c5-453f-a422-306e0f97930e", 17670, "9e9edfdefedf57f1c06a43065f3c2502",
        "3ee926cc14cd0ad9385713ff50f3bd324c76229418cb4889c83ec236f4ab02ce"), 61, 32),
    _s("tarragona", "10255/move.1166", "e91c81c7-2dbd-42cd-b30a-5458e0d11be7", "doi:10.5441/001/1.96t76sg0",
       "Spain Tarragona", "Meier CM, Aymí R, Liechti F",
       ("098a8cf0-39d3-4c0f-8141-affed734f7eb", 63433469, "931df0a694f77dc57c62df08bda3ab87"),
       ("b3c052b1-4c97-4c47-86e6-11a60c2af22c", 8662, "afe2882784ba85262848804307e9dab5",
        "d744112e6852258d01e17fde20f0d0df5fc78507505e5b122972f5aa888a92ba"),
       ("82ef1116-0cae-4706-843b-f85a73fa6a63", 17654, "8d649953601ae20c18f4c23836a81b32",
        "d5baa87503e157b1692292aded9665017973929552d8867b0c3659490e194367"), 17, 16),
    _s("baden", "10255/move.1172", "a9fd9754-3d78-4e99-b7a9-3b19aaeebb01", "doi:10.5441/001/1.d6n476k0",
       "Switzerland Baden", "Meier CM, Liechti F",
       ("6706c47d-478b-4029-b7b2-479b31621208", 95865341, "87267e13dbb90fc0a02e1b529d0d8434"),
       ("13c5ce6a-012b-407d-a31c-960ce5fafb12", 25130, "5353d91dcd81800ad2da00b8451dda0c",
        "8b1272171c3492c7955eeac5ed9e7dc4c2753dbd3e89858759d6f98c055f6c55"),
       ("93e4df5f-6cfa-4cb6-8b4b-d42d6f05e0c0", 17665, "7cc0fd23638660e960909e0ad105156a",
        "c7c7d7b1bb4e5d420369361bce19df765900eb1aa644ebdde0c5f9a03d6bb5e4"), 51, 27),
    _s("lenzburg", "10255/move.1178", "a4ce0dbf-76fc-4537-93db-957758c46e08", "doi:10.5441/001/1.31v444sc",
       "Switzerland Lenzburg", "Meier CM, Liechti F",
       ("4108e374-f713-483e-aa80-bdd3e5790896", 75166384, "7a5e00f8f5596ed3f0a0c3b4155d76a9"),
       ("c853cfb4-9a29-44ee-a504-d4342ad3056b", 17502, "34c1e3ace8770e0cc324f5f005ea86a5",
        "7e3245b2457a26366a2734dd2f8e6572cf0f439142972ac4ddd04d9fdabd202f"),
       ("5314234e-b304-4d74-bbf3-629af515d0b5", 17686, "39bfc81daf1ec50741d2b89f5e1d0b67",
        "2b1bda8f5608a25bf4b3d35cb7caea201abc0616d0da351fedcfd5a6ff01cd3e"), 35, 23),
    _s("luzern", "10255/move.1184", "a1773420-eb57-4d3a-b44e-086e820a9da5", "doi:10.5441/001/1.21nq5932",
       "Switzerland Luzern", "Meier CM, Liechti F",
       ("93eed385-a91a-4e13-9ba8-f9eb14282ad1", 47989423, "672f3ecd21f98f4d89afd9f3f02125ed"),
       ("7ef49443-c8b7-4817-89cf-fc567d98fe93", 4377, "5704c4c7b790a853d10c3a0f778d1568",
        "ff8979ff7446615ab97b863bf59f41e9956b30bce00399ba524802c895880c9f"),
       ("8c794bb4-3a29-4223-a7ca-c1330a00a521", 17665, "d3d42dc286197d7d76e1d25cf20cbf8d",
        "6fff378fe1418a98539213da2d9de80ef4c01d217b444933aed851ce8f829d6e"), 8, 8),
    _s("biel", "10255/move.1190", "f461bd81-eb04-467d-858e-a15c67273728", "doi:10.5441/001/1.k4g9f2n2",
       "Switzerland Biel", "Meier CM, Liechti F",
       ("f9adad25-dce2-492d-b374-a344db25b582", 51614638, "93469bc227209c6ded75bd87f31a46ab"),
       ("617ebd57-ab65-463c-b29b-ec3314cac7b3", 3875, "e54ee6902487b9cf14a1511ea578c4ec",
        "58c48676a640d3cbce1480774b829053a3483abe1e714a085b6ef672926c6dac"),
       ("f847626a-c5a9-430e-accd-d7590e29c228", 17646, "583ae3698002a3944d4b6177a4189469",
        "f507cef56bcd504b42df0500686695c5b56405a5a59a1712dab8c5bc28dcee9b"), 7, 7),
    _s("solothurn", "10255/move.1196", "8af14825-f39c-4b35-9588-9ed47922153d", "doi:10.5441/001/1.nn518dc4",
       "Switzerland Solothurn", "Meier CM, Liechti F",
       ("cbcb1c33-576b-4d35-9d88-9656c6846a7f", 65257911, "8faeda6d2492c9313eed4f179c5db274"),
       ("567d4ea1-eae9-4dd6-b663-b74e24e74465", 4863, "31a395ad5d7aad1967b7b5b24f316c45",
        "2b02264bb42709be0729b6fa294155761c41e88fdc81a95da84a38b1ea62751d"),
       ("c7e32969-bc5e-47b4-b64a-9765d72a4652", 17693, "663da49600034da928cb319b27b85f9d",
        "56c50127687691cf274bba4a281094703b59b0ff66175907ac48021d7ad52ec7"), 9, 9),
    _s("lausanne", "10255/move.1202", "f32e90c6-d9a1-4fe7-8020-927114731456", "doi:10.5441/001/1.ff3138d1",
       "Switzerland Lausanne", "Meier CM, Liechti F",
       ("1df1c2ed-48ff-4882-9743-bf5f7c0d9d37", 13664113, "d5e1efdcfdc6b12f8280c340bf3a803c"),
       ("80683f5d-21bf-47ca-9403-69621186a94f", 1471, "2ac07c1f942bac7a5eef25cc79e5beea",
        "8f520879daabc257348179ab3bb4a5435d7f0737b9251760481aabfab17c7c3e"),
       ("097d4f12-c4e3-4380-bfc4-123dd7a0fb72", 17686, "8214c181a2d704799a1cb38e19dcef91",
        "607acdd74ac25e17ff7282af62c971f5c93122324412bdbb50aa09ba61a968cb"), 2, 2),
]
SITE_BY_SLUG = {s.slug: s for s in SITES}


class Fatal(Exception):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def site_paths(data_root: Path, slug: str) -> dict:
    d = data_root / "downloads" / DATASET_ID / slug
    return {"dir": d, "item": d / "item.json", "bundles": d / "bundles.json", "readme": d / "README.txt",
            "ref": d / "reference-data.csv", "baro": d / "barometer.csv"}


def out_paths(data_root: Path) -> dict:
    return {"samples": data_root / "samples" / DATASET_ID / SERIES_ID,
            "index": data_root / "index" / DATASET_ID / "samples.jsonl",
            "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json"}


# --------------------------------------------------------------------------- timestamps

_DAY_CACHE: dict[str, int] = {}


def ts_s_build(ts: str) -> int:
    """'YYYY-MM-DD HH:MM:SS.000' (UTC) -> epoch seconds (datetime day cache). Sub-second parts must be 0."""
    if len(ts) != 23 or ts[4] != "-" or ts[7] != "-" or ts[10] != " " or ts[13] != ":" \
            or ts[16] != ":" or ts[19] != "." or ts[20:] != "000":
        raise ValueError(f"bad timestamp {ts!r}")
    day = ts[:10]
    base = _DAY_CACHE.get(day)
    if base is None:
        d = datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
        base = int(d.timestamp())
        _DAY_CACHE[day] = base
    hh, mm, ss = ts[11:13], ts[14:16], ts[17:19]
    if not (hh.isdigit() and mm.isdigit() and ss.isdigit()):
        raise ValueError(f"bad timestamp {ts!r}")
    h, m, s = int(hh), int(mm), int(ss)
    if h > 23 or m > 59 or s > 59:
        raise ValueError(f"bad timestamp {ts!r}")
    return base + (h * 60 + m) * 60 + s


def _days_from_civil(y: int, m: int, d: int) -> int:
    # Howard Hinnant's algorithm (proleptic Gregorian), independent of the datetime module.
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def ts_s_verify(ts: bytes) -> int:
    if len(ts) != 23 or ts[4:5] != b"-" or ts[7:8] != b"-" or ts[10:11] != b" " or ts[13:14] != b":" \
            or ts[16:17] != b":" or ts[19:20] != b"." or ts[20:] != b"000":
        raise ValueError(ts)
    parts = (ts[0:4], ts[5:7], ts[8:10], ts[11:13], ts[14:16], ts[17:19])
    if not all(p.isdigit() for p in parts):
        raise ValueError(ts)
    y, mo, d, h, mi, s = (int(p) for p in parts)
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60):
        raise ValueError(ts)
    return ((_days_from_civil(y, mo, d) * 24 + h) * 60 + mi) * 60 + s


def iso_s(t: int) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- pressure parsing

_DEC_RE = re.compile(r"-?[0-9]+(\.[0-9]+)?")   # signed: "-2.0" failure sentinel -> implausible


def pressure_build(raw: str):
    """-> (int value, integral?) ; raises ValueError for non plain-decimal text."""
    if not _DEC_RE.fullmatch(raw):
        raise ValueError(raw)
    f = float(raw)
    if f != int(f):
        return None, False
    return int(f), True


def pressure_verify(raw: bytes):
    neg = raw[:1] == b"-"
    ip, dot, fp = (raw[1:] if neg else raw).partition(b".")
    if not ip.isdigit() or (dot and not fp.isdigit()):
        raise ValueError(raw)
    if fp.strip(b"0"):
        return None, False
    return (-int(ip) if neg else int(ip)), True


# --------------------------------------------------------------------------- reference data

def load_reference_build(path: Path, site: Site, check_counts: bool = True) -> dict:
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = [dict(zip(header, r)) for r in reader if r]
    if header != REF_HEADER:
        raise Fatal(f"{site.slug}: reference header {header} != pinned")
    return _reference_rows(rows, site, check_counts)


def _split_quoted(line: str) -> list[str]:
    """Own RFC-4180 field splitter (verify path; no csv module)."""
    out, cur, q, i = [], [], False, 0
    while i < len(line):
        c = line[i]
        if q:
            if c == '"':
                if i + 1 < len(line) and line[i + 1] == '"':
                    cur.append('"')
                    i += 1
                else:
                    q = False
            else:
                cur.append(c)
        elif c == '"':
            q = True
        elif c == ",":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    if q:
        raise Fatal(f"unterminated quote in {line!r}")
    out.append("".join(cur))
    return out


def load_reference_verify(path: Path, site: Site, check_counts: bool = True) -> dict:
    lines = [ln for ln in path.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n") if ln]
    header = _split_quoted(lines[0])
    if header != REF_HEADER:
        raise Fatal(f"verify {site.slug}: reference header mismatch")
    rows = []
    for ln in lines[1:]:
        f = _split_quoted(ln)
        if len(f) != len(header):
            raise Fatal(f"verify {site.slug}: reference row width {len(f)}: {ln[:80]!r}")
        rows.append(dict(zip(header, f)))
    return _reference_rows(rows, site, check_counts, ts_fn=lambda s: ts_s_verify(s.encode()))


def _reference_rows(rows: list[dict], site: Site, check_counts: bool, ts_fn=ts_s_build) -> dict:
    if check_counts and len(rows) != site.ref_rows:
        raise Fatal(f"{site.slug}: reference has {len(rows)} rows, expected {site.ref_rows}")
    out, dep_ids = {}, set()
    for r in rows:
        if r["tag-manufacturer-name"] != TAG_MAKER or r["animal-taxon"] != TAXON:
            raise Fatal(f"{site.slug}: reference row {r['deployment-id']}: {r['tag-manufacturer-name']!r} "
                        f"{r['animal-taxon']!r}")
        key = (r["tag-id"], r["animal-id"])
        if key in out or r["deployment-id"] in dep_ids or not r["deployment-id"]:
            raise Fatal(f"{site.slug}: duplicate or empty reference deployment {key} {r['deployment-id']!r}")
        dep_ids.add(r["deployment-id"])
        on, off = ts_fn(r["deploy-on-date"]), ts_fn(r["deploy-off-date"])
        if off <= on:
            raise Fatal(f"{site.slug}: deployment {r['deployment-id']} window {on}..{off}")
        out[key] = {"deployment_id": r["deployment-id"], "tag_model": r["tag-model"],
                    "deploy_on": r["deploy-on-date"], "deploy_off": r["deploy-off-date"],
                    "on_s": on, "off_s": off}
    n_model = sum(1 for v in out.values() if v["tag_model"] == TAG_MODEL)
    if check_counts and n_model != site.gdl3pam_rows:
        raise Fatal(f"{site.slug}: {n_model} {TAG_MODEL} reference rows, expected {site.gdl3pam_rows}")
    return out


# --------------------------------------------------------------------------- metadata checks (download + build)

def cmd_check_meta(data_root: Path, slug: str) -> None:
    site = SITE_BY_SLUG[slug]
    p = site_paths(data_root, slug)
    item = json.loads(p["item"].read_text(encoding="utf-8"))
    md = item.get("metadata", {})

    def mv(key):
        return [x["value"] for x in md.get(key, [])]

    if item.get("uuid") != site.item or item.get("handle") != site.handle:
        raise Fatal(f"{slug}: item uuid/handle mismatch {item.get('uuid')} {item.get('handle')}")
    if mv("dc.rights") != [RIGHTS] or mv("dc.rights.uri") != [RIGHTS_URI]:
        raise Fatal(f"{slug}: license changed: {mv('dc.rights')} {mv('dc.rights.uri')}")
    if mv("dc.identifier.doi") != [site.doi]:
        raise Fatal(f"{slug}: DOI changed: {mv('dc.identifier.doi')}")
    if mv("dc.title") != [f'Data from: Study "{site.study}"']:
        raise Fatal(f"{slug}: title changed: {mv('dc.title')}")
    bundles = json.loads(p["bundles"].read_text(encoding="utf-8"))
    seen = {}
    for bu in bundles["_embedded"]["bundles"]:
        if bu.get("name") != "ORIGINAL":
            continue
        for bs in bu["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            seen[bs["uuid"]] = (bs["name"], bs["sizeBytes"], bs["checkSum"]["value"])
    pins = {site.baro[0]: (f"{site.study}-barometer.csv", site.baro[1], site.baro[2]),
            site.ref[0]: (f"{site.study}-reference-data.csv", site.ref[1], site.ref[2]),
            site.readme[0]: ("README.txt", site.readme[1], site.readme[2])}
    for uuid, pin in pins.items():
        if seen.get(uuid) != pin:
            raise Fatal(f"{slug}: bitstream {uuid} changed: {seen.get(uuid)} != {pin}")
    flat = " ".join(p["readme"].read_text(encoding="utf-8").split())
    for needle in README_NEEDLES + (f"{site.study}-barometer.csv", site.doi.replace("doi:", "")):
        if needle not in flat:
            raise Fatal(f"{slug}: README statement not found: {needle!r}")
    ref_b = load_reference_build(p["ref"], site)
    ref_v = load_reference_verify(p["ref"], site)
    if ref_b != ref_v:
        raise Fatal(f"{slug}: reference parsers disagree")
    models = collections.Counter(v["tag_model"] for v in ref_b.values())
    log(f"check-meta ok {slug}: {RIGHTS} ({RIGHTS_URI}) {site.doi} {site.handle}; pinned barometer/reference/"
        f"README bitstreams; {len(ref_b)} reference deployments, tag models {dict(sorted(models.items()))}")


def cmd_check_csv(data_root: Path, slug: str) -> None:
    site = SITE_BY_SLUG[slug]
    p = site_paths(data_root, slug)
    ref = load_reference_build(p["ref"], site)
    n = 0
    with open(p["baro"], newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != HEADER:
            raise Fatal(f"{slug}: barometer header {header} != {HEADER}")
        for row in reader:
            n += 1
            _check_row_semantics(slug, row, ref)
            if n >= 5000:
                break
    with open(p["baro"], "rb") as fh:
        fh.seek(max(0, p["baro"].stat().st_size - 4096))
        last = fh.read().decode("utf-8").rstrip("\r\n").split("\r\n")[-1]
    _check_row_semantics(slug, next(csv.reader([last])), ref)
    log(f"check-csv ok {slug}: pinned header, first {n} rows and the last row are '{SENSOR}' rows of "
        f"reference deployments with plain-decimal pressures and 'YYYY-MM-DD HH:MM:SS.000' timestamps")


def _check_row_semantics(slug: str, row: list, ref: dict) -> None:
    if len(row) != 9 or row[4] != SENSOR or row[5] != TAXON or row[1] not in ("true", "false") \
            or not row[0].isdigit() or (row[6], row[7]) not in ref:
        raise Fatal(f"{slug}: unexpected barometer row {row}")
    ts_s_build(row[2])
    pressure_build(row[3])


# --------------------------------------------------------------------------- per-deployment assembly + policy

class Dep:
    __slots__ = ("t", "e", "v", "nonint", "oor", "oor_examples")

    def __init__(self):
        self.t = array.array("q")
        self.e = array.array("q")
        self.v = array.array("H")
        self.nonint = 0
        self.oor = 0
        self.oor_examples = []


def finalize(t, e, v):
    """Sort by (timestamp, event-id); keep the lowest event-id per timestamp; count duplicates."""
    order = sorted(range(len(t)), key=lambda i: (t[i], e[i]))
    ot, ov = array.array("q"), array.array("H")
    dup_same = dup_conflict = 0
    for i in order:
        if ot and ot[-1] == t[i]:
            if ov[-1] == v[i]:
                dup_same += 1
            else:
                dup_conflict += 1
            continue
        ot.append(t[i])
        ov.append(v[i])
    return ov, ot, dup_same, dup_conflict


def exclusion_reason(n_kept: int, n_distinct: int, nonint: int, oor: int, dup_conflict: int) -> str | None:
    """Shared deployment policy (applied to independently re-derived counts in verify)."""
    if nonint:
        return f"non_integer_values:{nonint}"
    if oor > MAX_OUT_OF_RANGE_SHARE * (n_kept + oor):
        return f"implausible_values:{oor}"
    if dup_conflict > MAX_DUP_CONFLICT_SHARE * max(1, n_kept):
        return f"conflicting_duplicate_timestamps:{dup_conflict}"
    if n_kept < MIN_VALUES:
        return f"below_{MIN_VALUES}_values:{n_kept}"
    if n_distinct < MIN_DISTINCT:
        return f"degenerate_distinct_values:{n_distinct}"
    return None


# --------------------------------------------------------------------------- build ingest (csv.reader)

def ingest_build(text_fh, site: Site, ref: dict):
    reader = csv.reader(text_fh)
    if next(reader) != HEADER:
        raise Fatal(f"{site.slug}: header mismatch")
    st = collections.Counter()
    per = collections.defaultdict(collections.Counter)
    deps: dict = collections.defaultdict(Dep)
    other_models = collections.Counter()
    for row in reader:
        st["rows"] += 1
        if len(row) != 9:
            st["malformed"] += 1
            continue
        eid_s, vis, ts, raw, sensor, taxon, tag, ind, study = row
        if sensor != SENSOR:
            st["other_sensor"] += 1
            continue
        if study != site.study or taxon != TAXON or not eid_s.isdigit():
            st["malformed"] += 1
            continue
        try:
            t = ts_s_build(ts)
        except ValueError:
            st["malformed"] += 1
            continue
        key = (tag, ind)
        r = ref.get(key)
        if r is None:
            raise Fatal(f"{site.slug}: barometer deployment {key} not in reference data")
        if r["tag_model"] != TAG_MODEL:
            other_models[r["tag_model"]] += 1
            st["other_tag_model"] += 1
            continue
        if vis == "false":
            per[key]["dropped_invisible"] += 1
            st["invisible"] += 1
            continue
        if vis != "true":
            st["malformed"] += 1
            continue
        if raw == "":
            per[key]["dropped_empty"] += 1
            st["empty"] += 1
            continue
        if not r["on_s"] <= t <= r["off_s"]:
            per[key]["dropped_out_of_window"] += 1
            st["out_of_window"] += 1
            continue
        try:
            val, integral = pressure_build(raw)
        except ValueError:
            st["malformed"] += 1
            continue
        d = deps[key]
        if not integral:
            d.nonint += 1
            continue
        if not P_MIN <= val <= P_MAX:
            d.oor += 1
            if len(d.oor_examples) < 5:
                d.oor_examples.append(raw)
            continue
        d.t.append(t)
        d.e.append(int(eid_s))
        d.v.append(val)
    if st["rows"] and st["malformed"] > MAX_MALFORMED_SHARE * st["rows"]:
        raise Fatal(f"{site.slug}: {st['malformed']} malformed rows of {st['rows']}")
    out = {}
    for key, d in deps.items():
        if len(set(d.e)) != len(d.e):
            raise Fatal(f"{site.slug}: repeated event-id in {key}")
        vals, times, ds, dc = finalize(d.t, d.e, d.v)
        c = per[key]
        counts = {"dropped_invisible": c["dropped_invisible"], "dropped_empty": c["dropped_empty"],
                  "dropped_out_of_window": c["dropped_out_of_window"], "dropped_non_integer": d.nonint,
                  "dropped_implausible": d.oor, "dup_same_dropped": ds, "dup_conflict_dropped": dc}
        out[key] = (vals, times, counts, list(d.oor_examples))
    st_d = dict(st)
    st_d["other_tag_model_rows"] = dict(other_models)
    return out, st_d


# --------------------------------------------------------------------------- verify ingest (byte split)

def iter_lines_verify(path: Path):
    with open(path, "rb") as fh:
        for ln in fh:
            if ln.endswith(b"\r\n"):
                ln = ln[:-2]
            elif ln.endswith(b"\n"):
                ln = ln[:-1]
            yield ln


def _unq(s: bytes) -> bytes:
    if len(s) >= 2 and s[:1] == b'"' and s[-1:] == b'"':
        return s[1:-1]
    return s


def ingest_verify(lines, site: Site, ref: dict):
    """Plain split on ',' (no barometer field contains a comma or quote; checked: width must be 9)."""
    first = next(lines)
    if [_unq(x).decode() for x in first.split(b",")] != HEADER:
        raise Fatal(f"verify {site.slug}: header mismatch {first!r}")
    refb = {(k[0].encode(), k[1].encode()): v for k, v in ref.items()}
    sensor_b, study_b, taxon_b = SENSOR.encode(), site.study.encode(), TAXON.encode()
    acc: dict = {}
    cnt = collections.defaultdict(collections.Counter)
    rows = malformed = 0
    for line in lines:
        rows += 1
        f = line.split(b",")
        if len(f) != 9:
            malformed += 1
            continue
        eid_s, vis, ts, raw, sensor, taxon, tag, ind, study = (_unq(x) for x in f)
        if sensor != sensor_b:
            continue
        if study != study_b or taxon != taxon_b or not eid_s.isdigit():
            malformed += 1
            continue
        try:
            t = ts_s_verify(ts)
        except ValueError:
            malformed += 1
            continue
        key = (tag, ind)
        r = refb.get(key)
        if r is None:
            raise Fatal(f"verify {site.slug}: deployment {key} not in reference data")
        if r["tag_model"] != TAG_MODEL:
            continue
        if vis == b"false":
            cnt[key]["dropped_invisible"] += 1
            continue
        if vis != b"true":
            malformed += 1
            continue
        if raw == b"":
            cnt[key]["dropped_empty"] += 1
            continue
        if t < r["on_s"] or t > r["off_s"]:
            cnt[key]["dropped_out_of_window"] += 1
            continue
        try:
            val, integral = pressure_verify(raw)
        except ValueError:
            malformed += 1
            continue
        if not integral:
            cnt[key]["dropped_non_integer"] += 1
            acc.setdefault(key, (array.array("q"), array.array("q"), array.array("H")))
            continue
        if val < P_MIN or val > P_MAX:
            cnt[key]["dropped_implausible"] += 1
            acc.setdefault(key, (array.array("q"), array.array("q"), array.array("H")))
            continue
        d = acc.get(key)
        if d is None:
            d = acc[key] = (array.array("q"), array.array("q"), array.array("H"))
        d[0].append(t)
        d[1].append(int(eid_s))
        d[2].append(val)
    if rows and malformed > MAX_MALFORMED_SHARE * rows:
        raise Fatal(f"verify {site.slug}: {malformed} malformed rows of {rows}")
    out = {}
    for kb, (t, e, v) in acc.items():
        key = (kb[0].decode(), kb[1].decode())
        if len(set(e)) != len(e):
            raise Fatal(f"verify {site.slug}: repeated event-id in {key}")
        idx = sorted(range(len(t)), key=lambda i: (t[i], e[i]))
        kt, kv = array.array("q"), array.array("H")
        ds = dc = 0
        for i in idx:
            if kt and kt[-1] == t[i]:
                if kv[-1] == v[i]:
                    ds += 1
                else:
                    dc += 1
                continue
            kt.append(t[i])
            kv.append(v[i])
        c = cnt[kb]
        counts = {"dropped_invisible": c["dropped_invisible"], "dropped_empty": c["dropped_empty"],
                  "dropped_out_of_window": c["dropped_out_of_window"],
                  "dropped_non_integer": c["dropped_non_integer"], "dropped_implausible": c["dropped_implausible"],
                  "dup_same_dropped": ds, "dup_conflict_dropped": dc}
        out[key] = (kv, kt, counts)
    return out, {"rows": rows, "malformed": malformed}


# --------------------------------------------------------------------------- stats, outputs

def le_bytes(values: array.array) -> bytes:
    if sys.byteorder == "little":
        return values.tobytes()
    c = array.array("H", values)
    c.byteswap()
    return c.tobytes()


def series_stats(values: array.array, times: array.array) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = collections.Counter(times[i + 1] - times[i] for i in range(n - 1))
    modal_step = max(steps.items(), key=lambda kv: (kv[1], -kv[0]))[0] if steps else 0
    deltas = collections.Counter(values[i + 1] - values[i] for i in range(n - 1))
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "fill_flag": mode_count / n >= FILL_FLAG_SHARE,
        "zero_delta_share": round(deltas.get(0, 0) / max(1, n - 1), 6),
        "max_abs_delta": max((abs(k) for k in deltas), default=0),
        "modal_step_s": modal_step,
        "steps_900s": steps.get(900, 0),
        "steps_1800s": steps.get(1800, 0),
        "steps_other": sum(c for s, c in steps.items() if s not in (900, 1800)),
        "steps_over_1800s": sum(c for s, c in steps.items() if s > 1800),
        "min_step_s": min(steps) if steps else 0,
        "max_step_s": max(steps) if steps else 0,
        "first_timestamp": iso_s(times[0]),
        "last_timestamp": iso_s(times[-1]),
        "sha256": hashlib.sha256(le_bytes(values)).hexdigest(),
    }


def sample_name(site: Site, dep_id: str) -> str:
    if not dep_id or any(not (c.isalnum() or c in "_-") for c in dep_id):
        raise Fatal(f"unsafe deployment id {dep_id!r}")
    return f"{site.slug}__{dep_id}.bin"


def decide_all(per_site: dict, sites: list[Site], refs: dict, nonint_key: str = "dropped_non_integer"):
    """-> (kept [(site, key, values, times, counts)], excluded [dict])."""
    kept, excluded = [], []
    for site in sites:
        ref = refs[site.slug]
        deps = per_site[site.slug]
        for key in sorted(deps, key=lambda k: ref[k]["deployment_id"]):
            values, times, counts = deps[key][0], deps[key][1], deps[key][2]
            reason = exclusion_reason(len(values), len(set(values)), counts[nonint_key],
                                      counts["dropped_implausible"], counts["dup_conflict_dropped"])
            if reason:
                excluded.append({"site": site.slug, "deployment_id": ref[key]["deployment_id"], "reason": reason,
                                 "values_left": len(values)})
            else:
                kept.append((site, key, values, times, counts))
        for key in sorted(k for k, r in ref.items() if r["tag_model"] == TAG_MODEL and k not in deps):
            excluded.append({"site": site.slug, "deployment_id": ref[key]["deployment_id"],
                             "reason": "no_barometer_rows", "values_left": 0})
    return kept, excluded


def index_row(site: Site, key, r: dict, values, times, counts: dict) -> dict:
    name = sample_name(site, r["deployment_id"])
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * len(values),
        "site": site.slug,
        "study_name": site.study,
        "source_doi": site.doi,
        "deployment_id": r["deployment_id"],
        "tag_local_identifier": key[0],
        "individual_local_identifier": key[1],
        "tag_model": r["tag_model"],
        "deploy_on": r["deploy_on"],
        "deploy_off": r["deploy_off"],
        **{k: counts[k] for k in ("dropped_invisible", "dropped_empty", "dropped_out_of_window",
                                  "dropped_non_integer", "dropped_implausible", "dup_same_dropped",
                                  "dup_conflict_dropped")},
        **series_stats(values, times),
    }


def write_outputs(data_root: Path, kept: list, excluded: list, refs: dict, stats: dict,
                  min_deployments: int = MIN_DEPLOYMENTS) -> list[dict]:
    if len(kept) < min_deployments:
        raise Fatal(f"only {len(kept)} kept deployments (< {min_deployments})")
    o = out_paths(data_root)
    sdir = o["samples"]
    sdir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".build_", dir=sdir.parent))
    rows = []
    for site, key, values, times, counts in kept:
        r = refs[site.slug][key]
        row = index_row(site, key, r, values, times, counts)
        (tmp / Path(row["sample_path"]).name).write_bytes(le_bytes(values))
        rows.append(row)
        flag = " FILL_FLAG(>=80% one value)" if row["fill_flag"] else ""
        log(f"  {Path(row['sample_path']).name}: n={row['value_count']} range={row['min']}..{row['max']} "
            f"distinct={row['distinct_values']} mode={row['mode_value']}@{row['mode_share']:.3f} "
            f"zero_delta={row['zero_delta_share']:.3f} max|d|={row['max_abs_delta']} "
            f"steps(900/1800/other/>1800)={row['steps_900s']}/{row['steps_1800s']}/{row['steps_other']}/"
            f"{row['steps_over_1800s']} maxstep={row['max_step_s']}s "
            f"drops(inv/empty/win/nonint/implaus/dup=/dup!=)={row['dropped_invisible']}/{row['dropped_empty']}/"
            f"{row['dropped_out_of_window']}/{row['dropped_non_integer']}/{row['dropped_implausible']}/"
            f"{row['dup_same_dropped']}/{row['dup_conflict_dropped']} "
            f"{row['first_timestamp']}..{row['last_timestamp']}{flag}")
    for e in excluded:
        log(f"  EXCLUDED {e['site']}/{e['deployment_id']}: {e['reason']} (values left {e['values_left']})")
    if sdir.exists():
        for f in sdir.iterdir():
            f.unlink()
        sdir.rmdir()
    tmp.rename(sdir)
    o["index"].parent.mkdir(parents=True, exist_ok=True)
    with open(o["index"], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    total = sum(r["value_count"] for r in rows)
    counts = sorted(r["value_count"] for r in rows)
    stats["realized"] = {"samples": len(rows), "values": total, "bytes": 2 * total,
                         "median_values": (counts[(len(counts) - 1) // 2] + counts[len(counts) // 2]) / 2,
                         "per_site": dict(collections.Counter(r["site"] for r in rows)),
                         "excluded": excluded}
    o["stats"].parent.mkdir(parents=True, exist_ok=True)
    o["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    log(f"build: {len(rows)} samples, {total} values, {2 * total} bytes, median {stats['realized']['median_values']}"
        f" values; per site {stats['realized']['per_site']}; {len(excluded)} GDL3pam deployments excluded")
    return rows


def cmd_build(data_root: Path, sites: list[Site] = SITES, check_counts: bool = True,
              min_deployments: int = MIN_DEPLOYMENTS) -> list[dict]:
    refs, per_site, stats = {}, {}, {"per_site": {}}
    for site in sites:
        p = site_paths(data_root, site.slug)
        ref = refs[site.slug] = load_reference_build(p["ref"], site, check_counts)
        with open(p["baro"], newline="", encoding="utf-8") as fh:
            deps, st = ingest_build(fh, site, ref)
        per_site[site.slug] = {k: (v[0], v[1], v[2]) for k, v in deps.items()}
        st["implausible_examples"] = {ref[k]["deployment_id"]: v[3] for k, v in deps.items() if v[3]}
        stats["per_site"][site.slug] = st
        log(f"ingest {site.slug}: {st}")
    kept, excluded = decide_all(per_site, sites, refs)
    return write_outputs(data_root, kept, excluded, refs, stats, min_deployments)


def verify_all(data_root: Path, manifest: dict | None, sites: list[Site] = SITES, check_counts: bool = True,
               min_deployments: int = MIN_DEPLOYMENTS) -> None:
    refs, per_site = {}, {}
    for site in sites:
        p = site_paths(data_root, site.slug)
        refs[site.slug] = load_reference_verify(p["ref"], site, check_counts)
        deps, st = ingest_verify(iter_lines_verify(p["baro"]), site, refs[site.slug])
        per_site[site.slug] = deps
        log(f"verify re-parse {site.slug}: {st}, {len(deps)} {TAG_MODEL} deployments with rows")
    kept, excluded = decide_all(per_site, sites, refs)
    if len(kept) < min_deployments:
        raise Fatal(f"verify: only {len(kept)} kept deployments")
    o = out_paths(data_root)
    rows = [json.loads(l) for l in o["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    expected = [index_row(site, key, refs[site.slug][key], v, t, c) for site, key, v, t, c in kept]
    if len(rows) != len(expected):
        raise Fatal(f"verify: index has {len(rows)} rows, re-derived {len(expected)}")
    on_disk = sorted(f.name for f in o["samples"].iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in expected):
        raise Fatal("verify: sample file set differs from re-derived deployments")
    total_bytes, counts = 0, []
    for (site, key, values, times, _), exp, got in zip(kept, expected, rows):
        if got != exp:
            diff = {k: (got.get(k), exp.get(k)) for k in set(got) | set(exp) if got.get(k) != exp.get(k)}
            raise Fatal(f"verify: index row {exp['sample_path']} differs: {diff}")
        blob = (data_root / exp["sample_path"]).read_bytes()
        if blob != le_bytes(values):
            raise Fatal(f"verify: {exp['sample_path']} bytes differ from re-derived series")
        dec = array.array("H")
        dec.frombytes(blob)
        if sys.byteorder != "little":
            dec.byteswap()
        if min(dec) < P_MIN or max(dec) > P_MAX or min(dec) == max(dec) or len(set(dec)) < MIN_DISTINCT:
            raise Fatal(f"verify: {exp['sample_path']} out of range or degenerate")
        if len(dec) < MIN_VALUES or exp["min_step_s"] <= 0:
            raise Fatal(f"verify: {exp['sample_path']} too short or non-increasing timestamps")
        total_bytes += len(blob)
        counts.append(len(dec))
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
    log(f"verify ok: {len(rows)} samples, {sum(counts)} values, {total_bytes} bytes, median {med:.0f} values; "
        f"{len(excluded)} GDL3pam deployments excluded by the shared policy "
        f"({dict(collections.Counter(e['reason'].split(':')[0] for e in excluded))})")


# --------------------------------------------------------------------------- selftest

def cmd_selftest() -> None:
    import random
    rng = random.Random(7)
    # parser unit checks
    for good, val in (("954.0", 954), ("1004", 1004), ("635.00", 635), ("0.0", 0), ("32536.0", 32536), ("-2.0", -2), ("-954.0", -954)):
        assert pressure_build(good) == (val, True) and pressure_verify(good.encode()) == (val, True), good
    for frac in ("954.5", "1003.1", "0.25"):
        assert pressure_build(frac) == (None, False) and pressure_verify(frac.encode()) == (None, False), frac
    for bad in ("--2.0", "-", "+954.0", "1e3", "nan", "inf", " 954", "954.", ".5", "0x10", "9 54"):
        for fn, arg in ((pressure_build, bad), (pressure_verify, bad.encode())):
            try:
                fn(arg)
                raise AssertionError(f"bad pressure {bad!r} accepted by {fn.__name__}")
            except ValueError:
                pass
    for ts in ("2014-07-03 00:30:00.000", "2016-02-29 23:45:00.000", "1999-12-31 00:00:00.000"):
        assert ts_s_build(ts) == ts_s_verify(ts.encode()), ts
    for bad in ("2014-07-03 00:30:00.500", "2014-07-03T00:30:00.000", "2014-13-03 00:30:00.000"):
        for fn, arg in ((ts_s_build, bad), (ts_s_verify, bad.encode())):
            try:
                fn(arg)
                raise AssertionError(f"bad ts {bad!r} accepted")
            except ValueError:
                pass
    assert _split_quoted('a,"Sofia, Bulgaria",b,"x""y"') == ["a", "Sofia, Bulgaria", "b", 'x"y']

    def ref_line(tag, ind, model, on, off):
        vals = {h: "" for h in REF_HEADER}
        vals.update({"tag-id": tag, "animal-id": ind, "animal-taxon": TAXON, "deploy-on-date": on,
                     "deploy-off-date": off, "deployment-id": f"{ind}_{tag}", "study-site": "Testville, Nowhere",
                     "tag-manufacturer-name": TAG_MAKER, "tag-model": model, "duty-cycle": "light, 5 min"})
        return ",".join(f'"{vals[h]}"' if "," in vals[h] else vals[h] for h in REF_HEADER)

    def fmt(t):
        return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")

    with tempfile.TemporaryDirectory(prefix="swiftbaro_selftest_") as td:
        root = Path(td)
        sites = []
        expect = {}
        eid = 16923389344
        for s_i, slug in enumerate(("alpha", "beta")):
            site = Site(slug, "x", "x", "x", f"Test {slug} - Long term study", "x", (), (), (), 0, 0)
            sites.append(site)
            p = site_paths(root, slug)
            p["dir"].mkdir(parents=True)
            deps = [(f"1{s_i}AA", f"AM00{s_i}1", TAG_MODEL), (f"1{s_i}AB", f"AM00{s_i}2", TAG_MODEL),
                    (f"1{s_i}AC", f"AM00{s_i}3", "GDL2v2"),      # other model: dropped
                    (f"1{s_i}AD", f"AM00{s_i}4", TAG_MODEL),     # 0.1 hPa values: excluded
                    (f"1{s_i}AE", f"AM00{s_i}5", TAG_MODEL),     # too short: excluded
                    (f"1{s_i}AF", f"AM00{s_i}6", TAG_MODEL),     # constant: excluded
                    (f"1{s_i}AG", f"AM00{s_i}7", TAG_MODEL)]     # no rows: logged
            on, off = "2014-07-03 00:00:00.000", "2015-07-01 00:00:00.000"
            p["ref"].write_text(",".join(REF_HEADER) + "\r\n" + "".join(
                ref_line(t, a, m, on, off) + "\r\n" for t, a, m in deps), encoding="utf-8")
            base = ts_s_build(on)
            lines = []
            for k, (tag, ind, model) in enumerate(deps[:6]):
                n = {0: 3000, 1: 2500, 2: 1500, 3: 1200, 4: 400, 5: 1500}[k]
                tt, pv, kept = base, 950, []
                for j in range(n):
                    tt += 1800 if j < n // 2 else 900          # 30-min then 15-min sampling
                    if j == n // 3:
                        tt += 7 * 86400                        # gap, never filled
                    pv = max(640, min(1030, pv + rng.choice([-9, -3, -1, 0, 0, 0, 1, 3, 9])))
                    v = 960 if k == 5 else pv
                    raw = f"{v}.0" if not (k == 3 and j == 600) else f"{v}.4"
                    lines.append((eid, "true", fmt(tt), raw, tag, ind))
                    kept.append(v)
                    eid += 1
                if k in (0, 1):
                    # duplicate timestamp (higher event-id dropped), invisible, empty, out-of-window, zero, sentinel
                    first_t = base + 1800
                    lines.append((eid, "true", fmt(first_t), f"{kept[0]}.0", tag, ind)); eid += 1
                    lines.append((eid, "false", fmt(base + 60), "955.0", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base + 120), "", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base - 1800), "955.0", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base + 180), "0.0", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base + 240), "32536.0", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base + 300), "-2.0", tag, ind)); eid += 1
                    lines.append((eid, "true", fmt(base + 360), "320.0", tag, ind)); eid += 1
                    expect[(slug, f"{ind}_{tag}")] = array.array("H", kept)
            rng.shuffle(lines)
            with open(p["baro"], "w", encoding="utf-8", newline="") as fh:
                fh.write(",".join(HEADER) + "\r\n")
                for e, vis, ts, v, tag, ind in lines:
                    fh.write(f'{e},{vis},{ts},{v},"{SENSOR}","{TAXON}","{tag}","{ind}","{site.study}"\r\n')
        rows = cmd_build(root, sites, check_counts=False, min_deployments=4)
        assert len(rows) == 4, rows
        for r in rows:
            blob = (root / r["sample_path"]).read_bytes()
            assert blob == le_bytes(expect[(r["site"], r["deployment_id"])]), r["sample_path"]
            assert r["dropped_invisible"] == r["dropped_empty"] == r["dropped_out_of_window"] == 1
            assert r["dropped_implausible"] == 4 and r["dup_same_dropped"] == 1
            assert r["steps_over_1800s"] == 1 and r["steps_900s"] > 0 and r["steps_1800s"] > 0
        st = json.loads(out_paths(root)["stats"].read_text())
        reasons = sorted(e["reason"].split(":")[0] for e in st["realized"]["excluded"])
        assert reasons == sorted(["non_integer_values", "below_1000_values", "degenerate_distinct_values",
                                  "no_barometer_rows"] * 2), reasons
        assert st["per_site"]["alpha"]["other_tag_model_rows"] == {"GDL2v2": 1500}
        verify_all(root, None, sites, check_counts=False, min_deployments=4)
        # tamper detection
        victim = root / rows[0]["sample_path"]
        good = victim.read_bytes()
        b = bytearray(good); b[10] ^= 0x01; victim.write_bytes(bytes(b))
        try:
            verify_all(root, None, sites, check_counts=False, min_deployments=4)
            raise AssertionError("tamper not detected")
        except Fatal:
            pass
        victim.write_bytes(good)
        # unknown deployment must be fatal in both parsers
        p = site_paths(root, "alpha")
        with open(p["baro"], "a", encoding="utf-8", newline="") as fh:
            fh.write(f'1,true,2014-08-01 00:00:00.000,950.0,"{SENSOR}","{TAXON}","ZZ","YY","{sites[0].study}"\r\n')
        for fn in (lambda: cmd_build(root, sites, False, 4), lambda: verify_all(root, None, sites, False, 4)):
            try:
                fn()
                raise AssertionError("unknown deployment accepted")
            except Fatal:
                pass
    log("selftest ok: quoted CRLF CSV, shuffled rows, other-model rows, invisible/empty/out-of-window/zero/-2.0 sentinel/320 hPa transient "
        "drops, duplicate-timestamp policy, 15/30-min steps with an unfilled gap, non-integer/short/constant/"
        "missing deployment exclusions, tamper and unknown-deployment detection")


def cmd_plan() -> None:
    for s in SITES:
        print(s.slug, s.item, s.baro[0], s.baro[1], s.baro[2], s.ref[0], s.ref[1], s.ref[2], s.ref[3],
              s.readme[0], s.readme[1], s.readme[2], s.readme[3])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "check-meta", "check-csv", "selftest", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--site")
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    try:
        if a.cmd == "plan":
            cmd_plan()
        elif a.cmd == "selftest":
            cmd_selftest()
        elif a.cmd == "check-meta":
            cmd_check_meta(a.data_root, a.site)
        elif a.cmd == "check-csv":
            cmd_check_csv(a.data_root, a.site)
        elif a.cmd == "build":
            for s in SITES:
                cmd_check_meta(a.data_root, s.slug)
            cmd_build(a.data_root)
        elif a.cmd == "verify":
            verify_all(a.data_root, tomllib.loads(a.manifest.read_text(encoding="utf-8")))
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
