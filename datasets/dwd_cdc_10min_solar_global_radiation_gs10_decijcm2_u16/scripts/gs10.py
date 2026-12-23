#!/usr/bin/env python3
"""Build uint16 GS_10 samples from DWD CDC 10-minute solar station files.

Usage: gs10.py build <DATA_ROOT>

Input (local only): downloads/<id>/plan.tsv, download_inventory.tsv,
historical/*.zip, meta_data/*.zip, zehn_min_sd_Beschreibung_Stationen.txt.

Rules, per station historical product file (one zip = one natural record):
  * member: exactly one produkt_zehn_min_sd_<begin>_<end>_<id>.txt, latin-1,
    ';'-separated with whitespace padding, header (fields stripped)
    STATIONS_ID;MESS_DATUM;QN;DS_10;GS_10;SD_10;LS_10;eor.
  * every row: 8 fields, station id equal to the file's, MESS_DATUM 12
    digits, strictly increasing, last field 'eor'. Violations reject the file.
  * only rows whose date lies in the file-name period [begin, end] are
    considered (DWD pads the 2020-2025 files to 2025-12-31 with -999 rows
    after the station's last date). Rows outside are counted, with the count
    of non-missing GS among them (2,287 on 2026-12-23: leading rows before
    the begin date in two files), and dropped.
  * GS_10 '-999' is missing: dropped and counted. Any other value must match
    ^[0-9]+\\.[0-9]$ (non-negative, exactly one decimal). A negative value
    (pyranometer night offset) or another format rejects the whole file; no
    clamping. Conversion: int(round(float(x) * 10)) -> deci-J/cm^2, asserted
    0..65535.
  * keep a file when valid GS share within the period >= 0.90, valid values
    >= 10,000, distinct values >= 50, and no single value >= 80% of values.
  * DS_10, SD_10 and LS_10 are parsed only for the row-shape check and never
    emitted.
Output: samples/<id>/gs10_decijcm2_u16/station_<sid>_<begin>_<end>.bin (raw
little-endian uint16, row order), index/<id>/samples.jsonl,
filtered/<id>/ingest_stats.json.
"""
from __future__ import annotations

import array
import collections
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_10min_solar_global_radiation_gs10_decijcm2_u16"
SERIES_ID = "gs10_decijcm2_u16"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN", "DS_10", "GS_10", "SD_10", "LS_10", "eor"]
VALUE_RE = re.compile(r"[0-9]+\.[0-9]")
TS_RE = re.compile(r"[0-9]{12}")
MIN_SHARE = 0.90
MIN_VALID = 10_000
MIN_DISTINCT = 50
MAX_TOP_SHARE = 0.80


def read_tsv(p: Path) -> list[dict[str, str]]:
    lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    head = lines[0].split("\t")
    return [dict(zip(head, l.split("\t"))) for l in lines[1:]]


LAENDER = {
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
    "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
    "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
}


def station_names(p: Path) -> dict[str, str]:
    """Labels only. Rows are space-padded but not aligned to the ruler, so
    parse by tokens: six leading fields, the free-text name, then Bundesland."""
    out: dict[str, str] = {}
    if not p.exists():
        return out
    for line in p.read_text(encoding="latin-1").splitlines()[2:]:
        tok = line.split()
        if len(tok) >= 7 and re.fullmatch(r"\d{5}", tok[0]):
            li = max((i for i in range(7, len(tok)) if tok[i] in LAENDER), default=len(tok))
            out[tok[0]] = " ".join(tok[6:li])
    return out


def device_hint(meta_zip: Path, sid: str, begin: str, end: str) -> tuple[str, list[str]]:
    """Informational only: radiation device types listed for the period."""
    if not meta_zip.exists():
        return "no_device_metadata", []
    glob, dif = set(), set()
    with zipfile.ZipFile(meta_zip) as z:
        for m in z.namelist():
            if not m.endswith(".txt"):
                continue
            target = glob if m.startswith("Metadaten_Geraete_Globalstrahlung") else (
                dif if m.startswith("Metadaten_Geraete_Dif_Himmelsstrahlung") else None)
            if target is None:
                continue
            for line in z.read(m).decode("latin-1").splitlines()[1:]:
                f = [x.strip() for x in line.split(";")]
                if len(f) > 9 and f[6].isdigit() and f[7].isdigit() and f[6] <= end and f[7] >= begin:
                    target.add(f[8])
    if glob:
        cls = "global_pyranometer_listed"
    elif any("SCAPP" in d for d in dif):
        cls = "scapp_listed"
    elif dif:
        cls = "diffuse_pyranometer_only_listed"
    else:
        cls = "no_device_metadata"
    return cls, sorted(glob) + sorted("dif:" + d for d in dif)


def process(zpath: Path, sid: str, begin: str, end: str) -> dict:
    st = {"reject": None, "rows_total": 0, "rows_in_period": 0, "rows_outside": 0,
          "outside_valid": 0, "missing_dropped": 0, "negative": 0, "bad_format": 0,
          "qn": collections.Counter(), "step_not_10min": 0}
    with zipfile.ZipFile(zpath) as z:
        prod = [m for m in z.namelist() if re.fullmatch(r"produkt_zehn_min_sd_\d{8}_\d{8}_\d{5}\.txt", m)]
        if len(prod) != 1:
            st["reject"] = f"product members {prod}"
            return st
        st["member"] = prod[0]
        text = z.read(prod[0]).decode("latin-1")
    lines = text.splitlines()
    if [x.strip() for x in lines[0].split(";")] != HEADER:
        st["reject"] = f"header {lines[0]!r}"
        return st
    sid_int = int(sid)
    lo, hi = begin + "0000", end + "2350"
    prev = ""
    vals = array.array("H")
    for line in lines[1:]:
        if not line.strip():
            continue
        f = [x.strip() for x in line.split(";")]
        st["rows_total"] += 1
        if len(f) != 8 or f[7] != "eor" or not f[0].isdigit() or int(f[0]) != sid_int or not TS_RE.fullmatch(f[1]):
            st["reject"] = f"malformed row {line!r}"
            return st
        ts = f[1]
        if ts <= prev:
            st["reject"] = f"MESS_DATUM not strictly increasing at {ts}"
            return st
        prev = ts
        g = f[4]
        if ts < lo or ts > hi:
            st["rows_outside"] += 1
            if g != "-999":
                st["outside_valid"] += 1
            continue
        st["rows_in_period"] += 1
        st["qn"][f[2]] += 1
        if g == "-999":
            st["missing_dropped"] += 1
            continue
        if not VALUE_RE.fullmatch(g):
            if g.startswith("-"):
                st["negative"] += 1
            else:
                st["bad_format"] += 1
            continue
        v = int(round(float(g) * 10))
        if not 0 <= v <= 65535:
            st["bad_format"] += 1
            continue
        vals.append(v)
    st["values"] = vals
    n = len(vals)
    st["valid_share"] = n / st["rows_in_period"] if st["rows_in_period"] else 0.0
    if st["negative"]:
        st["reject"] = f"{st['negative']} negative GS_10 values"
    elif st["bad_format"]:
        st["reject"] = f"{st['bad_format']} GS_10 values not on the one-decimal lattice"
    elif st["valid_share"] < MIN_SHARE:
        st["reject"] = f"valid GS_10 share {st['valid_share']:.4f} < {MIN_SHARE}"
    elif n < MIN_VALID:
        st["reject"] = f"{n} valid values < {MIN_VALID}"
    else:
        hist = collections.Counter(vals)
        top_v, top_c = hist.most_common(1)[0]
        if len(hist) < MIN_DISTINCT:
            st["reject"] = f"{len(hist)} distinct values < {MIN_DISTINCT}"
        elif top_c / n >= MAX_TOP_SHARE:
            st["reject"] = f"value {top_v} at {top_c / n:.3f} >= {MAX_TOP_SHARE}"
        st["hist"] = hist
    return st


def build(root: Path) -> int:
    dl = root / "downloads" / DATASET_ID
    plan = read_tsv(dl / "plan.tsv")
    inv = {r["file_name"]: r for r in read_tsv(dl / "download_inventory.tsv")}
    names = station_names(dl / "zehn_min_sd_Beschreibung_Stationen.txt")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    if sys.byteorder != "little":
        raise SystemExit("big-endian host not supported")
    index, rejected = [], []
    totals = collections.Counter()
    hist_all = collections.Counter()
    by_class = collections.defaultdict(lambda: collections.Counter())
    by_window = collections.defaultdict(lambda: collections.Counter())
    for r in plan:
        name, sid, begin, end, window = r["file_name"], r["station_id"], r["name_begin"], r["name_end"], r["window"]
        if name not in inv:
            raise SystemExit(f"{name} missing from download_inventory.tsv")
        st = process(dl / "historical" / name, sid, begin, end)
        for k in ("rows_total", "rows_in_period", "rows_outside", "outside_valid", "missing_dropped", "negative", "bad_format"):
            totals[k] += st[k]
        if st["reject"]:
            rejected.append({"file_name": name, "reason": st["reject"],
                             "valid_share": round(st.get("valid_share", 0.0), 6),
                             "rows_in_period": st["rows_in_period"]})
            print(f"skip {name}: {st['reject']}")
            continue
        vals, hist = st["values"], st["hist"]
        data = vals.tobytes()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid}_{begin}_{end}.bin"
        (root / rel).write_bytes(data)
        cls, devices = device_hint(dl / "meta_data" / f"Meta_Daten_zehn_min_sd_{sid}.zip", sid, begin, end)
        n = len(vals)
        rec = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": n,
            "sha256": hashlib.sha256(data).hexdigest(),
            "min": min(vals), "max": max(vals), "distinct_values": len(hist),
            "zero_fraction": round(hist[0] / n, 6),
            "source_file": name, "source_member": st["member"], "source_zip_sha256": inv[name]["sha256"],
            "station_id": sid, "station_name": names.get(sid, ""), "window": window,
            "period_begin": begin, "period_end": end,
            "rows_in_period": st["rows_in_period"], "missing_dropped": st["missing_dropped"],
            "rows_outside_period_dropped": st["rows_outside"], "valid_share": round(st["valid_share"], 6),
            "qn_counts": dict(st["qn"]), "device_class_hint": cls, "device_types_listed": devices,
        }
        index.append(rec)
        hist_all.update(hist)
        for agg in (by_class[cls], by_window[window]):
            agg["samples"] += 1
            agg["values"] += n
            agg["zeros"] += hist[0]
            agg["sum_dJ"] += sum(vals)
            agg["max"] = max(agg["max"], rec["max"])
        totals["kept_values"] += n
        totals["kept_bytes"] += len(data)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in index:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")

    def summarize(d):
        return {k: {"samples": v["samples"], "values": v["values"],
                    "zero_fraction": round(v["zeros"] / v["values"], 4) if v["values"] else None,
                    "mean_nonzero_dJ": round(v["sum_dJ"] / max(1, v["values"] - v["zeros"]), 2),
                    "max": v["max"]} for k, v in sorted(d.items())}

    stats = {
        "dataset_id": DATASET_ID, "files_planned": len(plan), "files_kept": len(index),
        "files_rejected": len(rejected), "rejected": rejected, "totals": dict(totals),
        "by_window": summarize(by_window), "by_device_class_hint": summarize(by_class),
        "overall_zero_fraction": round(hist_all[0] / max(1, totals["kept_values"]), 6),
        "overall_distinct_values": len(hist_all),
        "value_quantiles_dJ": quantiles(hist_all),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("files_planned", "files_kept", "files_rejected", "totals",
                                             "by_window", "by_device_class_hint", "overall_zero_fraction")}, indent=1))
    if not index:
        raise SystemExit("no samples kept")
    return 0


def quantiles(hist: collections.Counter) -> dict[str, int]:
    n = sum(hist.values())
    out, acc, qs = {}, 0, [0.5, 0.75, 0.9, 0.99, 0.999, 1.0]
    for v in sorted(hist):
        acc += hist[v]
        while qs and acc >= qs[0] * n:
            out[f"q{qs.pop(0)}"] = v
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(build(Path(sys.argv[2])))
