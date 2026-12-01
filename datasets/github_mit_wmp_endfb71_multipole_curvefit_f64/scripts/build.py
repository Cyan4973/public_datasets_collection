#!/usr/bin/env python3
"""Build: one little-endian float64 sample per nuclide = /<nuclide>/curvefit unchanged.

Reads the pinned tarball members in memory with tarfile (no extraction).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wmp_h5  # noqa: E402
from wmp_common import (  # noqa: E402
    DATASET_ID, EXPECTED_NUCLIDES, EXPECTED_VALUES, MEMBER_PREFIX, SERIES_ID, TARBALL,
    parse_nuclides_md, sample_name,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    table = parse_nuclides_md(dl / "nuclides.md")

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    seen = set()
    with tarfile.open(dl / TARBALL, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
        members.sort(key=lambda m: m.name)
        for m in members:
            if not m.name.startswith(MEMBER_PREFIX) or not m.name.endswith(".h5") or "/" in m.name[len(MEMBER_PREFIX):]:
                raise SystemExit(f"unexpected tar member {m.name!r}")
            fn = m.name[len(MEMBER_PREFIX):]
            if fn not in table:
                raise SystemExit(f"tar member {fn} not listed in nuclides.md")
            exp = table[fn]
            blob = tar.extractfile(m).read()
            f, group, ents = wmp_h5.open_wmp_group(blob)
            if group != exp["nuclide"]:
                raise SystemExit(f"{fn}: group {group!r} != nuclides.md {exp['nuclide']!r}")
            for name, addr in ents.items():  # every dataset must be decodable (fail on chunked/filtered)
                f.dataset(addr, name)
            ds = f.dataset(ents["curvefit"], "curvefit")
            if len(ds.shape) != 3:
                raise SystemExit(f"{fn}: curvefit rank {len(ds.shape)} != 3")
            nw, ncoef, nreact = ds.shape
            if nw != exp["windows"] or ncoef != exp["cf_order"] + 1 or nreact not in (2, 3):
                raise SystemExit(f"{fn}: curvefit shape {ds.shape} inconsistent with nuclides.md {exp}")
            payload = wmp_h5.read_f64_le(f, ds)
            values = struct.unpack(f"<{ds.count}d", payload)
            if not all(math.isfinite(v) for v in values):
                raise SystemExit(f"{fn}: non-finite curvefit value")
            if len(set(payload[i:i + 8] for i in range(0, len(payload), 8))) < 2:
                raise SystemExit(f"{fn}: constant curvefit array")
            name = sample_name(fn, group)
            (out_dir / name).write_bytes(payload)
            seen.add(fn)
            zeros = sum(1 for v in values if v == 0.0)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": ds.count,
                "nuclide": group,
                "source_member": m.name,
                "shape": [nw, ncoef, nreact],
                "axes": ["window", "coefficient_index", "reaction"],
                "n_windows": nw,
                "cf_order": exp["cf_order"],
                "n_reactions": nreact,
                "zero_count": zeros,
                "min": min(values),
                "max": max(values),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
    missing = sorted(set(table) - seen)
    if missing:
        raise SystemExit(f"nuclides.md entries without tar member: {missing[:10]}")
    total_values = sum(r["value_count"] for r in rows)
    if len(rows) != EXPECTED_NUCLIDES or total_values != EXPECTED_VALUES:
        raise SystemExit(f"realized {len(rows)} samples / {total_values} values, expected "
                         f"{EXPECTED_NUCLIDES} / {EXPECTED_VALUES}")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    zeros = sum(r["zero_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": 8 * total_values,
        "median_values": (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2 if len(counts) % 2 == 0 else counts[len(counts) // 2],
        "min_values": counts[0],
        "max_values": counts[-1],
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "n_reactions_histogram": {str(k): sum(1 for r in rows if r["n_reactions"] == k) for k in (2, 3)},
        "zero_values": zeros,
        "zero_fraction": zeros / total_values,
        "samples_with_any_zero": sum(1 for r in rows if r["zero_count"]),
        "samples_zero_fraction_over_1pct": sorted(
            [[r["nuclide"], r["zero_count"], r["value_count"], round(r["zero_count"] / r["value_count"], 6)]
             for r in rows if r["zero_count"] / r["value_count"] > 0.01], key=lambda x: -x[3]),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "samples_zero_fraction_over_1pct"}, sort_keys=True))
    print("zero_fraction_over_1pct:", stats["samples_zero_fraction_over_1pct"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
