#!/usr/bin/env python3
"""Parse every pinned MICRO QTM TSV and emit, per session and participant head
marker, one raw little-endian float64 sample of the marker's Z column (vertical
position, mm) over the whole 6-minute recording in frame order. Marker-sessions
with any QTM gap frame (Z exactly 0.000) are excluded whole, never filled.
Writes the sample index and ingest stats."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import micro_pins as P  # noqa: E402
import micro_qtm as Q  # noqa: E402
import micro_synth as S  # noqa: E402

JUMP_MM = 50.0  # reported only: |dZ| > 50 mm in one 10 ms frame


def gap_summary(z: list[float]) -> dict:
    n_gap = 0
    longest = run = 0
    first = last = None
    for i, v in enumerate(z):
        if v == 0.0:
            n_gap += 1
            run += 1
            longest = max(longest, run)
            if first is None:
                first = i
            last = i
        else:
            run = 0
    return {"gap_frames": n_gap, "longest_gap_run": longest, "first_gap_frame": first, "last_gap_frame": last}


def sample_stats(values: list[float]) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_v, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    max_step = max((abs(values[i + 1] - values[i]) for i in range(n - 1)), default=0.0)
    jumps = sum(1 for i in range(n - 1) if abs(values[i + 1] - values[i]) > JUMP_MM)
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "mode_value": mode_v,
        "mode_share": round(mode_n / n, 6),
        "max_abs_step": round(max_step, 3),
        "jumps_gt_50mm": jumps,
    }


def pack_le(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def self_test() -> None:
    for trailing in (False, True):
        text, pin, exp = S.synthetic_tsv(seed=3, frames=1500, trailing_tab_rows=trailing)
        got = Q.parse_tsv(text, pin)
        assert list(got["z"]) == ["S1", "S2"], got["z"].keys()  # Corner1 excluded
        assert got["z"]["S1"] == exp["S1"] and got["z"]["S2"] == exp["S2"], "self-test: Z doubles differ"
        assert gap_summary(got["z"]["S2"])["gap_frames"] == 20 and got["triple_zero"]["S2"] == 20
        assert gap_summary(got["z"]["S1"])["gap_frames"] == 0
    raw = pack_le([1733.871, -0.5])
    assert raw[:8] == struct.pack("<d", 1733.871) and raw[:8].hex() == "448b6ce77b179b40", raw[:8].hex()
    text, pin, _ = S.synthetic_tsv(seed=4, frames=300, gap_marker=None)
    lines = text.split("\r\n")
    f = lines[20].split("\t")
    bad = [
        "\r\n".join(lines[:20] + ["\t".join(f[:2] + ["1.23"] + f[3:])] + lines[21:]),   # 2-decimal token
        "\r\n".join(lines[:20] + ["\t".join(f[:-1])] + lines[21:]),                     # ragged row
        "\r\n".join(lines[:20] + lines[21:]),                                            # row count
        "\r\n".join(lines[:20] + ["\t".join(f[:2] + ["nan"] + f[3:])] + lines[21:]),    # nan
        text.replace("S2 Y\tS2 Z", "S2 Z\tS2 Y"),                                        # column names
    ]
    for b in bad:
        try:
            Q.parse_tsv(b, pin)
        except ValueError:
            continue
        raise AssertionError("self-test: malformed TSV accepted")
    try:
        P.participant_markers(["S1", "Head"])
        raise AssertionError("self-test: unknown marker accepted")
    except ValueError:
        pass
    print("build self-test ok (synthetic QTM TSV, name-mapped Z columns, reference marker exclusion, gap detection, "
          "LE float64 packing, malformed-input rejection)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    self_test()
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    out_dir = args.samples_root / P.SERIES_ID
    out_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows_out: list[dict] = []
    excluded: list[dict] = []
    per_session: list[dict] = []
    seen_sha: dict[str, str] = {}
    for pin in P.tsv_rows():
        path = args.download_dir / pin["file"]
        raw = path.read_bytes()
        if len(raw) != pin["size"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
            raise SystemExit(f"{pin['file']}: size/SHA-256 differs from pin")
        parsed = Q.parse_tsv(raw.decode("ascii"), pin)
        sess = {"file": pin["file"], "frames": parsed["frames"], "markers": parsed["markers"],
                "participant_markers": list(parsed["z"]), "kept": [], "excluded": []}
        for marker, z in parsed["z"].items():
            label = f"{pin['year']}_{pin['stem']}_{marker}"
            gaps = gap_summary(z)
            gaps["triple_zero_frames"] = parsed["triple_zero"][marker]
            if gaps["gap_frames"] > 0:
                excluded.append({"sample": label, "reason": "qtm_gap_frames", **gaps})
                sess["excluded"].append(marker)
                continue
            st = sample_stats(z)
            if st["distinct_values"] < 2:
                excluded.append({"sample": label, "reason": "constant", "value": st["min"]})
                sess["excluded"].append(marker)
                continue
            payload = pack_le(z)
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_sha:
                raise SystemExit(f"{label}: payload identical to {seen_sha[digest]}")
            seen_sha[digest] = label
            out = out_dir / f"{label}.bin"
            out.write_bytes(payload)
            sess["kept"].append(marker)
            rows_out.append({
                "dataset_id": P.DATASET_ID,
                "series_id": P.SERIES_ID,
                "sample_path": str(out.relative_to(args.data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(z),
                "float_format": "ieee754",
                "source_file": pin["file"],
                "source_column": f"{marker} Z",
                "year": int(pin["year"]),
                "session": pin["stem"],
                "marker": marker,
                "sampling_hz": P.SAMPLING_HZ,
                "unit": "mm",
                "sha256": digest,
                **st,
            })
        per_session.append(sess)

    rows_out.sort(key=lambda r: r["sample_path"])
    with args.index.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    by_year = collections.Counter(r["year"] for r in rows_out)
    stats = {
        "dataset_id": P.DATASET_ID,
        "series_id": P.SERIES_ID,
        "tsv_files": len(per_session),
        "participant_marker_sessions": sum(len(s["participant_markers"]) for s in per_session),
        "sample_count": len(rows_out),
        "samples_by_year": {str(k): v for k, v in sorted(by_year.items())},
        "total_values": sum(counts),
        "total_size_bytes": 8 * sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "global_min": min(r["min"] for r in rows_out),
        "global_max": max(r["max"] for r in rows_out),
        "samples_with_jumps_gt_50mm": sorted(f"{r['year']}_{r['session']}_{r['marker']}" for r in rows_out if r["jumps_gt_50mm"]),
        "excluded": excluded,
        "per_session": per_session,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"{P.SERIES_ID}: {stats['sample_count']} samples of {stats['participant_marker_sessions']} participant "
          f"marker-sessions ({stats['samples_by_year']}), {stats['total_values']} values, {stats['total_size_bytes']} bytes, "
          f"median {stats['median_values']} values")
    print(f"excluded {len(excluded)}: " + ", ".join(f"{e['sample']}({e['reason']}:{e.get('gap_frames', '')})" for e in excluded))
    print(f"Z range {stats['global_min']} .. {stats['global_max']} mm; samples with |dZ|>50mm: {stats['samples_with_jumps_gt_50mm']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
