#!/usr/bin/env python3
"""Movebank Migrate Technology Intigeo solar-geolocator raw light levels (lux, 3 decimals)
-> exact integer milli-lux, uint32 little-endian, one sample per deployment.

Four CC0 Movebank Data Repository packages (see ../README.md):
  elaenia   Bravo et al. 2017 white-crested elaenias      Intigeo-P55B1-7   light-levels.csv
  capehorn  Jara et al. 2024 Cape Horn elaenias           Intigeo P55B1-7   <study>.csv
  rail      Lislevand et al. 2020 water rails, Norway     Intigeo-C65       light-levels.csv
  jaeger    Seyer et al. long-tailed jaegers, Arctic CA   Intigeo C65       light-levels.csv.zip

Subcommands
  check-meta   --data-root DIR   item JSON (license, DOI) + bundle JSON (bitstream identity),
                                 README license text, reference-data schema and tag models
  check-light  --data-root DIR   zip members, CSV headers and the first rows of every light table
  selftest                       synthetic end-to-end test of build + verify (incl. tampering)
  build        --data-root DIR   emit samples + index + ingest stats
  verify       --data-root DIR   independent re-derivation and checks

Pure standard library. build parses the light tables with the csv module and converts the
decimal text with integer string arithmetic; verify uses a split-based tokenizer, Decimal
arithmetic and datetime parsing, and re-derives selection, bytes and statistics from scratch.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import decimal
import hashlib
import io
import json
import re
import shutil
import statistics
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "movebank_migrate_intigeo_gls_light_lux_milli_u32"
SERIES_ID = "intigeo_gls_light_lux_milli_5min_u32"
SENSOR = "solar-geolocator-raw"
STEP_S = 300                    # every reference declares / every probe showed max light per 5 min
MIN_VALUES = 1000
MIN_DISTINCT = 16
MAX_MODE_SHARE = 0.80           # a deployment with one value >= 80% is dropped (fill_dominated)
FULL_RANGE_MIN = 9303603        # must reach >= 9,303.603 lux (k = 8193): full-range light mode
MAX_BAD_ROW_FRACTION = 0.01
MIN_SAMPLES = 20
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000
CC0_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
CC0_PHRASE = "licensed by the Creative Commons Zero (CC0 1.0) license"

# Intigeo published light levels (milli-lux). Every value is round(B * k) with
# B = 1135.5551163601056 milli-lux and k in the two-gain-range mini-float code set KSET below
# (low gain: k = 1..65 step 1, ..129 step 2, ..257 step 4, ..513 step 8; high gain (32x):
# ..1025 step 32, ..2049 step 64, ..4097 step 128, ..8193 step 256, ..16385 step 1024,
# ..32769 step 2048, ..61441 step 4096; clip k = 65535 = 74,418.605 lux). Pinned from
# byte-range probes of all four packages (all 249 points observed); selftest re-derives it.
LATTICE_B = 1135.5551163601056
KSET_RUNS = [(1, 1, 65), (2, 65, 129), (4, 129, 257), (8, 257, 513), (32, 513, 1025),
             (64, 1025, 2049), (128, 2049, 4097), (256, 4097, 8193), (1024, 8193, 16385),
             (2048, 16385, 32769), (4096, 32769, 61441), (4094, 61441, 65535)]
LATTICE = (
    1136, 2271, 3407, 4542, 5678, 6813, 7949, 9084, 10220, 11356, 12491, 13627, 14762, 15898,
    17033, 18169, 19304, 20440, 21576, 22711, 23847, 24982, 26118, 27253, 28389, 29524, 30660,
    31796, 32931, 34067, 35202, 36338, 37473, 38609, 39744, 40880, 42016, 43151, 44287, 45422,
    46558, 47693, 48829, 49964, 51100, 52236, 53371, 54507, 55642, 56778, 57913, 59049, 60184,
    61320, 62456, 63591, 64727, 65862, 66998, 68133, 69269, 70404, 71540, 72676, 73811, 76082,
    78353, 80624, 82896, 85167, 87438, 89709, 91980, 94251, 96522, 98793, 101064, 103336,
    105607, 107878, 110149, 112420, 114691, 116962, 119233, 121504, 123776, 126047, 128318,
    130589, 132860, 135131, 137402, 139673, 141944, 144215, 146487, 151029, 155571, 160113,
    164655, 169198, 173740, 178282, 182824, 187367, 191909, 196451, 200993, 205535, 210078,
    214620, 219162, 223704, 228247, 232789, 237331, 241873, 246415, 250958, 255500, 260042,
    264584, 269127, 273669, 278211, 282753, 287295, 291838, 300922, 310007, 319091, 328175,
    337260, 346344, 355429, 364513, 373598, 382682, 391767, 400851, 409935, 419020, 428104,
    437189, 446273, 455358, 464442, 473526, 482611, 491695, 500780, 509864, 518949, 528033,
    537118, 546202, 555286, 564371, 573455, 582540, 618878, 655215, 691553, 727891, 764229,
    800566, 836904, 873242, 909580, 945917, 982255, 1018593, 1054931, 1091268, 1127606, 1163944,
    1236620, 1309295, 1381971, 1454646, 1527322, 1599997, 1672673, 1745348, 1818024, 1890699,
    1963375, 2036050, 2108726, 2181401, 2254077, 2326752, 2472103, 2617455, 2762806, 2908157,
    3053508, 3198859, 3344210, 3489561, 3634912, 3780263, 3925614, 4070965, 4216316, 4361667,
    4507018, 4652369, 4943071, 5233774, 5524476, 5815178, 6105880, 6396582, 6687284, 6977986,
    7268688, 7559390, 7850093, 8140795, 8431497, 8722199, 9012901, 9303603, 10466412, 11629220,
    12792028, 13954837, 15117645, 16280454, 17443262, 18606071, 20931687, 23257304, 25582921,
    27908538, 30234155, 32559772, 34885389, 37211006, 41862239, 46513473, 51164707, 55815941,
    60467174, 65118408, 69769642, 74418605,
)
LATTICE_SET = frozenset(LATTICE)
FLOOR_VALUE = LATTICE[0]        # 1.136 lux night floor
CLIP_VALUE = LATTICE[-1]        # 74,418.605 lux daylight clip

HEADER_STD = [
    "event-id", "visible", "timestamp", "gls:light-level", "sensor-type",
    "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
HEADER_JAEGER = [
    "event-id", "visible", "timestamp", "comments", "gls:light-level", "sensor-type",
    "individual-taxon-canonical-name", "tag-local-identifier",
    "individual-local-identifier", "study-name",
]
REF_COLUMNS = ["tag-id", "animal-id", "deploy-on-date", "deploy-off-date",
               "tag-manufacturer-name", "tag-model"]

# (local name, bitstream uuid, DSpace name, size, md5[, sha256])
PACKAGES = {
    "elaenia": {
        "item_uuid": "c32b98d9-43cc-4880-806b-4a7475671a69",
        "handle": "10255/move.651",
        "doi": "doi:10.5441/001/1.406327g0",
        "study": "Migration of white-crested Elaenia (data from Bravo et al. 2017)",
        "light": ("light.csv", "ce5988b6-fa89-4c75-811b-bb7d2cfe1ee9",
                  "Migration of white-crested Elaenia (data from Bravo et al. 2017)-light-levels.csv",
                  238108867, "733a0bdf3cada797f5ff5a6438b0c969"),
        "member": None,
        "ref": ("reference-data.csv", "81122e0b-3446-4b42-b134-76064eb9cedf",
                "Migration of white-crested Elaenia (data from Bravo et al. 2017)-reference-data.csv",
                7733, "090d1d917657e8a554e5b2db47e67a4b",
                "ee7588bcabb549f15092cbbc2ac4c65ddb6d9eaa5074a6eef55ba3296572babb"),
        "readme": ("README.txt", "8f38cd8e-c9d6-4247-9125-bbd1cd1fcaca", "README.txt",
                   28875, "420eeb8e9868da39ee70cc5511521a7d",
                   "03da76aed7ff697231887d0556b5168bf1ef54928158a60d7ddbd4ea4a1e8677"),
        "header": HEADER_STD,
        "maker": "Migrate Technology Ltd",
        "model": "Intigeo-P55B1-7",
        "ref_rows": 15,
    },
    "capehorn": {
        "item_uuid": "7ead7721-858c-4be2-8e19-19bde94b8b12",
        "handle": "10255/move.3097",
        "doi": "doi:10.5441/001/1.325",
        "study": "Migration of breeding white-crested Elaenia in Cape Horn",
        "light": ("light.csv", "c499c4f9-1d88-48ca-942b-ce61d41250b7",
                  "Migration of breeding white-crested Elaenia in Cape Horn.csv",
                  220231391, "d1858b3cc10fb7b611a2d05e87d026ad"),
        "member": None,
        "ref": ("reference-data.csv", "b5e09b5c-d386-428b-a09e-ec8c628827c2",
                "Migration of breeding white-crested Elaenia in Cape Horn-reference-data.csv",
                11931, "94f613ae34201bc671a694e20f01b51b",
                "f5e42ed89d2dff160040b2d9c8228158281c7f61ea7fa058e070b43f8d0d3f80"),
        "readme": ("README.txt", "2c824ccb-ff6c-4295-8eef-d4b7126aa94d", "README.txt",
                   37477, "7296db52fb10f995dc752c19b03bfe1b",
                   "bc976bd0236901a530594629cc7cdc7d0beae66ba11db2e2ffd7aba2663c5e33"),
        "header": HEADER_STD,
        "maker": "Migrate Technology",
        "model": "Intigeo P55B1-7",
        "ref_rows": 15,
    },
    "rail": {
        "item_uuid": "d7f8abbc-7842-4249-a421-5b072567d996",
        "handle": "10255/move.1208",
        "doi": "doi:10.5441/001/1.761jk64n",
        "study": "Movements of water rails from Norway",
        "light": ("light.csv", "a6a7e57d-8087-445d-af9d-3716ab4d79cb",
                  "Movements of water rails from Norway-light-levels.csv",
                  122987458, "7bbec55193a6f7a0d31c70beb33688ea"),
        "member": None,
        "ref": ("reference-data.csv", "eed94338-0141-4536-8d6f-62cd96e425d8",
                "Movements of water rails from Norway-reference-data.csv",
                4155, "bb7502a04eac8594063baf5abd7a4650",
                "3db1cce119489144d49f2f156993592e798379752ec027d36d33df9b85a6be0a"),
        "readme": ("README.txt", "58b273d1-af72-43c1-9d9d-f54b2184faf2", "README.txt",
                   27274, "24b93524c9b4ea5b62f140cd53d60a21",
                   "391a5181ee60d8f84ae11286904286f7994c2592c98ab8d8c4b2441fce1d3fcb"),
        "header": HEADER_STD,
        "maker": "Migrate Technology",
        "model": "Intigeo-C65",
        "ref_rows": 11,
    },
    "jaeger": {
        "item_uuid": "874dbf6c-b8e6-4f55-8b34-9c5c2dc3f0b1",
        "handle": "10255/move.1434",
        "doi": "doi:10.5441/001/1.558kn337",
        "study": "Long-tailed Jaeger - GLS - Canadian Arctic",
        "light": ("light.csv.zip", "a5b51644-01fa-4631-b069-904f496f7212",
                  "Long-tailed Jaeger - GLS - Canadian Arctic-light-levels.csv.zip",
                  34515153, "2565d8fd75d3141fe5ceaa770041767c"),
        "member": ("Long-tailed Jaeger - GLS - Canadian Arctic-light-levels.csv", 682362356),
        "ref": ("reference-data.csv", "44271b87-febd-424c-9d89-4241ad9f9062",
                "Long-tailed Jaeger - GLS - Canadian Arctic-reference-data.csv",
                31364, "88544d682c8fa449d4f1a30a889167aa",
                "bb4b9cb7bb73375e27bd7e5ed2f92d860d04cb19c5f5c57abe852f9e65b6773c"),
        "readme": ("README.txt", "0736231e-33c4-4abe-a8b1-e9288cc0aea5", "README.txt",
                   22413, "e30dc1b511484e0ffb6248c4a3ff46fc",
                   "4c4b80450dd7a6a616d9c19a0b4af06d876171a9e3ab26e79ed638343a417f56"),
        "header": HEADER_JAEGER,
        "maker": "Migrate Technology",
        "model": "Intigeo C65",
        "ref_rows": 39,
    },
}
PKG_ORDER = ["elaenia", "capehorn", "rail", "jaeger"]

TS_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}\Z")
VAL_RE = re.compile(r"(\d+)(?:\.(\d{1,3}))?\Z")
DROP_KEYS = ["invisible", "empty_value", "out_of_window", "duplicate_timestamp"]


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def paths(data_root: Path) -> dict:
    return {
        "dl": data_root / "downloads" / DATASET_ID,
        "series": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def pkg_file(data_root: Path, pkg: str, local: str) -> Path:
    return paths(data_root)["dl"] / pkg / local


def sample_name(pkg: str, tag: str, ind: str) -> str:
    safe = lambda s: re.sub(r"[^A-Za-z0-9_.-]", "_", s)
    return f"{pkg}__{safe(tag)}__{safe(ind)}.bin"


def open_light_text(data_root: Path, pkg: str, P: dict):
    """Return a latin-1 text stream of the light table (zip member streamed with zipfile)."""
    f = pkg_file(data_root, pkg, P["light"][0])
    if P["member"] is None:
        return open(f, "r", encoding="latin-1", newline="")
    zf = zipfile.ZipFile(f)
    names = zf.namelist()
    member = P["member"][0]
    if member not in names:
        die(f"{pkg}: zip lacks member {member!r}: {names}")
    others = [n for n in names if n != member and not n.startswith("__MACOSX/")]
    if others:
        die(f"{pkg}: unexpected zip members {others}")
    return io.TextIOWrapper(zf.open(member), encoding="latin-1", newline="")


def read_reference(data_root: Path, pkg: str, P: dict) -> dict:
    """(tag, individual) -> deployment dict for rows matching the pinned maker/model."""
    with open(pkg_file(data_root, pkg, P["ref"][0]), encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != P["ref_rows"]:
        die(f"{pkg}: reference-data has {len(rows)} rows, expected {P['ref_rows']}")
    missing = [c for c in REF_COLUMNS if c not in rows[0]]
    if missing:
        die(f"{pkg}: reference-data lacks columns {missing}")
    deps = {}
    for r in rows:
        if r["tag-manufacturer-name"] != P["maker"] or r["tag-model"] != P["model"]:
            die(f"{pkg}: tag {r['tag-id']} is {r['tag-manufacturer-name']!r} {r['tag-model']!r}, "
                f"expected {P['maker']!r} {P['model']!r}")
        key = (r["tag-id"], r["animal-id"])
        if not key[0] or not key[1] or key in deps:
            die(f"{pkg}: empty or repeated deployment key {key}")
        on, off = r["deploy-on-date"], r["deploy-off-date"]
        if not TS_RE.match(on) or (off and not TS_RE.match(off)):
            die(f"{pkg}: deployment {key} has malformed deploy dates {on!r} {off!r}")
        deps[key] = {"tag": key[0], "individual": key[1], "deploy_on": on, "deploy_off": off,
                     "deployment_end_type": r.get("deployment-end-type", ""),
                     "tag_model": r["tag-model"], "tag_maker": r["tag-manufacturer-name"]}
    return deps


# ---------------------------------------------------------------- value / time conversion (build)

def milli_lux(text: str) -> int | None:
    """Exact decimal text -> integer milli-lux by string arithmetic ('337.26' -> 337260)."""
    m = VAL_RE.match(text)
    if not m:
        return None
    frac = (m.group(2) or "")
    return int(m.group(1)) * 1000 + int((frac + "000")[:3])


_DAY_CACHE: dict = {}
_EPOCH_ORD = dt.date(1970, 1, 1).toordinal()


def ts_ms(ts: str) -> int:
    """'YYYY-MM-DD HH:MM:SS.mmm' (UTC) -> epoch milliseconds, by integer arithmetic."""
    d = ts[:10]
    days = _DAY_CACHE.get(d)
    if days is None:
        days = dt.date(int(d[:4]), int(d[5:7]), int(d[8:10])).toordinal() - _EPOCH_ORD
        _DAY_CACHE[d] = days
    secs = int(ts[11:13]) * 3600 + int(ts[14:16]) * 60 + int(ts[17:19])
    return (days * 86400 + secs) * 1000 + int(ts[20:23])


def series_stats(vals, times_ms) -> dict:
    n = len(vals)
    cnt = collections.Counter(vals)
    mode_value, mode_n = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = collections.Counter(round((b - a) / 1000) for a, b in zip(times_ms, times_ms[1:]))
    modal = max(steps.items(), key=lambda kv: (kv[1], -kv[0]))[0] if steps else 0
    max_gap = max(steps) if steps else 0
    return {
        "value_count": n,
        "min": min(vals), "max": max(vals),
        "distinct_values": len(cnt),
        "mode_value": mode_value, "mode_share": round(mode_n / n, 6),
        "share_floor_1136": round(cnt.get(FLOOR_VALUE, 0) / n, 6),
        "share_clip_74418605": round(cnt.get(CLIP_VALUE, 0) / n, 6),
        "modal_step_s": modal,
        "non_modal_steps": n - 1 - steps.get(modal, 0),
        "max_gap_s": max_gap,
    }


def ms_to_iso(ms: int) -> str:
    return (dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=ms)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def finalize_deployment(rows: list, drops: dict) -> tuple[list, list, int, str | None, dict]:
    """rows = [(ts_ms, event_id, milli or None)]; return kept vals, times, offlattice, reason, stats."""
    rows.sort(key=lambda r: (r[0], r[1]))
    vals, times = [], []
    last_t = None
    last_v = None
    off = 0
    for t, _eid, v in rows:
        if t == last_t:
            drops["duplicate_timestamp"] += 1
            if v != last_v:
                drops["duplicate_conflict"] = drops.get("duplicate_conflict", 0) + 1
            continue
        last_t, last_v = t, v
        if v is None or v not in LATTICE_SET:
            off += 1
            continue
        vals.append(v)
        times.append(t)
    reason = None
    st = series_stats(vals, times) if vals else {}
    if off:
        reason = "off_lattice"
    elif len(vals) < MIN_VALUES:
        reason = "too_short"
    elif st["modal_step_s"] != STEP_S:
        reason = "unsupported_interval"
    elif st["distinct_values"] < MIN_DISTINCT:
        reason = "low_distinct"
    elif st["max"] < FULL_RANGE_MIN:
        reason = "no_full_range"
    elif st["mode_share"] >= MAX_MODE_SHARE:
        reason = "fill_dominated"
    return vals, times, off, reason, st


def ingest_build(data_root: Path, pkgs: dict, order: list) -> tuple[list, dict]:
    """Parse every light table with csv; return kept samples and ingest stats."""
    samples, stats = [], {"packages": {}}
    for pkg in order:
        P = pkgs[pkg]
        deps = read_reference(data_root, pkg, P)
        hdr = P["header"]
        ix = {c: hdr.index(c) for c in hdr}
        i_eid, i_vis, i_ts = ix["event-id"], ix["visible"], ix["timestamp"]
        i_val, i_sen = ix["gls:light-level"], ix["sensor-type"]
        i_tag, i_ind, i_study = (ix["tag-local-identifier"], ix["individual-local-identifier"],
                                 ix["study-name"])
        win = {k: (ts_ms(d["deploy_on"]), ts_ms(d["deploy_off"]) if d["deploy_off"] else None)
               for k, d in deps.items()}
        rows_by = {k: [] for k in deps}
        drops_by = {k: dict.fromkeys(DROP_KEYS, 0) for k in deps}
        c = collections.Counter()
        with open_light_text(data_root, pkg, P) as fh:
            reader = csv.reader(fh)
            if next(reader) != hdr:
                die(f"{pkg}: light header differs from pinned header")
            for row in reader:
                c["rows"] += 1
                if (len(row) != len(hdr) or not row[i_eid].isdigit()
                        or not TS_RE.match(row[i_ts]) or row[i_study] != P["study"]):
                    c["malformed"] += 1
                    continue
                if row[i_sen] != SENSOR:
                    c["other_sensor"] += 1
                    continue
                ind = row[i_ind]
                if not ind:
                    c["no_individual"] += 1
                    continue
                key = (row[i_tag], ind)
                if key not in deps:
                    c["unknown_deployment"] += 1
                    continue
                d = drops_by[key]
                if row[i_vis] != "true":
                    d["invisible"] += 1
                    continue
                if row[i_val] == "":
                    d["empty_value"] += 1
                    continue
                t = ts_ms(row[i_ts])
                lo, hi = win[key]
                if t < lo or (hi is not None and t > hi):
                    d["out_of_window"] += 1
                    continue
                rows_by[key].append((t, int(row[i_eid]), milli_lux(row[i_val])))
        if c["rows"] == 0:
            die(f"{pkg}: no data rows")
        if c["malformed"] > MAX_BAD_ROW_FRACTION * c["rows"]:
            die(f"{pkg}: {c['malformed']} malformed rows of {c['rows']}")
        pst = {"row_counts": dict(sorted(c.items())), "deployments": []}
        for key in sorted(deps):
            dep = deps[key]
            vals, times, off, reason, st = finalize_deployment(rows_by.pop(key), drops_by[key])
            entry = {"package": pkg, "tag": key[0], "individual": key[1],
                     "tag_model": dep["tag_model"], "deploy_on": dep["deploy_on"],
                     "deploy_off": dep["deploy_off"], "kept_values": len(vals),
                     "off_lattice_values": off, "drops": drops_by[key],
                     "status": "kept" if reason is None else f"dropped:{reason}"}
            entry.update({k: st[k] for k in ("max", "distinct_values", "mode_value", "mode_share",
                                             "modal_step_s")} if st else {})
            pst["deployments"].append(entry)
            if reason is None:
                samples.append({"package": pkg, "dep": dep, "vals": vals, "times": times,
                                "stats": st, "drops": drops_by[key], "doi": P["doi"]})
        stats["packages"][pkg] = pst
        log(f"{pkg}: rows={c['rows']} counts={dict(sorted(c.items()))} "
            f"kept_deployments={sum(1 for e in pst['deployments'] if e['status'] == 'kept')}/{len(deps)}")
        for e in pst["deployments"]:
            log(f"  {e['tag']:>6} {e['individual']:<12} {e['status']:<28} values={e['kept_values']:>7} "
                f"mode={e.get('mode_value')} share={e.get('mode_share')} step={e.get('modal_step_s')} "
                f"drops={e['drops']}")
    return samples, stats


def index_row(s: dict) -> dict:
    dep, st = s["dep"], s["stats"]
    name = sample_name(s["package"], dep["tag"], dep["individual"])
    raw = to_bytes(s["vals"])
    row = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": len(raw),
        "value_count": len(s["vals"]),
        "package": s["package"], "source_doi": s["doi"],
        "tag_local_identifier": dep["tag"], "individual_local_identifier": dep["individual"],
        "tag_maker": dep["tag_maker"], "tag_model": dep["tag_model"],
        "unit": "milli-lux", "recording_interval_s": STEP_S,
        "first_timestamp": ms_to_iso(s["times"][0]), "last_timestamp": ms_to_iso(s["times"][-1]),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    row.update({k: v for k, v in st.items() if k != "value_count"})
    row.update({f"dropped_{k}": v for k, v in sorted(s["drops"].items())})
    return row


def to_bytes(vals) -> bytes:
    a = array.array("I", vals)
    if a.itemsize != 4:
        a = array.array("L", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def build(data_root: Path, pkgs: dict, order: list) -> None:
    P_ = paths(data_root)
    samples, stats = ingest_build(data_root, pkgs, order)
    if len(samples) < MIN_SAMPLES:
        die(f"only {len(samples)} deployments kept (< {MIN_SAMPLES})")
    if P_["series"].parent.exists():
        shutil.rmtree(P_["series"].parent)
    P_["series"].mkdir(parents=True)
    P_["index"].parent.mkdir(parents=True, exist_ok=True)
    P_["stats"].parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for s in samples:
        row = index_row(s)
        (data_root / row["sample_path"]).write_bytes(to_bytes(s["vals"]))
        rows.append(row)
    with open(P_["index"], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot_v = sum(r["value_count"] for r in rows)
    stats["realized"] = {"sample_count": len(rows), "total_values": tot_v,
                         "total_size_bytes": 4 * tot_v,
                         "median_values": statistics.median(r["value_count"] for r in rows)}
    P_["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    log(f"build realized: {stats['realized']}")
    for pkg in order:
        pr = [r for r in rows if r["package"] == pkg]
        if pr:
            log(f"  {pkg}: samples={len(pr)} values={sum(r['value_count'] for r in pr)} "
                f"max_mode_share={max(r['mode_share'] for r in pr)} "
                f"floor_share={sum(r['share_floor_1136'] * r['value_count'] for r in pr) / sum(r['value_count'] for r in pr):.3f} "
                f"clip_share={sum(r['share_clip_74418605'] * r['value_count'] for r in pr) / sum(r['value_count'] for r in pr):.3f}")


# ---------------------------------------------------------------- independent verify

def v_milli(text: str) -> int | None:
    if not text or not text[0].isdigit() or not text[-1].isdigit():
        return None
    try:
        d = decimal.Decimal(text)
    except decimal.InvalidOperation:
        return None
    if not d.is_finite() or d < 0 or d.as_tuple().exponent < -3 or "e" in text.lower():
        return None
    q = d * 1000
    if q != q.to_integral_value():
        return None
    return int(q)


def v_ms(ts: str) -> int:
    t = dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=dt.timezone.utc)
    return int(round(t.timestamp() * 1000))


def v_reference(data_root: Path, pkg: str, P: dict) -> dict:
    text = pkg_file(data_root, pkg, P["ref"][0]).read_text(encoding="utf-8")
    rdr = csv.reader(io.StringIO(text))   # reference data carry quoted commas; csv is fine here
    hdr = next(rdr)
    out = {}
    for r in rdr:
        if not r:
            continue
        m = dict(zip(hdr, r))
        if m["tag-model"] == P["model"] and m["tag-manufacturer-name"] == P["maker"]:
            out[(m["tag-id"], m["animal-id"])] = (m["deploy-on-date"], m["deploy-off-date"])
    return out


def v_lines(data_root: Path, pkg: str, P: dict):
    f = pkg_file(data_root, pkg, P["light"][0])
    if P["member"] is None:
        with open(f, "rb") as fh:
            for raw in fh:
                yield raw.decode("latin-1")
    else:
        with zipfile.ZipFile(f) as zf:
            with zf.open(P["member"][0]) as fh:
                for raw in fh:
                    yield raw.decode("latin-1")


def v_ingest(data_root: Path, pkgs: dict, order: list) -> dict:
    """Independent split-based re-derivation -> {sample_name: (vals, times, package, key)}."""
    out = {}
    for pkg in order:
        P = pkgs[pkg]
        deps = v_reference(data_root, pkg, P)
        win = {k: (v_ms(a), v_ms(b) if b else None) for k, (a, b) in deps.items()}
        lines = v_lines(data_root, pkg, P)
        hdr = next(lines).rstrip("\r\n").split(",")
        if hdr != P["header"]:
            die(f"verify {pkg}: header mismatch {hdr}")
        pos = {c: i for i, c in enumerate(hdr)}
        acc = collections.defaultdict(list)
        n = bad = 0
        for line in lines:
            line = line.rstrip("\r\n")
            if not line:
                continue
            n += 1
            f = [x[1:-1] if len(x) >= 2 and x[0] == '"' and x[-1] == '"' else x
                 for x in line.split(",")]
            if len(f) != len(hdr):
                bad += 1
                continue
            g = lambda c: f[pos[c]]
            ts = g("timestamp")
            if not g("event-id").isdigit() or g("study-name") != P["study"] or len(ts) != 23:
                bad += 1
                continue
            try:
                t = v_ms(ts)
            except ValueError:
                bad += 1
                continue
            if g("sensor-type") != SENSOR or not g("individual-local-identifier"):
                continue
            key = (g("tag-local-identifier"), g("individual-local-identifier"))
            if key not in deps or g("visible") != "true" or g("gls:light-level") == "":
                continue
            lo, hi = win[key]
            if t < lo or (hi is not None and t > hi):
                continue
            acc[key].append((t, int(g("event-id")), v_milli(g("gls:light-level"))))
        if bad > MAX_BAD_ROW_FRACTION * max(n, 1):
            die(f"verify {pkg}: {bad} malformed lines of {n}")
        for key, rows in acc.items():
            rows.sort()
            seen = set()
            vals, times, ok = [], [], True
            for t, _e, v in rows:
                if t in seen:
                    continue
                seen.add(t)
                if v is None or v not in LATTICE_SET:
                    ok = False
                    break
                vals.append(v)
                times.append(t)
            if not ok or len(vals) < MIN_VALUES:
                continue
            cnt = collections.Counter(vals)
            steps = collections.Counter(round((b - a) / 1000) for a, b in zip(times, times[1:]))
            if (steps.most_common(1)[0][0] != STEP_S or max(vals) < FULL_RANGE_MIN
                    or len(cnt) < MIN_DISTINCT or cnt.most_common(1)[0][1] / len(vals) >= MAX_MODE_SHARE):
                continue
            out[sample_name(pkg, *key)] = (vals, times, pkg, key)
    return out


def verify(data_root: Path, pkgs: dict, order: list, manifest: Path | None) -> None:
    P_ = paths(data_root)
    derived = v_ingest(data_root, pkgs, order)
    rows = [json.loads(l) for l in P_["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    by_name = {Path(r["sample_path"]).name: r for r in rows}
    if len(by_name) != len(rows):
        die("verify: duplicate sample paths in index")
    if set(by_name) != set(derived):
        die(f"verify: index/derived sample sets differ: only-index={sorted(set(by_name) - set(derived))[:5]} "
            f"only-derived={sorted(set(derived) - set(by_name))[:5]}")
    on_disk = {p.name for p in P_["series"].iterdir()}
    if on_disk != set(derived):
        die(f"verify: series directory holds {len(on_disk)} files, expected {len(derived)}")
    for name, (vals, times, pkg, key) in sorted(derived.items()):
        r = by_name[name]
        raw = (data_root / r["sample_path"]).read_bytes()
        exp = b"".join(v.to_bytes(4, "little") for v in vals)
        if raw != exp:
            die(f"verify: bytes of {name} differ from re-derivation")
        stored = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw), 4)]
        if len(set(stored)) <= 1:
            die(f"verify: {name} is constant")
        cnt = collections.Counter(stored)
        mode_v, mode_n = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(raw), "value_count": len(stored),
            "min": min(stored), "max": max(stored), "distinct_values": len(cnt),
            "mode_value": mode_v, "mode_share": round(mode_n / len(stored), 6),
            "share_floor_1136": round(cnt.get(FLOOR_VALUE, 0) / len(stored), 6),
            "share_clip_74418605": round(cnt.get(CLIP_VALUE, 0) / len(stored), 6),
            "package": pkg, "tag_local_identifier": key[0], "individual_local_identifier": key[1],
            "sha256": hashlib.sha256(raw).hexdigest(), "modal_step_s": STEP_S,
            "max_gap_s": max(round((b - a) / 1000) for a, b in zip(times, times[1:])),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                die(f"verify: {name} index {k}={r.get(k)!r}, re-derived {v!r}")
        if r["mode_share"] >= MAX_MODE_SHARE or r["distinct_values"] < MIN_DISTINCT:
            die(f"verify: {name} degenerate")
    tot_v = sum(len(v[0]) for v in derived.values())
    med = statistics.median(len(v[0]) for v in derived.values())
    if len(derived) < MIN_SAMPLES or tot_v < FLOOR_VALUES or med < FLOOR_MEDIAN:
        die(f"verify: floors not met (samples={len(derived)} values={tot_v} median={med})")
    if manifest is not None:
        man = tomllib.loads(manifest.read_text(encoding="utf-8"))
        prim = [s for s in man["series"] if s.get("role") == "primary"]
        if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
            die(f"verify: manifest primary series {[s['id'] for s in prim]}")
        s = prim[0]
        if s["sample_count"] != len(derived) or s["total_size_bytes"] != 4 * tot_v:
            die(f"verify: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                f"!= realized {len(derived)}/{4 * tot_v}")
    log(f"verify ok: samples={len(derived)} values={tot_v} bytes={4 * tot_v} median={med}")


# ---------------------------------------------------------------- download-time checks

def cmd_check_meta(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        item = json.loads(pkg_file(data_root, pkg, "item.json").read_text(encoding="utf-8"))
        md = item.get("metadata", {})
        vals = lambda k: [v.get("value") for v in md.get(k, [])]
        if item.get("uuid") != P["item_uuid"] or item.get("handle") != P["handle"]:
            die(f"{pkg}: item uuid/handle {item.get('uuid')} {item.get('handle')}")
        if "CC0 1.0 Universal" not in vals("dc.rights") or CC0_URI not in vals("dc.rights.uri"):
            die(f"{pkg}: license metadata {vals('dc.rights')} {vals('dc.rights.uri')}")
        if P["doi"] not in vals("dc.identifier.doi"):
            die(f"{pkg}: DOI {vals('dc.identifier.doi')}")
        bundles = json.loads(pkg_file(data_root, pkg, "bundles.json").read_text(encoding="utf-8"))
        bs = {}
        for b in bundles["_embedded"]["bundles"]:
            if b.get("name") == "ORIGINAL":
                for x in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
                    bs[x["uuid"]] = x
        for spec in (P["light"], P["ref"], P["readme"]):
            x = bs.get(spec[1])
            if (x is None or x["name"] != spec[2] or x["sizeBytes"] != spec[3]
                    or x["checkSum"]["value"] != spec[4]):
                die(f"{pkg}: bitstream {spec[1]} ({spec[2]}) not as pinned: {x and (x['name'], x['sizeBytes'], x['checkSum'])}")
        readme = pkg_file(data_root, pkg, "README.txt").read_text(encoding="utf-8", errors="replace")
        if CC0_PHRASE not in readme:
            die(f"{pkg}: README lacks the CC0 statement")
        deps = read_reference(data_root, pkg, P)
        log(f"meta ok: {pkg} {P['doi']} CC0, {len(deps)} {P['model']} deployments")


def cmd_check_light(data_root: Path) -> None:
    for pkg in PKG_ORDER:
        P = PACKAGES[pkg]
        if P["member"] is not None:
            with zipfile.ZipFile(pkg_file(data_root, pkg, P["light"][0])) as zf:
                info = zf.getinfo(P["member"][0])
                if info.file_size != P["member"][1]:
                    die(f"{pkg}: member size {info.file_size} != {P['member'][1]}")
        n = lat = 0
        with open_light_text(data_root, pkg, P) as fh:
            rdr = csv.reader(fh)
            if next(rdr) != P["header"]:
                die(f"{pkg}: light header differs from pinned header")
            iv = P["header"].index("gls:light-level")
            isen = P["header"].index("sensor-type")
            for row in rdr:
                n += 1
                if row[isen] == SENSOR and row[iv] and milli_lux(row[iv]) in LATTICE_SET:
                    lat += 1
                if n >= 20000:
                    break
        if lat < 0.95 * n:
            die(f"{pkg}: only {lat} of the first {n} rows carry on-lattice {SENSOR} light values")
        log(f"light ok: {pkg} header pinned, {lat}/{n} leading rows on the Intigeo lux lattice")


# ---------------------------------------------------------------- selftest

def selftest() -> None:
    # lattice: pinned list == round(B*k) over the pinned k set
    ks = sorted({k for st, a, b in KSET_RUNS for k in range(a, b + 1, st)})
    assert len(ks) == len(LATTICE) == 249, (len(ks), len(LATTICE))
    for k, v in zip(ks, LATTICE):
        assert abs(v - LATTICE_B * k) < 0.5, (k, v)
    # exact conversions, both parsers
    for txt, exp in [("337.26", 337260), ("319.091", 319091), ("1.136", 1136), ("1.1", 1100),
                     ("74418.605", 74418605), ("9303.603", 9303603), ("2", 2000)]:
        assert milli_lux(txt) == exp and v_milli(txt) == exp, txt
    for txt in ["1.1364", "-1.136", "1e3", "abc", "", "1.", ".5"]:
        assert milli_lux(txt) is None and v_milli(txt) is None, txt
    assert ts_ms("2014-12-28 00:01:23.000") == v_ms("2014-12-28 00:01:23.000")
    assert ts_ms("2016-02-29 23:59:59.250") == v_ms("2016-02-29 23:59:59.250")

    def fmt(v: int) -> str:   # Movebank style: 3 decimals with trailing zeros dropped
        s = f"{v // 1000}.{v % 1000:03d}".rstrip("0").rstrip(".")
        return s

    tmp = Path(tempfile.mkdtemp(prefix="gls_lux_selftest_"))
    try:
        t0 = ts_ms("2015-01-01 00:00:00.000")
        def iso(ms): return ms_to_iso(ms)
        pkgs = {
            "plain": dict(PACKAGES["elaenia"], study="Test study A", ref_rows=4,
                          light=("light.csv",), member=None, ref=("reference-data.csv",)),
            "zipped": dict(PACKAGES["jaeger"], study="Test study B", ref_rows=2,
                           light=("light.csv.zip",), member=("inner.csv", 0),
                           ref=("reference-data.csv",)),
        }
        diurnal = [LATTICE[min(len(LATTICE) - 1, max(0, int(250 * abs(((i % 288) - 144) / 144.0) ** 0.5) - 1 if (i % 288) > 60 else 0))]
                   for i in range(288)]
        def dep_rows(tag, ind, n, step, value_fn, eid0):
            out = []
            for i in range(n):
                out.append([str(eid0 + i), "true", iso(t0 + i * step * 1000), fmt(value_fn(i)),
                            SENSOR, "Taxon x", tag, ind])
            return out
        exp = {}
        # plain package: A good (with drops), B constant, C off-lattice, D 600 s step
        A = dep_rows("T1", "I1", 3000, 300, lambda i: diurnal[i % 288], 1000)
        A[5][1] = "false"; A[6][3] = ""; A[7] = A[7][:2] + [A[8][2]] + A[7][3:]  # dup ts of row 8
        A.append([str(999), "true", iso(t0 - 86400000), "1.136", SENSOR, "Taxon x", "T1", "I1"])  # out of window
        A.append([str(998), "true", iso(t0), "5.678", "solar-geolocator", "Taxon x", "T1", "I1"])
        B = dep_rows("T2", "I2", 3000, 300, lambda i: 1136, 10000)
        C = dep_rows("T3", "I3", 3000, 300, lambda i: diurnal[i % 288], 20000)
        C[100][3] = "1.137"
        D = dep_rows("T4", "I4", 3000, 600, lambda i: diurnal[i % 288], 30000)
        rows = A + B + C + D
        rows = rows[::-1]   # unsorted input
        d = tmp / "downloads" / DATASET_ID / "plain"
        d.mkdir(parents=True)
        q = lambda s: f'"{s}"'
        with open(d / "light.csv", "w", encoding="latin-1") as fh:
            fh.write(",".join(HEADER_STD) + "\n")
            for r in rows:
                fh.write(",".join([r[0], r[1], r[2], r[3], q(r[4]), q(r[5]), q(r[6]), q(r[7]),
                                   q("Test study A")]) + "\n")
        def ref(dd, keys, model, maker):
            with open(dd / "reference-data.csv", "w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(REF_COLUMNS + ["deployment-end-type"])
                for tag, ind in keys:
                    w.writerow([tag, ind, iso(t0), iso(t0 + 40 * 86400000), maker, model, "removal, x"])
        ref(d, [("T1", "I1"), ("T2", "I2"), ("T3", "I3"), ("T4", "I4")],
            pkgs["plain"]["model"], pkgs["plain"]["maker"])
        # zipped package: E good with calibration rows (no individual) + comments column
        d2 = tmp / "downloads" / DATASET_ID / "zipped"
        d2.mkdir(parents=True)
        E = dep_rows("T5", "I5", 2500, 300, lambda i: diurnal[(i + 7) % 288], 50000)
        buf = io.StringIO()
        buf.write(",".join(HEADER_JAEGER) + "\n")
        for i in range(50):
            buf.write(f'{40000 + i},true,{iso(t0 - 3600000 + i * 300000)},"roof_top_calib",618.878,'
                      f'"{SENSOR}",,"T5",,"Test study B"\n')
        for r in E:
            buf.write(",".join([r[0], r[1], r[2], q("on_bird_migrat"), r[3], q(r[4]), q(r[5]),
                                q(r[6]), q(r[7]), q("Test study B")]) + "\n")
        with zipfile.ZipFile(d2 / "light.csv.zip", "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("inner.csv", buf.getvalue())
            zf.writestr("__MACOSX/._inner.csv", b"junk")
        ref(d2, [("T5", "I5"), ("T6", "I6")], pkgs["zipped"]["model"], pkgs["zipped"]["maker"])
        order = ["plain", "zipped"]
        global MIN_SAMPLES, FLOOR_VALUES
        saved = (MIN_SAMPLES, FLOOR_VALUES)
        MIN_SAMPLES, FLOOR_VALUES = 1, 1000
        try:
            build(tmp, pkgs, order)
            verify(tmp, pkgs, order, None)
            idx = [json.loads(l) for l in paths(tmp)["index"].read_text().splitlines()]
            names = sorted(Path(r["sample_path"]).name for r in idx)
            assert names == ["plain__T1__I1.bin", "zipped__T5__I5.bin"], names
            st = json.loads(paths(tmp)["stats"].read_text())
            dl = {e["tag"]: e for p in st["packages"].values() for e in p["deployments"]}
            assert dl["T2"]["status"] == "dropped:low_distinct", dl["T2"]["status"]
            assert dl["T3"]["status"] == "dropped:off_lattice", dl["T3"]["status"]
            assert dl["T4"]["status"] == "dropped:unsupported_interval", dl["T4"]["status"]
            assert dl["T6"]["status"] == "dropped:too_short", dl["T6"]["status"]
            a = dl["T1"]
            assert a["drops"] == {"invisible": 1, "empty_value": 1, "out_of_window": 1,
                                  "duplicate_timestamp": 1}, a["drops"]
            assert a["kept_values"] == 3000 - 3, a["kept_values"]
            assert st["packages"]["zipped"]["row_counts"]["no_individual"] == 50
            raw = (tmp / idx[0]["sample_path"]).read_bytes()
            first = int.from_bytes(raw[:4], "little")
            assert first == diurnal[0], (first, diurnal[0])
            # tampering must be caught
            p = tmp / idx[0]["sample_path"]
            p.write_bytes(raw[:-4] + (int.from_bytes(raw[-4:], "little") ^ 1).to_bytes(4, "little"))
            try:
                verify(tmp, pkgs, order, None)
            except SystemExit:
                pass
            else:
                raise AssertionError("tampered sample passed verify")
            p.write_bytes(raw)
            (paths(tmp)["series"] / "extra.bin").write_bytes(b"\0" * 4000)
            try:
                verify(tmp, pkgs, order, None)
            except SystemExit:
                pass
            else:
                raise AssertionError("extra file passed verify")
        finally:
            MIN_SAMPLES, FLOOR_VALUES = saved
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check-meta", "check-light", "selftest", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return
    if a.data_root is None:
        die("--data-root required")
    if a.cmd == "check-meta":
        cmd_check_meta(a.data_root)
    elif a.cmd == "check-light":
        cmd_check_light(a.data_root)
    elif a.cmd == "build":
        build(a.data_root, PACKAGES, PKG_ORDER)
    elif a.cmd == "verify":
        verify(a.data_root, PACKAGES, PKG_ORDER, Path(__file__).resolve().parents[1] / "manifest.toml")


if __name__ == "__main__":
    main()
