#!/usr/bin/env python3
"""Build / verify the Coral int8 per-channel PTQ TFLite int32 bias family.

build:  decode every downloaded model, apply the eligibility and dedupe rules,
        emit one little-endian int32 sample per kept model, the sample index,
        and a per-model decision report.
verify: re-derive everything from the downloaded files with a fresh decode and
        compare it byte-for-byte with the emitted samples, index, report, and
        manifest counts; reject constant or degenerate output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tflite_bias as tb  # noqa: E402

DATASET_ID = "coral_tflite_int8_ptq_accumulator_bias_i32"
SERIES_ID = "tflite_int8_ptq_conv_fc_bias_i32"
MIN_VALUES_PER_MODEL = 1000
MAX_BIAS_SCALE_RELERR = 1e-5
SHARED_FRACTION_LIMIT = 0.5
NEAR_DUP_MEDIAN_RELDIFF = 1e-3
INT16_MAX = 32767


def read_sources(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    for line in path.read_text().splitlines()[1:]:
        if not line.strip():
            continue
        p, size, blob = line.split("\t")[:3]
        rows.append((p, int(size), blob))
    return rows


def stem_of(path: str) -> str:
    name = path.replace("/", "__")
    return name[:-len(".tflite")] if name.endswith(".tflite") else name


def decode_all(sources: Path, model_dir: Path) -> list[dict]:
    """Decode every pinned model and evaluate per-model rules R1-R5."""
    out = []
    for path, size, blob in read_sources(sources):
        f = model_dir / path.replace("/", "__")
        data = f.read_bytes()
        if len(data) != size:
            raise SystemExit(f"{path}: size {len(data)} != pinned {size}")
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != blob:
            raise SystemExit(f"{path}: git blob sha1 mismatch")
        rec = {"source_path": path, "source_size_bytes": size, "git_blob_sha1": blob,
               "source_sha256": hashlib.sha256(data).hexdigest()}
        reasons = []
        try:
            model = tb.parse_model(data)
            a = tb.analyze(model, data)
        except tb.TFLiteError as exc:
            rec.update(decision="excluded", reasons=[f"R1_parse_error:{exc}"])
            out.append(rec)
            continue
        v = a["values"]
        bias_ops = [o for o in a["ops"] if o.get("bias")]
        rec["subgraph_count"] = a["subgraph_count"]
        rec["opcounts"] = a["opcounts"]
        rec["bias_op_count"] = len(a["ops"])
        rec["bias_tensor_count"] = len(bias_ops)
        rec["ops_without_bias"] = sum(1 for o in a["ops"] if o.get("bias") is None)
        rec["value_count"] = len(v)
        if a["subgraph_count"] != 1:
            reasons.append(f"R1_subgraph_count={a['subgraph_count']}")
        if a["problems"]:
            kinds = sorted({p.split(":", 2)[2] for p in a["problems"]})
            reasons.append("R2_not_int8_per_channel_int32_bias:" + ",".join(kinds))
        errs = [o.get("bias_scale_relerr") for o in bias_ops]
        if any(e is None for e in errs):
            reasons.append("R3_bias_scale_unverifiable")
        elif errs and max(errs) > MAX_BIAS_SCALE_RELERR:
            reasons.append(f"R3_bias_scale_not_accumulator:{max(errs):.3g}")
        rec["max_bias_scale_relerr"] = max((e for e in errs if e is not None), default=None)
        if len(v) < MIN_VALUES_PER_MODEL:
            reasons.append(f"R4_value_count={len(v)}<{MIN_VALUES_PER_MODEL}")
        beyond = sum(1 for x in v if x > INT16_MAX or x < -INT16_MAX)
        rec["beyond_int16_count"] = beyond
        rec["beyond_int16_fraction"] = round(beyond / len(v), 6) if v else 0.0
        if v and beyond == 0:
            reasons.append("R5_never_leaves_int16")
        if v:
            rec["min"] = min(v)
            rec["max"] = max(v)
            rec["distinct_values"] = len(set(v))
        rec["_values"] = v
        rec["_ops"] = [(o.get("bias", 0) or 0, o.get("bias_sha256"), o.get("weight_sha256"))
                       for o in a["ops"] if o.get("bias")]
        rec["decision"] = "excluded" if reasons else "candidate"
        rec["reasons"] = reasons
        out.append(rec)
    # R6: one sample per distinct trained network. Greedy over candidates in
    # (value_count desc, path asc) order; a model is a duplicate when at least
    # half of its bias values sit in ops whose bias tensor bytes or int8 weight
    # tensor bytes already appear in a kept model.
    seen_bias, seen_weight = {}, {}
    kept_layouts = []
    cands = sorted((r for r in out if r["decision"] == "candidate"),
                   key=lambda r: (-r["value_count"], r["source_path"]))
    for r in cands:
        shared = 0
        owners = set()
        for n, bh, wh in r["_ops"]:
            if bh in seen_bias or (wh is not None and wh in seen_weight):
                shared += n
                owners.add(seen_bias.get(bh) or seen_weight.get(wh))
        frac = shared / r["value_count"]
        r["shared_value_fraction"] = round(frac, 6)
        if frac >= SHARED_FRACTION_LIMIT:
            r["decision"] = "excluded"
            r["reasons"] = [f"R6_duplicate_network_of:{','.join(sorted(owners))}"]
            continue
        # R6b: the same trained network re-calibrated / re-converted. Same
        # per-operator bias tensor sizes as a kept model and a median per-value
        # relative difference below NEAR_DUP_MEDIAN_RELDIFF.
        layout = tuple(n for n, _, _ in r["_ops"])
        near = None
        for k in kept_layouts:
            if k[0] != layout:
                continue
            rel = statistics.median(abs(x - y) / max(1, abs(y)) for x, y in zip(r["_values"], k[2]))
            if rel < NEAR_DUP_MEDIAN_RELDIFF:
                near = (k[1], rel)
                break
        if near is not None:
            r["near_duplicate_median_reldiff"] = round(near[1], 9)
            r["decision"] = "excluded"
            r["reasons"] = [f"R6b_recalibrated_copy_of:{near[0]}"]
            continue
        r["decision"] = "kept"
        kept_layouts.append((layout, r["source_path"], r["_values"]))
        for n, bh, wh in r["_ops"]:
            seen_bias.setdefault(bh, r["source_path"])
            if wh is not None:
                seen_weight.setdefault(wh, r["source_path"])
    return out


def public(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def sample_rel(stem: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin"


def index_row(rec: dict, raw: bytes) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(stem_of(rec["source_path"])),
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(raw),
        "value_count": rec["value_count"],
        "source_path": rec["source_path"],
        "source_sha256": rec["source_sha256"],
        "bias_tensor_count": rec["bias_tensor_count"],
        "min": rec["min"],
        "max": rec["max"],
        "beyond_int16_fraction": rec["beyond_int16_fraction"],
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    recs = decode_all(Path(args.sources), Path(args.model_dir))
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    rows = []
    for rec in sorted((r for r in recs if r["decision"] == "kept"), key=lambda r: r["source_path"]):
        raw = struct.pack("<%di" % rec["value_count"], *rec["_values"])
        (data_root / sample_rel(stem_of(rec["source_path"]))).write_bytes(raw)
        rows.append(index_row(rec, raw))
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    counts = [r["value_count"] for r in rows]
    summary = {
        "dataset_id": DATASET_ID,
        "downloaded_models": len(recs),
        "kept_models": len(rows),
        "total_values": sum(counts),
        "total_bytes": 4 * sum(counts),
        "median_values": statistics.median(counts) if counts else 0,
        "min_values": min(counts) if counts else 0,
        "max_values": max(counts) if counts else 0,
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest(),
        "models": [public(r) for r in recs],
    }
    rep = data_root / "filtered" / DATASET_ID / "model_decisions.json"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    for r in recs:
        print(f"{r['decision']:8s} {r['source_path']} values={r.get('value_count')} "
              f"beyond_int16={r.get('beyond_int16_fraction')} {';'.join(r['reasons'])}")
    print(f"kept={len(rows)} values={summary['total_values']} bytes={summary['total_bytes']} "
          f"median={summary['median_values']} aggregate_sha256={summary['aggregate_sha256']}")
    if not rows:
        raise SystemExit("no models kept")


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    fails = []
    recs = decode_all(Path(args.sources), Path(args.model_dir))
    kept = sorted((r for r in recs if r["decision"] == "kept"), key=lambda r: r["source_path"])
    rep = json.loads((data_root / "filtered" / DATASET_ID / "model_decisions.json").read_text())
    if [public(r) for r in recs] != rep["models"]:
        fails.append("model_decisions.json differs from re-derived decisions")
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(kept):
        fails.append(f"index rows {len(rows)} != kept models {len(kept)}")
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*"))
    expect_names = sorted(f"{stem_of(r['source_path'])}.bin" for r in kept)
    if on_disk != expect_names:
        fails.append(f"sample files on disk {len(on_disk)} differ from expected {len(expect_names)}")
    for rec, row in zip(kept, rows):
        raw = struct.pack("<%di" % rec["value_count"], *rec["_values"])
        want = index_row(rec, raw)
        if row != want:
            fails.append(f"index row mismatch for {rec['source_path']}")
        f = data_root / want["sample_path"]
        got = f.read_bytes() if f.exists() else b""
        if got != raw:
            fails.append(f"sample bytes differ for {rec['source_path']}")
        v = rec["_values"]
        if len(v) < MIN_VALUES_PER_MODEL:
            fails.append(f"{rec['source_path']}: below per-model floor")
        if len(set(v)) < 0.1 * len(v) or len(set(v)) < 100:
            fails.append(f"{rec['source_path']}: degenerate ({len(set(v))} distinct values)")
        if rec["beyond_int16_count"] == 0:
            fails.append(f"{rec['source_path']}: hollow at 32 bits")
    # Manifest realized-scope agreement.
    man = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    counts = [r["value_count"] for r in kept]
    if len(series) != 1:
        fails.append("manifest lacks the primary series")
    else:
        s = series[0]
        if s["sample_count"] != len(kept):
            fails.append(f"manifest sample_count {s['sample_count']} != realized {len(kept)}")
        if s["total_size_bytes"] != 4 * sum(counts):
            fails.append(f"manifest total_size_bytes {s['total_size_bytes']} != realized {4 * sum(counts)}")
    if sum(counts) < 10000 or (counts and statistics.median(counts) < 1000):
        fails.append("acceptance floors not met")
    if fails:
        for f in fails:
            print("FAIL:", f)
        raise SystemExit(1)
    allv = [x for r in kept for x in r["_values"]]
    beyond = sum(1 for x in allv if x > INT16_MAX or x < -INT16_MAX)
    print(f"verify_ok models={len(kept)} values={len(allv)} bytes={4 * len(allv)} "
          f"median={statistics.median(counts)} min={min(allv)} max={max(allv)} "
          f"beyond_int16_fraction={beyond / len(allv):.4f} excluded={len(recs) - len(kept)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--sources", required=True)
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.command == "build":
        cmd_build(args)
    else:
        if not args.manifest:
            raise SystemExit("--manifest required for verify")
        cmd_verify(args)


if __name__ == "__main__":
    main()
