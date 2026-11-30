#!/usr/bin/env python3
"""Mars 2020 RIMFAX raw EDR helper (pure standard library).

Subcommands:
  candidates  (discover)  list every traverse (XM*) EDR .DAT of data_raw from the
                          bundle MD5 manifest, with the per-sol listing size
  finalize    (discover)  read every candidate's PDS4 label, keep the config-26
                          traverse soundings, write sources.tsv
  validate    (download)  check every downloaded DAT/label against sources.tsv
  build       (build)     decode each DAT (big-endian int16) to one LE int16 sample

The PDS4 label is the authority for every selection keyword; file-name codes are
only reported as a cross-check.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_rimfax_shallow_sweep_i16"
SERIES_ID = "rimfax_config26_traverse_sweep_i16"
BASE_URL = "https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/data_raw"
REPETITIONS = 305
RECORD_BYTES = REPETITIONS * 2
NS = {
    "pds": "http://pds.nasa.gov/pds4/pds/v1",
    "m": "http://pds.nasa.gov/pds4/mission/mars2020/v1",
    "msn": "http://pds.nasa.gov/pds4/msn_surface/v1",
}
NAME_RE = re.compile(r"XM\d_(\d{4})_(\d{10})EDR\d{7}[0-9A-Z_]{4}_([0-9A-F]{2})([A-Z0-9])1rfax\d{5}J\d{2}\.DAT")
SOURCE_FIELDS = [
    "ordinal", "product_id", "sol", "sclk", "dat_name", "dat_url", "dat_bytes", "dat_md5",
    "xml_name", "xml_url", "xml_md5", "records", "decimation", "group_spacing", "start_utc",
    "lid", "version_id", "product_completion_status",
]
# Exact label values required for the kept configuration.
REQUIRED = {
    "config_id": "26",
    "gate_frequency": "12.5",
    "number_of_samples": "305",
    "number_of_sweeps": "32",
    "start_frequency": "150",
    "stop_frequency": "1200",
    "sweep_time": "3.125",
    "rx_attenuation": "31",
    "tx_attenuation": "31",
    "calibration": "false",
    "receive_only": "false",
    "lis_soundings": "0",
    "rx_delay": "0",
    "tx_delay": "0",
}


def text(root: ET.Element, path: str) -> str | None:
    node = root.find(path, NS)
    return None if node is None or node.text is None else node.text.strip()


def parse_label(raw: bytes) -> dict:
    """Return the selection keywords and table layout of one RIMFAX EDR label."""
    root = ET.fromstring(raw)
    rp = "pds:Observation_Area/pds:Mission_Area/m:Mars2020_Parameters/m:RIMFAX_Parameters/m:"
    lab = {k: text(root, rp + k) for k in list(REQUIRED) + ["decimation", "group_spacing", "number_of_soundings"]}
    lab["lid"] = text(root, "pds:Identification_Area/pds:logical_identifier")
    lab["version_id"] = text(root, "pds:Identification_Area/pds:version_id")
    lab["sol"] = text(root, "pds:Observation_Area/pds:Mission_Area/m:Mars2020_Parameters/m:Observation_Information/m:sol_number")
    lab["sclk"] = text(root, "pds:Observation_Area/pds:Mission_Area/m:Mars2020_Parameters/m:Observation_Information/m:spacecraft_clock_start")
    lab["start_utc"] = text(root, "pds:Observation_Area/pds:Time_Coordinates/pds:start_date_time")
    lab["product_completion_status"] = text(
        root, "pds:Observation_Area/pds:Discipline_Area/msn:Surface_Mission_Information/msn:Telemetry/msn:product_completion_status")
    fa = root.findall("pds:File_Area_Observational", NS)
    lab["file_areas"] = len(fa)
    if fa:
        lab["file_name"] = text(fa[0], "pds:File/pds:file_name")
        tables = fa[0].findall("pds:Table_Binary", NS)
        lab["tables"] = len(tables)
        if tables:
            t = tables[0]
            lab["offset"] = text(t, "pds:offset")
            lab["records"] = text(t, "pds:records")
            lab["record_length"] = text(t, "pds:Record_Binary/pds:record_length")
            lab["fields"] = text(t, "pds:Record_Binary/pds:fields")
            lab["groups"] = text(t, "pds:Record_Binary/pds:groups")
            g = "pds:Record_Binary/pds:Group_Field_Binary/"
            lab["repetitions"] = text(t, g + "pds:repetitions")
            lab["group_location"] = text(t, g + "pds:group_location")
            lab["group_length"] = text(t, g + "pds:group_length")
            lab["field_location"] = text(t, g + "pds:Field_Binary/pds:field_location")
            lab["data_type"] = text(t, g + "pds:Field_Binary/pds:data_type")
            lab["field_length"] = text(t, g + "pds:Field_Binary/pds:field_length")
            lab["unit"] = text(t, g + "pds:Field_Binary/pds:unit")
    return lab


def label_problems(lab: dict) -> list[str]:
    """Empty list when the label describes a config-26 traverse sounding table."""
    bad = [f"{k}={lab.get(k)!r}" for k, v in REQUIRED.items() if lab.get(k) != v]
    layout = {
        "file_areas": 1, "tables": 1, "offset": "0", "record_length": str(RECORD_BYTES), "fields": "0",
        "groups": "1", "repetitions": str(REPETITIONS), "group_location": "1", "group_length": str(RECORD_BYTES),
        "field_location": "1", "data_type": "SignedMSB2", "field_length": "2", "unit": "DN",
    }
    bad += [f"{k}={lab.get(k)!r}" for k, v in layout.items() if lab.get(k) != v]
    try:
        records = int(lab.get("records") or 0)
        if records < 1:
            bad.append("records<1")
        if lab.get("number_of_soundings") != str(records):
            bad.append("number_of_soundings!=records")
        if int(lab.get("group_spacing") or 0) <= 0:
            bad.append("group_spacing<=0 (stationary)")
    except ValueError:
        bad.append("non-integer records/group_spacing")
    if lab.get("decimation") not in ("0", "1"):
        bad.append(f"decimation={lab.get('decimation')!r}")
    return bad


def decode(raw: bytes) -> array.array:
    values = array.array("h")
    values.frombytes(raw)
    if sys.byteorder == "little":
        values.byteswap()
    return values


def quality(values: array.array) -> dict:
    counts = collections.Counter(values)
    dom = counts.most_common(1)[0][1]
    rows = len(values) // REPETITIONS
    const_rows = sum(1 for i in range(rows) if min(values[i * REPETITIONS:(i + 1) * REPETITIONS]) ==
                     max(values[i * REPETITIONS:(i + 1) * REPETITIONS]))
    return {"min": min(values), "max": max(values), "distinct_values": len(counts),
            "dominant_fraction": round(dom / len(values), 6), "constant_rows": const_rows}


def quality_reject(q: dict, values: int) -> str:
    if q["distinct_values"] < 64:
        return "fewer than 64 distinct values"
    if q["dominant_fraction"] > 0.5:
        return "one value above 50% of samples"
    if q["constant_rows"] * REPETITIONS * 2 > values:
        return "more than half the soundings constant"
    return ""


# ----------------------------------------------------------------- discovery
def read_md5_manifest(path: str) -> dict[str, str]:
    out = {}
    for line in open(path, encoding="latin-1"):
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9A-Fa-f]{32}", parts[0]):
            out[parts[1].replace("\\", "/").lstrip("/")] = parts[0].lower()
    return out


def read_listings(listing_dir: str) -> dict[str, int]:
    sizes = {}
    for f in Path(listing_dir).glob("sol_*.html"):
        t = f.read_text(encoding="latin-1").replace("<br>", "\n")
        for m in re.finditer(r"\s(\d+)\s+<A HREF=\"[^\"]+\">([^<]+)</A>", t, re.I):
            sizes[f"data_raw/{f.stem}/{m[2]}"] = int(m[1])
    return sizes


def cmd_candidates(args: argparse.Namespace) -> None:
    md5 = read_md5_manifest(args.md5)
    sizes = read_listings(args.listings)
    cands = []
    for path in sorted(md5):
        parts = path.split("/")
        if len(parts) != 3 or parts[0] != "data_raw" or not parts[2].startswith("XM") or not parts[2].endswith(".DAT"):
            continue
        if "EDR" not in parts[2]:
            continue
        xml = path[:-4] + ".xml"
        if xml not in md5:
            raise SystemExit(f"no label in MD5 manifest for {path}")
        if path not in sizes:
            raise SystemExit(f"{path} missing from sol listing")
        cands.append((parts[1], parts[2], sizes[path], md5[path], md5[xml]))
    with open(args.out, "w", encoding="utf-8") as fh:
        for c in cands:
            fh.write("\t".join(map(str, c)) + "\n")
    print(f"traverse_edr_candidates={len(cands)} bytes={sum(c[2] for c in cands)}")


def cmd_finalize(args: argparse.Namespace) -> None:
    label_dir = Path(args.labels)
    inventory = set()
    for line in open(args.inventory, encoding="utf-8"):
        parts = line.strip().split(",")
        if len(parts) == 2:
            inventory.add(parts[1].strip())
    kept, reasons, code_cross = [], collections.Counter(), collections.Counter()
    for line in open(args.candidates, encoding="utf-8"):
        sol_dir, dat, size, dat_md5, xml_md5 = line.rstrip("\n").split("\t")
        xml = dat[:-4] + ".xml"
        raw = (label_dir / xml).read_bytes()
        if hashlib.md5(raw).hexdigest() != xml_md5:
            raise SystemExit(f"{xml}: label MD5 differs from the bundle manifest")
        lab = parse_label(raw)
        m = NAME_RE.fullmatch(dat)
        code = m[3] if m else "??"
        bad = label_problems(lab)
        is26 = lab.get("config_id") == "26"
        code_cross[(code == "1A", is26)] += 1
        if bad:
            reasons[bad[0].split("=")[0]] += 1
            continue
        if lab["file_name"] != dat or int(lab["records"]) * RECORD_BYTES != int(size):
            raise SystemExit(f"{dat}: label file_name/records inconsistent with listing size {size}")
        if lab["product_completion_status"] != "COMPLETE_CHECKSUM_PASS":
            reasons["incomplete_product"] += 1
            continue
        lidvid = f"{lab['lid']}::{lab['version_id']}"
        if lidvid not in inventory:
            raise SystemExit(f"{dat}: {lidvid} not in collection inventory")
        if int(lab["sol"]) != int(sol_dir[4:]) or (m and int(m[1]) != int(lab["sol"])):
            raise SystemExit(f"{dat}: sol mismatch")
        kept.append({
            "product_id": dat[:-4].lower(), "sol": int(lab["sol"]), "sclk": int(lab["sclk"]), "dat_name": dat,
            "dat_url": f"{BASE_URL}/{sol_dir}/{dat}", "dat_bytes": int(size), "dat_md5": dat_md5,
            "xml_name": xml, "xml_url": f"{BASE_URL}/{sol_dir}/{xml}", "xml_md5": xml_md5,
            "records": int(lab["records"]), "decimation": int(lab["decimation"]),
            "group_spacing": int(lab["group_spacing"]), "start_utc": lab["start_utc"], "lid": lab["lid"],
            "version_id": lab["version_id"], "product_completion_status": lab["product_completion_status"],
        })
    kept.sort(key=lambda r: (r["sol"], r["sclk"], r["dat_name"]))
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SOURCE_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for i, r in enumerate(kept, 1):
            w.writerow({"ordinal": i, **r})
    print(f"kept={len(kept)} bytes={sum(r['dat_bytes'] for r in kept)} sols={len({r['sol'] for r in kept})}")
    print("first_rejection_reason_counts=" + json.dumps(dict(reasons.most_common()), sort_keys=True))
    print("filename_code_1A_vs_label_config26=" + json.dumps({f"code1A={a},cfg26={b}": n for (a, b), n in code_cross.items()}))


# ----------------------------------------------------------------- download / build
def load_sources(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def check_product(src: dict, ddir: Path) -> tuple[bytes, dict]:
    """Validate one downloaded product pair; return DAT bytes and its label."""
    dat = (ddir / src["dat_name"]).read_bytes()
    xml = (ddir / src["xml_name"]).read_bytes()
    if len(dat) != int(src["dat_bytes"]) or hashlib.md5(dat).hexdigest() != src["dat_md5"]:
        raise SystemExit(f"{src['dat_name']}: size/MD5 mismatch")
    if hashlib.md5(xml).hexdigest() != src["xml_md5"]:
        raise SystemExit(f"{src['xml_name']}: MD5 mismatch")
    lab = parse_label(xml)
    bad = label_problems(lab)
    if bad:
        raise SystemExit(f"{src['xml_name']}: label outside configuration: {bad}")
    if lab["file_name"] != src["dat_name"] or lab["records"] != src["records"] or int(lab["records"]) * RECORD_BYTES != len(dat):
        raise SystemExit(f"{src['dat_name']}: label records/file_name do not match the DAT")
    return dat, lab


def cmd_validate(args: argparse.Namespace) -> None:
    sources = load_sources(args.sources)
    ddir = Path(args.download_dir)
    recs = []
    for src in sources:
        dat, _ = check_product(src, ddir)
        values = decode(dat)
        if min(values) == max(values):
            raise SystemExit(f"{src['dat_name']}: constant payload")
        recs.append({"dat_name": src["dat_name"], "bytes": len(dat), "md5": src["dat_md5"],
                     "sha256": hashlib.sha256(dat).hexdigest()})
    inv = {"candidate_id": DATASET_ID, "products": len(recs), "dat_bytes": sum(r["bytes"] for r in recs),
           "sources_sha256": hashlib.sha256(Path(args.sources).read_bytes()).hexdigest(), "records": recs}
    (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"validated_products={inv['products']} dat_bytes={inv['dat_bytes']}")


def cmd_build(args: argparse.Namespace) -> None:
    sources = load_sources(args.sources)
    ddir = Path(args.download_dir)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root).resolve()
    samples_dir.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*.bin"):
        stale.unlink()
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    rows, rejected = [], []
    for src in sources:
        dat, lab = check_product(src, ddir)
        values = decode(dat)
        q = quality(values)
        why = quality_reject(q, len(values))
        if why:
            rejected.append({"product_id": src["product_id"], "reason": why, **q})
            print(f"quality_reject {src['product_id']} {why}")
            continue
        if sys.byteorder != "little":
            values.byteswap()
        payload = values.tobytes()
        out = samples_dir / f"{int(src['ordinal']):04d}_{src['product_id']}.bin"
        out.write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(data_root)),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(values),
            "soundings": int(lab["records"]), "samples_per_sounding": REPETITIONS,
            "product_id": src["product_id"], "sol": int(src["sol"]), "sclk": int(src["sclk"]),
            "decimation": int(src["decimation"]), "source_md5": src["dat_md5"],
            "sha256": hashlib.sha256(payload).hexdigest(), **q,
        })
    with open(args.index, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned_products": len(sources),
        "samples": len(rows), "quality_rejected": rejected,
        "total_values": sum(r["value_count"] for r in rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_soundings": sum(r["soundings"] for r in rows),
        "distinct_sols": len({r["sol"] for r in rows}),
        "sol_min": min(r["sol"] for r in rows), "sol_max": max(r["sol"] for r in rows),
        "value_min": min(r["min"] for r in rows), "value_max": max(r["max"] for r in rows),
        "median_value_count": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "median_distinct_values": sorted(r["distinct_values"] for r in rows)[len(rows) // 2],
        "max_dominant_fraction": max(r["dominant_fraction"] for r in rows),
        "products_with_constant_rows": sum(1 for r in rows if r["constant_rows"]),
        "total_constant_rows": sum(r["constant_rows"] for r in rows),
        "sources_sha256": hashlib.sha256(Path(args.sources).read_bytes()).hexdigest(),
    }
    Path(args.stats).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "quality_rejected"}, sort_keys=True))
    print(f"quality_rejected={len(rejected)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates")
    p.add_argument("--md5", required=True)
    p.add_argument("--listings", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("finalize")
    p.add_argument("--candidates", required=True)
    p.add_argument("--labels", required=True)
    p.add_argument("--inventory", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    for a in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    {"candidates": cmd_candidates, "finalize": cmd_finalize, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
