#!/usr/bin/env python3
"""Verify: independently re-derive every SHAREE lead-III sample.

Separate implementation from sharee_build.py: regex header tokenizer, decode
through array('b') with an arithmetic (byte - 128) table, signed sums for
the WFDB checksums, set/count based statistics. Checks sample bytes, every
index field, ingest stats, manifest totals, floors, stray files, payload
uniqueness, and the same missing-value policy (-128 kept and counted, no
clipping) and content sanity limits as the build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharee_pins as P  # noqa: E402
from sharee_synth import synth_pin, write_synth  # noqa: E402

TO_SIGNED = bytes(((b - 128) & 0xFF) for b in range(256))
HEAD_RE = re.compile(r"^(\S+)\s+(\d+)\s+(\d+)\s+(\d+)(?:\s+.*)?$")
SIG_RE = re.compile(r"^(\S+)\s+(\d+)\s+(\S+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(.+?)\s*$")


def tokenize(text: str, pin: dict) -> None:
    lines = [ln for ln in text.split("\n") if ln.strip() and not ln.startswith("#")]
    m = HEAD_RE.match(lines[0].strip())
    if not m or m.groups() != (pin["record"], "3", "128", str(pin["frames"])):
        raise ValueError(f"{pin['record']}: header line {lines[0]!r}")
    if len(lines) != 4:
        raise ValueError(f"{pin['record']}: expected 3 signal lines")
    for i, ln in enumerate(lines[1:]):
        s = SIG_RE.match(ln.strip())
        if not s:
            raise ValueError(f"{pin['record']}: bad signal line {ln!r}")
        f = s.groups()
        exp = (f"{pin['record']}.dat", "80", "35(-5)/mV", "8", "0", str((0, 10, 20)[i]),
               str(pin["checksums"][i]), "0", ("III", "V3", "V5")[i])
        if f != exp:
            raise ValueError(f"{pin['record']}: signal {i} {f} != {exp}")


def derive(dat: Path, pin: dict) -> tuple[bytes, dict]:
    raw = dat.read_bytes()
    if len(raw) != 3 * pin["frames"]:
        raise ValueError(f"{pin['record']}: size {len(raw)}")
    leads = []
    for s in range(3):
        a = array("b")
        a.frombytes(raw[s::3].translate(TO_SIGNED))
        c = sum(a) % 65536
        if c >= 32768:
            c -= 65536
        if c != pin["checksums"][s]:
            raise ValueError(f"{pin['record']}: checksum signal {s}")
        if a[0] != (0, 10, 20)[s]:
            raise ValueError(f"{pin['record']}: initial value signal {s}")
        leads.append(a)
    a = leads[0]
    n = len(a)
    codes = set(a)
    counts = {v: a.count(v) for v in codes}
    top_n = max(counts.values())
    top_code = min(v for v, k in counts.items() if k == top_n)
    flat = 0
    nwin = 0
    for i in range(0, n, 128):
        nwin += 1
        if len(set(a[i : i + 128])) == 1:
            flat += 1
    payload = a.tobytes()
    st = {
        "record": pin["record"],
        "value_count": n,
        "min": min(codes),
        "max": max(codes),
        "distinct_codes": len(codes),
        "invalid_count": counts.get(-128, 0),
        "code_plus127_count": counts.get(127, 0),
        "code_minus127_count": counts.get(-127, 0),
        "top_code": top_code,
        "top_code_count": top_n,
        "flat_1s_windows": flat,
        "windows_1s": nwin,
        "sum": sum(a),
        "sample_sha256": hashlib.sha256(payload).hexdigest(),
    }
    if st["invalid_count"] > 0.05 * n or st["distinct_codes"] < 32 or top_n > 0.5 * n or flat > 0.2 * nwin:
        raise ValueError(f"{pin['record']}: content sanity limits violated {st}")
    return payload, st


def self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="sharee_verify_selftest_") as td:
        d = Path(td)
        exp = write_synth(d, "syn_good", frames=90007)
        pin = synth_pin(d, "syn_good")
        tokenize((d / "syn_good.hea").read_text(), pin)
        payload, st = derive(d / "syn_good.dat", pin)
        assert payload == bytes(v & 0xFF for v in exp), "verify self-test: payload differs"
        assert st["invalid_count"] == 1 and st["min"] == -128 and st["max"] == 127
        for variant in ("bad_checksum", "bad_gain", "truncated", "bad_init", "bad_name"):
            write_synth(d, f"v_{variant}", frames=90007, variant=variant)
            vpin = dict(synth_pin(d, f"v_{variant}"))
            if variant != "bad_checksum":
                vpin["checksums"] = pin["checksums"]
            try:
                tokenize((d / f"v_{variant}.hea").read_text(), vpin)
                derive(d / f"v_{variant}.dat", vpin)
            except ValueError:
                continue
            raise AssertionError(f"verify self-test: {variant} accepted")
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

    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != P.SERIES_ID:
        raise SystemExit("manifest must declare exactly the one primary series")
    ms = series[0]

    rows = [json.loads(ln) for ln in args.index.read_text().splitlines() if ln.strip()]
    if len(rows) != len(P.RECORDS):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(P.RECORDS)}")
    stats = json.loads(args.stats.read_text())
    series_dir = args.samples_root / P.SERIES_ID
    expected_files = {f"{p['record']}.bin" for p in P.record_rows()}
    present = {p.name for p in args.samples_root.rglob("*") if p.is_file()}
    if present != expected_files or {p.name for p in args.samples_root.iterdir()} != {P.SERIES_ID}:
        raise SystemExit(f"stray or missing sample files: {sorted(present ^ expected_files)[:10]}")

    if len(stats.get("records", [])) != len(P.RECORDS):
        raise SystemExit("ingest stats record list length differs")
    seen_sha = set()
    total = 0
    hist_total: dict[int, int] = {}
    agg = hashlib.sha256()
    for pin, row, srec in zip(P.record_rows(), rows, stats["records"]):
        rec = pin["record"]
        hea = (args.download_dir / f"{rec}.hea").read_bytes()
        if hashlib.sha256(hea).hexdigest() != pin["hea_sha256"]:
            raise SystemExit(f"{rec}.hea hash")
        tokenize(hea.decode("ascii"), pin)
        dat = args.download_dir / f"{rec}.dat"
        h = hashlib.sha256()
        with open(dat, "rb") as f:
            for block in iter(lambda: f.read(1 << 22), b""):
                h.update(block)
        if h.hexdigest() != pin["dat_sha256"]:
            raise SystemExit(f"{rec}.dat hash")
        payload, st = derive(dat, pin)
        sample = series_dir / f"{rec}.bin"
        if sample.read_bytes() != payload:
            raise SystemExit(f"{rec}: sample bytes differ from re-derivation")
        if st != srec:
            raise SystemExit(f"{rec}: ingest stats differ\n{st}\n{srec}")
        want = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID,
            "sample_path": f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{rec}.bin",
            "numeric_kind": "int", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": pin["frames"], "value_count": pin["frames"], "record": rec, "lead": "III",
            "sampling_hz": 128, "gain_adu_per_mv": 35, "baseline_adu": -5, "min": st["min"], "max": st["max"],
            "invalid_count": st["invalid_count"], "sha256": st["sample_sha256"],
        }
        if row != want:
            raise SystemExit(f"{rec}: index row differs\n{row}\n{want}")
        if (args.data_root / row["sample_path"]).resolve() != sample.resolve():
            raise SystemExit(f"{rec}: sample_path does not resolve to the sample")
        if st["sample_sha256"] in seen_sha:
            raise SystemExit(f"{rec}: duplicate payload")
        seen_sha.add(st["sample_sha256"])
        agg.update(bytes.fromhex(st["sample_sha256"]))
        total += st["value_count"]
        a = array("b")
        a.frombytes(payload)
        for v in set(a):
            hist_total[v] = hist_total.get(v, 0) + a.count(v)
        print(f"verify {rec}: ok values={st['value_count']} invalid={st['invalid_count']} distinct={st['distinct_codes']}")

    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(rows)}/{total}")
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("int", 8, "little"):
        raise SystemExit("manifest series type mismatch")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) // 2
    if total < 10_000 or median < 1_000 or total > 1_000_000_000:
        raise SystemExit("floors/cap violated")
    checks = {
        "sample_count": len(rows), "total_values": total, "total_bytes": total, "median_sample_values": median,
        "min_sample_values": sizes[0], "max_sample_values": sizes[-1],
        "invalid_count": hist_total.get(-128, 0), "code_plus127_count": hist_total.get(127, 0),
        "code_minus127_count": hist_total.get(-127, 0), "distinct_codes": len(hist_total),
        "aggregate_sample_sha256": agg.hexdigest(),
        "histogram": {str(k): hist_total[k] for k in sorted(hist_total)},
    }
    for k, v in checks.items():
        if stats.get(k) != v:
            raise SystemExit(f"ingest stats {k}: {stats.get(k)!r} != {v!r}")
    print(f"verify ok: samples={len(rows)} values={total} median={median} invalid={checks['invalid_count']} "
          f"aggregate_sha256={checks['aggregate_sample_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
