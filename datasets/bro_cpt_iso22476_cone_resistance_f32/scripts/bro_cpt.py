#!/usr/bin/env python3
"""BRO CPT (IMBRO, ISO 22476-1) discovery, payload validation and build.

Pure standard library. Network I/O is done by curl in the shell scripts; this
module only parses files that are already local.

Subcommands
  discover  parse characteristics-search XML responses -> sources.tsv
  validate  check every downloaded object XML -> download_manifest.tsv
  build     decode cptResult values -> float32 samples + samples.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "bro_cpt_iso22476_cone_resistance_f32"
NS = {
    "ds": "http://www.broservices.nl/xsd/dscpt/1.1",
    "cptcommon": "http://www.broservices.nl/xsd/cptcommon/1.1",
    "brocom": "http://www.broservices.nl/xsd/brocommon/3.0",
    "swe": "http://www.opengis.net/swe/2.0",
}
# ParametersType sequence of the cptcommon 1.1 XSD
# (https://schema.broservices.nl/xsd/cptcommon/1.1/cptcommon.xsd); the
# cptResult values record has exactly these 25 fields in this order.
PARAMETERS = [
    "penetrationLength", "depth", "elapsedTime", "coneResistance",
    "correctedConeResistance", "netConeResistance", "magneticFieldStrengthX",
    "magneticFieldStrengthY", "magneticFieldStrengthZ",
    "magneticFieldStrengthTotal", "electricalConductivity", "inclinationEW",
    "inclinationNS", "inclinationX", "inclinationY", "inclinationResultant",
    "magneticInclination", "magneticDeclination", "localFriction", "poreRatio",
    "temperature", "porePressureU1", "porePressureU2", "porePressureU3",
    "frictionRatio",
]
COL_QC = PARAMETERS.index("coneResistance")  # 3
COL_FS = PARAMETERS.index("localFriction")  # 18
SENTINEL = Decimal("-999999")
MIN_PENETRATED_M = Decimal("20.0")
MIN_DISTINCT = 10

SERIES_QC_FINE = "cpt_cone_resistance_qc_res0001mpa_f32"
SERIES_QC_COARSE = "cpt_cone_resistance_qc_res001mpa_f32"
SERIES_FS = "cpt_local_friction_fs_res0001mpa_f32"
SERIES_ORDER = [SERIES_QC_FINE, SERIES_QC_COARSE, SERIES_FS]
SOURCES_HEADER = [
    "bro_id", "object_registration_time", "final_depth_m",
    "predrilled_depth_m", "penetrated_m", "quality_class",
]


def q(tag: str) -> str:
    prefix, local = tag.split(":")
    return "{%s}%s" % (NS[prefix], local)


# ---------------------------------------------------------------- discover
def cmd_discover(args: argparse.Namespace) -> None:
    files = sorted(Path(args.searches).glob("search_*.xml"))
    if len(files) != 12:
        raise SystemExit(f"expected 12 half-month search responses, found {len(files)}")
    rows: dict[str, list[str]] = {}
    seen = 0
    excluded = {"deregistered": 0, "under_review": 0, "shallow": 0}
    for f in files:
        root = ET.parse(f).getroot()
        if root.tag != q("ds:dispatchCharacteristicsResponse"):
            raise SystemExit(f"{f}: unexpected root {root.tag}")
        n_docs = int(root.findtext(q("ds:numberOfDocuments")))
        docs = root.findall(f"{q('ds:dispatchDocument')}/{q('ds:CPT_C')}")
        if n_docs != len(docs) or n_docs >= 2000:
            raise SystemExit(f"{f}: numberOfDocuments={n_docs} parsed={len(docs)} (2000 is the server cap)")
        for d in docs:
            seen += 1
            bro_id = d.findtext(q("brocom:broId"))
            if d.findtext(q("ds:cptStandard")) != "ISO22476D1":
                raise SystemExit(f"{bro_id}: unexpected cptStandard")
            if d.findtext(q("brocom:qualityRegime")) != "IMBRO":
                raise SystemExit(f"{bro_id}: unexpected qualityRegime")
            if d.findtext(q("brocom:deregistered")) != "nee":
                excluded["deregistered"] += 1
                continue
            if d.findtext(q("brocom:underReview")) != "nee":
                excluded["under_review"] += 1
                continue
            final = Decimal(d.findtext(q("ds:finalDepth")))
            pre = Decimal(d.findtext(q("ds:predrilledDepth")) or "0")
            pen = final - pre
            if pen < MIN_PENETRATED_M:
                excluded["shallow"] += 1
                continue
            rows[bro_id] = [
                bro_id, d.findtext(q("brocom:objectRegistrationTime")), str(final),
                str(pre), str(pen), d.findtext(q("ds:qualityClass")) or "",
            ]
    out = Path(args.out)
    with out.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(SOURCES_HEADER) + "\n")
        for bro_id in sorted(rows):
            fh.write("\t".join(rows[bro_id]) + "\n")
    print(f"characteristics_seen={seen} unique_selected={len(rows)} excluded={excluded}")


def read_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        raise SystemExit("sources.tsv header mismatch")
    out = [dict(zip(SOURCES_HEADER, ln.split("\t"))) for ln in lines[1:] if ln]
    ids = [r["bro_id"] for r in out]
    if len(set(ids)) != len(ids) or ids != sorted(ids):
        raise SystemExit("sources.tsv must hold unique, sorted broIds")
    return out


# ---------------------------------------------------------------- parsing
class CptError(Exception):
    pass


def parse_object(path: Path, bro_id: str) -> dict:
    """Parse one dispatchDataResponse; return flags and the raw value rows."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise CptError(f"XML parse error: {exc}") from exc
    if root.tag != q("ds:dispatchDataResponse"):
        raise CptError(f"unexpected root {root.tag}")
    obj = root.find(f"{q('ds:dispatchDocument')}/{q('ds:CPT_O')}")
    if obj is None:
        raise CptError("no CPT_O (registered object) in response")
    if obj.findtext(q("brocom:broId")) != bro_id:
        raise CptError("broId mismatch")
    if obj.findtext(q("brocom:qualityRegime")) != "IMBRO":
        raise CptError("qualityRegime is not IMBRO")
    if obj.findtext(q("ds:cptStandard")) != "ISO22476D1":
        raise CptError("cptStandard is not ISO22476D1")
    survey = obj.find(q("ds:conePenetrometerSurvey"))
    params_el = survey.find(q("cptcommon:parameters"))
    params = [(c.tag.split("}")[1], (c.text or "").strip()) for c in params_el]
    if [p for p, _ in params] != PARAMETERS:
        raise CptError("parameters element does not follow the 25-field record")
    flags = {p: v == "ja" for p, v in params}
    result = survey.find(f"{q('cptcommon:conePenetrationTest')}/{q('cptcommon:cptResult')}")
    enc = result.find(f"{q('swe:encoding')}/{q('swe:TextEncoding')}")
    dec, tok, blk = enc.get("decimalSeparator"), enc.get("tokenSeparator"), enc.get("blockSeparator")
    if (dec, tok, blk) != (".", ",", ";"):
        raise CptError(f"unexpected TextEncoding {dec!r} {tok!r} {blk!r}")
    text = (result.findtext(q("cptcommon:values")) or "").strip()
    rows = [r.split(",") for r in text.split(";") if r.strip()]
    if not rows:
        raise CptError("empty cptResult values")
    for r in rows:
        if len(r) != 25:
            raise CptError(f"row with {len(r)} fields")
    return {"flags": flags, "rows": rows}


def column(rows: list[list[str]], idx: int) -> list[str]:
    """Non-sentinel tokens of one column, in source row order."""
    out = []
    for r in rows:
        tok = r[idx].strip()
        try:
            v = Decimal(tok)
        except InvalidOperation as exc:
            raise CptError(f"non-numeric token {tok!r}") from exc
        if v == SENTINEL:
            continue
        if not v.is_finite():
            raise CptError(f"non-finite token {tok!r}")
        out.append(tok)
    return out


def lattice(tokens: list[str]) -> str:
    """Classify the reporting resolution of one profile column (MPa)."""
    milli = []
    for t in tokens:
        v = Decimal(t)
        if v.as_tuple().exponent < -3 and v != v.quantize(Decimal("0.001")):
            return "finer"
        milli.append(int(v * 1000))
    n = len(milli)
    if sum(1 for m in milli if m % 100 == 0) * 2 >= n:
        return "0.1"
    if sum(1 for m in milli if m % 10 == 0) * 2 >= n:
        return "0.01"
    return "0.001"


def to_f32_bytes(tokens: list[str]) -> bytes:
    return struct.pack("<%df" % len(tokens), *(float(t) for t in tokens))


def decide(parsed: dict) -> dict[str, tuple[list[str], str]]:
    """Return {series_id: (tokens, lattice)} plus exclusion reasons."""
    out: dict = {"_reasons": []}
    rows, flags = parsed["rows"], parsed["flags"]
    if not flags["coneResistance"]:
        out["_reasons"].append("qc_flag_nee")
    else:
        qc = column(rows, COL_QC)
        lat = lattice(qc) if qc else "empty"
        if len(set(qc)) < MIN_DISTINCT:
            out["_reasons"].append("qc_degenerate")
        elif lat == "0.001":
            out[SERIES_QC_FINE] = (qc, lat)
        elif lat == "0.01":
            out[SERIES_QC_COARSE] = (qc, lat)
        else:
            out["_reasons"].append(f"qc_lattice_{lat}")
    if not flags["localFriction"]:
        out["_reasons"].append("fs_flag_nee")
    else:
        fs = column(rows, COL_FS)
        lat = lattice(fs) if fs else "empty"
        if len(set(fs)) < MIN_DISTINCT:
            out["_reasons"].append("fs_degenerate")
        elif lat == "0.001":
            out[SERIES_FS] = (fs, lat)
        else:
            out["_reasons"].append(f"fs_lattice_{lat}")
    return out


# ---------------------------------------------------------------- validate
def cmd_validate(args: argparse.Namespace) -> None:
    sources = read_sources(Path(args.sources))
    obj_dir = Path(args.objects)
    bad = []
    total = 0
    with Path(args.manifest_out).open("w", encoding="utf-8") as fh:
        fh.write("bro_id\tsize_bytes\tsha256\trows\tqc_flag\tfs_flag\n")
        for s in sources:
            p = obj_dir / f"{s['bro_id']}.xml"
            try:
                if not p.is_file():
                    raise CptError("missing")
                parsed = parse_object(p, s["bro_id"])
                column(parsed["rows"], COL_QC)
            except CptError as exc:
                bad.append((s["bro_id"], str(exc)))
                continue
            data = p.read_bytes()
            total += len(data)
            fh.write(
                f"{s['bro_id']}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\t"
                f"{len(parsed['rows'])}\t{int(parsed['flags']['coneResistance'])}\t"
                f"{int(parsed['flags']['localFriction'])}\n"
            )
    for b in bad[:20]:
        print(f"invalid {b[0]}: {b[1]}", file=sys.stderr)
    print(f"validated objects={len(sources) - len(bad)} invalid={len(bad)} bytes={total}")
    if bad:
        raise SystemExit(1)


# ---------------------------------------------------------------- build
def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    sources = read_sources(Path(args.sources))
    obj_dir = data_root / "downloads" / DATASET_ID / "objects"
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    for sid in SERIES_ORDER:
        d = samples_root / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    reasons: dict[str, int] = {}
    per_series = {sid: {"samples": 0, "values": 0, "bytes": 0} for sid in SERIES_ORDER}
    rows_out = []
    seen_keys: dict[str, str] = {}
    duplicates: dict[str, str] = {}
    for i, s in enumerate(sources):
        bro_id = s["bro_id"]
        parsed = parse_object(obj_dir / f"{bro_id}.xml", bro_id)
        # Double registrations: the same measurement delivered under a second
        # broId. Keep the first broId (sorted order) whose qc and fs columns
        # are token-identical; drop later copies from every series.
        dup_key = hashlib.sha256(repr((column(parsed["rows"], COL_QC),
                                       column(parsed["rows"], COL_FS))).encode()).hexdigest()
        if dup_key in seen_keys:
            reasons["duplicate_registration"] = reasons.get("duplicate_registration", 0) + 1
            duplicates[bro_id] = seen_keys[dup_key]
            continue
        seen_keys[dup_key] = bro_id
        dec = decide(parsed)
        for r in dec["_reasons"]:
            reasons[r] = reasons.get(r, 0) + 1
        for sid in SERIES_ORDER:
            if sid not in dec:
                continue
            tokens, lat = dec[sid]
            payload = to_f32_bytes(tokens)
            stored = struct.unpack("<%df" % len(tokens), payload)
            rel = Path("samples") / DATASET_ID / sid / f"{bro_id}.bin"
            (data_root / rel).write_bytes(payload)
            per_series[sid]["samples"] += 1
            per_series[sid]["values"] += len(tokens)
            per_series[sid]["bytes"] += len(payload)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(tokens),
                "source_bro_id": bro_id,
                "source_url": f"https://publiek.broservices.nl/sr/cpt/v1/objects/{bro_id}",
                "source_rows": len(parsed["rows"]),
                "reporting_lattice_mpa": lat,
                "min": min(stored),
                "max": max(stored),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        if (i + 1) % 500 == 0:
            print(f"processed {i + 1}/{len(sources)}", flush=True)
    rows_out.sort(key=lambda r: (SERIES_ORDER.index(r["series_id"]), r["source_bro_id"]))
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    for sid, st in per_series.items():
        counts = sorted(r["value_count"] for r in rows_out if r["series_id"] == sid)
        st["median_values"] = counts[len(counts) // 2] if counts else 0
    stats = {
        "dataset_id": DATASET_ID,
        "sources": len(sources),
        "exclusion_reasons": dict(sorted(reasons.items())),
        "duplicate_of": dict(sorted(duplicates.items())),
        "series": per_series,
        "total_samples": len(rows_out),
        "total_values": sum(st["values"] for st in per_series.values()),
        "total_bytes": sum(st["bytes"] for st in per_series.values()),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--searches", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--sources", required=True)
    p.add_argument("--objects", required=True)
    p.add_argument("--manifest-out", required=True)
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"discover": cmd_discover, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
