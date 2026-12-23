#!/usr/bin/env python3
"""Build: de-interleave lead III of every pinned SHAREE record as int8.

For each pinned record (sharee_pins.RECORDS, RECORDS order): parse the WFDB
header and require the pinned geometry and calibration (3 signals, 128 Hz,
all format 80 in <rec>.dat, gain 35(-5)/mV, 8-bit ADC, ADC zero 0, names
III/V3/V5, initial values 0/10/20, pinned checksums); require the .dat to be
exactly 3 x frames bytes with the pinned SHA-256; verify the 16-bit WFDB
checksum of all three signals and the initial values against the data; write
lead III (every 3rd byte from offset 0) as signed int8 = stored byte - 128.
Nothing is clipped, remapped or cut; -128 (WFDB invalid) stays in place and
is counted. Writes samples, samples.jsonl and ingest_stats.json.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharee_pins as P  # noqa: E402
from sharee_synth import synth_pin, write_synth  # noqa: E402

XOR80 = bytes(b ^ 0x80 for b in range(256))  # offset-binary byte -> two's complement byte


def parse_header(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    head = lines[0].split()
    sigs = []
    for ln in lines[1:]:
        f = ln.split()
        if len(f) < 9:
            raise ValueError(f"short signal line: {ln!r}")
        sigs.append({"file": f[0], "fmt": f[1], "gain": f[2], "adcres": f[3], "adczero": f[4],
                     "init": int(f[5]), "checksum": int(f[6]), "blocksize": f[7], "name": " ".join(f[8:])})
    return {"record": head[0], "nsig": int(head[1]), "freq": head[2], "frames": int(head[3]), "signals": sigs}


def check_header(h: dict, pin: dict) -> None:
    rec = pin["record"]
    if (h["record"], h["nsig"], h["freq"], h["frames"]) != (rec, P.NSIG, P.SAMPLING_HZ, pin["frames"]):
        raise ValueError(f"{rec}: header geometry {h['record']} {h['nsig']} {h['freq']} {h['frames']}")
    if len(h["signals"]) != P.NSIG:
        raise ValueError(f"{rec}: {len(h['signals'])} signal lines")
    for i, s in enumerate(h["signals"]):
        want = (f"{rec}.dat", "80", P.GAIN_STRING, P.ADC_RES, P.ADC_ZERO, P.INITIAL_VALUES[i],
                pin["checksums"][i], P.SIGNAL_NAMES[i])
        got = (s["file"], s["fmt"], s["gain"], s["adcres"], s["adczero"], s["init"], s["checksum"], s["name"])
        if got != want:
            raise ValueError(f"{rec}: signal {i} {got} != {want}")


def decode_record(dat: Path, pin: dict, out: Path | None, want_sha: str | None) -> dict:
    rec, frames = pin["record"], pin["frames"]
    raw = dat.read_bytes()
    if len(raw) != P.NSIG * frames:
        raise ValueError(f"{rec}: .dat size {len(raw)} != {P.NSIG} x {frames}")
    if want_sha is not None and hashlib.sha256(raw).hexdigest() != want_sha:
        raise ValueError(f"{rec}: .dat SHA-256 mismatch")
    cols = [raw[s::P.NSIG] for s in range(P.NSIG)]
    for s, col in enumerate(cols):
        c = (sum(col) - 128 * len(col)) & 0xFFFF
        c = c - 0x10000 if c >= 0x8000 else c
        if c != pin["checksums"][s]:
            raise ValueError(f"{rec}: signal {s} checksum {c} != {pin['checksums'][s]}")
        if col[0] - 128 != P.INITIAL_VALUES[s]:
            raise ValueError(f"{rec}: signal {s} initial value {col[0] - 128} != {P.INITIAL_VALUES[s]}")
    lead = cols[P.EMIT_INDEX]
    payload = lead.translate(XOR80)
    raw_hist = collections.Counter(lead)
    hist = {b - 128: n for b, n in raw_hist.items()}
    flat = 0
    nwin = 0
    w = P.FLAT_WINDOW
    for i in range(0, len(lead), w):
        seg = lead[i : i + w]
        nwin += 1
        if max(seg) == min(seg):
            flat += 1
    n = len(lead)
    top_code, top_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    stats = {
        "record": rec,
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "distinct_codes": len(hist),
        "invalid_count": hist.get(P.INVALID_CODE, 0),
        "code_plus127_count": hist.get(127, 0),
        "code_minus127_count": hist.get(-127, 0),
        "top_code": top_code,
        "top_code_count": top_n,
        "flat_1s_windows": flat,
        "windows_1s": nwin,
        "sum": sum(lead) - 128 * n,
        "sample_sha256": hashlib.sha256(payload).hexdigest(),
    }
    if stats["invalid_count"] > P.MAX_INVALID_FRACTION * n:
        raise ValueError(f"{rec}: invalid fraction {stats['invalid_count'] / n:.4f}")
    if stats["distinct_codes"] < P.MIN_DISTINCT_CODES:
        raise ValueError(f"{rec}: only {stats['distinct_codes']} distinct codes")
    if top_n > P.MAX_TOP_CODE_FRACTION * n:
        raise ValueError(f"{rec}: code {top_code} holds {top_n / n:.3f}")
    if flat > P.MAX_FLAT_WINDOW_FRACTION * nwin:
        raise ValueError(f"{rec}: {flat}/{nwin} flat 1 s windows")
    if out is not None:
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
    return {"stats": stats, "hist": hist}


def self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="sharee_build_selftest_") as td:
        d = Path(td)
        expected = write_synth(d, "syn_good")
        pin = synth_pin(d, "syn_good")
        check_header(parse_header((d / "syn_good.hea").read_text()), pin)
        out = d / "syn_good.bin"
        res = decode_record(d / "syn_good.dat", pin, out, None)
        got = list(memoryview(out.read_bytes()).cast("b"))
        assert got == expected, "self-test: decoded values differ"
        assert res["stats"]["invalid_count"] == expected.count(-128) == 1
        assert res["stats"]["min"] == -128 and res["stats"]["max"] == 127
        assert res["stats"]["flat_1s_windows"] >= 1
        for variant in ("bad_checksum", "bad_gain", "truncated", "bad_init", "bad_name"):
            write_synth(d, f"syn_{variant}", variant=variant)
            vpin = synth_pin(d, f"syn_{variant}")
            if variant in ("bad_gain", "bad_init", "bad_name"):
                vpin = dict(vpin, checksums=pin["checksums"])
            try:
                check_header(parse_header((d / f"syn_{variant}.hea").read_text()), dict(vpin, record=f"syn_{variant}"))
                decode_record(d / f"syn_{variant}.dat", vpin, None, None)
            except ValueError:
                continue
            raise AssertionError(f"self-test: variant {variant} was not rejected")
    print("build self-test ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    self_test()

    series_dir = args.samples_root / P.SERIES_ID
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows, per_record = [], []
    total_hist: collections.Counter = collections.Counter()
    for pin in P.record_rows():
        rec = pin["record"]
        hea = args.download_dir / f"{rec}.hea"
        hb = hea.read_bytes()
        if len(hb) != pin["hea_bytes"] or hashlib.sha256(hb).hexdigest() != pin["hea_sha256"]:
            raise SystemExit(f"{rec}.hea pin mismatch")
        check_header(parse_header(hb.decode("ascii")), pin)
        out = series_dir / f"{rec}.bin"
        res = decode_record(args.download_dir / f"{rec}.dat", pin, out, pin["dat_sha256"])
        st = res["stats"]
        total_hist.update(res["hist"])
        per_record.append(st)
        rows.append({
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "sample_path": str(out.relative_to(args.data_root)),
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": st["value_count"],
            "value_count": st["value_count"],
            "record": rec,
            "lead": P.SIGNAL_NAMES[P.EMIT_INDEX],
            "sampling_hz": int(P.SAMPLING_HZ),
            "gain_adu_per_mv": 35,
            "baseline_adu": -5,
            "min": st["min"],
            "max": st["max"],
            "invalid_count": st["invalid_count"],
            "sha256": st["sample_sha256"],
        })
        print(f"record {rec}: values={st['value_count']} range={st['min']}..{st['max']} distinct={st['distinct_codes']} "
              f"invalid={st['invalid_count']} +127={st['code_plus127_count']} flat1s={st['flat_1s_windows']}/{st['windows_1s']} "
              f"top={st['top_code']}:{st['top_code_count'] / st['value_count']:.3f}")

    with open(args.index, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    values = sum(r["value_count"] for r in rows)
    sizes = sorted(r["value_count"] for r in rows)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(bytes.fromhex(r["sha256"]))
    summary = {
        "dataset_id": P.DATASET_ID,
        "series_id": P.SERIES_ID,
        "sample_count": len(rows),
        "total_values": values,
        "total_bytes": values,
        "min_sample_values": sizes[0],
        "median_sample_values": sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) // 2,
        "max_sample_values": sizes[-1],
        "invalid_count": total_hist.get(P.INVALID_CODE, 0),
        "code_plus127_count": total_hist.get(127, 0),
        "code_minus127_count": total_hist.get(-127, 0),
        "distinct_codes": len(total_hist),
        "aggregate_sample_sha256": agg.hexdigest(),
        "histogram": {str(k): total_hist[k] for k in sorted(total_hist)},
        "records": per_record,
    }
    args.stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build ok: samples={len(rows)} values={values} median={summary['median_sample_values']} "
          f"invalid={summary['invalid_count']} distinct={summary['distinct_codes']} aggregate_sha256={agg.hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
