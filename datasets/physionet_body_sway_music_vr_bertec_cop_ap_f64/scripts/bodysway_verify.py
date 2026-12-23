#!/usr/bin/env python3
"""Independent re-derivation and check of the body-sway CoPy samples.

Uses its own full-row regex tokenizer and an exact integer micro-unit decimal
parser (value = n / 10**6 with Python's correctly rounded int true division,
sign kept for -0.000000; self-tested equal to float() on random tokens),
checks the CoPy = Mx/Fz identity in exact integer arithmetic
(|Mx_u * 10**6 - CoPy_u * Fz_u| <= Fz_u, i.e. within 1e-6 m) on every row of
every kept trial, re-applies the keep rule (>= 1000 rows, min Fz >= 100 N,
non-constant), and compares sample bytes, every index field, the ingest stats,
manifest totals, stray files, payload uniqueness and the acceptance floors."""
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
import bodysway_pins as P  # noqa: E402
import bodysway_synth as S  # noqa: E402

MIN_ROWS = 1000
FZ_MIN_MICRO = 100 * 10**6
ROW_RE = re.compile(r"(-?)(\d+)\.(\d{6}),(-?)(\d+)\.(\d{6}),(-?)(\d+)\.(\d{6}),(-?)(\d+)\.(\d{6}),(-?)(\d+)\.(\d{6}),(-?)(\d+)\.(\d{6})")


def micro_to_float(neg: str, n: int) -> float:
    v = n / 10**6
    return -v if neg else v


def derive(text: str, label: str) -> dict:
    head = P.HEADER + "\r\n"
    if text[:len(head)] != head or text[-2:] != "\r\n":
        raise ValueError(f"{label}: header or final CRLF")
    body = text[len(head):-2]
    cop: list[float] = []
    fz_min = None
    ident_ok = True
    rows = 0
    gaps: list[list[int]] = []
    prev_us = None
    for i, line in enumerate(body.split("\r\n")):
        m = ROW_RE.fullmatch(line)
        if m is None:
            raise ValueError(f"{label}: row {i + 1} does not match six 6-decimal tokens")
        g = m.groups()
        ints = []
        for k in range(6):
            n = int(g[3 * k + 1]) * 10**6 + int(g[3 * k + 2])
            ints.append(-n if g[3 * k] else n)
        t_us = ints[0]
        if t_us < 0 or t_us % 1000 or (prev_us is None and t_us != 0) or (prev_us is not None and t_us <= prev_us):
            raise ValueError(f"{label}: row {i + 1} Time not a strictly increasing 1 ms lattice point from 0")
        if prev_us is not None and t_us != prev_us + 1000:
            gaps.append([i + 1, prev_us // 1000, t_us // 1000])
        prev_us = t_us
        fz, mx, cy = ints[1], ints[2], ints[5]
        fz_min = fz if fz_min is None or fz < fz_min else fz_min
        if fz >= FZ_MIN_MICRO and abs(mx * 10**6 - cy * fz) > fz:
            ident_ok = False
        cop.append(micro_to_float(g[15], abs(cy)))
        rows += 1
    return {"cop": cop, "rows": rows, "fz_min_micro": fz_min, "identity_ok": ident_ok, "time_gaps": gaps}


def self_test() -> None:
    rng = random.Random(3)
    for _ in range(20000):
        n = rng.randrange(0, 10**rng.randrange(1, 13))
        neg = "-" if rng.random() < 0.5 else ""
        tok = f"{neg}{n // 10**6}.{n % 10**6:06d}"
        a, b = micro_to_float(neg, n), float(tok)
        assert struct.pack("<d", a) == struct.pack("<d", b), tok
    text, exp, _ = S.synthetic_trial(seed=19, n=2100, negative_zero_row=1500)
    r = derive(text, "synth")
    assert struct.pack(f"<{len(exp)}d", *exp) == struct.pack(f"<{len(r['cop'])}d", *r["cop"]) and r["identity_ok"]
    assert r["time_gaps"] == []
    lines = text.split("\r\n")
    lf = lines[-2].split(",")
    jumped = "\r\n".join(lines[:-2] + [",".join(["2.103000"] + lf[1:])] + lines[-1:])
    assert derive(jumped, "jump")["time_gaps"] == [[2100, 2098, 2103]], "forward Time step not recorded"
    f = lines[9].split(",")
    for bad in ("\r\n".join(lines[:9] + [",".join(f[:5] + ["inf"])] + lines[10:]),
                "\r\n".join(lines[:9] + [",".join(f[:5] + ["0.5"])] + lines[10:]),
                "\r\n".join(lines[:9] + [",".join(["0.009000"] + f[1:])] + lines[10:]),
                "\r\n".join(lines[:9] + [",".join(["0.007500"] + f[1:])] + lines[10:])):
        try:
            derive(bad, "bad")
        except ValueError:
            continue
        raise AssertionError("verify self-test: malformed accepted")
    f = lines[9].split(",")
    shifted = "\r\n".join(lines[:9] + [",".join(f[:5] + [f"{float(f[5]) + 0.001:.6f}"])] + lines[10:])
    assert not derive(shifted, "shift")["identity_ok"], "identity violation not detected"
    print("verify self-test ok (20,000 random decimal tokens == float(), synthetic trial, malformed and identity rejection)")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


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

    index = [json.loads(l) for l in args.index.read_text().splitlines() if l.strip()]
    by_path = {}
    for row in index:
        if row["sample_path"] in by_path:
            fail(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row
    stats = json.loads(args.stats.read_text())

    expected_paths = set()
    excluded = []
    seen_sha = {}
    total_values = total_bytes = 0
    counts = []
    gmin, gmax = math.inf, -math.inf
    time_steps = []
    for rel, subj, cond, size, sha in P.TRIAL_PINS:
        raw = (args.download_dir / rel).read_bytes()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"{rel}: download differs from pin")
        d = derive(raw.decode("ascii"), rel)
        if d["time_gaps"]:
            time_steps.append({"file": rel, "gaps_row_prev_ms_ms": d["time_gaps"]})
        if d["rows"] < MIN_ROWS:
            excluded.append(rel)
            continue
        if d["fz_min_micro"] < FZ_MIN_MICRO:
            excluded.append(rel)
            continue
        vals = d["cop"]
        payload = struct.pack(f"<{len(vals)}d", *vals)
        stored = struct.unpack(f"<{len(vals)}d", payload)
        distinct = len(set(stored))
        if distinct < 2:
            excluded.append(rel)
            continue
        if not d["identity_ok"]:
            fail(f"{rel}: CoPy deviates from Mx/Fz by more than 1e-6 m")
        if not all(math.isfinite(v) for v in stored):
            fail(f"{rel}: non-finite value")
        sp = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/S{subj:02d}_{cond}.bin"
        expected_paths.add(sp)
        out = args.data_root / sp
        if not out.is_file() or out.read_bytes() != payload:
            fail(f"{sp}: sample bytes differ from re-derivation")
        psha = hashlib.sha256(payload).hexdigest()
        if psha in seen_sha:
            fail(f"{sp}: payload identical to {seen_sha[psha]}")
        seen_sha[psha] = sp
        row = by_path.get(sp)
        if row is None:
            fail(f"{sp}: missing index row")
        reps = sum(1 for a, b in zip(stored, stored[1:]) if a == b)
        want = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "sample_path": sp,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(vals),
            "float_format": "ieee754", "source_file": rel, "source_column": "CoPy",
            "subject": subj, "condition": cond, "sampling_hz": 1000, "unit": "m",
            "min": min(stored), "max": max(stored), "distinct_values": distinct,
            "repeat_prev_share": round(reps / (len(stored) - 1), 6),
            "fz_min_n": d["fz_min_micro"] / 10**6, "sha256": psha,
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{sp}: index field {k}={row.get(k)!r}, expected {v!r}")
        if row.get("visual") is None or row.get("music") is None:
            fail(f"{sp}: missing condition metadata")
        total_values += len(vals)
        total_bytes += len(payload)
        counts.append(len(vals))
        gmin, gmax = min(gmin, want["min"]), max(gmax, want["max"])

    if set(by_path) != expected_paths:
        fail(f"index rows differ from re-derived set: extra={sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {str(p.relative_to(args.data_root)) for p in args.samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if sorted(e["file"] for e in stats["excluded"]) != sorted(excluded):
        fail(f"excluded list {stats['excluded']} differs from re-derived {excluded}")
    if stats.get("time_steps_not_1ms") != time_steps:
        fail(f"time_steps_not_1ms {stats.get('time_steps_not_1ms')} differs from re-derived {time_steps}")
    counts.sort()
    median = counts[len(counts) // 2]
    for k, v in (("sample_count", len(counts)), ("total_values", total_values),
                 ("total_size_bytes", total_bytes), ("median_values", median)):
        if stats[k] != v:
            fail(f"stats {k}={stats[k]} expected {v}")
    if not (total_values >= 10000 or total_bytes >= 100_000) or median < 1000:
        fail("acceptance floors not met")
    if gmin == gmax:
        fail("degenerate series")

    man = tomllib.loads(args.manifest.read_text())
    if man["dataset_id"] != P.DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in man["series"] if s["id"] == P.SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one CoPy series")
    s = series[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(counts)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok: {len(counts)} samples, {total_values} values, {total_bytes} bytes, median {median} values, "
          f"excluded {len(excluded)} {excluded}, CoPy range [{gmin}, {gmax}] m")
    return 0


if __name__ == "__main__":
    sys.exit(main())
