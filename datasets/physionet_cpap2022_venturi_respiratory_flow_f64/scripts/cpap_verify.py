#!/usr/bin/env python3
"""Independent re-derivation and check of the CPAP2022 Venturi Flow samples.

Does not reuse the build parser: splits lines and fields by hand (rejecting
quotes), locates 'Flow [L/s]' in the header line by name, and converts every
Flow token with an exact integer decimal parser (digits * 10**exp, then
Python's correctly rounded int -> float / int true division; the sign is applied
last so '-0' gives -0.0), self-tested bit-equal to float() on random tokens.
Re-applies the same exclusion rule (non-numeric Flow token anywhere, no rows,
or bit-constant Flow excludes the whole trial) and compares sample bytes,
every index field (stats computed from the stored doubles), ingest stats,
stray files, payload uniqueness, floors and the manifest totals."""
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
import cpap_pins as P  # noqa: E402
import cpap_synth as S  # noqa: E402

TOK_RE = re.compile(r"(-?)(\d*)(?:\.(\d*))?(?:[eE]([-+]?\d+))?")
TIME_RE = re.compile(r"(\d+)(?:\.(\d+))?")


def exact_float(tok: str) -> float | None:
    m = TOK_RE.fullmatch(tok)
    if m is None:
        return None
    neg, ip, fp, ex = m.group(1), m.group(2), m.group(3) or "", m.group(4)
    if not ip and not fp:
        return None
    digits = int((ip or "0") + fp)
    e = (int(ex) if ex else 0) - len(fp)
    try:
        v = float(digits * 10**e) if e >= 0 else digits / 10**(-e)
    except OverflowError:
        return None
    if not math.isfinite(v):
        return None
    return -v if neg else v


def time_on_lattice(tok: str, i: int) -> bool:
    m = TIME_RE.fullmatch(tok)
    if m is None:
        return False
    frac = m.group(2) or ""
    n = int(m.group(1) + frac)
    return n * 100 == i * 10**len(frac)


def derive(text: str, label: str) -> dict:
    if '"' in text:
        raise ValueError(f"{label}: quoted fields not expected")
    if "\r\n" in text:
        eol, body = "crlf", text.split("\r\n")
    else:
        eol, body = "lf", text.split("\n")
    final_nl = body[-1] == ""
    if final_nl:
        body = body[:-1]
    for ln in body:
        if "\r" in ln or "\n" in ln:
            raise ValueError(f"{label}: mixed line endings")
    header = body[0].split(",")
    if body[0] != P.HEADER:
        raise ValueError(f"{label}: header line differs from {P.HEADER!r}")
    fi = header.index(P.FLOW_COLUMN)
    ti = header.index("Time [s]")
    flow: list[float] = []
    bad = 0
    time_off = 0
    for i, ln in enumerate(body[1:]):
        f = ln.split(",")
        if len(f) != len(header):
            raise ValueError(f"{label}: row {i + 1} has {len(f)} fields")
        v = exact_float(f[fi])
        if v is None:
            bad += 1
            continue
        flow.append(v)
        if not time_on_lattice(f[ti], i):
            time_off += 1
    return {"flow": flow, "rows": len(body) - 1, "bad": bad, "time_off": time_off, "eol": eol, "final_newline": final_nl}


def self_test() -> None:
    rng = random.Random(5)
    for _ in range(20000):
        k = rng.random()
        if k < 0.6:
            tok = f"{rng.uniform(-2, 2):.{rng.randrange(1, 18)}g}"
        elif k < 0.8:
            tok = repr(rng.uniform(-2, 2) * 10**rng.randrange(-8, 3))
        else:
            tok = f"{rng.uniform(-9, 9):.{rng.randrange(0, 16)}e}"
        a, b = exact_float(tok), float(tok)
        assert a is not None and struct.pack("<d", a) == struct.pack("<d", b), tok
    for tok in ("-0", "0", "-0.0", "0.000"):
        assert struct.pack("<d", exact_float(tok)) == struct.pack("<d", float(tok)), tok
    for tok in ("", "-", ".", "NaN", "inf", "1e999", "1,2", "0x10", "--1"):
        assert exact_float(tok) is None, tok
    text, exp, _ = S.synthetic_trial(seed=23, n=2500)
    d = derive(text, "synth")
    assert struct.pack(f"<{len(exp)}d", *exp) == struct.pack(f"<{len(d['flow'])}d", *d["flow"])
    assert d["bad"] == 0 and d["time_off"] == 0 and d["eol"] == "crlf" and d["final_newline"]
    dl = derive(S.synthetic_trial(seed=23, n=2500, eol="\n")[0], "lf")
    assert dl["flow"] == d["flow"] and dl["eol"] == "lf"
    lines = text.split("\r\n")
    f = lines[4].split(",")
    assert derive("\r\n".join(lines[:4] + [",".join(f[:2] + ["nan"] + f[3:])] + lines[5:]), "n")["bad"] == 1
    assert derive("\r\n".join(lines[:4] + [",".join(["0.035"] + f[1:])] + lines[5:]), "t")["time_off"] == 1
    for bad in ("\r\n".join(lines[:4] + [",".join(f[:5])] + lines[5:]),
                text.replace("Flow [L/s]", "Flow", 1),
                text.replace("\r\n", "\n", 3)):
        try:
            derive(bad, "bad")
        except ValueError:
            continue
        raise AssertionError("verify self-test: malformed accepted")
    print("verify self-test ok (20,000 random tokens == float(), signed zeros, synthetic CRLF/LF trials, "
          "non-numeric/time-lattice detection, malformed rejection)")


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
    by_path: dict[str, dict] = {}
    for row in index:
        if row["sample_path"] in by_path:
            fail(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row
    stats = json.loads(args.stats.read_text())

    expected_paths: set[str] = set()
    excluded: list[str] = []
    time_files: list[str] = []
    seen_sha: dict[str, str] = {}
    total_values = total_bytes = zeros = negzeros = 0
    counts: list[int] = []
    gmin, gmax = math.inf, -math.inf
    for rel, subj, peep, btype, size, sha in P.TRIAL_PINS:
        raw = (args.download_dir / rel).read_bytes()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"{rel}: download differs from pin")
        d = derive(raw.decode("ascii"), rel)
        if d["time_off"]:
            time_files.append(rel)
        vals = d["flow"]
        payload = struct.pack(f"<{len(vals)}d", *vals)
        words = [payload[i:i + 8] for i in range(0, len(payload), 8)]
        if d["bad"] or not vals or len(set(words)) < 2:
            excluded.append(rel)
            continue
        stored = struct.unpack(f"<{len(vals)}d", payload)
        sp = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{peep}cmH2O_{btype}_S{subj:02d}.bin"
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
        z = sum(1 for v in stored if v == 0.0)
        nz = sum(1 for w in words if w == b"\x00" * 7 + b"\x80")
        reps = sum(1 for a, b in zip(words, words[1:]) if a == b)
        want = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "sample_path": sp,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(vals),
            "float_format": "ieee754", "source_file": rel, "source_column": P.FLOW_COLUMN,
            "subject": subj, "peep_cmh2o": peep, "breath_type": btype, "sampling_hz": 100, "unit": "L/s",
            "min": min(stored), "max": max(stored), "distinct_values": len(set(words)),
            "zero_count": z, "negative_zero_count": nz,
            "repeat_prev_share": round(reps / (len(stored) - 1), 6) if len(stored) > 1 else 0.0,
            "sha256": psha,
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{sp}: index field {k}={row.get(k)!r}, expected {v!r}")
        extra = set(row) - set(want)
        if extra:
            fail(f"{sp}: unexpected index fields {sorted(extra)}")
        if not all(math.isfinite(v) for v in stored):
            fail(f"{sp}: non-finite value")
        total_values += len(vals)
        total_bytes += len(payload)
        zeros += z
        negzeros += nz
        counts.append(len(vals))
        gmin, gmax = min(gmin, want["min"]), max(gmax, want["max"])

    if set(by_path) != expected_paths:
        fail(f"index rows differ from re-derived set: {sorted(set(by_path) ^ expected_paths)[:5]}")
    on_disk = {str(p.relative_to(args.data_root)) for p in args.samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if sorted(e["file"] for e in stats["excluded"]) != sorted(excluded):
        fail(f"excluded list {stats['excluded']} differs from re-derived {excluded}")
    if sorted(t["file"] for t in stats["time_off_lattice_files"]) != sorted(time_files):
        fail(f"time-lattice anomaly files differ from re-derived {time_files[:5]}")
    counts.sort()
    median = counts[len(counts) // 2]
    for k, v in (("sample_count", len(counts)), ("total_values", total_values),
                 ("total_size_bytes", total_bytes), ("median_values", median),
                 ("zero_count", zeros), ("negative_zero_count", negzeros)):
        if stats[k] != v:
            fail(f"stats {k}={stats[k]} expected {v}")
    if not (total_values >= 10000 or total_bytes >= 100_000) or median < 1000:
        fail("acceptance floors not met")
    if gmin == gmax or zeros == total_values:
        fail("degenerate series")
    if len(counts) < 0.9 * len(P.TRIAL_PINS):
        fail(f"only {len(counts)} of {len(P.TRIAL_PINS)} trials kept")

    man = tomllib.loads(args.manifest.read_text())
    if man["dataset_id"] != P.DATASET_ID:
        fail("manifest dataset_id")
    if len(man["series"]) != 1 or man["series"][0]["id"] != P.SERIES_ID:
        fail("manifest must declare exactly the one Flow series")
    s = man["series"][0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(counts)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok: {len(counts)} samples, {total_values} values, {total_bytes} bytes, median {median} values, "
          f"excluded {len(excluded)} {excluded}, Flow range [{gmin}, {gmax}] L/s, zeros {zeros} (negative {negzeros})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
