#!/usr/bin/env python3
"""ODRE / RTE CWE flow-based monitoring: hourly J-1 PTDF FR->BE per French CNEC.

Subcommands
-----------
validate-file  validate one downloaded monthly CSV export (used by download.sh)
validate-meta  validate one downloaded ODS dataset-metadata JSON (used by download.sh)
build          derive one int32 sample per physical CNEC record from local files
verify         independently re-derive every sample and check files, index, manifest

Pure standard library. Input is the ODS CSV export (';' delimiter, UTF-8 BOM)
projected to six columns. See README.md for the record definition.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "odre_rte_cwe_flowbased_cnec_ptdf_fr_be_i32"
SERIES_ID = "ptdf_fr_be_i32"
HEADER = [
    "pas_de_temps_concerne_mtu",
    "nom_de_la_cnec",
    "code_eic_de_la_cne",
    "code_eic_de_la_contingence",
    "echeance",
    "ptdf_fr_be",
]
DS_2020 = "monitoring-capacites-echanges-cwe"
DS_2122 = "monitoring-capacites-echanges-cwe-2021-2022"
EXPECTED_META = {
    DS_2020: {"records_count": 571431, "license": "Licence Ouverte v2.0 (Etalab)", "publisher": "RTE"},
    DS_2122: {"records_count": 930776, "license": "Licence Ouverte v2.0 (Etalab)", "publisher": "RTE"},
}
# (dataset, UTC month, pinned row count from the ODS aggregate API, 2026-12-21)
MONTHS = [
    (DS_2020, "2019-12", 75), (DS_2020, "2020-01", 49467), (DS_2020, "2020-02", 38576),
    (DS_2020, "2020-03", 38043), (DS_2020, "2020-04", 45288), (DS_2020, "2020-05", 42774),
    (DS_2020, "2020-06", 42690), (DS_2020, "2020-07", 48469), (DS_2020, "2020-08", 53346),
    (DS_2020, "2020-09", 51807), (DS_2020, "2020-10", 54471), (DS_2020, "2020-11", 51158),
    (DS_2020, "2020-12", 55267),
    (DS_2122, "2020-12", 75), (DS_2122, "2021-01", 57231), (DS_2122, "2021-02", 51130),
    (DS_2122, "2021-03", 50252), (DS_2122, "2021-04", 56820), (DS_2122, "2021-05", 56793),
    (DS_2122, "2021-06", 54964), (DS_2122, "2021-07", 61248), (DS_2122, "2021-08", 50878),
    (DS_2122, "2021-09", 43320), (DS_2122, "2021-10", 43508), (DS_2122, "2021-11", 49297),
    (DS_2122, "2021-12", 64299), (DS_2122, "2022-01", 69724), (DS_2122, "2022-02", 53031),
    (DS_2122, "2022-03", 51222), (DS_2122, "2022-04", 51956), (DS_2122, "2022-05", 51926),
    (DS_2122, "2022-06", 13102),
]
MIN_HOURS = 168  # one week of hourly values; shorter CNEC records are excluded
MAX_ABS_UNITS = 100000  # |PTDF| <= 1.0 -> |units| <= 100000

TF_RE = re.compile(r"\s*-\s*(1|10|20)\s*'\s*$")
DIR_STATE_RE = re.compile(r"\b(exp|imp)\s+(?:(?:o-e|n-s|e-o|s-n)\s+)?(n-1|n)\b", re.IGNORECASE)
MTU_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):00:00\+00:00$")


def month_path(download_dir: Path, dataset: str, month: str) -> Path:
    return download_dir / dataset / f"{month}.csv"


# --------------------------------------------------------------------------
# download validation
# --------------------------------------------------------------------------

def read_rows(path: Path):
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        header = next(reader, None)
        if header != HEADER:
            raise SystemExit(f"{path}: unexpected header {header!r}")
        for lineno, row in enumerate(reader, start=2):
            if len(row) != len(HEADER):
                raise SystemExit(f"{path}:{lineno}: expected {len(HEADER)} fields, got {len(row)}")
            yield row


def validate_file(path: Path, month: str, expected_rows: int) -> int:
    raw = path.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise SystemExit(f"{path}: missing UTF-8 BOM; not an ODS CSV export")
    n = 0
    for row in read_rows(path):
        mtu = row[0]
        if not MTU_RE.match(mtu) or not mtu.startswith(month + "-"):
            raise SystemExit(f"{path}: timestamp {mtu!r} outside UTC month {month}")
        n += 1
    if n != expected_rows:
        raise SystemExit(f"{path}: row count {n} != pinned {expected_rows}")
    return n


def validate_meta(path: Path, dataset: str) -> None:
    meta = json.loads(path.read_text(encoding="utf-8"))
    if meta.get("dataset_id") != dataset:
        raise SystemExit(f"{path}: dataset_id {meta.get('dataset_id')!r} != {dataset}")
    default = meta["metas"]["default"]
    exp = EXPECTED_META[dataset]
    for key, value in exp.items():
        if default.get(key) != value:
            raise SystemExit(f"{path}: metas.default.{key} {default.get(key)!r} != {value!r}")
    fields = {f["name"] for f in meta.get("fields", [])}
    missing = [h for h in HEADER if h not in fields]
    if missing:
        raise SystemExit(f"{path}: schema lacks fields {missing}")
    print(
        f"meta_ok dataset={dataset} records={default['records_count']} license={default['license']!r} "
        f"license_url={default.get('license_url')} modified={default.get('modified')} "
        f"data_processed={default.get('data_processed')}"
    )


# --------------------------------------------------------------------------
# build derivation
# --------------------------------------------------------------------------

def parse_units(text: str) -> int:
    """Exact 1e-5 units of a decimal PTDF text; raises on any inexact value."""
    try:
        d = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"unparseable ptdf {text!r}") from exc
    if not d.is_finite():
        raise ValueError(f"non-finite ptdf {text!r}")
    scaled = d.scaleb(5)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"ptdf {text!r} is not on the 1e-5 lattice")
    units = int(scaled)
    if abs(units) > MAX_ABS_UNITS:
        raise ValueError(f"ptdf {text!r} outside [-1, 1]")
    return units


def mtu_hour(text: str) -> int:
    m = MTU_RE.match(text)
    if not m:
        raise ValueError(f"bad MTU timestamp {text!r}")
    y, mo, d, h = (int(g) for g in m.groups())
    return int(datetime(y, mo, d, h, tzinfo=timezone.utc).timestamp()) // 3600


def hour_iso(hour: int) -> str:
    return datetime.fromtimestamp(hour * 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")


def derive(download_dir: Path, months=MONTHS, check_counts: bool = True):
    """Return (records, stats). records: list of dicts sorted by sample name."""
    stats: Counter = Counter()
    # key = (direction, cne_eic, contingency_eic) -> hour -> list[(name, units)]
    obs: dict = defaultdict(lambda: defaultdict(list))
    # same key -> hour -> {timeframe: set(units)} for documentation of dropped time frames
    tfside: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    # From 2022-01 (and sporadically before) RTE left code_eic_de_la_contingence empty on
    # N-1 CNEC rows. The contingency EIC of such a row is recovered from rows of the same
    # (CNE EIC, time-frame-stripped CNEC name) that do carry it, only if that mapping is unique.
    learned: dict = defaultdict(set)
    deferred = []

    def accept(mtu, name, cne, cont, ptdf, tfm, dsm):
        if ptdf == "":
            stats["drop_missing_ptdf"] += 1
            return
        units = parse_units(ptdf)
        hour = mtu_hour(mtu)
        key = (dsm.group(1).lower(), cne, cont)
        tf = tfm.group(1)
        tfside[key][hour][tf].add(units)
        if tf != "1":
            stats[f"drop_timeframe_{tf}min"] += 1
            return
        stats["kept_rows_timeframe_1min"] += 1
        obs[key][hour].append((name, units))

    for dataset, month, expected in months:
        path = month_path(download_dir, dataset, month)
        n = 0
        for mtu, name, cne, cont, echeance, ptdf in read_rows(path):
            n += 1
            stats["rows_total"] += 1
            if echeance != "J-1":
                stats["drop_echeance_not_J-1"] += 1
                continue
            tfm = TF_RE.search(name)
            if not tfm:
                stats["drop_name_without_timeframe"] += 1
                continue
            dsm = DIR_STATE_RE.search(name)
            if not dsm:
                stats["drop_name_without_direction_state"] += 1
                continue
            if not cne:
                stats["drop_missing_cne_eic"] += 1
                continue
            state = dsm.group(2).upper()
            if state == "N" and cont != "":
                stats["drop_state_contingency_inconsistent"] += 1
                continue
            if state == "N-1" and cont == "":
                deferred.append((mtu, name, cne, ptdf, tfm, dsm))
                continue
            if state == "N-1":
                learned[(cne, name[: tfm.start()])].add(cont)
            accept(mtu, name, cne, cont, ptdf, tfm, dsm)
        if check_counts and n != expected:
            raise SystemExit(f"{path}: row count {n} != pinned {expected}")
    for mtu, name, cne, ptdf, tfm, dsm in deferred:
        conts = learned.get((cne, name[: tfm.start()]), set())
        if len(conts) != 1:
            stats["drop_n1_contingency_" + ("ambiguous" if conts else "unrecoverable")] += 1
            continue
        stats["n1_contingency_recovered_from_name"] += 1
        accept(mtu, name, cne, next(iter(conts)), ptdf, tfm, dsm)

    # one direction per physical (element, contingency) pair
    pairs: dict = defaultdict(dict)
    for (direction, cne, cont), byhour in obs.items():
        pairs[(cne, cont)][direction] = len(byhour)
    mirror = {"pairs_with_both_directions": 0, "common_hours": 0, "exact_negation_hours": 0, "max_abs_sum_units": 0}
    selected = []
    for (cne, cont), dirs in sorted(pairs.items()):
        direction = max(sorted(dirs), key=lambda d: (dirs[d], d == "exp"))
        selected.append((direction, cne, cont))
        if len(dirs) == 2:
            mirror["pairs_with_both_directions"] += 1
            a, b = obs[("exp", cne, cont)], obs[("imp", cne, cont)]
            for hour in set(a) & set(b):
                va = {v for _, v in a[hour]}
                vb = {v for _, v in b[hour]}
                if len(va) == 1 and len(vb) == 1:
                    x, y = next(iter(va)), next(iter(vb))
                    mirror["common_hours"] += 1
                    mirror["exact_negation_hours"] += int(x == -y)
                    mirror["max_abs_sum_units"] = max(mirror["max_abs_sum_units"], abs(x + y))

    tfrel = Counter()
    records = []
    for key in selected:
        direction, cne, cont = key
        byhour = obs[key]
        alias_hours = Counter()
        for hour, items in byhour.items():
            for name in {nm for nm, _ in items}:
                alias_hours[name] += 1
        priority = {nm: i for i, nm in enumerate(sorted(alias_hours, key=lambda nm: (-alias_hours[nm], nm)))}
        hours = sorted(byhour)
        values = []
        conflicts = 0
        for hour in hours:
            items = byhour[hour]
            distinct = {v for _, v in items}
            if len(distinct) > 1:
                conflicts += 1
                items = sorted(items, key=lambda it: (priority[it[0]], it[1]))
            values.append(items[0][1])
            # documentation of the dropped 10'/20' time frames versus the kept 1'
            tfs = tfside[key][hour]
            one = tfs.get("1", set())
            for tf in ("10", "20"):
                if tf in tfs:
                    tfrel[f"{'N' if not cont else 'N-1'}_tf{tf}_{'equal' if tfs[tf] == one else 'differs'}"] += 1
        state = "N" if not cont else "N-1"
        if len(values) < MIN_HOURS:
            stats["records_below_min_hours"] += 1
            stats["values_in_records_below_min_hours"] += len(values)
            continue
        if len(set(values)) < 2:
            stats["records_constant_excluded"] += 1
            continue
        sample_name = re.sub(r"[^A-Za-z0-9_-]", "_", f"{direction}_{state.replace('-', '')}_{cne}__{cont or 'none'}")
        records.append(
            {
                "sample_name": sample_name,
                "direction": direction,
                "network_state": state,
                "cne_eic": cne,
                "contingency_eic": cont or None,
                "canonical_cnec_name": min(priority, key=priority.get),
                "alias_count": len(alias_hours),
                "conflict_hours": conflicts,
                "first_mtu_utc": hour_iso(hours[0]),
                "last_mtu_utc": hour_iso(hours[-1]),
                "hour_span": hours[-1] - hours[0] + 1,
                "values": values,
            }
        )
        stats["conflict_hours_in_kept_records"] += conflicts
    records.sort(key=lambda r: r["sample_name"])
    if len({r["sample_name"] for r in records}) != len(records):
        raise SystemExit("duplicate sample names")
    stats_out = {
        "row_stats": dict(sorted(stats.items())),
        "physical_pairs": len(pairs),
        "direction_keys": len(obs),
        "exp_imp_mirror_check": mirror,
        "timeframe_relation_in_selected_keys": dict(sorted(tfrel.items())),
        "min_hours": MIN_HOURS,
        "records_kept": len(records),
        "values_kept": sum(len(r["values"]) for r in records),
    }
    return records, stats_out


def pack(values) -> bytes:
    return struct.pack(f"<{len(values)}i", *values)


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    records, stats = derive(download_dir)
    if samples_dir.exists():
        for old in samples_dir.glob("*.bin"):
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    with index_path.open("w", encoding="utf-8") as idx:
        for rec in records:
            payload = pack(rec["values"])
            out = samples_dir / f"{rec['sample_name']}.bin"
            out.write_bytes(payload)
            total_bytes += len(payload)
            vals = rec["values"]
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "direction": rec["direction"],
                "network_state": rec["network_state"],
                "cne_eic": rec["cne_eic"],
                "contingency_eic": rec["contingency_eic"],
                "canonical_cnec_name": rec["canonical_cnec_name"],
                "alias_count": rec["alias_count"],
                "conflict_hours": rec["conflict_hours"],
                "first_mtu_utc": rec["first_mtu_utc"],
                "last_mtu_utc": rec["last_mtu_utc"],
                "hour_span": rec["hour_span"],
            }
            idx.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    counts = sorted(len(r["values"]) for r in records)
    stats["total_sample_bytes"] = total_bytes
    stats["median_value_count"] = counts[len(counts) // 2] if counts else 0
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"build_ok samples={len(records)} values={sum(counts)} bytes={total_bytes}")


# --------------------------------------------------------------------------
# verify: independent re-derivation (DictReader, float cross-check, own grouping)
# --------------------------------------------------------------------------

def verify_derive(download_dir: Path):
    """Second implementation of the record rule; returns {sample_name: (values, meta)}."""
    per_key: dict = {}
    all_rows = []
    for dataset, month, expected in MONTHS:
        path = month_path(download_dir, dataset, month)
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh, delimiter=";"))
        if len(rows) != expected:
            raise SystemExit(f"verify: {path} has {len(rows)} rows, pinned {expected}")
        all_rows.extend(r for r in rows if r["echeance"] == "J-1")
    # contingency EIC by (CNE EIC, CNEC name without the time-frame suffix), from N-1 rows carrying it
    cont_of: dict = {}
    for r in all_rows:
        name, cne, cont = r["nom_de_la_cnec"], r["code_eic_de_la_cne"], r["code_eic_de_la_contingence"]
        tail = TF_RE.search(name)
        ds = DIR_STATE_RE.search(name)
        if tail and ds and ds.group(2).upper() == "N-1" and cne and cont:
            cont_of.setdefault((cne, name[: tail.start()]), set()).add(cont)
    for r in all_rows:
        name = r["nom_de_la_cnec"]
        if r["echeance"] != "J-1" or not name.rstrip().endswith("'"):
            continue
        tail = TF_RE.search(name)
        if tail is None or tail.group(1) != "1":
            continue
        ds = DIR_STATE_RE.search(name)
        cne, cont, text = r["code_eic_de_la_cne"], r["code_eic_de_la_contingence"], r["ptdf_fr_be"]
        if ds is None or cne == "" or text == "":
            continue
        is_n = ds.group(2).upper() == "N"
        if not is_n and cont == "":
            found = cont_of.get((cne, name[: tail.start()]), set())
            if len(found) != 1:
                continue
            cont = min(found)
        if is_n != (cont == ""):
            continue
        units = int(round(float(text) * 100000))
        if parse_units(text) != units:
            raise SystemExit(f"verify: float/decimal disagreement for {text!r}")
        t = datetime.fromisoformat(r["pas_de_temps_concerne_mtu"])
        if t.minute or t.second or t.utcoffset().total_seconds() != 0:
            raise SystemExit(f"verify: non-hourly or non-UTC MTU {r['pas_de_temps_concerne_mtu']!r}")
        hour = int(t.timestamp()) // 3600
        per_key.setdefault((ds.group(1).lower(), cne, cont), {}).setdefault(hour, []).append((name, units))
    out = {}
    for cne, cont in sorted({(c, k) for _, c, k in per_key}):
        e = per_key.get(("exp", cne, cont), {})
        i = per_key.get(("imp", cne, cont), {})
        direction, chosen = ("exp", e) if len(e) >= len(i) else ("imp", i)
        names = Counter(nm for items in chosen.values() for nm in {x for x, _ in items})
        rank = sorted(names, key=lambda nm: (-names[nm], nm))
        values = []
        for hour in sorted(chosen):
            items = chosen[hour]
            best = min(items, key=lambda it: (rank.index(it[0]), it[1]))
            values.append(best[1])
        if len(values) < MIN_HOURS or len(set(values)) < 2:
            continue
        state = "N" if cont == "" else "N1"
        sample = re.sub(r"[^A-Za-z0-9_-]", "_", f"{direction}_{state}_{cne}__{cont or 'none'}")
        out[sample] = (values, {"direction": direction, "cne_eic": cne, "contingency_eic": cont or None})
    return out


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    expected = verify_derive(download_dir)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit("verify: empty index")
    by_name = {}
    for row in rows:
        for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                    "element_size_bytes", "sample_size_bytes", "value_count"):
            if key not in row:
                raise SystemExit(f"verify: index row lacks {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            raise SystemExit(f"verify: bad index typing in {row['sample_path']}")
        name = Path(row["sample_path"]).stem
        if name in by_name:
            raise SystemExit(f"verify: duplicate index entry {name}")
        by_name[name] = row
    if set(by_name) != set(expected):
        raise SystemExit(
            f"verify: sample set mismatch; index-only={sorted(set(by_name) - set(expected))[:5]} "
            f"derived-only={sorted(set(expected) - set(by_name))[:5]}"
        )
    on_disk = {p.stem for p in samples_dir.glob("*.bin")}
    if on_disk != set(expected):
        raise SystemExit("verify: sample directory contains files not in the derived set (or misses some)")
    total_bytes = 0
    total_values = 0
    counts = []
    for name, (values, meta) in sorted(expected.items()):
        row = by_name[name]
        path = data_root / row["sample_path"]
        payload = path.read_bytes()
        if payload != struct.pack(f"<{len(values)}i", *values):
            raise SystemExit(f"verify: payload mismatch for {name}")
        decoded = [v for (v,) in struct.iter_unpack("<i", payload)]
        if len(set(decoded)) < 2:
            raise SystemExit(f"verify: constant sample {name}")
        if max(abs(v) for v in decoded) > MAX_ABS_UNITS:
            raise SystemExit(f"verify: out-of-range PTDF in {name}")
        if sum(1 for v in decoded if v == 0) == len(decoded):
            raise SystemExit(f"verify: all-zero sample {name}")
        checks = {
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "min": min(values),
            "max": max(values),
            "direction": meta["direction"],
            "cne_eic": meta["cne_eic"],
            "contingency_eic": meta["contingency_eic"],
        }
        for key, value in checks.items():
            if row.get(key) != value:
                raise SystemExit(f"verify: index {key} mismatch for {name}: {row.get(key)!r} != {value!r}")
        total_bytes += len(payload)
        total_values += len(values)
        counts.append(len(values))
    counts.sort()
    median = counts[len(counts) // 2]
    if median < 1000:
        raise SystemExit(f"verify: median value count {median} < 1000")
    if total_values < 10000 and total_bytes < 100_000:
        raise SystemExit("verify: below aggregate floor")
    series = [s for s in manifest["series"] if s.get("id") == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("verify: manifest must declare exactly one ptdf series")
    s = series[0]
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"verify: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(expected)}/{total_bytes}"
        )
    # the full value distribution must not collapse to a few levels
    all_distinct = len({v for name in expected for v in expected[name][0]})
    if all_distinct < 1000:
        raise SystemExit(f"verify: only {all_distinct} distinct PTDF values across the series")
    print(
        f"verify_ok samples={len(expected)} values={total_values} bytes={total_bytes} "
        f"median_values={median} distinct_values={all_distinct}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-file")
    p.add_argument("--path", required=True)
    p.add_argument("--month", required=True)
    p.add_argument("--expected-rows", type=int, required=True)
    p = sub.add_parser("validate-meta")
    p.add_argument("--path", required=True)
    p.add_argument("--dataset", required=True)
    p = sub.add_parser("list-months")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "validate-file":
        n = validate_file(Path(args.path), args.month, args.expected_rows)
        print(f"file_ok path={args.path} rows={n}")
    elif args.cmd == "validate-meta":
        validate_meta(Path(args.path), args.dataset)
    elif args.cmd == "list-months":
        for dataset, month, expected in MONTHS:
            print(f"{dataset} {month} {expected}")
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
