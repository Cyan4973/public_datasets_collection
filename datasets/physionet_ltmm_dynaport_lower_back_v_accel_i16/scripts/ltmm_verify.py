#!/usr/bin/env python3
"""Independently re-derive every LTMM v-acceleration sample and check it.

Decoder here: struct.iter_unpack('<h10x') over 12-byte frames (different from
the build's array slicing), its own header parsing and its own statistics.
Checks sample bytes, header checksum and initial value, every index field,
ingest stats, content thresholds, manifest totals and stray files."""
from __future__ import annotations

import argparse
import json
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ltmm_pins as P  # noqa: E402

DATASET_ID = "physionet_ltmm_dynaport_lower_back_v_accel_i16"
SERIES_ID = "ltmm_lower_back_v_accel_i16"
FRAME = struct.Struct("<h10x")
CHUNK = 12 * 500_000


def fail(msg: str) -> None:
    print(f"verify FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def selftest() -> None:
    frames = [(-32768, 9, 9, 9, 9, 9), (32767, 0, 0, 0, 0, 0), (-16, 1, 2, 3, 4, 5), (48, -1, -2, -3, -4, -5)]
    raw = b"".join(struct.pack("<6h", *f) for f in frames)
    if [v for (v,) in FRAME.iter_unpack(raw)] != [f[0] for f in frames]:
        fail("verify decoder self-test")


def header_ch0(path: Path, rec: str) -> tuple[int, int, int, str]:
    lines = [l for l in path.read_text("ascii").splitlines() if l and not l.startswith("#")]
    name, nsig, fs, frames = lines[0].split()
    if name != rec or int(nsig) != 6 or int(fs) != 100:
        fail(f"{rec}: header record line")
    f = lines[1].split()
    if f[0] != f"{rec}.dat" or f[1] != "16" or f[2] != "5463.8346(16)/g" or f[8] != "v-acceleration":
        fail(f"{rec}: header line 2 {lines[1]!r}")
    return int(frames), int(f[5]), int(f[6]), f[2]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    selftest()

    rows = [json.loads(l) for l in args.index.read_text().splitlines() if l.strip()]
    stats = json.loads(args.stats.read_text())
    records = [r["record"] for r in P.keep_rows()]
    if [r.get("record") for r in rows] != records:
        fail("index records/order differ from pinned records")
    expected_files = {f"{rec}.bin" for rec in records}
    present = {p.name for p in (args.samples_root / SERIES_ID).iterdir()}
    if present != expected_files or {p.name for p in args.samples_root.iterdir()} != {SERIES_ID}:
        fail(f"stray or missing sample files: {sorted(present ^ expected_files)}")

    total_values = 0
    for row, st in zip(rows, stats["records"]):
        rec = row["record"]
        frames, init, cksum, gain = header_ch0(args.download_dir / "headers" / f"{rec}.hea", rec)
        dat = args.download_dir / f"{rec}.dat"
        if dat.stat().st_size != 12 * frames:
            fail(f"{rec}: dat size != 12 * frames")
        sample = args.data_root / row["sample_path"]
        if sample.parent != args.samples_root / SERIES_ID or sample.name != f"{rec}.bin":
            fail(f"{rec}: unexpected sample path {row['sample_path']}")
        if sample.stat().st_size != 2 * frames:
            fail(f"{rec}: sample size {sample.stat().st_size} != 2 * frames")

        hist: dict[int, int] = {}
        s = 0
        n = zero = m16 = 0
        prev = None
        first = None
        with dat.open("rb") as fd, sample.open("rb") as fs:
            while True:
                chunk = fd.read(CHUNK)
                if not chunk:
                    break
                vals = [v for (v,) in FRAME.iter_unpack(chunk)]
                got = fs.read(2 * len(vals))
                if got != struct.pack("<%dh" % len(vals), *vals):
                    fail(f"{rec}: sample bytes differ near value {n}")
                if first is None:
                    first = vals[0]
                for v in vals:
                    hist[v] = hist.get(v, 0) + 1
                    if prev is not None:
                        d = v - prev
                        if d == 0:
                            zero += 1
                        if d % 16 == 0:
                            m16 += 1
                    prev = v
                s += sum(vals)
                n += len(vals)
            if fs.read(1):
                fail(f"{rec}: sample longer than decoded channel")
        if n != frames:
            fail(f"{rec}: decoded {n} != {frames}")
        if first != init:
            fail(f"{rec}: first value {first} != header initial value {init}")
        if ((s + 32768) % 65536) - 32768 != cksum:
            fail(f"{rec}: checksum mismatch")
        mode_n = max(hist.values())
        mode_code = min(v for v, c in hist.items() if c == mode_n)
        derived = {
            "min": min(hist), "max": max(hist), "distinct_codes": len(hist),
            "mode_code": mode_code, "mode_share": round(mode_n / n, 6),
            "invalid_count": hist.get(-32768, 0),
            "zero_delta_share": round(zero / (n - 1), 6),
            "mult16_delta_share": round(m16 / (n - 1), 6),
        }
        expect_row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
            "source_file": f"{rec}.dat", "source_channel": 0, "source_signal": "v-acceleration",
            "header_gain": gain, "sampling_hz": 100, **derived,
        }
        for k, v in expect_row.items():
            if row.get(k) != v:
                fail(f"{rec}: index field {k} = {row.get(k)!r}, re-derived {v!r}")
        for k, v in derived.items():
            if st.get(k) != v:
                fail(f"{rec}: ingest stat {k} = {st.get(k)!r}, re-derived {v!r}")
        # Degenerate / off-lattice rejection (same thresholds as build).
        if derived["distinct_codes"] < 64 or derived["mode_share"] > 0.95:
            fail(f"{rec}: constant or degenerate series {derived}")
        if derived["invalid_count"] > 0.5 * n:
            fail(f"{rec}: mostly WFDB invalid value")
        if derived["mult16_delta_share"] < 0.90:
            fail(f"{rec}: deltas off the 16-code lattice")
        total_values += n
        print(f"{rec}: ok {n} values, mode share {derived['mode_share']}, zeroΔ {derived['zero_delta_share']}, "
              f"Δ%16==0 {derived['mult16_delta_share']}", flush=True)

    if total_values < 10_000 or sorted(r["value_count"] for r in rows)[len(rows) // 2] < 1000:
        fail("repository floors not met")
    if stats["total_values"] != total_values or stats["sample_count"] != len(rows):
        fail("ingest stats totals differ")
    man = tomllib.loads(args.manifest.read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != 2 * total_values:
        fail(f"manifest totals differ: realized {len(rows)} samples, {2 * total_values} bytes")
    print(f"verify ok: {len(rows)} samples, {total_values} values, {2 * total_values} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
