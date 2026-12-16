#!/usr/bin/env python3
"""Independent verifier for adsblol_globe_history_adsb_vertical_rate_i16.

Re-reads the local tar stream with the standard `tarfile` module (not the hand
walker used by the build), re-applies the same selection policy, and checks the
emitted samples, the sample index and the manifest totals byte for byte.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "adsblol_globe_history_adsb_vertical_rate_i16"
SERIES_ID = "adsb_vertical_rate_fpm_i16"
MIN_VALUES = 1000
DAY_TIMESTAMP = 1767052800.0
NAME_RE = re.compile(r"^(?:\./)?traces/[0-9a-f]{2}/trace_full_~?[0-9a-f]{6}\.json$")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


class Chain:
    def __init__(self, paths):
        self.files = [open(p, "rb") for p in paths]
        self.i = 0

    def read(self, n=-1):
        parts = []
        while self.i < len(self.files) and (n < 0 or n > 0):
            b = self.files[self.i].read(n if n >= 0 else -1)
            if not b:
                self.i += 1
                continue
            parts.append(b)
            if n >= 0:
                n -= len(b)
        return b"".join(parts)


def expected_values(doc):
    if not isinstance(doc, dict) or doc.get("timestamp") != DAY_TIMESTAMP:
        return None
    trace = doc.get("trace")
    if not isinstance(trace, list):
        return None
    times = [r[0] for r in trace]
    if any(isinstance(t, bool) or not isinstance(t, (int, float)) for t in times):
        return None
    if any(b < a for a, b in zip(times, times[1:])):
        return None
    vals = [r[7] for r in trace if r[9] == "adsb_icao" and r[7] is not None]
    if any(isinstance(v, bool) or not isinstance(v, int) for v in vals):
        return None
    if any(v < -32768 or v > 32767 or v % 64 != 0 for v in vals):
        return None
    if len(vals) < MIN_VALUES:
        return None
    return vals


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--inputs", nargs="+", required=True)
    p.add_argument("--index", required=True)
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
        for k in INDEX_KEYS:
            if k not in row:
                fail.append(f"index row missing {k}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail.append(f"index row fields wrong: {row['sample_path']}")
        if re.search(r"[0-9a-f]{6}\.bin$", row["sample_path"]) and "trace_" not in row["sample_path"]:
            fail.append("sample path looks like an aircraft address")
        payload = (root / row["sample_path"]).read_bytes()
        n = len(payload) // 2
        if len(payload) != row["sample_size_bytes"] or n != row["value_count"] or len(payload) % 2:
            fail.append(f"size mismatch {row['sample_path']}")
            continue
        if hashlib.sha256(payload).hexdigest() != row.get("sha256"):
            fail.append(f"sha256 mismatch {row['sample_path']}")
        vals = struct.unpack("<%dh" % n, payload)
        if n < MIN_VALUES:
            fail.append(f"short sample {row['sample_path']}")
        if any(v % 64 for v in vals):
            fail.append(f"off-lattice value in {row['sample_path']}")
        if min(vals) == max(vals):
            constant += 1
        if (min(vals), max(vals)) != (row.get("min"), row.get("max")):
            fail.append(f"min/max mismatch {row['sample_path']}")
        hist.update(vals)
        if row["trace_member_ordinal"] in by_ordinal:
            fail.append(f"duplicate ordinal {row['trace_member_ordinal']}")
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

    # 3. Independent re-derivation from the tar stream.
    chain = Chain(a.inputs)
    ordinal = -1
    expected = 0
    members = 0
    first_name = None
    with tarfile.open(fileobj=chain, mode="r|") as tf:
        for m in tf:
            members += 1
            if first_name is None:
                first_name = m.name
            if not m.isreg() or not NAME_RE.match(m.name):
                continue
            ordinal += 1
            doc = json.loads(gzip.decompress(tf.extractfile(m).read()))
            vals = expected_values(doc)
            if vals is None:
                if ordinal in by_ordinal:
                    fail.append(f"ordinal {ordinal} emitted but should be rejected")
                continue
            expected += 1
            want = struct.pack("<%dh" % len(vals), *vals)
            got = by_ordinal.get(ordinal)
            if got is None:
                fail.append(f"ordinal {ordinal} qualifies but was not emitted")
            elif got != want:
                fail.append(f"ordinal {ordinal} bytes differ from re-derivation")
    if first_name not in ("./LICENSE-ODbL.txt", "LICENSE-ODbL.txt"):
        fail.append(f"unexpected first member {first_name!r}")
    if expected != len(rows):
        fail.append(f"re-derived {expected} samples, index has {len(rows)}")

    # 4. Degeneracy checks.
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
        "tar_members": members,
        "trace_members": ordinal + 1,
        "samples": len(rows),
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
