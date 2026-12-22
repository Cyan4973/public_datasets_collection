"""Independently re-derive and check the SPARC 33 colon HRM int16 output.

Uses a separate parser (bytes.splitlines + decimal.Decimal) and a separate
column classifier (second differences across sensors), then compares sample
bytes and index fields, manifest totals, and degeneracy rules. Also checks
that no source file name or demographic text leaked into index or stats.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from collections import Counter
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrm_common as C  # noqa: E402

MIN_DISTINCT_CODES = 32
MIN_CHANGE_SHARE = 0.02
LEAK_RE = re.compile(r"(?i)birth|\bsex\b|\bmale\b|\bfemale\b|sam-\d")
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def forbidden_tokens(listing_path: str) -> list[str]:
    """Source name stems and their numeric parts, read from the local bucket listing."""
    import xml.etree.ElementTree as ET
    tokens = set()
    for item in ET.parse(listing_path).getroot().iter(f"{NS}Contents"):
        key = item.findtext(f"{NS}Key")
        parts = key.split("/")
        if len(parts) == 6 and parts[2] == "primary":
            stem = parts[5].rsplit(".", 1)[0]
            tokens.update({parts[4], stem})
            tokens.update(t for t in re.split(r"[_-]", stem) if len(t) >= 6 and t.isdigit())
    return sorted(tokens)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(raw: bytes):
    twenty = Decimal(20)
    ten = Decimal(10)
    cache: dict[bytes, int] = {}
    tenths: dict[int, int | None] = {}  # x20 half-step code -> x10 code, or None for a 0.05 midpoint
    table: list[list[int]] = []
    times: list[Decimal] = []
    width = None
    for line in raw.splitlines():
        line = line.strip(b" \t")
        if not line or not (line[:1].isdigit() or line[:1] == b"-"):
            continue
        parts = line.split(b"\t")
        if width is None:
            width = len(parts)
        if len(parts) != width:
            continue
        t = Decimal(parts[0].decode())
        if times and t - times[-1] != Decimal("0.1"):
            fail(f"time step {t - times[-1]} at {t}")
        times.append(t)
        row = []
        for tok in parts[2:]:
            v = cache.get(tok)
            if v is None:
                d = Decimal(tok.decode())
                if d.as_tuple().exponent < -2:
                    fail(f"token {tok!r} has more than 2 decimals")
                scaled = d * twenty
                if scaled != scaled.to_integral_value():
                    fail(f"token {tok!r} off the 0.05 lattice")
                v = int(scaled)
                s10 = d * ten
                t10 = int(s10) if s10 == s10.to_integral_value() else None
                if t10 is not None and not -32768 <= t10 <= 32767:
                    fail(f"token {tok!r} outside int16 after x10")
                prev = tenths.setdefault(v, t10)
                if prev != t10:
                    fail(f"token {tok!r}: inconsistent x10 mapping")
                cache[tok] = v
            row.append(v)
        table.append(row)
    sensors = [list(col) for col in zip(*table)]
    n = len(sensors)
    flat = [j for j in range(n) if len(set(sensors[j])) == 1]
    interp = [j for j in range(1, n - 1)
              if not any(x - 2 * y + z for x, y, z in zip(sensors[j - 1], sensors[j], sensors[j + 1]))]
    # Edge interpolation: any remaining column holding a 0.05 mmHg midpoint
    # (Decimal x10 not integral) is the exporter's mean against an unexported sensor.
    edge = [j for j in range(n) if j not in flat and j not in interp
            and any(tenths[v] is None for v in set(sensors[j]))]
    kept: list[int] = []
    for j in range(n):
        if j in flat or j in interp or j in edge or any(sensors[j] == sensors[k] for k in kept):
            continue
        kept.append(j)
    values = []
    for j in kept:
        for v in sensors[j]:
            t10 = tenths[v]
            if t10 is None:
                fail(f"kept sensor {j + 1} holds a 0.05 mmHg midpoint")
            values.append(t10)
    return values, kept, interp, edge, flat, len(times), n


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = args.data_root
    download_dir = os.path.join(root, "downloads", C.DATASET_ID)
    index_path = os.path.join(root, "index", C.DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(root, "filtered", C.DATASET_ID, "build_stats.json")
    with open(index_path, encoding="utf-8") as handle:
        index_text = handle.read()
    with open(stats_path, encoding="utf-8") as handle:
        stats_text = handle.read()
    tokens = forbidden_tokens(os.path.join(download_dir, "primary_listing.xml"))
    if len(tokens) < 34:
        fail("could not read source name tokens from primary_listing.xml")
    for name, text in (("index", index_text), ("build_stats", stats_text)):
        scrubbed = re.sub(r'"sha256": "[0-9a-f]{64}"', "", text)
        if LEAK_RE.search(scrubbed):
            fail(f"{name} contains demographic wording (possible patient metadata leak)")
        for tok in tokens:
            if re.search(rf"(?<![0-9A-Za-z]){re.escape(tok)}(?![0-9A-Za-z])", scrubbed):
                fail(f"{name} contains a source file-name token (patient metadata leak)")
    rows = [json.loads(line) for line in index_text.splitlines() if line.strip()]
    by_subject = {r["subject"]: r for r in rows}
    if len(by_subject) != len(rows):
        fail("duplicate subject rows in index")
    inventory = C.read_inventory()
    stats = json.loads(stats_text)
    dropped = {d["subject"] for d in stats.get("dropped", [])}
    seen_hashes = set()
    total_bytes = 0
    for inv in inventory:
        subject = inv["subject"]
        if subject in dropped:
            if subject in by_subject:
                fail(f"{subject} both dropped and indexed")
            continue
        row = by_subject.get(subject)
        if row is None:
            fail(f"{subject} missing from index")
        with open(C.params_path(download_dir, subject), "rb") as handle:
            C.check_params(handle.read().decode("latin-1"))
        with open(C.data_path(download_dir, subject), "rb") as handle:
            raw = handle.read()
        values, kept, interp, edge, flat, n_rows, n_sensors = rederive(raw)
        expected = struct.pack(f"<{len(values)}h", *values)
        rel = f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{subject}.bin"
        if row["sample_path"] != rel:
            fail(f"{subject}: sample_path {row['sample_path']}")
        with open(os.path.join(root, rel), "rb") as handle:
            actual = handle.read()
        if actual != expected:
            fail(f"{subject}: sample bytes differ from independent re-derivation")
        digest = hashlib.sha256(actual).hexdigest()
        if digest in seen_hashes:
            fail(f"{subject}: duplicate sample content")
        seen_hashes.add(digest)
        checks = {
            "dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(actual), "value_count": len(values),
            "sensor_count": len(kept), "time_steps": n_rows,
            "sample_shape": [len(kept), n_rows],
            "kept_sensor_numbers": [j + 1 for j in kept],
            "dropped_interpolated_sensor_numbers": [j + 1 for j in interp],
            "dropped_edge_interpolated_sensor_numbers": [j + 1 for j in edge],
            "unit": "0.1 mmHg",
            "min_code": min(values), "max_code": max(values),
            "distinct_codes": len(set(values)), "sha256": digest,
        }
        for key, want in checks.items():
            if row.get(key) != want:
                fail(f"{subject}: index {key}={row.get(key)!r} != {want!r}")
        if len(values) != len(kept) * n_rows:
            fail(f"{subject}: value_count is not sensors x rows")
        # Degeneracy: whole sample and every kept sensor trace.
        if len(set(values)) < MIN_DISTINCT_CODES:
            fail(f"{subject}: fewer than {MIN_DISTINCT_CODES} distinct codes")
        for i, j in enumerate(kept):
            trace = values[i * n_rows:(i + 1) * n_rows]
            changes = sum(1 for a, b in zip(trace, trace[1:]) if a != b)
            if changes < MIN_CHANGE_SHARE * (n_rows - 1):
                fail(f"{subject}: sensor {j + 1} changes on only {changes}/{n_rows - 1} steps")
        counts = Counter(values)
        top = max(counts.values())
        if top / len(values) >= C.MAX_TOP_VALUE_SHARE:
            fail(f"{subject}: fill share {top / len(values):.3f}")
        if row.get("top_value_share") != round(top / len(values), 6):
            fail(f"{subject}: index top_value_share {row.get('top_value_share')} != {round(top / len(values), 6)}")
        if "odd_code_share" in row:
            fail(f"{subject}: stale odd_code_share field in index")
        total_bytes += len(actual)
        print(f"{subject}: ok values={len(values)} sensors={len(kept)}/{n_sensors} interp={[j + 1 for j in interp]} edge={[j + 1 for j in edge]} flat={[j + 1 for j in flat]}", flush=True)
    extra = set(by_subject) - {i["subject"] for i in inventory}
    if extra:
        fail(f"index has unexpected subjects {sorted(extra)}")
    sample_dir = os.path.join(root, "samples", C.DATASET_ID, C.SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if on_disk != sorted(f"{s}.bin" for s in by_subject):
        fail("stray or missing sample files on disk")
    with open(args.manifest, "rb") as handle:
        manifest = tomllib.load(handle)
    series = [s for s in manifest["series"] if s["id"] == C.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
