#!/usr/bin/env python3
"""Validate NOMAD archive JSON responses and build float64 band-energy samples.

Subcommands:
  validate --archive=F --entry-id=ID --upload-id=U --mainfile=M --formula=X
      Used by download.sh before a response is accepted (semantic checks).
  build --entries entries.tsv --archives DIR --data-root DIR
      Emits one little-endian float64 sample per entry plus samples.jsonl.
  selftest
      Exercises the parser on a small synthetic archive.

Pure standard library. JSON numbers are the shortest round-trip repr of the
float64 that NOMAD stores, so float() reproduces the served value exactly.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "nomad_fhiaims_binaries_pbe_band_energies_f64"
SERIES_ID = "fhiaims_band_energies_f64"
LICENSE = "CC BY 4.0"
PROGRAM_VERSION = "071914"
ELEMENTARY_CHARGE = 1.602176634e-19
# Physical sanity window for energies in joules (about -1e6 eV .. +1e3 eV).
MIN_J = -1e6 * ELEMENTARY_CHARGE
MAX_J = 1e3 * ELEMENTARY_CHARGE
MAX_DOMINANT_FRACTION = 0.5


class InvalidArchive(Exception):
    pass


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise InvalidArchive(msg)


def parse_archive(doc: dict, entry_id: str, upload_id: str, mainfile: str, formula: str):
    """Return (values, shapes, meta) for one archive/query response."""
    _require(isinstance(doc, dict) and "data" in doc, "missing data")
    data = doc["data"]
    _require(doc.get("entry_id") == entry_id, f"entry_id mismatch {doc.get('entry_id')}")
    _require(data.get("entry_id") == entry_id, "data.entry_id mismatch")
    _require(data.get("upload_id") == upload_id, f"upload_id mismatch {data.get('upload_id')}")
    archive = data.get("archive")
    _require(isinstance(archive, dict), "missing archive")
    md = archive.get("metadata") or {}
    _require(md.get("license") == LICENSE, f"license is {md.get('license')!r}, expected {LICENSE!r}")
    _require(md.get("mainfile") == mainfile, f"mainfile mismatch {md.get('mainfile')}")
    _require(md.get("upload_id") == upload_id, "metadata.upload_id mismatch")
    # The formula label comes from the pinned search-index listing; the archive's
    # results.material.chemical_formula_reduced is normalised differently in
    # older-processed archives (e.g. "HLi" vs "H4Li4"), so it is recorded only.
    got_formula = ((archive.get("results") or {}).get("material") or {}).get("chemical_formula_reduced")
    _require(isinstance(got_formula, str) and got_formula, "missing results.material formula")
    runs = archive.get("run")
    _require(isinstance(runs, list) and len(runs) == 1, "expected exactly one run")
    run = runs[0]
    program = run.get("program") or {}
    _require(program.get("name") == "FHI-aims", f"program {program.get('name')}")
    _require(program.get("version") == PROGRAM_VERSION, f"program version {program.get('version')}")
    calcs = run.get("calculation")
    _require(isinstance(calcs, list) and len(calcs) >= 1, "no calculation")
    n_bs_total = sum(len(c.get("band_structure_electronic") or []) for c in calcs)
    _require(n_bs_total == 1, f"expected exactly one band_structure_electronic, got {n_bs_total}")
    bs_list = calcs[-1].get("band_structure_electronic") or []
    _require(len(bs_list) == 1, "last calculation does not hold the band structure")
    segments = bs_list[0].get("segment")
    _require(isinstance(segments, list) and len(segments) >= 1, "no segments")
    values: list[float] = []
    shapes = []
    n_spin = n_bands = None
    for si, seg in enumerate(segments):
        e = seg.get("energies")
        _require(isinstance(e, list) and len(e) >= 1, f"segment {si}: no energies")
        ns = len(e)
        nk = len(e[0])
        nb = len(e[0][0]) if nk else 0
        _require(nk >= 2 and nb >= 1, f"segment {si}: empty energies")
        if n_spin is None:
            n_spin, n_bands = ns, nb
        _require(ns == n_spin and nb == n_bands, f"segment {si}: spin/band count changes")
        for sp in e:
            _require(isinstance(sp, list) and len(sp) == nk, f"segment {si}: ragged k axis")
            for kv in sp:
                _require(isinstance(kv, list) and len(kv) == nb, f"segment {si}: ragged band axis")
                prev = -math.inf
                for v in kv:
                    _require(isinstance(v, (int, float)) and not isinstance(v, bool), "non-numeric energy")
                    f = float(v)
                    _require(math.isfinite(f), "non-finite energy")
                    _require(MIN_J <= f <= MAX_J, f"energy {f} J outside sanity window (unit change?)")
                    _require(f >= prev, f"segment {si}: bands not ascending within a k-point")
                    prev = f
                    values.append(f)
        shapes.append([ns, nk, nb])
    meta = {
        "n_segments": len(segments),
        "n_spin_channels": n_spin,
        "n_bands": n_bands,
        "segment_shapes": shapes,
        "archive_formula": got_formula,
    }
    return values, shapes, meta


def load_and_parse(path: Path, entry_id: str, upload_id: str, mainfile: str, formula: str):
    try:
        doc = json.loads(path.read_bytes())
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidArchive(f"invalid JSON: {exc}") from exc
    return parse_archive(doc, entry_id, upload_id, mainfile, formula)


def read_entries(path: Path):
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    _require(header[:5] == ["element_dir", "formula", "entry_id", "upload_id", "mainfile"], "bad entries header")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        cols = line.split("\t")
        rows.append(dict(zip(header, cols)))
    return rows


def pack_f64(values) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def series_stats(values):
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    dominant = max(counts.values())
    return len(counts), dominant / len(values)


def cmd_validate(args) -> int:
    try:
        values, shapes, meta = load_and_parse(Path(args.archive), args.entry_id, args.upload_id, args.mainfile, args.formula)
    except InvalidArchive as exc:
        print(f"INVALID {args.entry_id}: {exc}", file=sys.stderr)
        return 1
    print(f"valid entry={args.entry_id} values={len(values)} shape0={shapes[0]} segments={len(shapes)}")
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_root).resolve()
    entries = read_entries(Path(args.entries))
    archives = Path(args.archives)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if out_dir.exists():
        for old in out_dir.glob("*.bin"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    seen_hash = {}
    total_values = 0
    for e in entries:
        values, shapes, meta = load_and_parse(archives / f"{e['entry_id']}.json", e["entry_id"], e["upload_id"], e["mainfile"], e["formula"])
        payload = pack_f64(values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hash:
            raise SystemExit(f"duplicate band structure: {e['entry_id']} == {seen_hash[digest]}")
        seen_hash[digest] = e["entry_id"]
        distinct, dom = series_stats(values)
        if distinct < 2:
            raise SystemExit(f"constant sample {e['entry_id']}")
        if dom > MAX_DOMINANT_FRACTION:
            raise SystemExit(f"dominant value fraction {dom:.3f} in {e['entry_id']}")
        if len(values) < 1000:
            raise SystemExit(f"sample {e['entry_id']} has only {len(values)} values")
        expected_n = int(e["value_count"]) if e.get("value_count") else None
        if expected_n is not None and expected_n != len(values):
            raise SystemExit(f"value_count mismatch for {e['entry_id']}: {len(values)} != {expected_n}")
        if e.get("sample_sha256") and e["sample_sha256"] != digest:
            raise SystemExit(f"sample sha256 mismatch for {e['entry_id']}")
        name = f"{e['element_dir']}_{e['formula']}_{e['entry_id']}.f64le.bin"
        out = out_dir / name
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        total_values += len(values)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "sha256": digest,
            "entry_id": e["entry_id"],
            "upload_id": e["upload_id"],
            "mainfile": e["mainfile"],
            "formula": e["formula"],
            "archive_formula": meta["archive_formula"],
            "unit": "J",
            "axis_order": "segment,spin,kpoint,band",
            "n_segments": meta["n_segments"],
            "n_spin_channels": meta["n_spin_channels"],
            "n_bands": meta["n_bands"],
            "segment_shapes": shapes,
            "min": min(values),
            "max": max(values),
            "distinct_values": distinct,
            "dominant_value_fraction": round(dom, 6),
        })
        print(f"sample {name} values={len(values)} shape0={shapes[0]} segs={len(shapes)} distinct={distinct} dom={dom:.4f}")
    with index_path.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "entries": len(rows),
        "total_values": total_values,
        "total_bytes": total_values * 8,
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats))
    return 0


def cmd_selftest(_args) -> int:
    e = ELEMENTARY_CHARGE
    seg = lambda off: {"energies": [[[(-100.0 + off) * e, (-1.5 + off) * e, (2.25 + off) * e] for _ in range(3)]]}
    doc = {
        "entry_id": "X",
        "data": {
            "entry_id": "X",
            "upload_id": "U",
            "archive": {
                "metadata": {"license": LICENSE, "mainfile": "m/output.out", "upload_id": "U"},
                "results": {"material": {"chemical_formula_reduced": "AB"}},
                "run": [{
                    "program": {"name": "FHI-aims", "version": PROGRAM_VERSION},
                    "calculation": [{"band_structure_electronic": [{"segment": [seg(0.0), seg(0.5)]}]}],
                }],
            },
        },
    }
    raw = json.dumps(doc)
    values, shapes, meta = parse_archive(json.loads(raw), "X", "U", "m/output.out", "AB")
    assert shapes == [[1, 3, 3], [1, 3, 3]], shapes
    assert len(values) == 18
    assert values[0] == -100.0 * e and values[9] == -99.5 * e
    payload = pack_f64(values)
    assert struct.unpack("<18d", payload) == tuple(values)
    assert payload[:8] == struct.pack("<d", -100.0 * e)
    bad = json.loads(raw)
    bad["data"]["archive"]["metadata"]["license"] = "CC BY-NC 4.0"
    try:
        parse_archive(bad, "X", "U", "m/output.out", "AB")
        raise AssertionError("license check failed")
    except InvalidArchive:
        pass
    bad = json.loads(raw)
    bad["data"]["archive"]["run"][0]["calculation"][0]["band_structure_electronic"][0]["segment"][0]["energies"][0][0] = [2.0 * e, 1.0 * e, 3.0 * e]
    try:
        parse_archive(bad, "X", "U", "m/output.out", "AB")
        raise AssertionError("ascending check failed")
    except InvalidArchive:
        pass
    bad = json.loads(raw)
    bad["data"]["archive"]["run"][0]["calculation"].append({"band_structure_electronic": [{"segment": [seg(0.0)]}]})
    try:
        parse_archive(bad, "X", "U", "m/output.out", "AB")
        raise AssertionError("single band structure check failed")
    except InvalidArchive:
        pass
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    # Option form (--entry-id=VALUE): NOMAD entry ids may start with '-'.
    for name in ("archive", "entry-id", "upload-id", "mainfile", "formula"):
        v.add_argument(f"--{name}", required=True)
    b = sub.add_parser("build")
    b.add_argument("--entries", required=True)
    b.add_argument("--archives", required=True)
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"validate": cmd_validate, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
