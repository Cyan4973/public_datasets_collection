#!/usr/bin/env python3
"""Independent re-derivation and checks of the gaitpdb VGRF samples.

Uses its own tokenizer (regex on tabs/spaces after stripping CR) and its own
exact decimal parser (sign, digits, fraction -> integer / 10**d, which Python
rounds correctly to the nearest double, i.e. the same value as a correct
strtod). On every row of every walk it checks, in exact integer arithmetic,
that column 18 equals the sum of columns 2-9 within 0.01 N. It recomputes
per-sample statistics, applies the same keep rule (a sample is excluded whole
only when constant), and compares sample bytes, every index field, ingest
stats, manifest totals, floors, stray files and payload uniqueness.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitpdb_pins as P  # noqa: E402
import gaitpdb_synth as S  # noqa: E402

SERIES_COLS = {
    "gaitpdb_left_heel_l1_vgrf_f64": 2,       # 1-based source column
    "gaitpdb_left_foot_total_vgrf_f64": 18,
}
SEP = re.compile(r"[\t ]+")
DEC = re.compile(r"(-?)([0-9]+)(?:\.([0-9]+))?")
SCALE_DIGITS = 4  # exact integer scale for the sum check (VGRF tokens carry <= 2 decimals)


def exact(tok: str) -> tuple[int, int]:
    """Return (signed integer mantissa, decimal digits)."""
    m = DEC.fullmatch(tok)
    if not m:
        raise ValueError(f"bad token {tok!r}")
    frac = m.group(3) or ""
    n = int(m.group(2) + frac)
    return (-n if m.group(1) else n), len(frac)


def to_double(tok: str) -> float:
    n, d = exact(tok)
    v = n / (10 ** d)
    if not math.isfinite(v):
        raise ValueError(f"non-finite {tok!r}")
    return v


def scaled(tok: str) -> int:
    n, d = exact(tok)
    if d > SCALE_DIGITS:
        raise ValueError(f"token {tok!r} has more than {SCALE_DIGITS} decimals")
    return n * 10 ** (SCALE_DIGITS - d)


def rows_of(text: str) -> list[list[str]]:
    out = []
    raw_lines = text.split("\n")
    while raw_lines and raw_lines[-1].strip() == "":
        raw_lines.pop()
    for i, ln in enumerate(raw_lines):
        toks = SEP.split(ln.rstrip("\r").strip())
        if len(toks) != 19:
            raise ValueError(f"row {i + 1}: {len(toks)} fields")
        out.append(toks)
    return out


def derive(text: str) -> tuple[dict[str, list[float]], int, int]:
    rows = rows_of(text)
    cols = {sid: [] for sid in SERIES_COLS}
    tol = 10 ** (SCALE_DIGITS - 2)  # 0.01 N
    bad_sum, max_dev = 0, 0
    for toks in rows:
        for t in toks[1:]:
            to_double(t)  # every value must parse and be finite
        dev = abs(sum(scaled(toks[c]) for c in range(1, 9)) - scaled(toks[17]))
        max_dev = max(max_dev, dev)
        if dev > tol:
            bad_sum += 1
        for sid, c in SERIES_COLS.items():
            cols[sid].append(to_double(toks[c - 1]))
    return cols, bad_sum, max_dev


def stats_of(values: list[float]) -> dict:
    hist: dict[float, int] = {}
    for v in values:
        hist[v] = hist.get(v, 0) + 1
    n = len(values)
    best = max(hist.values())
    mode_v = min(v for v, c in hist.items() if c == best)
    return {
        "value_count": n, "min": min(hist), "max": max(hist), "distinct_values": len(hist),
        "zero_share": round(hist.get(0.0, 0) / n, 6), "mode_value": mode_v, "mode_share": round(best / n, 6),
    }


def self_test() -> None:
    rng = random.Random(5)
    for _ in range(20000):
        d = rng.randint(0, 4)
        s = str(rng.randint(0, 10 ** 7))
        tok = s if d == 0 else (s[:-d] or "0") + "." + s[-d:].rjust(d, "0")
        assert to_double(tok) == float(tok), tok
    text, exp_l1, exp_lt = S.synthetic_walk(seed=29, n=1100)
    cols, bad, dev = derive(text)
    assert cols["gaitpdb_left_heel_l1_vgrf_f64"] == exp_l1 and cols["gaitpdb_left_foot_total_vgrf_f64"] == exp_lt
    assert bad == 0 and dev == 0
    lines = text.split("\r\n")
    f = lines[9].split("\t")
    f[17] = S.fmt_cents(scaled(f[17]) // 100 + 5)  # +0.05 N
    _, bad, _ = derive("\r\n".join(lines[:9] + ["\t".join(f)] + lines[10:]))
    assert bad == 1, bad
    for broken in ("\r\n".join(lines[:3] + ["\t".join(lines[3].split("\t")[:18])] + lines[4:]),
                   "\r\n".join(lines[:3] + ["\t".join(["0.03", "nan"] + lines[3].split("\t")[2:])] + lines[4:])):
        try:
            derive(broken)
        except ValueError:
            continue
        raise AssertionError("verify self-test: broken walk accepted")
    assert struct.pack("<d", to_double("9.24")) == bytes([0x7B, 0x14, 0xAE, 0x47, 0xE1, 0x7A, 0x22, 0x40])
    print("verify self-test ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    self_test()

    errors: list[str] = []
    rows = [json.loads(ln) for ln in args.index.read_text().splitlines() if ln.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        errors.append("duplicate sample_path in index")
    stats = json.loads(args.stats.read_text())

    expected_paths: set[str] = set()
    totals = {sid: {"n": 0, "values": 0, "bytes": 0, "counts": [], "hashes": set(), "excluded": [], "high_fill": []}
              for sid in SERIES_COLS}
    total_rows = 0
    worst_dev = 0
    unique_walks = 0
    seen_raw: dict[str, str] = {}
    dups: dict[str, str] = {}
    for pin in P.walk_rows():
        raw = (args.download_dir / pin["file"]).read_bytes()
        raw_digest = hashlib.sha256(raw).hexdigest()
        if raw_digest != pin["sha256"]:
            errors.append(f"{pin['file']}: SHA-256 differs from pin")
            continue
        if raw_digest in seen_raw:
            # whole-file duplicate of an earlier walk in canonical order: must not be emitted
            dups[pin["file"]] = seen_raw[raw_digest]
            for sid in SERIES_COLS:
                rel = f"samples/{P.DATASET_ID}/{sid}/{pin['stem']}.bin"
                if rel in by_path or (args.data_root / rel).exists():
                    errors.append(f"{rel}: release duplicate of {seen_raw[raw_digest]} must not be emitted")
            continue
        seen_raw[raw_digest] = pin["file"]
        unique_walks += 1
        try:
            cols, bad_sum, max_dev = derive(raw.decode("ascii"))
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"{pin['file']}: {exc}")
            continue
        worst_dev = max(worst_dev, max_dev)
        if bad_sum:
            errors.append(f"{pin['file']}: {bad_sum} rows where column 18 != sum of columns 2-9 (+-0.01 N)")
        total_rows += len(cols["gaitpdb_left_heel_l1_vgrf_f64"])
        for sid, values in cols.items():
            st = stats_of(values)
            t = totals[sid]
            rel = f"samples/{P.DATASET_ID}/{sid}/{pin['stem']}.bin"
            if st["distinct_values"] < 2:
                t["excluded"].append(pin["file"])
                if rel in by_path or (args.data_root / rel).exists():
                    errors.append(f"{rel}: constant sample must be excluded")
                continue
            expected_paths.add(rel)
            payload = struct.pack(f"<{len(values)}d", *values)
            path = args.data_root / rel
            if not path.is_file() or path.read_bytes() != payload:
                errors.append(f"{rel}: sample bytes differ from re-derivation")
                continue
            digest = hashlib.sha256(payload).hexdigest()
            if digest in t["hashes"]:
                errors.append(f"{rel}: duplicate payload within series")
            t["hashes"].add(digest)
            r = by_path.get(rel)
            want = {
                "dataset_id": P.DATASET_ID, "series_id": sid, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(payload), "value_count": len(values), "float_format": "ieee754",
                "source_file": pin["file"], "source_column": SERIES_COLS[sid], "study": pin["study"],
                "group": pin["group"], "subject": pin["subject"], "walk": pin["walk"], "sampling_hz": 100,
                "unit": "N", "sha256": digest, **st,
            }
            if r is None:
                errors.append(f"{rel}: missing index row")
            else:
                for k, v in want.items():
                    if r.get(k) != v:
                        errors.append(f"{rel}: index field {k} = {r.get(k)!r}, expected {v!r}")
                if set(r) != set(want):
                    errors.append(f"{rel}: index keys differ: {sorted(set(r) ^ set(want))}")
            if st["zero_share"] >= 0.80:
                t["high_fill"].append(pin["file"])
            t["n"] += 1
            t["values"] += len(values)
            t["bytes"] += len(payload)
            t["counts"].append(len(values))

    if set(by_path) != expected_paths:
        errors.append(f"index paths differ from expected ({len(set(by_path) ^ expected_paths)} mismatches)")
    on_disk = {str(p.relative_to(args.data_root)) for p in args.samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        errors.append(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if stats.get("total_rows") != total_rows or stats.get("walks") != unique_walks \
            or stats.get("walks_listed") != len(P.WALK_PINS):
        errors.append("ingest stats walk/row totals differ")
    if dups != P.SOURCE_DUPLICATES or stats.get("source_duplicates_not_emitted") != dups:
        errors.append(f"release duplicates {dups} differ from pin/stats")
    if len(dups) > 5:
        errors.append(f"too many release duplicates: {len(dups)}")
    print(f"release whole-file duplicates not emitted: {dups}")

    manifest = tomllib.loads(args.manifest.read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SERIES_COLS):
        errors.append(f"manifest series {sorted(mseries)} != {sorted(SERIES_COLS)}")
    for sid, t in totals.items():
        counts = sorted(t["counts"])
        median = counts[len(counts) // 2] if counts else 0
        ss = stats["series"].get(sid, {})
        if ss.get("sample_count") != t["n"] or ss.get("total_values") != t["values"] or ss.get("total_size_bytes") != t["bytes"]:
            errors.append(f"{sid}: ingest stats totals differ")
        if sorted(e["file"] for e in ss.get("excluded", [])) != sorted(t["excluded"]):
            errors.append(f"{sid}: excluded list differs")
        if sorted(e["file"] for e in ss.get("high_fill_ge_0p80", [])) != sorted(t["high_fill"]):
            errors.append(f"{sid}: high-fill list differs")
        m = mseries.get(sid, {})
        if m.get("sample_count") != t["n"] or m.get("total_size_bytes") != t["bytes"]:
            errors.append(f"{sid}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} != realized {t['n']}/{t['bytes']}")
        if not (t["values"] >= 10000 or t["bytes"] >= 100_000) or median < 1000:
            errors.append(f"{sid}: below floor (values {t['values']}, median {median})")
        if t["n"] < 250:
            errors.append(f"{sid}: only {t['n']} samples kept of {unique_walks} unique walks")
        print(f"{sid}: {t['n']} samples, {t['values']} values, {t['bytes']} bytes, median {median}, "
              f"excluded {len(t['excluded'])}, zero-share>=0.80 {len(t['high_fill'])} {t['high_fill'][:10]}")
    print(f"rows {total_rows}, worst |col18 - sum(cols 2-9)| = {worst_dev / 10 ** SCALE_DIGITS} N")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        print(f"verify FAILED with {len(errors)} errors")
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
