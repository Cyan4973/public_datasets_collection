"""Build the uint16 reservoir-outflow samples from the local monthly parquet files.

One sample per monthly DADOS_HIDROLOGICOS_HO_YYYY_MM.parquet: every row's
val_vazaodefluente in native file order (reservoir-major, then din_instante),
missing (null) cells skipped, off-lattice / negative / > 65535 cells skipped
and counted, everything else written as little-endian uint16.
"""

from __future__ import annotations

import argparse
import array
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_hidro  # noqa: E402

MIN_VALUES = 50_000
MIN_DISTINCT = 1_000
MAX_MODE_SHARE = 0.5
MAX_VIOLATION_SHARE = 0.01


def load_observed(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    did = ons_hidro.DATASET_ID
    dl = os.path.join(a.data_root, "downloads", did)
    sample_dir = os.path.join(a.data_root, "samples", did, ons_hidro.SERIES_ID)
    index_dir = os.path.join(a.data_root, "index", did)
    filtered_dir = os.path.join(a.data_root, "filtered", did)
    for d in (sample_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)

    pinned = {}
    for line in open(a.sources, encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        if f[0] == "parquet":
            pinned[f[1]] = (int(f[3]), f[4])
    observed = [r for r in load_observed(os.path.join(dl, "observed_pins.tsv")) if r["kind"] == "parquet"]
    months = [r["month"] for r in observed]
    if sorted(months) != sorted(pinned) or len(set(months)) != len(months):
        raise SystemExit(f"observed_pins.tsv months do not match sources.tsv ({len(months)} vs {len(pinned)})")

    for stale in os.listdir(sample_dir):
        os.remove(os.path.join(sample_dir, stale))

    index_rows = []
    totals = collections.Counter()
    for obs in sorted(observed, key=lambda r: r["month"]):
        month = obs["month"]
        path = os.path.join(dl, obs["file"])
        size, md5, sha = ons_hidro.file_digests(path)
        if sha != obs["sha256"] or str(size) != obs["bytes"]:
            raise SystemExit(f"{obs['file']}: local file differs from observed_pins.tsv")
        fh, info, cols, leaves = ons_hidro.open_parquet(path)
        vals = ons_hidro.read_column(fh, cols, leaves, ons_hidro.VALUE_COLUMN)
        stamps = ons_hidro.read_column(fh, cols, leaves, "din_instante")
        rids = ons_hidro.read_column(fh, cols, leaves, "id_reservatorio")
        fh.close()
        n = info["num_rows"]
        if not (len(vals) == len(stamps) == len(rids) == n):
            raise SystemExit(f"{month}: column lengths differ")
        lo, hi = ons_hidro.month_window(month)
        times = [ons_hidro.int96_to_datetime(b) for b in stamps]
        if min(times) < lo or max(times) > hi:
            raise SystemExit(f"{month}: din_instante outside the month")
        runs = sum(1 for i in range(n) if i == 0 or rids[i] != rids[i - 1])
        reservoirs = len(set(bytes(r) for r in rids))
        counts = collections.Counter()
        out = array.array("H")
        for v in vals:
            kind, iv = ons_hidro.classify(v)
            counts[kind] += 1
            if kind == "ok":
                out.append(iv)
        if sys.byteorder != "little":
            out.byteswap()
        kept = len(out)
        violations = counts["nonint"] + counts["negative"] + counts["over"]
        if kept < MIN_VALUES:
            raise SystemExit(f"{month}: only {kept} values")
        if violations > MAX_VIOLATION_SHARE * (kept + violations):
            raise SystemExit(f"{month}: {violations} lattice/range violations exceed {MAX_VIOLATION_SHARE:.0%}")
        hist = collections.Counter(out)
        mode_share = hist.most_common(1)[0][1] / kept
        if len(hist) < MIN_DISTINCT or mode_share > MAX_MODE_SHARE:
            raise SystemExit(f"{month}: degenerate ({len(hist)} distinct, mode share {mode_share:.3f})")
        name = f"ons_reservoir_outflow_{month}.u16"
        spath = os.path.join(sample_dir, name)
        with open(spath, "wb") as so:
            out.tofile(so)
        rel = os.path.relpath(spath, a.data_root)
        pin_size, pin_etag = pinned[month]
        revised = not (str(pin_size) == obs["bytes"] and pin_etag == obs["md5"])
        row = {
            "dataset_id": did,
            "series_id": ons_hidro.SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": kept * 2,
            "value_count": kept,
            "month": month,
            "source_file": obs["file"],
            "source_sha256": sha,
            "source_bytes": size,
            "revised_vs_discovery_pin": revised,
            "parquet_writer": info["created_by"],
            "rows": n,
            "missing_rows": counts["missing"],
            "nonint_skipped": counts["nonint"],
            "negative_skipped": counts["negative"],
            "over_u16_skipped": counts["over"],
            "reservoirs": reservoirs,
            "reservoir_runs": runs,
            "din_instante_min": min(times).isoformat(),
            "din_instante_max": max(times).isoformat(),
            "min": min(out),
            "max": max(out),
            "distinct_values": len(hist),
            "mode_share": round(mode_share, 6),
        }
        index_rows.append(row)
        for k in ("rows", "missing_rows", "nonint_skipped", "negative_skipped", "over_u16_skipped", "value_count"):
            totals[k] += row[k]
        totals["revised_files"] += int(revised)
        print(f"{month} rows={n} kept={kept} missing={counts['missing']} nonint={counts['nonint']} "
              f"neg={counts['negative']} over={counts['over']} reservoirs={reservoirs} runs={runs} "
              f"min={row['min']} max={row['max']} distinct={len(hist)}")

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": did,
        "samples": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        **totals,
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
