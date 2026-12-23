#!/usr/bin/env python3
"""Independent verifier for adsblol_globe_history_2026_adsb_baro_altitude_ft_i32.

Re-reads the local tar prefix with the standard `tarfile` module (not the hand
walker used by the build), re-applies the selection policy, and checks the
emitted samples, the sample index, the skipped-trace list and the manifest
totals byte for byte.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "adsblol_globe_history_2026_adsb_baro_altitude_ft_i32"
SERIES_ID = "adsb_baro_altitude_ft_i32"
MIN_VALUES = 1000
DAY_TIMESTAMP = 1797811200.0  # 2026-12-21T00:00:00Z
NAME_RE = re.compile(r"^(?:\./)?traces/[0-9a-f]{2}/trace_full_~?[0-9a-f]{6}\.json$")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def expected_values(doc):
    if not isinstance(doc, dict) or doc.get("timestamp") != DAY_TIMESTAMP:
        return None
    trace = doc.get("trace")
    if not isinstance(trace, list) or any(not isinstance(r, list) or len(r) < 10 for r in trace):
        return None
    times = [r[0] for r in trace]
    if any(isinstance(t, bool) or not isinstance(t, (int, float)) for t in times):
        return None
    if any(b < a for a, b in zip(times, times[1:])):
        return None
    rows = [r for r in trace if r[9] == "adsb_icao" and r[3] != "ground" and r[3] is not None]
    if any(not is_int(r[3]) or not is_int(r[6]) for r in rows):
        return None
    if any(r[6] & 8 for r in rows):
        return None
    vals = [r[3] for r in rows]
    if any(v < -2147483648 or v > 2147483647 or v % 25 != 0 for v in vals):
        return None
    if len(vals) < MIN_VALUES:
        return None
    if min(vals) == max(vals):
        return None
    return vals


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--skipped", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--summary", required=True)
    a = p.parse_args(argv)
    root = Path(a.data_root)
    fail = []

    # 1. Index and sample files.
    rows = [json.loads(line) for line in Path(a.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit("empty index")
    by_ordinal = {}
    hist = collections.Counter()
    constant = 0
    for row in rows:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail.append(f"index row missing {missing}: {row.get('sample_path')}")
            continue
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail.append(f"index row fields wrong: {row['sample_path']}")
        if not re.fullmatch(rf"samples/{DATASET_ID}/{SERIES_ID}/trace_\d{{6}}\.bin", row["sample_path"]):
            fail.append(f"unexpected sample path {row['sample_path']}")
        payload = (root / row["sample_path"]).read_bytes()
        n = len(payload) // 4
        if len(payload) != row["sample_size_bytes"] or n != row["value_count"] or len(payload) % 4:
            fail.append(f"size mismatch {row['sample_path']}")
            continue
        if hashlib.sha256(payload).hexdigest() != row.get("sha256"):
            fail.append(f"sha256 mismatch {row['sample_path']}")
        vals = struct.unpack("<%di" % n, payload)
        if n < MIN_VALUES:
            fail.append(f"short sample {row['sample_path']}")
        if any(v % 25 for v in vals):
            fail.append(f"off-lattice value in {row['sample_path']}")
        if min(vals) == max(vals):
            constant += 1
        if (min(vals), max(vals)) != (row.get("min"), row.get("max")):
            fail.append(f"min/max mismatch {row['sample_path']}")
        if all(v % 100 == 0 for v in vals) != row.get("all_multiples_of_100ft"):
            fail.append(f"100-ft flag mismatch {row['sample_path']}")
        hist.update(vals)
        if row["trace_member_ordinal"] in by_ordinal:
            fail.append(f"duplicate ordinal {row['trace_member_ordinal']}")
        if not row["sample_path"].endswith(f"trace_{row['trace_member_ordinal']:06d}.bin"):
            fail.append(f"ordinal/path mismatch {row['sample_path']}")
        by_ordinal[row["trace_member_ordinal"]] = payload

    # 2. Manifest totals.
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail.append("manifest must declare exactly one series " + SERIES_ID)
    else:
        s = series[0]
        total = sum(r["sample_size_bytes"] for r in rows)
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
            fail.append(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
        if (s["numeric_kind"], s["bit_width"], s["endianness"]) != ("int", 32, "little"):
            fail.append("manifest series dtype is not little-endian int32")

    # 3. Independent re-derivation from the tar prefix with tarfile.
    file_size = os.path.getsize(a.input)
    skipped_expected = set()
    ordinal = -1
    expected = 0
    members = 0
    first_name = None
    truncated = None
    with open(a.input, "rb") as fh:
        tf = tarfile.open(fileobj=fh, mode="r|")
        try:
            for m in tf:
                members += 1
                if first_name is None:
                    first_name = m.name
                if m.offset_data + m.size > file_size:
                    truncated = m.offset
                    members -= 1
                    break
                if not m.isreg() or not NAME_RE.match(m.name):
                    continue
                ordinal += 1
                doc = json.loads(gzip.decompress(tf.extractfile(m).read()))
                vals = expected_values(doc)
                if vals is None:
                    skipped_expected.add(ordinal)
                    if ordinal in by_ordinal:
                        fail.append(f"ordinal {ordinal} emitted but should be rejected")
                    continue
                expected += 1
                want = struct.pack("<%di" % len(vals), *vals)
                got = by_ordinal.get(ordinal)
                if got is None:
                    fail.append(f"ordinal {ordinal} qualifies but was not emitted")
                elif got != want:
                    fail.append(f"ordinal {ordinal} bytes differ from re-derivation")
        except tarfile.ReadError as exc:
            # a partial final header block: must sit at the very end of the prefix
            if file_size - fh.tell() > 512 * 2:
                fail.append(f"tar read error away from the end of the prefix: {exc}")
            truncated = truncated if truncated is not None else "header"
    if first_name not in ("./", "."):
        fail.append(f"unexpected first member {first_name!r}")
    if expected != len(rows):
        fail.append(f"re-derived {expected} samples, index has {len(rows)}")

    # 4. Skipped-trace list must cover exactly the rejected ordinals.
    skipped_listed = set()
    for line in Path(a.skipped).read_text(encoding="utf-8").splitlines():
        if line.strip():
            skipped_listed.add(json.loads(line)["trace_member_ordinal"])
    if skipped_listed != skipped_expected:
        fail.append(f"skipped list has {len(skipped_listed)} ordinals, re-derivation rejects {len(skipped_expected)}")

    # 5. Degeneracy checks.
    total_values = sum(hist.values())
    top_value, top_count = hist.most_common(1)[0]
    if constant:
        fail.append(f"{constant} constant samples")
    if top_count / total_values >= 0.8:
        fail.append(f"value {top_value} fills {top_count / total_values:.3f} of the series")
    if len(hist) < 100:
        fail.append(f"only {len(hist)} distinct values")
    if len(rows) < 50:
        fail.append(f"only {len(rows)} samples")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "tar_members_complete": members,
        "truncated_tail_at": truncated,
        "trace_members_complete": ordinal + 1,
        "samples": len(rows),
        "skipped_traces": len(skipped_expected),
        "total_values": total_values,
        "median_values": counts[len(counts) // 2],
        "distinct_values": len(hist),
        "top_value": top_value,
        "top_value_fraction": round(top_count / total_values, 6),
        "min": min(hist),
        "max": max(hist),
        "failures": fail[:50],
        "ok": not fail,
    }
    Path(a.summary).parent.mkdir(parents=True, exist_ok=True)
    Path(a.summary).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if fail:
        raise SystemExit(f"verify failed with {len(fail)} problem(s)")


if __name__ == "__main__":
    sys.exit(main())
