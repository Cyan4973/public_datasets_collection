#!/usr/bin/env python3
"""Movebank BAS / Biotrack solar-geolocator raw light levels (0..64) -> uint8, one sample per deployment.

One primary series per logger recording interval (max light of each 2-, 5- or 10-minute
block): a deployment goes to the series of its realized modal step (120/300/600 s), which must
equal the reference-declared duty-cycle where one is declared; anything else is dropped.

Three Movebank Data Repository packages (see ../README.md):
  shrike  Pedersen et al. 2020 red-backed shrikes (CC0)        light-levels.csv.zip
  knot    Battley, Lisovski & Conklin 2024 Red Knot NZ (CC BY)  light-levels.csv
  petrel  Descamps et al. 2016 Antarctic petrels (CC0)          light levels.csv.zip

Subcommands
  check-item    --data-root DIR   license, DOI and bitstream identity (item + bundle JSON)
  check-readme  --data-root DIR   license and citation text in each package README
  check-ref     --data-root DIR   reference-data schema and expected tag inventories
  check-light   --data-root DIR   zip member names / sizes and CSV headers of the light tables
  selftest                        synthetic end-to-end test of build + verify
  build         --data-root DIR   emit samples + index
  verify        --data-root DIR   independent re-derivation and checks

Pure standard library. build parses the light tables with the csv module;
verify parses every line with an independent split-based tokenizer and
re-derives the deployment selection, sample bytes and statistics from scratch.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import re
import shutil
import statistics
import sys
import tempfile
import zipfile
from pathlib import Path

DATASET_ID = "movebank_bas_gls_light_level_u8"
# realized modal step (s) -> primary series; any other step is dropped (unsupported_interval)
SERIES_BY_STEP = {
    120: "gls_light_level_2min_u8",
    300: "gls_light_level_5min_u8",
    600: "gls_light_level_10min_u8",
}
SERIES_IDS = list(SERIES_BY_STEP.values())
API = "https://datarepository.movebank.org/server/api/core"

CC0_PHRASE = "licensed by the Creative Commons Zero (CC0 1.0) license"
CCBY_PHRASE = "Creative Commons Attribution (CC-BY) license: https://creativecommons.org/licenses/by/4.0/"

HEADER_STD = [
    "event-id", "visible", "timestamp", "gls:light-level", "sensor-type",
    "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
HEADER_PETREL = [
    "event-id", "visible", "timestamp", "comments", "gls:light-level", "tag-tech-spec",
    "sensor-type", "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]

# Package order is the output order.
PACKAGES = {
    "shrike": {
        "item_uuid": "611b90bd-37ae-47cf-b505-a60981ff8e8c",
        "doi": "doi:10.5441/001/1.4bt7365c",
        "rights": "CC0 1.0 Universal",
        "rights_uri": "http://creativecommons.org/publicdomain/zero/1.0/",
        "license_phrase": CC0_PHRASE,
        "citation_phrase": "10.5441/001/1.4bt7365c",
        "study": "Migration of red-backed shrike populations (data from Pedersen et al. 2020)",
        "taxon": "Lanius collurio",
        "light": ("light.csv.zip", "04563917-7bdf-4880-954e-de7f9457702e",
                  "Migration of red-backed shrike populations (data from Pedersen et al. 2020)-light-levels.csv.zip",
                  41118193, "a3fcf351acc1d28fe32ed93be54f6c56"),
        "member": ("Migration of red-backed shrike populations (data from Pedersen et al. 2020)-light-levels.csv",
                   1076354887),
        "ref": ("reference-data.csv", "efd85ee2-db50-4f5f-80ad-3a15165ad8d7",
                "Migration of red-backed shrike populations (data from Pedersen et al. 2020)-reference-data.csv",
                21992, "c1ebf645dea0acb2ae8f5aa2cbbe33e8",
                "6edcea5ff3141882fc882f70fed5a7019dbf0dae56a47456c58db64e40fc9524"),
        "readme": ("README.txt", "1981e142-b4f9-4130-ac81-5e018d895c26", "README.txt",
                   35029, "666de245fa86230490fdef34998b45ce",
                   "3ac1a25f32886f6636862c50a43d13f4647667cb4d6d9ebf207da6b9bba00109"),
        "header": HEADER_STD,
        # tag-manufacturer-name filter (model None = any model of that maker)
        "maker": ("British Antarctic Survey", None),
        "ref_rows": 48,
        "maker_rows": 32,
    },
    "knot": {
        "item_uuid": "d7e55b39-7f25-4656-8dab-d2b2ce8d8305",
        "doi": "doi:10.5441/001/1.328",
        "rights": "Attribution 4.0 International",
        "rights_uri": "http://creativecommons.org/licenses/by/4.0/",
        "license_phrase": CCBY_PHRASE,
        "citation_phrase": "Battley PF, Lisovski S, Conklin JR. 2024.",
        "study": "Red Knot geolocator tracking New Zealand 2013",
        "taxon": "Calidris canutus",
        "light": ("light.csv", "54d0019a-1236-4690-b5de-259075dc3eb2",
                  "Red Knot geolocator tracking New Zealand 2013-light-levels.csv",
                  78043472, "2dda6c4b04ed7eeaf7fe70efa30e5ebc"),
        "member": None,
        "ref": ("reference-data.csv", "2a6bd466-1962-4395-8b36-ed952f1a0b23",
                "Red Knot geolocator tracking New Zealand 2013-reference-data.csv",
                1851, "423fe9c23efc2975a1c69f9b45aa76ae",
                "64c89be4b566dab346d336be4a4531cbe158fd5311d5813f1fed4d2042904b29"),
        "readme": ("README.txt", "f16ee158-4af8-4c5f-847a-0e11a01f45a3", "README.txt",
                   20484, "8ba3b7605771d8faee2933c2967ceb04",
                   "d55bd6990fd268192ea33b9b8c011d229d2620ca0017e309f88403f7c06b5b0a"),
        "header": HEADER_STD,
        "maker": None,          # no manufacturer in reference data: value-lattice test only
        "ref_rows": 6,
        "maker_rows": 6,
    },
    "petrel": {
        "item_uuid": "cd578716-fe99-4c5d-9974-d6d764d0165b",
        "doi": "doi:10.5441/001/1.q4gn4q56",
        "rights": "CC0 1.0 Universal",
        "rights_uri": "http://creativecommons.org/publicdomain/zero/1.0/",
        "license_phrase": CC0_PHRASE,
        "citation_phrase": "doi:10.5441/001/1.q4gn4q56",
        "study": "At-sea distribution Antarctic Petrel, Antarctica 2012 (data from Descamps et al. 2016)",
        "taxon": "Thalassoica antarctica",
        "light": ("light.csv.zip", "ecc1a898-0844-42c3-906c-095fbc7c8789",
                  "At-sea distribution Antarctic Petrel, Antarctica 2012 (data from Descamps et al. 2016)-light levels.csv.zip",
                  26178684, "d5ec9637be4f17c71b3a9f8034bc9bc1"),
        "member": ("At-sea distribution Antarctic Petrel, Antarctica 2012 (data from Descamps et al. 2016)-light levels.csv",
                   492976157),
        "ref": ("reference-data.csv", "57d3f2ce-d718-4720-b003-b04a3de07371",
                "At-sea distribution Antarctic Petrel, Antarctica 2012 (data from Descamps et al. 2016)-reference-data.csv",
                50157, "f1d03f30c616e5210299ecfdcb17667a",
                "737053fc3b714fe6c26e88732b8f9e80decdad6300b6333e02e6683b215dfff1"),
        "readme": ("README.txt", "8bff2a5b-e9ca-4e87-aca9-f9b86bd76cb4", "README.txt",
                   14126, "8dc9f669b07943a1533fd1f366b66156",
                   "d4a228496e49668d7925c90a8f7f8a53d1f6c58bd85d4848be9b228abc305db4"),
        "header": HEADER_PETREL,
        "maker": ("Biotrack", "MK4083"),
        "ref_rows": 185,
        "maker_rows": 23,
    },
}
PKG_ORDER = ["shrike", "knot", "petrel"]

SENSOR = "solar-geolocator-raw"
LEVEL_MAX = 64                 # BAS / Biotrack MK-series clipped light scale 0..64
MIN_VALUES = 1000              # deployments with fewer emitted values are dropped
MIN_DISTINCT = 16
MAX_MODE_SHARE = 0.9
MAX_BAD_ROW_FRACTION = 0.01
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000
TS_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}")
NUM_RE = re.compile(r"-?\d+(\.\d+)?")
CADENCE_RE = re.compile(r"max light recorded every (\d+) ?min")


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def paths(data_root: Path) -> dict:
    return {
        "dl": data_root / "downloads" / DATASET_ID,
        "samples": data_root / "samples" / DATASET_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def pkg_file(data_root: Path, pkg: str, local: str) -> Path:
    return paths(data_root)["dl"] / pkg / local


# ---------------------------------------------------------------- checks (download.sh)

def cmd_check_item(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        item = json.loads(pkg_file(data_root, pkg, "item.json").read_text(encoding="utf-8"))
        bundles = json.loads(pkg_file(data_root, pkg, "bundles.json").read_text(encoding="utf-8"))
        if item.get("uuid") != P["item_uuid"]:
            die(f"{pkg}: item uuid {item.get('uuid')}")
        md = item.get("metadata", {})
        vals = lambda k: [v.get("value") for v in md.get(k, [])]
        if P["rights"] not in vals("dc.rights"):
            die(f"{pkg}: dc.rights {vals('dc.rights')} lacks {P['rights']!r}")
        if P["rights_uri"] not in vals("dc.rights.uri"):
            die(f"{pkg}: dc.rights.uri {vals('dc.rights.uri')} lacks {P['rights_uri']!r}")
        if P["doi"] not in vals("dc.identifier.doi"):
            die(f"{pkg}: dc.identifier.doi {vals('dc.identifier.doi')} lacks {P['doi']!r}")
        listed = {}
        for b in bundles["_embedded"]["bundles"]:
            if b.get("name") != "ORIGINAL":
                continue
            for s in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
                listed[s["uuid"]] = (s["name"], s["sizeBytes"], s["checkSum"]["value"])
        for key in ("light", "ref", "readme"):
            spec = P[key]
            got = listed.get(spec[1])
            if got != (spec[2], spec[3], spec[4]):
                die(f"{pkg}: bitstream {spec[1]} listed as {got}, expected {(spec[2], spec[3], spec[4])}")
        log(f"check-item ok: {pkg} {P['doi']} rights={P['rights']!r}")


def cmd_check_readme(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        text = pkg_file(data_root, pkg, "README.txt").read_text(encoding="utf-8", errors="replace")
        flat = " ".join(text.split())
        for phrase in (P["license_phrase"], P["citation_phrase"], P["light"][2].replace(".zip", "")):
            if " ".join(phrase.split()) not in flat:
                die(f"{pkg}: README lacks {phrase!r}")
        log(f"check-readme ok: {pkg}")


def read_ref(data_root: Path, pkg: str) -> list[dict]:
    with open(pkg_file(data_root, pkg, "reference-data.csv"), encoding="latin-1", newline="") as fh:
        return list(csv.DictReader(fh))


def ref_tags(rows: list[dict], pkg: str) -> dict:
    """tag-id -> {'maker': str, 'model': str, 'cadence_s': int|None, 'rows': int}"""
    out: dict = {}
    for r in rows:
        tag = r["tag-id"]
        maker = r.get("tag-manufacturer-name", "")
        model = r.get("tag-model", "")
        m = CADENCE_RE.search(r.get("duty-cycle", "") or "")
        cad = int(m.group(1)) * 60 if m else None
        if tag in out:
            o = out[tag]
            if (o["maker"], o["model"], o["cadence_s"]) != (maker, model, cad):
                die(f"{pkg}: tag {tag} has inconsistent reference rows")
            o["rows"] += 1
        else:
            out[tag] = {"maker": maker, "model": model, "cadence_s": cad, "rows": 1}
    return out


def maker_ok(P: dict, info: dict | None) -> bool:
    if P["maker"] is None:
        return info is not None
    if info is None:
        return False
    name, model = P["maker"]
    return info["maker"] == name and (model is None or info["model"] == model)


def cmd_check_ref(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        rows = read_ref(data_root, pkg)
        if len(rows) != P["ref_rows"]:
            die(f"{pkg}: {len(rows)} reference rows, expected {P['ref_rows']}")
        need = {"tag-id", "animal-id", "deploy-on-date", "deploy-off-date"}
        if P["maker"] is not None:
            need |= {"tag-manufacturer-name", "tag-model"}
        if not need <= set(rows[0]):
            die(f"{pkg}: reference header lacks {need - set(rows[0])}")
        tags = ref_tags(rows, pkg)
        n_maker_rows = sum(t["rows"] for t in tags.values() if maker_ok(P, t))
        if n_maker_rows != P["maker_rows"]:
            die(f"{pkg}: {n_maker_rows} reference rows of the kept maker, expected {P['maker_rows']}")
        cads = collections.Counter(t["cadence_s"] for t in tags.values() if maker_ok(P, t))
        log(f"check-ref ok: {pkg} rows={len(rows)} kept-maker rows={n_maker_rows} "
            f"tags={sum(1 for t in tags.values() if maker_ok(P, t))} declared cadences={dict(cads)}")


def open_light_text(data_root: Path, pkg: str):
    """Text stream (latin-1, newline='') of the light table, streaming from the zip if zipped."""
    P = PACKAGES[pkg]
    f = pkg_file(data_root, pkg, P["light"][0])
    if P["member"] is None:
        return open(f, encoding="latin-1", newline=""), None
    zf = zipfile.ZipFile(f)
    info = zf.getinfo(P["member"][0])
    return io.TextIOWrapper(zf.open(info), encoding="latin-1", newline=""), zf


def cmd_check_light(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        f = pkg_file(data_root, pkg, P["light"][0])
        if P["member"] is not None:
            with zipfile.ZipFile(f) as zf:
                csvs = [i for i in zf.infolist() if not i.filename.startswith("__MACOSX/") and not i.is_dir()]
                if [i.filename for i in csvs] != [P["member"][0]]:
                    die(f"{pkg}: zip members {[i.filename for i in csvs]}")
                if csvs[0].file_size != P["member"][1]:
                    die(f"{pkg}: member size {csvs[0].file_size} != {P['member'][1]}")
        fh, zf = open_light_text(data_root, pkg)
        try:
            header = fh.readline().rstrip("\r\n").split(",")
            first = next(csv.reader([fh.readline()]))
        finally:
            fh.close()
            if zf:
                zf.close()
        if header != P["header"]:
            die(f"{pkg}: light header {header}")
        row = dict(zip(header, first))
        if row.get("sensor-type") != SENSOR or row.get("study-name") != P["study"]:
            die(f"{pkg}: unexpected first row {first}")
        log(f"check-light ok: {pkg} header={len(header)} cols first-row tag={row['tag-local-identifier']}")


# ---------------------------------------------------------------- build (csv module)

_DAY_CACHE: dict = {}


def _days_from_civil(y: int, m: int, d: int) -> int:
    y -= m <= 2
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def ts_ms_build(s: str) -> int:
    day = _DAY_CACHE.get(s[:10])
    if day is None:
        day = _days_from_civil(int(s[0:4]), int(s[5:7]), int(s[8:10])) * 86_400_000
        _DAY_CACHE[s[:10]] = day
    return day + int(s[11:13]) * 3_600_000 + int(s[14:16]) * 60_000 + int(s[17:19]) * 1000 + int(s[20:23])


class Group:
    __slots__ = ("ts", "eid", "val", "fail", "rows", "empty", "invisible")

    def __init__(self) -> None:
        self.ts = array.array("q")
        self.eid = array.array("q")
        self.val = bytearray()
        self.fail = None
        self.rows = 0
        self.empty = 0
        self.invisible = 0


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


def sample_stats(vals: bytes | bytearray, ts: list[int]) -> dict:
    n = len(vals)
    cnt = collections.Counter(vals)
    mode_v, mode_n = cnt.most_common(1)[0]
    steps = collections.Counter(round((b - a) / 1000) for a, b in zip(ts, ts[1:]))
    modal = steps.most_common(1)[0][0] if steps else 0
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct_values": len(cnt),
        "mode_value": mode_v,
        "mode_share": round(mode_n / n, 6),
        "share_0": round(cnt.get(0, 0) / n, 6),
        "share_64": round(cnt.get(LEVEL_MAX, 0) / n, 6),
        "share_ramp_1_63": round((n - cnt.get(0, 0) - cnt.get(LEVEL_MAX, 0)) / n, 6),
        "modal_step_s": modal,
        "non_modal_steps": sum(v for k, v in steps.items() if k != modal),
        "duplicate_timestamps": steps.get(0, 0),
        "max_gap_s": max(steps) if steps else 0,
    }


def drop_reason(g_fail, vals, n_min=MIN_VALUES) -> str | None:
    if g_fail:
        return g_fail
    n = len(vals)
    if n < n_min:
        return "under_min_values"
    cnt = collections.Counter(vals)
    if cnt.get(LEVEL_MAX, 0) == 0:
        return "no_saturation_64"
    if cnt.most_common(1)[0][1] / n > MAX_MODE_SHARE:
        return "mode_dominant"
    if len(cnt) < MIN_DISTINCT:
        return "few_distinct_values"
    return None


def ingest_build(data_root: Path, pkg: str) -> tuple[dict, dict]:
    P = PACKAGES[pkg]
    tags = ref_tags(read_ref(data_root, pkg), pkg)
    groups: dict = {}
    c = collections.Counter()
    fh, zf = open_light_text(data_root, pkg)
    try:
        rd = csv.reader(fh)
        header = next(rd)
        if header != P["header"]:
            die(f"{pkg}: header {header}")
        H = {h: i for i, h in enumerate(header)}
        iE, iV, iT, iL, iS = H["event-id"], H["visible"], H["timestamp"], H["gls:light-level"], H["sensor-type"]
        iG, iI, iN = H["tag-local-identifier"], H["individual-local-identifier"], H["study-name"]
        ncol = len(header)
        study = P["study"]
        for row in rd:
            c["rows"] += 1
            if len(row) != ncol or row[iN] != study or not row[iE].isdigit() or not TS_RE.fullmatch(row[iT]) \
                    or not row[iG] or not row[iI]:
                c["bad_structure"] += 1
                continue
            if row[iS] != SENSOR:
                c["other_sensor"] += 1
                continue
            tag = row[iG]
            if not maker_ok(P, tags.get(tag)):
                c["rows_other_maker_or_unknown_tag"] += 1
                continue
            key = (tag, row[iI])
            g = groups.get(key)
            if g is None:
                g = groups[key] = Group()
            g.rows += 1
            vis = row[iV]
            if vis == "false":
                g.invisible += 1
                c["invisible"] += 1
                continue
            if vis != "true":
                c["bad_structure"] += 1
                continue
            s = row[iL]
            if s == "":
                g.empty += 1
                c["empty_value"] += 1
                continue
            if not NUM_RE.fullmatch(s):
                c["bad_structure"] += 1
                continue
            if g.fail:
                continue
            v = float(s)
            if v != int(v) or v < 0 or v > LEVEL_MAX:
                g.fail = f"off_lattice(first={s})"
                g.ts = array.array("q"); g.eid = array.array("q"); g.val = bytearray()
                continue
            g.ts.append(ts_ms_build(row[iT]))
            g.eid.append(int(row[iE]))
            g.val.append(int(v))
    finally:
        fh.close()
        if zf:
            zf.close()
    if c["rows"] == 0 or c["bad_structure"] > MAX_BAD_ROW_FRACTION * c["rows"]:
        die(f"{pkg}: {c['bad_structure']} malformed rows of {c['rows']}")
    return groups, {"counts": dict(c), "tags": tags}


def cmd_build(data_root: Path, recipe_dir: Path | None = None, n_min: int = MIN_VALUES) -> None:
    p = paths(data_root)
    if p["samples"].exists():
        shutil.rmtree(p["samples"])
    p["samples"].mkdir(parents=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    index_rows, stats = [], {"packages": {}}
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        groups, info = ingest_build(data_root, pkg)
        pstat = {"counts": info["counts"], "kept": [], "dropped": []}
        for key in sorted(groups):
            g = groups[key]
            tag, ind = key
            n = len(g.val)
            order = list(range(n))
            if any(g.ts[i] > g.ts[i + 1] or (g.ts[i] == g.ts[i + 1] and g.eid[i] > g.eid[i + 1])
                   for i in range(n - 1)):
                order.sort(key=lambda i: (g.ts[i], g.eid[i]))
            vals = bytes(g.val[i] for i in order)
            ts = [g.ts[i] for i in order]
            eids = [g.eid[i] for i in order]
            if len(set(eids)) != n:
                die(f"{pkg}: repeated event-id in deployment {key}")
            reason = drop_reason(g.fail, vals, n_min)
            ent = {"tag": tag, "individual": ind, "rows": g.rows, "values": n,
                   "invisible": g.invisible, "empty": g.empty}
            if reason:
                ent["reason"] = reason
                if n:
                    cnt = collections.Counter(vals)
                    ent["mode_share"] = round(cnt.most_common(1)[0][1] / n, 4)
                pstat["dropped"].append(ent)
                log(f"drop {pkg} tag={tag} ind={ind} values={n} reason={reason}")
                continue
            st = sample_stats(vals, ts)
            tinfo = info["tags"][tag]
            step = st["modal_step_s"]
            if step not in SERIES_BY_STEP:
                reason = "unsupported_interval"
            elif tinfo["cadence_s"] is not None and tinfo["cadence_s"] != step:
                reason = "interval_mismatch"
            if reason:
                ent.update(reason=reason, modal_step_s=step, declared_cadence_s=tinfo["cadence_s"])
                pstat["dropped"].append(ent)
                log(f"drop {pkg} tag={tag} ind={ind} values={n} reason={reason} "
                    f"modal_step={step}s declared={tinfo['cadence_s']}")
                continue
            series = SERIES_BY_STEP[step]
            name = f"{pkg}__{safe_name(tag)}__{safe_name(ind)}.bin"
            out = p["samples"] / series / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(vals)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": series,
                "recording_interval_s": step,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": n,
                "value_count": n,
                "package": pkg,
                "source_doi": P["doi"],
                "tag_local_identifier": tag,
                "individual_local_identifier": ind,
                "tag_manufacturer": tinfo["maker"] or None,
                "tag_model": tinfo["model"] or None,
                "declared_cadence_s": tinfo["cadence_s"],
                "first_timestamp": dt.datetime.fromtimestamp(ts[0] / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "last_timestamp": dt.datetime.fromtimestamp(ts[-1] / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "invisible_rows_dropped": g.invisible,
                "empty_rows_dropped": g.empty,
                "sha256": hashlib.sha256(vals).hexdigest(),
            }
            row.update({k: v for k, v in st.items() if k != "value_count"})
            index_rows.append(row)
            pstat["kept"].append({**ent, "series_id": series, "modal_step_s": st["modal_step_s"],
                                  "mode_share": st["mode_share"],
                                  "share_0": st["share_0"], "share_64": st["share_64"]})
            log(f"keep {pkg} tag={tag} ind={ind} series={series} values={n} step={st['modal_step_s']}s "
                f"declared={tinfo['cadence_s']} share0={st['share_0']:.3f} share64={st['share_64']:.3f} "
                f"ramp={st['share_ramp_1_63']:.3f} gaps={st['non_modal_steps']} dupts={st['duplicate_timestamps']}")
        stats["packages"][pkg] = pstat
        log(f"package {pkg}: counts={info['counts']} kept={len(pstat['kept'])} dropped={len(pstat['dropped'])}")
    if not index_rows:
        die("no deployments kept")
    with open(p["index"], "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in index_rows]
    allc = collections.Counter()
    for r in index_rows:
        allc.update((data_root / r["sample_path"]).read_bytes())
    tot = sum(sizes)
    stats["summary"] = {
        "samples": len(index_rows), "total_values": tot, "total_bytes": tot,
        "median_values": statistics.median(sizes), "min_values": min(sizes), "max_values": max(sizes),
        "share_0": round(allc.get(0, 0) / tot, 4), "share_64": round(allc.get(64, 0) / tot, 4),
        "per_package_samples": {k: len(v["kept"]) for k, v in stats["packages"].items()},
        "cadence_samples": dict(collections.Counter(str(r["modal_step_s"]) for r in index_rows)),
        "per_series": {},
    }
    for sid in SERIES_IDS:
        rs = [r for r in index_rows if r["series_id"] == sid]
        if not rs:
            continue
        sz = [r["value_count"] for r in rs]
        sc = collections.Counter()
        for r in rs:
            sc.update((data_root / r["sample_path"]).read_bytes())
        stats["summary"]["per_series"][sid] = {
            "samples": len(rs), "total_values": sum(sz), "median_values": statistics.median(sz),
            "min_values": min(sz), "max_values": max(sz),
            "per_package_samples": dict(collections.Counter(r["package"] for r in rs)),
            "share_0": round(sc.get(0, 0) / sum(sz), 4), "share_64": round(sc.get(64, 0) / sum(sz), 4),
            "max_mode_share": max(r["mode_share"] for r in rs),
        }
    p["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    log(f"build summary: {json.dumps(stats['summary'], sort_keys=True)}")


# ---------------------------------------------------------------- verify (independent parser)

EPOCH = dt.datetime(1970, 1, 1)
MS = dt.timedelta(milliseconds=1)


def split_fields(line: str) -> list[str]:
    parts = line.split(",")
    out, buf = [], None
    for part in parts:
        if buf is None:
            if part.startswith('"') and (len(part) < 2 or not part.endswith('"')):
                buf = part
            else:
                out.append(part)
        else:
            buf += "," + part
            if part.endswith('"'):
                out.append(buf)
                buf = None
    if buf is not None:
        raise ValueError("unterminated quote")
    return [f[1:-1] if len(f) >= 2 and f[0] == '"' and f[-1] == '"' else f for f in out]


def verify_reference(data_root: Path, pkg: str) -> dict:
    """Set of tag-ids whose reference rows name the kept maker/model (any tag for the knot package)."""
    P = PACKAGES[pkg]
    text = pkg_file(data_root, pkg, "reference-data.csv").read_text(encoding="latin-1")
    rows = list(csv.reader(io.StringIO(text)))
    head = rows[0]
    out = {}
    for r in rows[1:]:
        if not r:
            continue
        d = dict(zip(head, r))
        duty = d.get("duty-cycle", "") or ""
        cad = None
        if "max light recorded every" in duty:
            cad = 60 * int(duty.split("max light recorded every", 1)[1].strip().split("min")[0].strip())
        out.setdefault(d["tag-id"], set()).add((d.get("tag-manufacturer-name", ""), d.get("tag-model", ""), cad))
    keep, declared = set(), {}
    for tag, makers in out.items():
        if len(makers) != 1:
            die(f"verify {pkg}: tag {tag} with several makers or cadences")
        mk, md, cad = next(iter(makers))
        if P["maker"] is None or (mk == P["maker"][0] and (P["maker"][1] is None or md == P["maker"][1])):
            keep.add(tag)
            declared[tag] = cad
    return {"keep": keep, "declared": declared}


def verify_ingest(data_root: Path, pkg: str) -> dict:
    P = PACKAGES[pkg]
    ref = verify_reference(data_root, pkg)
    keep_tags = ref["keep"]
    f = pkg_file(data_root, pkg, P["light"][0])
    if P["member"] is None:
        fh = open(f, "rb")
        zf = None
    else:
        zf = zipfile.ZipFile(f)
        fh = zf.open(P["member"][0])
    recs: dict = collections.defaultdict(list)
    failed: set = set()
    rows = bad = 0
    try:
        header = fh.readline().decode("latin-1").rstrip("\r\n").split(",")
        if header != P["header"]:
            die(f"verify {pkg}: header")
        col = header.index
        iE, iV, iT, iL, iS = col("event-id"), col("visible"), col("timestamp"), col("gls:light-level"), col("sensor-type")
        iG, iI, iN = col("tag-local-identifier"), col("individual-local-identifier"), col("study-name")
        for raw in fh:
            line = raw.decode("latin-1").rstrip("\r\n")
            if not line:
                continue
            rows += 1
            try:
                fl = split_fields(line)
            except ValueError:
                bad += 1
                continue
            if len(fl) != len(header) or fl[iN] != P["study"]:
                bad += 1
                continue
            tag, ind = fl[iG], fl[iI]
            try:
                eid = int(fl[iE])
                t = dt.datetime.fromisoformat(fl[iT])
            except ValueError:
                bad += 1
                continue
            if not tag or not ind or fl[iV] not in ("true", "false") or len(fl[iT]) != 23:
                bad += 1
                continue
            if fl[iS] != SENSOR or tag not in keep_tags or fl[iV] == "false" or fl[iL] == "":
                continue
            try:
                v = float(fl[iL])
            except ValueError:
                bad += 1
                continue
            key = (tag, ind)
            if key in failed:
                continue
            if not (0 <= v <= LEVEL_MAX) or v % 1 != 0:
                failed.add(key)
                recs.pop(key, None)
                continue
            if not 0 <= eid < (1 << 40):
                die(f"verify {pkg}: event-id {eid} outside the packing range")
            # one packed int per record: sorts by (timestamp ms, event-id); low byte = value
            recs[key].append(((t - EPOCH) // MS) << 48 | eid << 8 | int(v))
    finally:
        fh.close()
        if zf:
            zf.close()
    if rows == 0 or bad > MAX_BAD_ROW_FRACTION * rows:
        die(f"verify {pkg}: {bad} malformed rows of {rows}")
    return {"recs": recs, "failed": failed, "rows": rows, "bad": bad, "declared": ref["declared"]}


def cmd_verify(data_root: Path, recipe_dir: Path | None, n_min: int = MIN_VALUES,
               floor_values: int = FLOOR_VALUES) -> None:
    p = paths(data_root)
    index = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        die("duplicate sample_path in index")
    expected_paths = set()
    expected_by_series = {sid: set() for sid in SERIES_IDS}
    interval_drops: list = []
    errors = []
    for pkg in PKG_ORDER:
        res = verify_ingest(data_root, pkg)
        kept = 0
        for key in sorted(res["recs"]):
            recs = sorted(res["recs"][key])
            vals = bytes(r & 0xFF for r in recs)
            if len({(r >> 8) & ((1 << 40) - 1) for r in recs}) != len(recs):
                die(f"verify {pkg}: repeated event-id in {key}")
            n = len(vals)
            cnt = collections.Counter(vals)
            if n < n_min or cnt.get(64, 0) == 0 or len(cnt) < MIN_DISTINCT or max(cnt.values()) > MAX_MODE_SHARE * n:
                continue
            ts = [r >> 48 for r in recs]
            steps = collections.Counter(round((b - a) / 1000) for a, b in zip(ts, ts[1:]))
            modal = steps.most_common(1)[0][0] if steps else 0
            declared = res["declared"].get(key[0])
            if modal not in SERIES_BY_STEP or (declared is not None and declared != modal):
                interval_drops.append((pkg, key, modal, declared))
                continue
            sid = SERIES_BY_STEP[modal]
            kept += 1
            rel = f"samples/{DATASET_ID}/{sid}/{pkg}__{safe_name(key[0])}__{safe_name(key[1])}.bin"
            expected_paths.add(rel)
            expected_by_series[sid].add(rel)
            row = by_path.get(rel)
            if row is None:
                errors.append(f"missing index row {rel}")
                continue
            fp = data_root / rel
            if not fp.is_file() or fp.read_bytes() != vals:
                errors.append(f"sample bytes differ {rel}")
                continue
            want = {
                "dataset_id": DATASET_ID, "series_id": sid, "recording_interval_s": modal,
                "declared_cadence_s": declared, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                "package": pkg, "tag_local_identifier": key[0], "individual_local_identifier": key[1],
                "min": min(vals), "max": max(vals), "distinct_values": len(cnt),
                "share_0": round(cnt.get(0, 0) / n, 6), "share_64": round(cnt.get(64, 0) / n, 6),
                "mode_share": round(max(cnt.values()) / n, 6),
                "modal_step_s": modal,
                "duplicate_timestamps": steps.get(0, 0),
                "sha256": hashlib.sha256(vals).hexdigest(),
            }
            for k, v in want.items():
                if row.get(k) != v:
                    errors.append(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        log(f"verify {pkg}: rows={res['rows']} malformed={res['bad']} off-lattice deployments={len(res['failed'])} kept={kept}")
    for pkg, key, modal, declared in interval_drops:
        log(f"verify interval drop {pkg} {key}: modal_step={modal}s declared={declared}")
    extra = set(by_path) - expected_paths
    if extra:
        errors.append(f"index rows not re-derived: {sorted(extra)[:5]}")
    root = p["samples"]
    stray = sorted(str(f.relative_to(data_root)) for f in root.iterdir()
                   if not (f.is_dir() and f.name in SERIES_BY_STEP.values()))
    if stray:
        errors.append(f"unexpected entries in {root}: {stray[:5]}")
    for sid in SERIES_IDS:
        d = root / sid
        on_disk = {str(f.relative_to(data_root)) for f in d.glob("*")} if d.is_dir() else set()
        if on_disk != expected_by_series[sid]:
            errors.append(f"series {sid} directory mismatch: extra={sorted(on_disk - expected_by_series[sid])[:5]} "
                          f"missing={sorted(expected_by_series[sid] - on_disk)[:5]}")
    if errors:
        for e in errors[:30]:
            log("ERROR " + e)
        die(f"{len(errors)} verification errors")
    for r in index:
        b = (data_root / r["sample_path"]).read_bytes()
        if len(set(b)) < 2 or max(b) > LEVEL_MAX:
            die(f"degenerate or out-of-range sample {r['sample_path']}")
    realized = {}
    for sid in SERIES_IDS:
        sizes = [r["value_count"] for r in index if r["series_id"] == sid]
        if not sizes:
            continue
        tot = sum(sizes)
        med = statistics.median(sizes)
        # floors per series: >= 10,000 values or >= 100 KB, and median >= 1,000 values
        if (tot < floor_values and tot < 100_000) or med < FLOOR_MEDIAN:
            die(f"series {sid} below floor: total={tot} median={med}")
        realized[sid] = (len(sizes), tot)
        log(f"verify series {sid}: samples={len(sizes)} total_values={tot} median={med} "
            f"min={min(sizes)} max={max(sizes)}")
    if not realized:
        die("no samples")
    if recipe_dir is not None:
        import tomllib
        man = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
        mser = {s["id"]: s for s in man["series"]}
        if set(mser) != set(SERIES_IDS):
            die(f"manifest series {sorted(mser)} != {sorted(SERIES_IDS)}")
        for sid in SERIES_IDS:
            s = mser[sid]
            got = realized.get(sid, (0, 0))
            if (s["sample_count"], s["total_size_bytes"]) != got:
                die(f"manifest {sid} sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                    f"!= realized {got[0]}/{got[1]}")
            if s.get("output_path") != f"samples/{DATASET_ID}/{sid}/" or s.get("role") != "primary":
                die(f"manifest {sid}: output_path/role")
            if got[0] == 0:
                die(f"series {sid} is empty")
    sizes = [r["value_count"] for r in index]
    log(f"verify ok: samples={len(index)} total_values={sum(sizes)} median={statistics.median(sizes)} "
        f"min={min(sizes)} max={max(sizes)} per_series={realized}")


# ---------------------------------------------------------------- selftest

def _synthetic_day(n_days: int, step_min: int, seed: int, night0: int = 0, cap: int = 64) -> list[int]:
    """Day/night light curve with twilight ramps and some shading, on the 0..64 lattice."""
    out = []
    per_day = 1440 // step_min
    x = seed
    for d in range(n_days):
        for k in range(per_day):
            minute = k * step_min
            x = (x * 1103515245 + 12345) & 0x7FFFFFFF
            if 360 <= minute < 1080:
                v = cap if x % 7 else (x >> 8) % cap
            elif 300 <= minute < 360:
                v = (minute - 300) * cap // 60
            elif 1080 <= minute < 1140:
                v = (1140 - minute) * cap // 60
            else:
                v = night0
            out.append(min(cap, max(0, v)))
    return out


def _write_pkg(root: Path, pkg: str, deployments: list[dict], ref_rows: list[dict]) -> None:
    P = PACKAGES[pkg]
    d = paths(root)["dl"] / pkg
    d.mkdir(parents=True, exist_ok=True)
    head = P["header"]
    lines = [",".join(head)]
    eid = 1000
    body = []
    for dep in deployments:
        t0 = dt.datetime(2013, 1, 1, 0, 0, 7)
        for k, v in enumerate(dep["values"]):
            eid += 1
            t = t0 + dt.timedelta(minutes=dep["step"] * k)
            if dep.get("dup_at") == k:
                t = t0 + dt.timedelta(minutes=dep["step"] * (k - 1))
            vis = "false" if dep.get("invisible_at") == k else "true"
            sval = "" if dep.get("empty_at") == k else (v if isinstance(v, str) else f"{v}.0")
            rec = {"event-id": str(eid), "visible": vis, "timestamp": t.strftime("%Y-%m-%d %H:%M:%S.000"),
                   "comments": '"ok"', "gls:light-level": sval, "tag-tech-spec": '"41271.000012"',
                   "sensor-type": f'"{SENSOR}"', "individual-taxon-canonical-name": f'"{P["taxon"]}"',
                   "tag-local-identifier": f'"{dep["tag"]}"', "individual-local-identifier": f'"{dep["ind"]}"',
                   "study-name": f'"{P["study"]}"'}
            body.append(",".join(rec[h] for h in head))
    # shuffle deterministically to exercise sorting
    body = body[::2] + body[1::2][::-1]
    body.append("garbage,line")  # one malformed row (below 1%)
    text = "\r\n".join(lines + body) + "\r\n"
    if P["member"] is None:
        (d / P["light"][0]).write_text(text, encoding="latin-1", newline="")
    else:
        with zipfile.ZipFile(d / P["light"][0], "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(P["member"][0], text.encode("latin-1"))
            zf.writestr("__MACOSX/._x", b"junk")
    cols = ["tag-id", "animal-id", "deploy-on-date", "deploy-off-date", "tag-manufacturer-name", "tag-model", "duty-cycle"]
    with open(d / "reference-data.csv", "w", encoding="latin-1", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in ref_rows:
            w.writerow([r.get(c, "") for c in cols])


def cmd_selftest() -> None:
    import contextlib
    tmp = Path(tempfile.mkdtemp(prefix="gls_selftest_", dir="/tmp"))
    try:
        good = _synthetic_day(5, 5, 1)                       # 1440 values
        knot_good = _synthetic_day(5, 5, 7)
        good10 = _synthetic_day(10, 10, 11)                  # 1440 values at 10 min
        good3 = _synthetic_day(3, 3, 13)                     # 1440 values at 3 min
        bas = {"tag-manufacturer-name": "British Antarctic Survey", "tag-model": "BAS mk10",
               "duty-cycle": "light sampled each min with max light recorded every 5 min"}
        _write_pkg(tmp, "shrike", [
            {"tag": "A1", "ind": "A1", "step": 5, "values": good, "invisible_at": 10, "empty_at": 20, "dup_at": 30},
            {"tag": "A2", "ind": "A2", "step": 5, "values": [64] * 1500},                       # mode_dominant
            {"tag": "A3", "ind": "A3", "step": 5, "values": good[:1000] + [65] + good[:400]},   # off lattice
            {"tag": "A4", "ind": "A4", "step": 5, "values": good[:500]},                        # under min
            {"tag": "M1", "ind": "M1", "step": 5, "values": [f"{1.136 * (i % 50):.3f}" for i in range(1500)]},
            {"tag": "A5", "ind": "A5", "step": 10, "values": [v // 2 + 1 for v in good]},     # no 64: dropped
            {"tag": "A6", "ind": "A6", "step": 10, "values": good10},                           # 10-min series
            {"tag": "A7", "ind": "A7", "step": 3, "values": good3},                             # 3 min: unsupported
            {"tag": "A8", "ind": "A8", "step": 5, "values": good},                              # declared 10: mismatch
        ], [{"tag-id": t, **bas} for t in ("A1", "A2", "A3", "A4", "A5")]
           + [{"tag-id": "A6", **bas, "duty-cycle": "light sampled each min with max light recorded every 10 min"},
              {"tag-id": "A7", **bas, "duty-cycle": "light sampled each min with max light recorded every 3 min"},
              {"tag-id": "A8", **bas, "duty-cycle": "light sampled each min with max light recorded every 10 min"}]
           + [{"tag-id": "M1", "tag-manufacturer-name": "Migrate Technology", "tag-model": "Intigeo P65"}])
        _write_pkg(tmp, "knot", [
            {"tag": "K1", "ind": "KA", "step": 5, "values": knot_good},
            {"tag": "K2", "ind": "KB", "step": 5, "values": [f"{v}.5" for v in knot_good]},   # off lattice
        ], [{"tag-id": "K1"}, {"tag-id": "K2"}])
        _write_pkg(tmp, "petrel", [
            {"tag": "P1", "ind": "P1", "step": 5, "values": _synthetic_day(5, 5, 3, night0=2)},
            {"tag": "L1", "ind": "L1", "step": 5, "values": _synthetic_day(5, 5, 4)},          # Lotek: other maker
        ], [{"tag-id": "P1", "tag-manufacturer-name": "Biotrack", "tag-model": "MK4083"},
            {"tag-id": "L1", "tag-manufacturer-name": "Lotek", "tag-model": "LAT2500"}])
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_build(tmp)
            cmd_verify(tmp, None, floor_values=1000)
        idx = [json.loads(l) for l in paths(tmp)["index"].read_text().splitlines()]
        names = sorted((r["series_id"], Path(r["sample_path"]).parent.name, Path(r["sample_path"]).name) for r in idx)
        assert names == [("gls_light_level_10min_u8", "gls_light_level_10min_u8", "shrike__A6__A6.bin"),
                         ("gls_light_level_5min_u8", "gls_light_level_5min_u8", "knot__K1__KA.bin"),
                         ("gls_light_level_5min_u8", "gls_light_level_5min_u8", "petrel__P1__P1.bin"),
                         ("gls_light_level_5min_u8", "gls_light_level_5min_u8", "shrike__A1__A1.bin")], names
        a6 = [r for r in idx if r["tag_local_identifier"] == "A6"][0]
        assert a6["recording_interval_s"] == 600 and a6["declared_cadence_s"] == 600, a6
        assert (tmp / a6["sample_path"]).read_bytes() == bytes(good10), "A6 bytes"
        a1 = [r for r in idx if r["tag_local_identifier"] == "A1"][0]
        assert a1["value_count"] == 1438 and a1["invisible_rows_dropped"] == 1 and a1["empty_rows_dropped"] == 1, a1
        assert a1["duplicate_timestamps"] == 1 and a1["modal_step_s"] == 300 and a1["declared_cadence_s"] == 300, a1
        sb = (tmp / a1["sample_path"]).read_bytes()
        exp = bytes(v for k, v in enumerate(good) if k not in (10, 20))
        # dup_at=30 moves record 30 onto record 29's timestamp; it sorts after 29 by event-id
        assert sb == exp, "A1 bytes"
        stats = json.loads(paths(tmp)["stats"].read_text())
        reasons = {d["tag"]: d["reason"].split("(")[0] for d in stats["packages"]["shrike"]["dropped"]}
        assert reasons == {"A2": "mode_dominant", "A3": "off_lattice", "A4": "under_min_values",
                           "A5": "no_saturation_64", "A7": "unsupported_interval",
                           "A8": "interval_mismatch"}, reasons
        assert not (paths(tmp)["samples"] / "gls_light_level_2min_u8").exists()
        assert stats["packages"]["shrike"]["counts"]["rows_other_maker_or_unknown_tag"] == 1500
        # corruption must be detected
        f = tmp / a1["sample_path"]
        f.write_bytes(bytes([sb[0] ^ 1]) + sb[1:])
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_verify(tmp, None, floor_values=1000)
        except SystemExit:
            pass
        else:
            raise AssertionError("verify accepted a corrupted sample")
        f.write_bytes(sb)
        # a sample moved into the wrong interval series must be detected
        moved = paths(tmp)["samples"] / "gls_light_level_10min_u8" / f.name
        f.rename(moved)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_verify(tmp, None, floor_values=1000)
        except SystemExit:
            pass
        else:
            raise AssertionError("verify accepted a sample in the wrong series directory")
        moved.rename(f)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_verify(tmp, None, floor_values=1000)
        ip = paths(tmp)["index"]
        orig = ip.read_text()
        ip.write_text(orig.replace('"share_64": ', '"share_64": 0.5, "x": ', 1))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_verify(tmp, None, floor_values=1000)
        except SystemExit:
            pass
        else:
            raise AssertionError("verify accepted a tampered index")
        assert split_fields('1,"a,b",c,"d"') == ["1", "a,b", "c", "d"]
        log("selftest ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check-item", "check-readme", "check-ref", "check-light", "selftest", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    a = ap.parse_args()
    recipe_dir = Path(__file__).resolve().parent.parent
    if a.cmd == "selftest":
        return cmd_selftest()
    if a.data_root is None:
        die("--data-root required")
    {
        "check-item": cmd_check_item, "check-readme": cmd_check_readme, "check-ref": cmd_check_ref,
        "check-light": cmd_check_light, "build": cmd_build,
    }.get(a.cmd, lambda d: cmd_verify(d, recipe_dir))(a.data_root)


if __name__ == "__main__":
    main()
