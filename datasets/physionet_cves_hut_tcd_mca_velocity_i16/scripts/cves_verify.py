#!/usr/bin/env python3
"""Independent verification of the CVES head-up-tilt MCA TCD samples.

Re-derives every sample from the downloads with a separate decoder (byte-level
slice de-interleave plus struct '<h' unpacking, a regex header tokenizer, and
counting-based window percentiles instead of sorting), re-hashes every pinned
download against download_inventory.json and the pins, re-checks the WFDB
checksums of all 10 signals, re-applies the pinned activity rule, and compares
sample bytes, every index field, the ingest stats, the manifest totals, and the
absence of stray files. Rejects constant or degenerate samples. Re-checks the
pinned regime (kept records = subject number <= 295; every kept channel has
header gain in [8,000, 25,000) and a 10-sample envelope hold, computed here
with a big-integer jump bitmask and popcounts instead of set lookups).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cves_pins as pins  # noqa: E402
import cves_synth  # noqa: E402

SIG_RE = re.compile(
    r"^(?P<file>\S+) 16 (?P<gain>[0-9.eE+-]+)\((?P<base>-?\d+)\)/(?P<units>\S+) 16 0 "
    r"(?P<init>-?\d+) (?P<ck>-?\d+) 0 (?P<name>\S+)$"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def header_signals(text: str, record: str, nsamp: int) -> list[dict]:
    body = [ln for ln in text.split("\n") if ln and not ln.startswith("#")]
    if body[0].split()[:4] != [record, "10", "500", str(nsamp)]:
        raise SystemExit(f"{record}: record line mismatch")
    sigs = []
    for ln in body[1:]:
        m = SIG_RE.match(ln.strip())
        if not m or m.group("file") != f"{record}.dat":
            raise SystemExit(f"{record}: signal line not recognized: {ln!r}")
        sigs.append(m.groupdict())
    if tuple(s["name"] for s in sigs) != pins.SIGNAL_NAMES:
        raise SystemExit(f"{record}: signal names mismatch")
    return sigs


def channel_bytes(data: bytes, index: int, nsig: int) -> bytes:
    """De-interleave one signal's little-endian int16 bytes by byte slicing."""
    out = bytearray(len(data) // nsig)
    out[0::2] = data[2 * index::2 * nsig]
    out[1::2] = data[2 * index + 1::2 * nsig]
    return bytes(out)


def ints(raw: bytes) -> tuple[int, ...]:
    return struct.unpack(f"<{len(raw) // 2}h", raw)


def order_stat(counter: collections.Counter, rank: int) -> int:
    seen = 0
    for value in sorted(counter):
        seen += counter[value]
        if seen > rank:
            return value
    raise ValueError("rank out of range")


def analyse(values: tuple[int, ...], gain: float, baseline: int) -> dict:
    step = gain * (20.0 / 65536.0)
    w = pins.WINDOW_SAMPLES
    n_windows = len(values) // w
    spreads, active, low_median = [], 0, 0
    for k in range(n_windows):
        counter = collections.Counter(values[k * w:(k + 1) * w])
        spread = order_stat(counter, pins.WINDOW_HI_RANK) - order_stat(counter, pins.WINDOW_LO_RANK)
        spreads.append(spread)
        mid_above = order_stat(counter, pins.WINDOW_MID_RANK) - baseline
        median_ok = mid_above >= pins.ACTIVE_MIN_MEDIAN_DAQ_STEPS * step
        low_median += not median_ok
        active += spread >= pins.ACTIVE_MIN_DAQ_STEPS * step and median_ok
    median_spread = sorted(spreads)[len(spreads) // 2] if spreads else 0
    whole = collections.Counter(values)
    near_zero = sum(c for v, c in whole.items() if abs(v - baseline) < pins.NEAR_ZERO_VOLTS * gain)
    resid = max(
        abs(((v - baseline) / gain / pins.DAQ_STEP_VOLTS) - round((v - baseline) / gain / pins.DAQ_STEP_VOLTS))
        for v in values[:pins.LATTICE_CHECK_VALUES]
    )
    distinct = len(set(values))
    return {
        "daq_step_codes": round(step, 6),
        "window_count": n_windows,
        "active_window_count": active,
        "active_window_fraction": round(active / n_windows, 6) if n_windows else 0.0,
        "low_median_window_count": low_median,
        "near_zero_volt_fraction": round(near_zero / len(values), 6) if values else 0.0,
        "median_window_spread_daq_steps": round(median_spread / step, 3),
        "daq_lattice_max_residual": round(resid, 4),
        "distinct_codes": len(whole),
        "min_code": min(values),
        "max_code": max(values),
        "invalid_code_count": values.count(-32768),
        "negative_rail_count": values.count(-32767),
        "positive_rail_count": values.count(32767),
        "keep": n_windows > 0
        and 4 * active >= 3 * n_windows
        and distinct >= pins.MIN_DISTINCT_CODES,
    }


def hold_samples(values: tuple[int, ...], step: float) -> int:
    """Jump-indicator autocorrelation peak via an integer bitmask: bit n is set
    when |x[n]-x[n-1]| > HOLD_JUMP_DAQ_STEPS steps; the count at lag L is
    popcount(mask & (mask >> L)); smallest lag wins ties; 0 if no jumps."""
    limit = pins.HOLD_JUMP_DAQ_STEPS * step
    bits = bytearray((len(values) + 7) // 8)
    prev = values[0]
    for n in range(1, len(values)):
        cur = values[n]
        if abs(cur - prev) > limit:
            bits[n >> 3] |= 1 << (n & 7)
        prev = cur
    mask = int.from_bytes(bits, "little")
    if mask == 0:
        return 0
    counts = {lag: (mask & (mask >> lag)).bit_count() for lag in range(pins.HOLD_LAG_MIN, pins.HOLD_LAG_MAX + 1)}
    top = max(counts.values())
    return min(lag for lag, c in counts.items() if c == top)


def self_test() -> None:
    record = "s9999-head-up-tilt"
    text, data, cols = cves_synth.make_record(record)
    sigs = header_signals(text, record, len(cols[0]))
    for i in range(10):
        raw = channel_bytes(data, i, 10)
        vals = ints(raw)
        assert list(vals) == cols[i]
        assert sum(vals) % 65536 == int(sigs[i]["ck"]) % 65536
    r = analyse(ints(channel_bytes(data, 3, 10)), float(sigs[3]["gain"]), int(sigs[3]["base"]))
    l = analyse(ints(channel_bytes(data, 4, 10)), float(sigs[4]["gain"]), int(sigs[4]["base"]))
    assert r["keep"] and r["active_window_count"] == 4 and not l["keep"] and l["active_window_count"] == 0
    assert r["low_median_window_count"] == 0 and l["low_median_window_count"] == 4
    assert r["near_zero_volt_fraction"] == 0.0 and l["near_zero_volt_fraction"] == 1.0
    # Intermittent probe-loss dropout (built differently from the build test):
    # each 10-sample block = 7 samples at baseline +/-1 code, then 3 pulsatile
    # samples 150-1002 DAQ steps above it. Spread passes, median fails.
    g, b = 12000.0, -5000
    st = g * 20.0 / 65536.0
    drop = []
    for n in range(3 * pins.WINDOW_SAMPLES + 777):
        if n % 10 < 7:
            drop.append(b + (-1, 0, 1)[(n // 10) % 3])
        else:
            drop.append(b + int(st * (150 + ((n // 10) * 37 + n % 10) % 853)))
    dr = analyse(tuple(drop), g, b)
    assert not dr["keep"] and dr["active_window_count"] == 0 and dr["low_median_window_count"] == 3, dr
    assert dr["distinct_codes"] >= pins.MIN_DISTINCT_CODES, dr
    assert dr["median_window_spread_daq_steps"] >= pins.ACTIVE_MIN_DAQ_STEPS, dr
    assert abs(dr["near_zero_volt_fraction"] - round(sum(1 for n in range(len(drop)) if n % 10 < 7) / len(drop), 6)) < 1e-12
    assert order_stat(collections.Counter([5, 1, 3, 3, 9]), 2) == 3
    step3 = float(sigs[3]["gain"]) * 20.0 / 65536.0
    assert hold_samples(ints(channel_bytes(data, 3, 10)), step3) == 10
    assert hold_samples(tuple(int(1000 * step3 * ((n // 4) % 7)) for n in range(4000)), step3) == 4
    assert hold_samples((5,) * 100, step3) == 0
    print("verify self-test ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("download-dir", "samples-root", "index", "stats", "data-root", "manifest"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    args = ap.parse_args()
    self_test()
    dl = args.download_dir
    inventory = json.loads((dl / "download_inventory.json").read_text())

    small = {"SHA256SUMS.txt": pins.SHA256SUMS_SHA256, "RECORDS": pins.RECORDS_SHA256,
             pins.NOTEBOOK_NAME: pins.NOTEBOOK_SHA256}
    for rel, sha in small.items():
        if sha256_file(dl / rel) != sha or inventory[rel]["sha256"] != sha:
            raise SystemExit(f"{rel}: hash mismatch")
    for rel in ("license/cves_1.0.0_project_page.html", "license/cves_1.0.0_view_license.html"):
        text = (dl / rel).read_text(encoding="utf-8", errors="replace")
        if "Open Data Commons Attribution License" not in text:
            raise SystemExit(f"{rel}: license statement missing")

    rows = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample paths in index")
    stats = json.loads(args.stats.read_text())
    series_dir = args.samples_root / pins.SERIES_ID
    expected_paths = []
    excluded = []
    total_values = 0
    all_ids = sorted(r["record_id"] for r in pins.record_rows())
    kept_pins = [r for r in pins.record_rows() if int(r["record_id"][1:5]) <= 295]
    if len(all_ids) != 68 or len(kept_pins) != 36 or kept_pins != pins.kept_record_rows():
        raise SystemExit("kept record set is not the 36 pinned records with subject number <= 295")
    listed = {
        ln.strip().rsplit("/", 1)[-1] for ln in (dl / "RECORDS").read_text(encoding="ascii").split("\n")
        if ln.strip().startswith("data/head-up-tilt/")
    }
    if sorted(listed) != all_ids:
        raise SystemExit("RECORDS head-up-tilt set differs from the 68 pins")
    for sub in ("hea", "dat"):
        names = sorted(p.name for p in (dl / sub).iterdir())
        if names != sorted(f"{r['record_id']}.{sub}" for r in kept_pins):
            raise SystemExit(f"download {sub}/ does not hold exactly the 36 kept records")
    for pin in kept_pins:
        rec = pin["record_id"]
        hea = dl / "hea" / f"{rec}.hea"
        dat = dl / "dat" / f"{rec}.dat"
        if sha256_file(hea) != pin["hea_sha256"]:
            raise SystemExit(f"{hea.name}: SHA-256 mismatch")
        data = dat.read_bytes()
        if len(data) != pin["dat_bytes"] or hashlib.sha256(data).hexdigest() != inventory[f"dat/{rec}.dat"]["sha256"]:
            raise SystemExit(f"{dat.name}: size or SHA-256 differs from download inventory")
        sigs = header_signals(hea.read_text(encoding="ascii"), rec, pin["nsamp"])
        decoded = {}
        for i, sig in enumerate(sigs):
            raw = channel_bytes(data, i, 10)
            vals = ints(raw)
            if len(vals) != pin["nsamp"] or vals[0] != int(sig["init"]):
                raise SystemExit(f"{rec}: {sig['name']} length/initial mismatch")
            if sum(vals) % 65536 != int(sig["ck"]) % 65536:
                raise SystemExit(f"{rec}: WFDB checksum mismatch for {sig['name']}")
            if sig["name"] in ("mcar", "mcal"):
                decoded[sig["name"]] = (i, raw, vals, sig)
        for name in ("mcar", "mcal"):
            i, raw, vals, sig = decoded[name]
            if sig["units"] != "cm/s":
                raise SystemExit(f"{rec}: {name} units {sig['units']}")
            res = analyse(vals, float(sig["gain"]), int(sig["base"]))
            rel = f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/{rec}_{name}.bin"
            if not res["keep"]:
                excluded.append((rec, name))
                if rel in by_path or (args.data_root / rel).exists():
                    raise SystemExit(f"{rec} {name}: excluded channel has a sample")
                continue
            # Degeneracy guards (independent of the keep rule's thresholds).
            if res["min_code"] == res["max_code"] or res["distinct_codes"] < pins.MIN_DISTINCT_CODES:
                raise SystemExit(f"{rec} {name}: degenerate sample")
            if res["invalid_code_count"] * 2 > len(vals):
                raise SystemExit(f"{rec} {name}: mostly invalid codes")
            gain = float(sig["gain"])
            if not (8000.0 <= gain < 25000.0):
                raise SystemExit(f"{rec} {name}: gain {gain} outside the pinned regime [8000, 25000)")
            hold = hold_samples(vals, res["daq_step_codes"])
            if hold != 10:
                raise SystemExit(f"{rec} {name}: envelope hold {hold} samples, regime requires 10")
            res["envelope_hold_samples"] = hold
            path = args.data_root / rel
            payload = path.read_bytes()
            if payload != raw:
                raise SystemExit(f"{rel}: sample bytes differ from re-derived channel")
            row = by_path.get(rel)
            if row is None:
                raise SystemExit(f"{rel}: missing index row")
            want = {
                "dataset_id": pins.DATASET_ID, "series_id": pins.SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(raw), "value_count": len(vals),
                "sha256": hashlib.sha256(raw).hexdigest(), "natural_record_kind": pins.NATURAL_RECORD_KIND,
                "sampling_hz": 500, "record_id": rec, "channel": name, "signal_index": i,
                "adc_gain_text": sig["gain"], "adc_baseline": int(sig["base"]), "units_label": "cm/s",
                "wfdb_checksum": int(sig["ck"]),
            }
            want.update({k: v for k, v in res.items() if k != "keep"})
            if row != want:
                diff = {k: (row.get(k), want.get(k)) for k in set(row) | set(want) if row.get(k) != want.get(k)}
                raise SystemExit(f"{rel}: index row mismatch {diff}")
            expected_paths.append(rel)
            total_values += len(vals)
        print(f"ok {rec}")

    if pins.EXPECTED_EXCLUDED is not None and sorted(excluded) != sorted(pins.EXPECTED_EXCLUDED):
        raise SystemExit(f"excluded set {sorted(excluded)} differs from pin")
    if sorted(by_path) != sorted(expected_paths):
        raise SystemExit("index rows do not match the kept channels")
    on_disk = sorted(str(p.relative_to(args.data_root)) for p in args.samples_root.rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        raise SystemExit(f"stray or missing sample files: {sorted(set(on_disk) ^ set(expected_paths))}")
    if [list(e) for e in sorted(excluded)] != stats["channels_excluded"] or stats["samples_kept"] != len(rows):
        raise SystemExit("ingest stats disagree with re-derived exclusions")
    if stats["total_values"] != total_values:
        raise SystemExit("ingest stats total mismatch")
    counts = sorted(r["value_count"] for r in rows)
    if not (total_values >= 10000 and counts[len(counts) // 2] >= 1000 and 2 * total_values <= 1_000_000_000):
        raise SystemExit("acceptance floors / cap not met")

    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == pins.SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != 2 * total_values:
        raise SystemExit(
            f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized "
            f"{len(rows)}/{2 * total_values}"
        )
    print(f"verify ok: {len(rows)} samples, {total_values} values, {2 * total_values} bytes, "
          f"median {counts[len(counts) // 2]} values, excluded {len(excluded)} channels")


if __name__ == "__main__":
    main()
