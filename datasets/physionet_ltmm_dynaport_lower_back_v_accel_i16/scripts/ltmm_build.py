#!/usr/bin/env python3
"""Extract channel 0 (v-acceleration) of each pinned LTMM WFDB format-16 record
as one raw little-endian int16 sample per record, streaming in chunks.

Format 16 stores each frame as 6 little-endian int16 (one per signal); channel
0 is the int16 at byte offset 0 of every 12-byte frame. The stored codes are
written unchanged (no gain/baseline scaling)."""
from __future__ import annotations

import argparse
import collections
import json
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ltmm_pins as P  # noqa: E402

DATASET_ID = "physionet_ltmm_dynaport_lower_back_v_accel_i16"
SERIES_ID = "ltmm_lower_back_v_accel_i16"
CHUNK_FRAMES = 1 << 20
BIG = sys.byteorder == "big"

# Content thresholds (re-implemented independently in ltmm_verify.py).
MIN_DISTINCT = 64
MAX_MODE_SHARE = 0.95
MAX_INVALID_SHARE = 0.5
MIN_MULT16_DELTA_SHARE = 0.90
FILL_WARN_SHARE = 0.80


def extract_ch0(chunk: bytes) -> array:
    if len(chunk) % P.FRAME_BYTES:
        raise ValueError("chunk is not a whole number of frames")
    a = array("h")
    a.frombytes(chunk)
    if BIG:
        a.byteswap()
    return a[0::P.N_SIGNALS]


def selftest() -> None:
    """Synthetic format-16 frames: channel 0 must come back exactly."""
    import struct
    frames = [(-32768, 1, 2, 3, 4, 5), (32767, -1, -2, -3, -4, -5), (0, 7, 7, 7, 7, 7),
              (-1, 0, 0, 0, 0, 0), (16, -16, 300, -300, 9, 9), (12345, 0, 0, 0, 0, 0)]
    raw = b"".join(struct.pack("<6h", *f) for f in frames)
    got = list(extract_ch0(raw))
    if got != [f[0] for f in frames]:
        raise SystemExit(f"self-test failed: {got}")
    try:
        extract_ch0(raw[:-1])
    except ValueError:
        pass
    else:
        raise SystemExit("self-test failed: truncated frame accepted")


def percentile(counts: dict, n: int, q: float) -> int:
    target = q * (n - 1)
    acc = 0
    for v in sorted(counts):
        acc += counts[v]
        if acc > target:
            return v
    return max(counts)


def process(dat: Path, out: Path, frames: int) -> dict:
    counts: collections.Counter = collections.Counter()
    total = 0
    zero_d = mult16_d = 0
    prev = None
    first = None
    n = 0
    with dat.open("rb") as fi, out.open("wb") as fo:
        while True:
            chunk = fi.read(CHUNK_FRAMES * P.FRAME_BYTES)
            if not chunk:
                break
            ch = extract_ch0(chunk)
            if first is None:
                first = ch[0]
            counts.update(ch)
            total += sum(ch)
            seq = ch if prev is None else array("h", [prev]) + ch
            nxt = seq[1:]
            zero_d += sum(1 for x, y in zip(seq, nxt) if x == y)
            mult16_d += sum(1 for x, y in zip(seq, nxt) if not (y - x) & 15)
            prev = ch[-1]
            n += len(ch)
            if BIG:
                ch.byteswap()
            fo.write(ch.tobytes())
    if n != frames:
        raise SystemExit(f"{dat.name}: decoded {n} frames, header says {frames}")
    mode_code, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": n,
        "first_value": first,
        "checksum16": ((total + 0x8000) & 0xFFFF) - 0x8000,
        "min": min(counts),
        "max": max(counts),
        "p05": percentile(counts, n, 0.05),
        "p50": percentile(counts, n, 0.50),
        "p95": percentile(counts, n, 0.95),
        "distinct_codes": len(counts),
        "mode_code": mode_code,
        "mode_share": round(mode_n / n, 6),
        "invalid_count": counts.get(P.INVALID_CODE, 0),
        "zero_delta_share": round(zero_d / (n - 1), 6),
        "mult16_delta_share": round(mult16_d / (n - 1), 6),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    selftest()
    print("format-16 channel-0 self-test ok")

    series_dir = args.samples_root / SERIES_ID
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows, per_record, warnings = [], [], []
    for r in P.keep_rows():
        rec = r["record"]
        dat = args.download_dir / f"{rec}.dat"
        if dat.stat().st_size != r["frames"] * P.FRAME_BYTES:
            raise SystemExit(f"{rec}.dat size mismatch")
        out = series_dir / f"{rec}.bin"
        st = process(dat, out, r["frames"])
        if st["first_value"] != r["initial_value"]:
            raise SystemExit(f"{rec}: first value {st['first_value']} != initial value {r['initial_value']}")
        if st["checksum16"] != r["checksum"]:
            raise SystemExit(f"{rec}: channel-0 checksum {st['checksum16']} != header {r['checksum']}")
        n = st["value_count"]
        problems = []
        if st["distinct_codes"] < MIN_DISTINCT:
            problems.append("too few distinct codes")
        if st["mode_share"] > MAX_MODE_SHARE:
            problems.append("single code dominates")
        if st["invalid_count"] / n > MAX_INVALID_SHARE:
            problems.append("mostly WFDB invalid value")
        if st["mult16_delta_share"] < MIN_MULT16_DELTA_SHARE:
            problems.append("deltas not on the 16-code lattice")
        if problems:
            raise SystemExit(f"{rec}: degenerate or off-lattice record: {problems} {st}")
        if st["mode_share"] >= FILL_WARN_SHARE:
            warnings.append(f"{rec}: mode share {st['mode_share']}")
        per_record.append({"record": rec, **st})
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(args.data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": out.stat().st_size,
            "value_count": n,
            "record": rec,
            "source_file": f"{rec}.dat",
            "source_channel": 0,
            "source_signal": P.KEEP_DESCRIPTION,
            "header_gain": P.KEEP_GAIN_TOKEN,
            "sampling_hz": P.SAMPLING_HZ,
            "min": st["min"],
            "max": st["max"],
            "distinct_codes": st["distinct_codes"],
            "mode_code": st["mode_code"],
            "mode_share": st["mode_share"],
            "invalid_count": st["invalid_count"],
            "zero_delta_share": st["zero_delta_share"],
            "mult16_delta_share": st["mult16_delta_share"],
        })
        print(f"{rec}: {n} values range {st['min']}..{st['max']} distinct {st['distinct_codes']} "
              f"mode {st['mode_code']} ({st['mode_share']:.4f}) zeroΔ {st['zero_delta_share']:.4f} "
              f"Δ%16==0 {st['mult16_delta_share']:.4f} invalid {st['invalid_count']}", flush=True)

    with args.index.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "records": per_record,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "max_mode_share": max(r["mode_share"] for r in per_record),
        "fill_warnings": warnings,
    }
    args.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"built {len(rows)} samples, {total_values} values, {2 * total_values} bytes; fill warnings: {warnings or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
