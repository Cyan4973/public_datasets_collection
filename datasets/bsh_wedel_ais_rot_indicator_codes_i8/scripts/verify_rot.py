#!/usr/bin/env python3
"""Independent verification of the BSH Wedel ROT_AIS int8 samples.

usage: verify_rot.py <DATA_ROOT> <manifest.toml> <pinned_files.tsv>

Re-derives each day sample with a different decoder from build (bytes
.splitlines() plus one full-line regex per Class-A position report, values
decoded as signed with struct 'b'), applies the same policy (every line ending
in [1]/[2]/[3] must parse, A and B receptions kept in file order, -128 kept as
the native 'not available' code) and compares against the built bytes, the
index rows and the manifest totals. Rejects constant or degenerate days and
fails if one value reaches 80% of the whole family. Reports the per-day mode
share (warning at >= 0.80), sentinel fractions and lag-1 autocorrelation.
"""
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "bsh_wedel_ais_rot_indicator_codes_i8"
SERIES_ID = "rot_ais_i8"
LINE_RE = re.compile(
    rb"(?P<mmsi>[^;]*);[^;]*;(?P<rot>[0-9]{3})\xb0?';[^;]*;[^;]*;[^;]*;[^;]*;[^;]*;[^;]*;"
    rb" (?P<date>[0-9]{6}) [0-9]{6};serial#1\((?P<ch>[AB])\)\[(?P<t>[123])\]")
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def derive(raw: bytes, day: str) -> tuple[bytes, Counter]:
    want = day[2:].replace("-", "").encode()
    vals = []
    ch = Counter()
    other_date = 0
    for ln in raw.splitlines():
        if ln[-3:] not in (b"[1]", b"[2]", b"[3]"):
            continue
        m = LINE_RE.fullmatch(ln)
        if m is None:
            raise SystemExit(f"FAIL {day}: position report does not match the documented layout: {ln[:160]!r}")
        code = int(m["rot"])
        if code > 255:
            raise SystemExit(f"FAIL {day}: ROT code {code} > 255")
        vals.append(code - 256 if code >= 128 else code)
        ch[m["ch"].decode()] += 1
        if m["date"] != want:
            other_date += 1
    if len(vals) < 100:
        raise SystemExit(f"FAIL {day}: {len(vals)} position reports")
    if other_date > 0.01 * len(vals):
        raise SystemExit(f"FAIL {day}: {other_date} reports dated another day")
    return struct.pack(f"<{len(vals)}b", *vals), ch


def lag1(v: tuple) -> float:
    n = len(v)
    mu = sum(v) / n
    den = sum((x - mu) ** 2 for x in v)
    if den == 0:
        return 0.0
    return sum((v[i] - mu) * (v[i + 1] - mu) for i in range(n - 1)) / den


def main() -> None:
    root, manifest_path, pins_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("FAIL manifest must declare exactly the one series rot_ais_i8")
    ser = series[0]
    pins = [ln.split("\t") for ln in pins_path.read_text(encoding="utf-8").splitlines()[1:] if ln]
    rows = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if x]
    if len(rows) != len(pins):
        raise SystemExit(f"FAIL index has {len(rows)} rows, {len(pins)} pinned days")
    by_path = {r["sample_path"]: r for r in rows}
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*.bin"))
    expected = sorted(f"wedel_{p[0]}.bin" for p in pins)
    if on_disk != expected:
        raise SystemExit("FAIL sample directory does not hold exactly one file per pinned day")

    total_vals = 0
    family = Counter()
    warn_days = []
    for day, size, *_ in pins:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/wedel_{day}.bin"
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"FAIL no index row for {rel}")
        missing = [k for k in REQUIRED if k not in row]
        if missing:
            raise SystemExit(f"FAIL {rel}: index row lacks {missing}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 8, "little", 1):
            raise SystemExit(f"FAIL {rel}: index type fields wrong")
        raw = (root / "downloads" / DATASET_ID / "logs" / f"wedel_{day}.log").read_bytes()
        if len(raw) != int(size):
            raise SystemExit(f"FAIL {day}: source size {len(raw)} != pinned {size}")
        ref, ch = derive(raw, day)
        built = (root / rel).read_bytes()
        if built != ref:
            raise SystemExit(f"FAIL {day}: built sample differs from independent re-derivation")
        n = len(ref)
        if row["value_count"] != n or row["sample_size_bytes"] != n:
            raise SystemExit(f"FAIL {day}: index counts {row['value_count']}/{row['sample_size_bytes']} != {n}")
        if row.get("sha256") != hashlib.sha256(ref).hexdigest():
            raise SystemExit(f"FAIL {day}: sha256 mismatch")
        v = struct.unpack(f"<{n}b", ref)
        hist = Counter(v)
        if row.get("min") != min(v) or row.get("max") != max(v):
            raise SystemExit(f"FAIL {day}: index min/max {row.get('min')}/{row.get('max')} != {min(v)}/{max(v)}")
        if len(hist) < 3:
            raise SystemExit(f"FAIL {day}: degenerate ({len(hist)} distinct values)")
        if row.get("channel_counts") != {k: ch[k] for k in sorted(ch)}:
            raise SystemExit(f"FAIL {day}: channel counts differ")
        mode_v, mode_c = hist.most_common(1)[0]
        share = mode_c / n
        if share >= 0.80:
            warn_days.append(day)
        print(f"{day} n={n} distinct={len(hist)} m128={hist[-128] / n:.3f} zero={hist[0] / n:.3f} "
              f"pm127={(hist[127] + hist[-127]) / n:.3f} mode={mode_v}@{share:.3f} A/B={ch['A']}/{ch['B']} "
              f"lag1={lag1(v):.3f}")
        total_vals += n
        family.update(hist)

    if ser["sample_count"] != len(rows):
        raise SystemExit(f"FAIL manifest sample_count {ser['sample_count']} != {len(rows)}")
    if ser["total_size_bytes"] != total_vals:
        raise SystemExit(f"FAIL manifest total_size_bytes {ser['total_size_bytes']} != {total_vals}")
    fam_mode, fam_c = family.most_common(1)[0]
    if fam_c / total_vals >= 0.80:
        raise SystemExit(f"FAIL family mode {fam_mode} holds {fam_c / total_vals:.3f} of all values")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if total_vals < 10000 or median < 1000:
        raise SystemExit(f"FAIL floor: total {total_vals}, median {median}")
    for day in warn_days:
        print(f"WARNING {day}: one value holds >= 80% of the day")
    print(f"OK samples={len(rows)} values={total_vals} bytes={total_vals} median={median} "
          f"distinct={len(family)} family_mode={fam_mode}@{fam_c / total_vals:.3f} "
          f"m128={family[-128] / total_vals:.3f} zero={family[0] / total_vals:.3f} days_mode_ge_0.80={len(warn_days)}")


if __name__ == "__main__":
    main()
