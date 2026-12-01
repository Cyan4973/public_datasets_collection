#!/usr/bin/env python3
"""Build the CVES head-up-tilt MCA TCD channel samples from local downloads.

For each of the 36 kept records (s0064-s0295, one TCD output regime): parse the WFDB header, locate mcar and mcal
by signal name, de-interleave the format-16 frames with array('h'), check
length, initial value and WFDB checksum, classify every full 60 s window as
active or inactive by the pinned rule (cves_pins.py: spread >= 100 DAQ steps and
median >= 328 DAQ steps above baseline, rejecting flat and probe-loss dropout), and write each kept
channel's stored codes unchanged as one little-endian int16 sample. Every
kept channel must satisfy the pinned regime assertion (header gain in
[8,000, 25,000) and a 10-sample envelope hold period).
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cves_pins as pins  # noqa: E402
import cves_synth  # noqa: E402

GAIN_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\((-?[0-9]+)\)/(.+)$")


def parse_header(text: str, record: str, nsamp: int | None) -> dict:
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    head = lines[0].split()
    if len(head) < 4 or head[0] != record or head[1] != str(pins.N_SIGNALS) or head[2] != str(pins.SAMPLING_HZ):
        raise ValueError(f"{record}: bad record line {head}")
    if nsamp is not None and int(head[3]) != nsamp:
        raise ValueError(f"{record}: nsamp {head[3]} != pinned {nsamp}")
    signals = []
    for line in lines[1:]:
        tok = line.split()
        if len(tok) != 9 or tok[0] != f"{record}.dat" or tok[1] != "16" or tok[3] != "16" or tok[4] != "0" or tok[7] != "0":
            raise ValueError(f"{record}: unexpected signal line {line!r}")
        match = GAIN_RE.match(tok[2])
        if not match:
            raise ValueError(f"{record}: bad gain field {tok[2]!r}")
        signals.append({
            "name": tok[8], "gain_text": match.group(1), "gain": float(match.group(1)),
            "baseline": int(match.group(2)), "units": match.group(3),
            "initial": int(tok[5]), "checksum": int(tok[6]),
        })
    if tuple(s["name"] for s in signals) != pins.SIGNAL_NAMES:
        raise ValueError(f"{record}: signal names {[s['name'] for s in signals]}")
    return {"nsamp": int(head[3]), "signals": signals}


def decode(header: dict, data: bytes, record: str) -> dict[str, array.array]:
    nsig = len(header["signals"])
    if len(data) != header["nsamp"] * nsig * 2:
        raise ValueError(f"{record}: .dat size {len(data)} != nsamp*{nsig}*2")
    values = array.array("h")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    out = {}
    for i, sig in enumerate(header["signals"]):
        channel = values[i::nsig]
        if len(channel) != header["nsamp"] or channel[0] != sig["initial"]:
            raise ValueError(f"{record}: {sig['name']} length/initial value mismatch")
        if sum(channel) % 65536 != sig["checksum"] % 65536:
            raise ValueError(f"{record}: WFDB checksum mismatch for {sig['name']}")
        out[sig["name"]] = channel
    return out


def classify(channel: array.array, gain: float, baseline: int) -> dict:
    step = gain * pins.DAQ_STEP_VOLTS
    threshold = pins.ACTIVE_MIN_DAQ_STEPS * step
    median_threshold = pins.ACTIVE_MIN_MEDIAN_DAQ_STEPS * step
    n_windows = len(channel) // pins.WINDOW_SAMPLES
    spreads = []
    active = 0
    low_median = 0
    for w in range(n_windows):
        window = sorted(channel[w * pins.WINDOW_SAMPLES:(w + 1) * pins.WINDOW_SAMPLES])
        spread = window[pins.WINDOW_HI_RANK] - window[pins.WINDOW_LO_RANK]
        spreads.append(spread)
        median_ok = (window[pins.WINDOW_MID_RANK] - baseline) >= median_threshold
        if not median_ok:
            low_median += 1
        if spread >= threshold and median_ok:
            active += 1
    near_zero_limit = pins.NEAR_ZERO_VOLTS * gain
    near_zero = sum(1 for v in channel if abs(v - baseline) < near_zero_limit)
    spreads.sort()
    median_spread = spreads[len(spreads) // 2] if spreads else 0
    residual = 0.0
    for v in channel[:pins.LATTICE_CHECK_VALUES]:
        x = (v - baseline) / gain / pins.DAQ_STEP_VOLTS
        residual = max(residual, abs(x - round(x)))
    distinct = len(set(channel))
    keep = (
        n_windows > 0
        and active * pins.KEEP_MIN_ACTIVE_DEN >= pins.KEEP_MIN_ACTIVE_NUM * n_windows
        and distinct >= pins.MIN_DISTINCT_CODES
    )
    return {
        "daq_step_codes": round(step, 6),
        "window_count": n_windows,
        "active_window_count": active,
        "active_window_fraction": round(active / n_windows, 6) if n_windows else 0.0,
        "low_median_window_count": low_median,
        "near_zero_volt_fraction": round(near_zero / len(channel), 6) if len(channel) else 0.0,
        "median_window_spread_daq_steps": round(median_spread / step, 3),
        "daq_lattice_max_residual": round(residual, 4),
        "distinct_codes": distinct,
        "keep": keep,
    }


def hold_period(channel, step: float) -> int:
    """Lag in [HOLD_LAG_MIN, HOLD_LAG_MAX] maximizing the jump-indicator
    autocorrelation (jump at n when |x[n]-x[n-1]| > HOLD_JUMP_DAQ_STEPS steps);
    ties go to the smaller lag. Returns 0 when there are no jumps."""
    threshold = pins.HOLD_JUMP_DAQ_STEPS * step
    jumps = [n for n in range(1, len(channel)) if abs(channel[n] - channel[n - 1]) > threshold]
    if not jumps:
        return 0
    jump_set = set(jumps)
    best_lag, best_count = 0, -1
    for lag in range(pins.HOLD_LAG_MIN, pins.HOLD_LAG_MAX + 1):
        count = sum(1 for n in jumps if n + lag in jump_set)
        if count > best_count:
            best_lag, best_count = lag, count
    return best_lag


def check_regime(record: str, name: str, gain: float, hold: int) -> None:
    if not (pins.REGIME_GAIN_MIN <= gain < pins.REGIME_GAIN_MAX):
        raise SystemExit(f"{record} {name}: gain {gain} outside pinned regime "
                         f"[{pins.REGIME_GAIN_MIN}, {pins.REGIME_GAIN_MAX})")
    if hold != pins.REGIME_HOLD_SAMPLES:
        raise SystemExit(f"{record} {name}: envelope hold {hold} != pinned {pins.REGIME_HOLD_SAMPLES}")


def channel_rows(record: str, header: dict, channels: dict[str, array.array]) -> list[dict]:
    rows = []
    for name, idx in pins.KEPT_CHANNELS:
        sig = header["signals"][idx]
        if sig["name"] != name or sig["units"] != pins.MCA_UNITS_LABEL:
            raise ValueError(f"{record}: signal {idx} is {sig['name']} [{sig['units']}], expected {name}")
        values = channels[name]
        info = classify(values, sig["gain"], sig["baseline"])
        info.update({
            "record_id": record, "channel": name, "signal_index": idx,
            "adc_gain_text": sig["gain_text"], "adc_gain": sig["gain"], "adc_baseline": sig["baseline"],
            "units_label": sig["units"], "wfdb_checksum": sig["checksum"],
            "min_code": min(values), "max_code": max(values),
            "invalid_code_count": values.count(-32768),
            "negative_rail_count": values.count(-32767), "positive_rail_count": values.count(32767),
            "values": values,
        })
        rows.append(info)
    return rows


def self_test() -> None:
    record = "s9999-head-up-tilt"
    text, data, cols = cves_synth.make_record(record)
    header = parse_header(text, record, len(cols[0]))
    rows = channel_rows(record, header, decode(header, data, record))
    by = {r["channel"]: r for r in rows}
    assert by["mcar"]["keep"] and by["mcar"]["active_window_count"] == by["mcar"]["window_count"] == 4, by["mcar"]
    assert list(by["mcar"]["values"]) == cols[3]
    assert by["mcar"]["daq_lattice_max_residual"] < 0.15  # rounding to codes: <= 0.5/step
    step = by["mcar"]["daq_step_codes"]
    assert hold_period(by["mcar"]["values"], step) == 10
    fast = [int(1000 * step * ((n // 4) % 7)) for n in range(4000)]  # 4-sample hold
    assert hold_period(fast, step) == 4
    assert hold_period([5] * 100, step) == 0
    for bad_gain, bad_hold in ((7999.0, 10), (25000.0, 10), (17000.0, 4)):
        try:
            check_regime(record, "mcar", bad_gain, bad_hold)
        except SystemExit:
            pass
        else:
            raise AssertionError("regime violation was accepted")
    assert not by["mcal"]["keep"] and by["mcal"]["active_window_count"] == 0, by["mcal"]
    assert by["mcar"]["low_median_window_count"] == 0 and by["mcar"]["near_zero_volt_fraction"] == 0.0
    assert by["mcal"]["low_median_window_count"] == 4 and by["mcal"]["near_zero_volt_fraction"] == 1.0
    # Intermittent probe-loss dropout: 70% of every window at baseline +/-1
    # code, 30% pulsatile far above it. The spread condition passes, the
    # median condition must fail in every window, so the channel is dropped.
    gain, baseline = 17347.90898203593, -39840 + 32000
    dstep = gain * pins.DAQ_STEP_VOLTS
    dropout = []
    for n in range(4 * pins.WINDOW_SAMPLES):
        if n % 100 < 70:
            dropout.append(baseline + (n % 3) - 1)
        else:
            dropout.append(int(baseline + dstep * (500 + 400 * math.sin(2 * math.pi * n / 457.0))))
    d = classify(array.array("h", dropout), gain, baseline)
    assert not d["keep"] and d["active_window_count"] == 0 and d["low_median_window_count"] == 4, d
    assert d["distinct_codes"] >= pins.MIN_DISTINCT_CODES and abs(d["near_zero_volt_fraction"] - 0.7) < 1e-9, d
    for w in range(4):
        win = sorted(dropout[w * pins.WINDOW_SAMPLES:(w + 1) * pins.WINDOW_SAMPLES])
        assert win[pins.WINDOW_HI_RANK] - win[pins.WINDOW_LO_RANK] >= pins.ACTIVE_MIN_DAQ_STEPS * dstep
    bad = bytearray(data)
    bad[2 * 3] ^= 0x01  # first mcar value: initial-value and checksum mismatch
    for corrupt in (bytes(bad), data[:-20]):
        try:
            decode(header, corrupt, record)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupted synthetic record was accepted")
    bad2 = bytearray(data)
    bad2[-2 * 7] ^= 0x01  # last frame, mcar: checksum only
    try:
        decode(header, bytes(bad2), record)
    except ValueError:
        pass
    else:
        raise AssertionError("checksum corruption was accepted")
    swapped = text.replace(" mcar\n", " tmp\n").replace(" mcal\n", " mcar\n").replace(" tmp\n", " mcal\n")
    try:
        parse_header(swapped, record, None)
    except ValueError:
        pass
    else:
        raise AssertionError("reordered signal names were accepted")
    print("self-test ok: synthetic record decoded, 10-sample hold found, flat channel excluded, corruptions rejected")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    self_test()

    inventory = json.loads((args.download_dir / "download_inventory.json").read_text())
    series_dir = args.samples_root / pins.SERIES_ID
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    index_rows, channel_stats = [], []
    aggregate = hashlib.sha256()
    for pin in pins.kept_record_rows():
        record = pin["record_id"]
        hea = args.download_dir / "hea" / f"{record}.hea"
        dat = args.download_dir / "dat" / f"{record}.dat"
        hea_bytes = hea.read_bytes()
        if hashlib.sha256(hea_bytes).hexdigest() != pin["hea_sha256"]:
            raise SystemExit(f"{hea.name}: SHA-256 differs from pin")
        if dat.stat().st_size != pin["dat_bytes"] or inventory[f"dat/{record}.dat"]["bytes"] != pin["dat_bytes"]:
            raise SystemExit(f"{dat.name}: size differs from pin/inventory")
        header = parse_header(hea_bytes.decode("ascii"), record, pin["nsamp"])
        channels = decode(header, dat.read_bytes(), record)
        for row in channel_rows(record, header, channels):
            values = row.pop("values")
            stat = {k: v for k, v in row.items()}
            channel_stats.append(stat)
            if not row["keep"]:
                print(f"exclude {record} {row['channel']} active={row['active_window_count']}/{row['window_count']} "
                      f"distinct={row['distinct_codes']} gain={row['adc_gain_text']}")
                continue
            hold = hold_period(values, row["daq_step_codes"])
            check_regime(record, row["channel"], row["adc_gain"], hold)
            row["envelope_hold_samples"] = hold
            stat["envelope_hold_samples"] = hold
            payload = values.tobytes() if sys.byteorder == "little" else _swapped(values)
            path = series_dir / f"{record}_{row['channel']}.bin"
            path.write_bytes(payload)
            sha = hashlib.sha256(payload).hexdigest()
            aggregate.update(sha.encode())
            out = {
                "dataset_id": pins.DATASET_ID,
                "series_id": pins.SERIES_ID,
                "sample_path": str(path.relative_to(args.data_root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "sha256": sha,
                "natural_record_kind": pins.NATURAL_RECORD_KIND,
                "sampling_hz": pins.SAMPLING_HZ,
            }
            for key in ("record_id", "channel", "signal_index", "adc_gain_text", "adc_baseline", "units_label",
                        "wfdb_checksum", "min_code", "max_code", "distinct_codes", "invalid_code_count",
                        "negative_rail_count", "positive_rail_count", "daq_step_codes", "window_count",
                        "active_window_count", "active_window_fraction", "low_median_window_count",
                        "near_zero_volt_fraction", "median_window_spread_daq_steps",
                        "daq_lattice_max_residual", "envelope_hold_samples"):
                out[key] = row[key]
            index_rows.append(out)
            print(f"keep {record} {row['channel']} values={len(values)} step={row['daq_step_codes']} "
                  f"active={row['active_window_count']}/{row['window_count']} distinct={row['distinct_codes']} hold={hold}")

    excluded = sorted((s["record_id"], s["channel"]) for s in channel_stats if not s["keep"])
    if pins.EXPECTED_EXCLUDED is not None and tuple(excluded) != tuple(sorted(pins.EXPECTED_EXCLUDED)):
        raise SystemExit(f"activity rule excluded {excluded}, pinned {sorted(pins.EXPECTED_EXCLUDED)}")
    if not index_rows:
        raise SystemExit("no channel kept")
    with args.index.open("w") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": pins.DATASET_ID,
        "records": len(pins.kept_record_rows()),
        "channels_considered": len(channel_stats),
        "samples_kept": len(index_rows),
        "channels_excluded": [list(e) for e in excluded],
        "total_values": sum(counts),
        "total_bytes": 2 * sum(counts),
        "median_values": counts[len(counts) // 2],
        "aggregate_sample_sha256": aggregate.hexdigest(),
        "channels": channel_stats,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"build ok: kept {len(index_rows)} of {len(channel_stats)} channels, {sum(counts)} values, "
          f"{2 * sum(counts)} bytes, median {stats['median_values']} values; excluded {len(excluded)}")


def _swapped(values: array.array) -> bytes:
    copy = array.array("h", values)
    copy.byteswap()
    return copy.tobytes()


if __name__ == "__main__":
    main()
