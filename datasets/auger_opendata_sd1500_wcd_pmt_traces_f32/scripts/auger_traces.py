#!/usr/bin/env python3
"""Pierre Auger Open Data SD-1500 vertical events -> float32 WCD PMT traces.

Subcommands:
  validate  semantic validation of downloaded event JSON files (download.sh)
  build     emit one little-endian float32 sample per event + index + sidecar
  verify    independently re-derive every sample from the JSON and re-check

Pure standard library. One sample = one air-shower event: every station of
the event in source order, and for each station its PMT traces pmt1, pmt2,
pmt3 (each exactly 768 FADC bins of 25 ns), concatenated as [n_traces, 768].
PMTs published as empty lists (or null / absent) are skipped, never padded,
and recorded in the trace-layout sidecar.
"""
from __future__ import annotations

import argparse
import collections
import decimal
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "auger_opendata_sd1500_wcd_pmt_traces_f32"
SERIES_ID = "auger_sd1500_wcd_pmt_trace_vem_f32"
TRACE_BINS = 768
PMT_KEYS = ("pmt1", "pmt2", "pmt3")
EXPECTED_EVENTS = 1197
EXPECTED_META = {
    "type": "auger data release",
    "format": 2,
    "software": "Offline",
}
# The ICRC-2019 SD-1500 production: events up to 2017 carry v3r99p1, the 2018
# events carry the patch release v3r99p2a (identical schema, 768-bin VEM traces).
ALLOWED_RECO_VERSIONS = ("v3r99p1-icrc-2019", "v3r99p2a-icrc-2019")
NATURAL_RECORD_KIND = "auger_sd1500_air_shower_event_all_station_pmt_traces"
BASELINE_ABS = 0.025  # |v| <= 0.02 VEM-peak counts as baseline; reporting only, never filtered


def load_events(recipe_dir: Path) -> list[dict]:
    rows = []
    with (recipe_dir / "events.tsv").open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["evid", "content_length", "etag", "last_modified"]:
            raise SystemExit(f"unexpected events.tsv header: {header}")
        for line in handle:
            if not line.strip():
                continue
            evid, length, etag, modified = line.rstrip("\n").split("\t")
            rows.append({"evid": evid, "content_length": int(length), "etag": etag, "last_modified": modified})
    ids = [row["evid"] for row in rows]
    if len(rows) != EXPECTED_EVENTS or len(set(ids)) != len(ids) or ids != sorted(ids):
        raise SystemExit(f"events.tsv must list {EXPECTED_EVENTS} unique sorted event ids, got {len(rows)}")
    return rows


def event_path(download_dir: Path, evid: str) -> Path:
    return download_dir / "events" / f"Auger_{evid}.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def check_header(doc: dict, evid: str) -> None:
    """Shared semantic checks of one event document (meta, flags, identity)."""
    if not isinstance(doc, dict):
        raise ValueError("top level is not an object")
    for key in ("meta", "info", "flags", "sdrec", "stations"):
        if key not in doc:
            raise ValueError(f"missing top-level key {key!r}")
    meta = doc["meta"]
    reco = meta.get("reconstruction") or {}
    if meta.get("type") != EXPECTED_META["type"] or meta.get("format") != EXPECTED_META["format"]:
        raise ValueError(f"unexpected meta {meta!r}")
    if reco.get("software") != EXPECTED_META["software"] or reco.get("version") not in ALLOWED_RECO_VERSIONS:
        raise ValueError(f"unexpected reconstruction {reco!r}")
    if int(doc["info"].get("id", -1)) != int(evid):
        raise ValueError(f"info.id {doc['info'].get('id')!r} != {evid}")
    flags = doc["flags"]
    if flags.get("sd1500") != 1 or flags.get("sd750") != 0:
        raise ValueError(f"not an SD-1500 event: flags={flags!r}")
    theta = doc["sdrec"].get("theta")
    if not isinstance(theta, (int, float, decimal.Decimal)) or not (0 <= float(theta) < 60.0):
        raise ValueError(f"zenith angle outside vertical selection: {theta!r}")
    stations = doc["stations"]
    if not isinstance(stations, list) or not stations:
        raise ValueError("no stations")
    ids = [station.get("id") for station in stations]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate station ids")


def walk_traces(doc: dict):
    """Yield (station, pmt_key, values or None) in emission order."""
    for station in doc["stations"]:
        for key in PMT_KEYS:
            values = station.get(key)
            if values is None or (isinstance(values, list) and len(values) == 0):
                yield station, key, None
                continue
            if not isinstance(values, list) or len(values) != TRACE_BINS:
                raise ValueError(
                    f"station {station.get('id')} {key}: expected {TRACE_BINS} bins, "
                    f"got {len(values) if isinstance(values, list) else type(values).__name__}"
                )
            yield station, key, values


def decode_event(path: Path, evid: str) -> tuple[dict, bytes, list, list]:
    """Build-side decode: json floats -> float32 bytes."""
    doc = json.loads(path.read_bytes())
    check_header(doc, evid)
    out = bytearray()
    layout: list = []
    missing: list = []
    for station, key, values in walk_traces(doc):
        if values is None:
            missing.append([station["id"], key])
            continue
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"station {station['id']} {key}: non-finite or non-numeric bin {value!r}")
        out += struct.pack(f"<{TRACE_BINS}f", *values)
        layout.append([station["id"], key])
    if not layout:
        raise ValueError("event has no non-empty PMT trace")
    return doc, bytes(out), layout, missing


def station_aux(doc: dict) -> list[dict]:
    keep = ("id", "sat", "signal", "dsignal", "t", "dt", "signalStartBin", "signalStopBin", "isSelected", "spDistance")
    return [{key: station.get(key) for key in keep} for station in doc["stations"]]


def f32_values(raw: bytes) -> tuple:
    return struct.unpack(f"<{len(raw) // 4}f", raw)


# --------------------------------------------------------------------------- validate


def cmd_validate(args: argparse.Namespace) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir = Path(args.download_dir)
    events = load_events(recipe_dir)
    pinned_sha = {}
    sha_file = recipe_dir / "events.sha256"
    if sha_file.is_file():
        for line in sha_file.read_text(encoding="utf-8").splitlines():
            digest, name = line.split()
            pinned_sha[name] = digest
    bad = []
    lines = ["evid\tbytes\tsha256\tstations\ttraces\tmissing_pmts"]
    total_bytes = 0
    for row in events:
        path = event_path(download_dir, row["evid"])
        try:
            if not path.is_file():
                raise ValueError("missing file")
            size = path.stat().st_size
            if size != row["content_length"]:
                raise ValueError(f"size {size} != pinned {row['content_length']}")
            digest = sha256_file(path)
            if pinned_sha and pinned_sha.get(path.name) != digest:
                raise ValueError(f"sha256 {digest} != pinned {pinned_sha.get(path.name)}")
            doc, _, layout, missing = decode_event(path, row["evid"])
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            bad.append((row["evid"], str(exc)))
            if path.is_file() and not args.keep_invalid:
                path.unlink()
            continue
        total_bytes += size
        lines.append(f"{row['evid']}\t{size}\t{digest}\t{len(doc['stations'])}\t{len(layout)}\t{len(missing)}")
    for evid, reason in bad[:20]:
        print(f"invalid event {evid}: {reason}", file=sys.stderr)
    if bad:
        print(f"validate FAILED: {len(bad)} invalid events (removed for refetch)", file=sys.stderr)
        return 1
    (download_dir / "download_manifest.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"validate=ok events={len(events)} bytes={total_bytes}")
    return 0


# --------------------------------------------------------------------------- build


def cmd_build(args: argparse.Namespace) -> int:
    recipe_dir = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_rel = Path("samples") / DATASET_ID / SERIES_ID
    sample_dir = data_root / sample_rel
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    events = load_events(recipe_dir)
    manifest_rows = {}
    manifest_path = download_dir / "download_manifest.tsv"
    if not manifest_path.is_file():
        raise SystemExit("download_manifest.tsv missing; run download.sh first")
    for line in manifest_path.read_text(encoding="utf-8").splitlines()[1:]:
        evid, size, digest, *_ = line.split("\t")
        manifest_rows[evid] = (int(size), digest)

    for directory in (sample_dir, index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()

    index_rows = []
    layout_lines = []
    total_bytes = total_values = total_traces = total_missing = 0
    baseline_values = 0
    for row in events:
        evid = row["evid"]
        path = event_path(download_dir, evid)
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        size = path.stat().st_size
        digest = sha256_file(path)
        if manifest_rows.get(evid) != (size, digest) or size != row["content_length"]:
            raise SystemExit(f"download for {evid} does not match download_manifest.tsv / events.tsv")
        try:
            doc, payload, layout, missing = decode_event(path, evid)
        except (ValueError, KeyError, TypeError) as exc:
            raise SystemExit(f"event {evid}: {exc}")
        values = f32_values(payload)
        stored_min = min(values)
        stored_max = max(values)
        if stored_min == stored_max:
            raise SystemExit(f"event {evid}: constant sample")
        name = f"Auger_{evid}.bin"
        (sample_dir / name).write_bytes(payload)
        baseline = sum(1 for value in values if abs(value) <= BASELINE_ABS)
        counts = collections.Counter(payload[i : i + 4] for i in range(0, len(payload), 4))
        top_bits, top_count = counts.most_common(1)[0]
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(sample_rel / name),
                "role": "primary",
                "natural_record_kind": NATURAL_RECORD_KIND,
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "shape": [len(layout), TRACE_BINS],
                "event_id": evid,
                "reconstruction_version": doc["meta"]["reconstruction"]["version"],
                "station_count": len(doc["stations"]),
                "trace_count": len(layout),
                "missing_pmt_count": len(missing),
                "min": stored_min,
                "max": stored_max,
                "baseline_fraction": round(baseline / len(values), 6),
                "top_value": struct.unpack("<f", top_bits)[0],
                "top_value_fraction": round(top_count / len(values), 6),
                "source_file": path.name,
                "source_sha256": digest,
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
        layout_lines.append(
            json.dumps(
                {
                    "event_id": evid,
                    "sample": name,
                    "gpstime": doc["info"].get("gpstime"),
                    "reconstruction_version": doc["meta"]["reconstruction"]["version"],
                    "energy_eev": doc["sdrec"].get("energy"),
                    "theta_deg": doc["sdrec"].get("theta"),
                    "traces": layout,
                    "missing_pmts": missing,
                    "stations": station_aux(doc),
                },
                sort_keys=True,
            )
        )
        total_bytes += len(payload)
        total_values += len(values)
        total_traces += len(layout)
        total_missing += len(missing)
        baseline_values += baseline

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    (filtered_dir / "trace_layout.jsonl").write_text("\n".join(layout_lines) + "\n", encoding="utf-8")
    sizes = sorted(item["value_count"] for item in index_rows)
    stats = {
        "events": len(index_rows),
        "traces": total_traces,
        "missing_pmts": total_missing,
        "total_values": total_values,
        "total_bytes": total_bytes,
        "median_values": sizes[len(sizes) // 2],
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "baseline_fraction": round(baseline_values / total_values, 6),
        "max_top_value_fraction": max(item["top_value_fraction"] for item in index_rows),
        "series_min": min(item["min"] for item in index_rows),
        "series_max": max(item["max"] for item in index_rows),
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("build_stats " + json.dumps(stats, sort_keys=True))
    return 0


# --------------------------------------------------------------------------- verify


def reference_bytes(path: Path, evid: str) -> tuple[bytes, list, list, int]:
    """Independent decode: exact Decimal tokens, then IEEE float32 rounding.

    Uses Decimal parsing (not the build's float path), checks that every bin
    carries at most two decimals as published, and returns the expected
    little-endian float32 payload.
    """
    doc = json.loads(path.read_text(encoding="utf-8"), parse_float=decimal.Decimal, parse_int=decimal.Decimal)
    check_header(doc, evid)
    chunks = []
    layout = []
    missing = []
    for station, key, values in walk_traces(doc):
        if values is None:
            missing.append([int(station["id"]), key])
            continue
        floats = []
        for token in values:
            if not isinstance(token, decimal.Decimal) or not token.is_finite():
                raise ValueError(f"non-decimal bin {token!r}")
            if token.as_tuple().exponent < -2:
                raise ValueError(f"bin {token} has more than two decimals")
            floats.append(float(token))
        chunks.append(struct.pack(f"<{TRACE_BINS}f", *floats))
        layout.append([int(station["id"]), key])
    return b"".join(chunks), layout, missing, len(doc["stations"])


def cmd_verify(args: argparse.Namespace) -> int:
    recipe_dir = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    events = load_events(recipe_dir)
    with (recipe_dir / "manifest.toml").open("rb") as handle:
        manifest = tomllib.load(handle)
    series = [item for item in manifest["series"] if item.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]
    rows = [json.loads(line) for line in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if line.strip()]
    if [row["event_id"] for row in rows] != [event["evid"] for event in events]:
        raise SystemExit("index rows do not match events.tsv order")
    layout_rows = [
        json.loads(line)
        for line in (data_root / "filtered" / DATASET_ID / "trace_layout.jsonl").read_text().splitlines()
        if line.strip()
    ]
    if len(layout_rows) != len(rows):
        raise SystemExit("trace_layout.jsonl row count mismatch")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(path.name for path in sample_dir.glob("*"))
    if on_disk != sorted(Path(row["sample_path"]).name for row in rows):
        raise SystemExit("sample directory contains files not in the index (or misses some)")

    failures = []
    total_bytes = total_values = traces = baseline_total = 0
    global_min, global_max = math.inf, -math.inf
    distinct = set()
    worst_top = 0.0
    for row, event, layout_row in zip(rows, events, layout_rows):
        evid = event["evid"]
        try:
            for key, expected in (
                ("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4), ("float_format", "ieee754"),
            ):
                if row.get(key) != expected:
                    raise ValueError(f"index field {key}={row.get(key)!r}")
            source = event_path(download_dir, evid)
            if source.stat().st_size != event["content_length"] or sha256_file(source) != row["source_sha256"]:
                raise ValueError("source file changed since build")
            expected_bytes, layout, missing, station_count = reference_bytes(source, evid)
            sample = data_root / row["sample_path"]
            payload = sample.read_bytes()
            if payload != expected_bytes:
                raise ValueError("sample bytes differ from independent Decimal->float32 decode")
            if len(payload) % (4 * TRACE_BINS) or len(payload) // (4 * TRACE_BINS) != len(layout):
                raise ValueError("sample is not a whole number of 768-bin traces")
            if row["sample_size_bytes"] != len(payload) or row["value_count"] != len(payload) // 4:
                raise ValueError("index size/value_count mismatch")
            if row["shape"] != [len(layout), TRACE_BINS] or row["trace_count"] != len(layout):
                raise ValueError("index shape mismatch")
            if row["station_count"] != station_count or row["missing_pmt_count"] != len(missing):
                raise ValueError("index station/missing counts mismatch")
            if layout_row["event_id"] != evid or layout_row["traces"] != layout or layout_row["missing_pmts"] != missing:
                raise ValueError("trace_layout sidecar disagrees with source")
            if hashlib.sha256(payload).hexdigest() != row["sample_sha256"]:
                raise ValueError("sample sha256 mismatch")
            values = f32_values(payload)
            if any(not math.isfinite(value) for value in values):
                raise ValueError("non-finite value")
            low, high = min(values), max(values)
            if low == high:
                raise ValueError("constant sample")
            if row["min"] != low or row["max"] != high:
                raise ValueError("index min/max not computed from stored float32")
            if high < 1.0:
                raise ValueError(f"no trace reaches 1 VEM-peak (max {high}); all-baseline event")
            counts = collections.Counter(payload[i : i + 4] for i in range(0, len(payload), 4))
            if len(counts) < 32:
                raise ValueError(f"degenerate alphabet ({len(counts)} distinct values)")
            top = counts.most_common(1)[0][1] / len(values)
            if top > 0.9:
                raise ValueError(f"single value covers {top:.1%} of the sample")
            worst_top = max(worst_top, top)
            baseline_total += sum(1 for value in values if abs(value) <= BASELINE_ABS)
            if len(distinct) < 200_000:
                distinct.update(counts)
            global_min, global_max = min(global_min, low), max(global_max, high)
            total_bytes += len(payload)
            total_values += len(values)
            traces += len(layout)
        except (ValueError, KeyError, OSError, TypeError) as exc:
            failures.append(f"{evid}: {exc}")
    if failures:
        for line in failures[:20]:
            print("FAIL " + line, file=sys.stderr)
        raise SystemExit(f"verify failed for {len(failures)} samples")
    sizes = sorted(row["value_count"] for row in rows)
    median = sizes[len(sizes) // 2]
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest scope mismatch: manifest sample_count={series['sample_count']} total_size_bytes="
            f"{series['total_size_bytes']} realized {len(rows)} / {total_bytes}"
        )
    if total_values < 10_000 or median < 1_000 or total_bytes > 1_000_000_000:
        raise SystemExit("floor/cap check failed")
    print(
        f"verify=ok samples={len(rows)} traces={traces} values={total_values} bytes={total_bytes} "
        f"median_values={median} min={global_min} max={global_max} distinct_values>={len(distinct)} "
        f"baseline_fraction={baseline_total / total_values:.4f} max_top_value_fraction={worst_top:.4f}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--keep-invalid", action="store_true")
    p.set_defaults(func=cmd_validate)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--recipe-dir", required=True)
        p.add_argument("--data-root", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
