#!/usr/bin/env python3
"""Build per-vehicle OBD-II fuel-trim code samples from the VED Dynamic Data.

Both 7z archives are streamed through `bsdtar -cf - --format pax @archive`
(libarchive re-emits the 7z members as a tar stream; nothing is extracted to
disk) and read with tarfile in streaming mode. Every weekly CSV member is
checked against scripts/members.tsv (name, unpacked size, CRC32), its header
row is located by column name, and every data row is parsed.

For each series (Short Term Fuel Trim Bank 1 = SAE J1979 PID 0x06, Long Term
Fuel Trim Bank 1 = PID 0x07) the published percent value v is mapped back to
the native PID data byte A = v * 128 / 100 + 128 (J1979: percent =
(A - 128) * 100 / 128). The mapping is exact rational arithmetic: a value that
is not on the 100/128 % lattice, or whose code leaves 0..255, aborts the build.
`NaN` or empty cells mean the signal was not updated on that row; such rows
are skipped for that series only.

One sample per (series, VehId) holds the vehicle's codes in archive order
(Part1 then Part2, week files in archive order, rows in file order). A sample
is kept when it has at least MIN_VALUES codes and at least two distinct codes;
the excluded VehIds and their counts are written to build_stats.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import zlib
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ved7z  # noqa: E402

DATASET_ID = "umich_ved_obd_fuel_trim_bank1_codes_u8"
ARCHIVES = ["VED_DynamicData_Part1.7z", "VED_DynamicData_Part2.7z"]
SERIES = [
    # series_id, source column, J1979 PID
    ("stft_bank1_code_u8", "Short Term Fuel Trim Bank 1[%]", "0x06"),
    ("ltft_bank1_code_u8", "Long Term Fuel Trim Bank 1[%]", "0x07"),
]
KEY_COLUMNS = ["DayNum", "VehId", "Trip", "Timestamp(ms)"]
N_COLUMNS = 22
MIN_VALUES = 1000
MISSING = {b"NaN", b""}
MEMBER_RE = re.compile(r"^VED_\d{6}_week\.csv$")


def resolve_data_dir(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def code_of(text: bytes, cache: dict[bytes, int]) -> int:
    code = cache.get(text)
    if code is not None:
        return code
    try:
        value = Fraction(text.decode("ascii"))
    except (ValueError, ZeroDivisionError, UnicodeDecodeError) as exc:
        raise SystemExit(f"FATAL: unparseable fuel-trim cell {text!r}: {exc}")
    scaled = value * 128 / 100
    if scaled.denominator != 1:
        raise SystemExit(f"FATAL: fuel-trim value {text!r} is off the 100/128 % lattice")
    code = int(scaled) + 128
    if not 0 <= code <= 255:
        raise SystemExit(f"FATAL: fuel-trim value {text!r} maps to code {code} outside 0..255")
    cache[text] = code
    return code


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    repo_root = Path(args.repo_root)
    data_root = resolve_data_dir(repo_root, args.data_dir)
    recipe = Path(__file__).resolve().parent.parent
    pins = ved7z.load_pins(recipe / "scripts" / "members.tsv")
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID

    if shutil.which("bsdtar") is None:
        raise SystemExit("FATAL: bsdtar (libarchive) is required to stream the 7z members")
    assert code_of(b"0", {}) == 128, "0 % must map to code 128"

    # per series: VehId -> bytearray of codes, set of trips, set of week files
    codes: list[dict[int, bytearray]] = [{} for _ in SERIES]
    trips: list[dict[int, set]] = [{} for _ in SERIES]
    weeks: list[dict[int, list]] = [{} for _ in SERIES]
    caches: list[dict[bytes, int]] = [{} for _ in SERIES]
    rows_per_vehicle: Counter = Counter()
    stats = {
        "members": [],
        "header_variants": {},
        "data_rows": 0,
        "missing_nan": [0 for _ in SERIES],
        "missing_blank": [0 for _ in SERIES],
        "values": [0 for _ in SERIES],
        "nan_pattern_mismatch_rows": 0,
    }

    for archive_name in ARCHIVES:
        archive = downloads / archive_name
        if not archive.is_file():
            raise SystemExit(f"FATAL: missing {archive}; run download.sh first")
        pinned = pins[archive_name]
        proc = subprocess.Popen(["bsdtar", "-cf", "-", "--format", "pax", "@" + str(archive)],
                                stdout=subprocess.PIPE)
        seen = 0
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
            for info in tf:
                if not info.isfile():
                    continue
                if seen >= len(pinned):
                    raise SystemExit(f"FATAL: {archive_name}: more members than pinned")
                pin = pinned[seen]
                seen += 1
                if info.name != pin["name"] or not MEMBER_RE.match(info.name) or info.size != pin["size"]:
                    raise SystemExit(f"FATAL: {archive_name}: member {info.name} size {info.size} != pin {pin}")
                week = info.name[4:10]
                handle = tf.extractfile(info)
                crc = 0
                carry = b""
                header = None
                cols = None
                member_rows = 0
                member_values = [0 for _ in SERIES]

                def process(line: bytes) -> None:
                    nonlocal header, cols, member_rows
                    if header is None:
                        text = line.rstrip(b"\r").decode("ascii")
                        names = text.split(",")
                        if len(names) != N_COLUMNS or len(set(names)) != N_COLUMNS:
                            raise SystemExit(f"FATAL: {info.name}: unexpected header {text!r}")
                        missing = [c for c in KEY_COLUMNS + [s[1] for s in SERIES] if c not in names]
                        if missing:
                            raise SystemExit(f"FATAL: {info.name}: header lacks {missing}")
                        header = text
                        stats["header_variants"][text] = stats["header_variants"].get(text, 0) + 1
                        cols = (names.index("VehId"), names.index("Trip"),
                                [names.index(s[1]) for s in SERIES])
                        return
                    if line.startswith(b"DayNum"):
                        raise SystemExit(f"FATAL: {info.name}: header row repeated inside a member")
                    fields = line.split(b",")
                    if len(fields) != N_COLUMNS:
                        raise SystemExit(f"FATAL: {info.name}: row with {len(fields)} fields: {line[:120]!r}")
                    veh = int(fields[cols[0]])
                    trip = int(fields[cols[1]])
                    member_rows += 1
                    rows_per_vehicle[veh] += 1
                    present = []
                    for k, ci in enumerate(cols[2]):
                        cell = fields[ci].strip()
                        if cell in MISSING:
                            if cell == b"":
                                stats["missing_blank"][k] += 1
                            else:
                                stats["missing_nan"][k] += 1
                            present.append(False)
                            continue
                        present.append(True)
                        c = code_of(cell, caches[k])
                        buf = codes[k].get(veh)
                        if buf is None:
                            buf = codes[k][veh] = bytearray()
                            trips[k][veh] = set()
                            weeks[k][veh] = []
                        buf.append(c)
                        trips[k][veh].add(trip)
                        wl = weeks[k][veh]
                        if not wl or wl[-1] != week:
                            wl.append(week)
                        member_values[k] += 1
                    if len(set(present)) > 1:
                        stats["nan_pattern_mismatch_rows"] += 1

                while True:
                    block = handle.read(1 << 22)
                    if not block:
                        break
                    crc = zlib.crc32(block, crc)
                    lines = (carry + block).split(b"\n")
                    carry = lines.pop()
                    for line in lines:
                        if line:
                            process(line)
                if carry:
                    process(carry)
                if crc & 0xFFFFFFFF != pin["crc32"]:
                    raise SystemExit(f"FATAL: {info.name}: CRC32 mismatch")
                if header is None:
                    raise SystemExit(f"FATAL: {info.name}: empty member")
                stats["data_rows"] += member_rows
                for k in range(len(SERIES)):
                    stats["values"][k] += member_values[k]
                stats["members"].append({"archive": archive_name, "member": info.name, "data_rows": member_rows,
                                         **{SERIES[k][0] + "_values": member_values[k] for k in range(len(SERIES))}})
                print(f"{info.name}: rows={member_rows} " +
                      " ".join(f"{SERIES[k][0]}={member_values[k]}" for k in range(len(SERIES))), flush=True)
        rc = proc.wait()
        if rc != 0:
            raise SystemExit(f"FATAL: bsdtar exited with status {rc} on {archive_name}")
        if seen != len(pinned):
            raise SystemExit(f"FATAL: {archive_name}: saw {seen} members, pinned {len(pinned)}")

    if len(stats["members"]) != 54:
        raise SystemExit(f"FATAL: expected 54 weekly members, got {len(stats['members'])}")

    if samples_root.exists():
        shutil.rmtree(samples_root)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    stats["series"] = {}
    for k, (sid, column, pid) in enumerate(SERIES):
        out_dir = samples_root / sid
        out_dir.mkdir(parents=True)
        kept, excluded = [], []
        hist: Counter = Counter()
        for veh in sorted(codes[k]):
            buf = codes[k][veh]
            distinct = len(set(buf))
            if len(buf) < MIN_VALUES or distinct < 2:
                excluded.append({"VehId": veh, "values": len(buf), "distinct_codes": distinct,
                                 "reason": "below_min_values" if len(buf) < MIN_VALUES else "constant"})
                continue
            data = bytes(buf)
            path = out_dir / f"vehid_{veh:05d}.bin"
            path.write_bytes(data)
            hist.update(data)
            kept.append(len(data))
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(data),
                "value_count": len(data),
                "vehid": veh,
                "source_column": column,
                "j1979_pid": pid,
                "trip_count": len(trips[k][veh]),
                "week_file_count": len(weeks[k][veh]),
                "first_week": weeks[k][veh][0],
                "last_week": weeks[k][veh][-1],
                "min": min(data),
                "max": max(data),
                "distinct_codes": distinct,
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        no_value = sorted(set(rows_per_vehicle) - set(codes[k]))
        stats["series"][sid] = {
            "source_column": column,
            "j1979_pid": pid,
            "vehicles_with_any_row": len(rows_per_vehicle),
            "vehicles_with_values": len(codes[k]),
            "vehicles_without_values": no_value,
            "kept_samples": len(kept),
            "kept_values": sum(kept),
            "median_sample_values": statistics.median(kept) if kept else 0,
            "excluded": excluded,
            "excluded_values": sum(e["values"] for e in excluded),
            "distinct_codes": len(hist),
            "code_min": min(hist) if hist else None,
            "code_max": max(hist) if hist else None,
            "code_histogram": {str(c): n for c, n in sorted(hist.items())},
            "source_value_to_code": {t.decode(): c for t, c in sorted(caches[k].items(), key=lambda kv: kv[1])},
        }
        print(f"{sid}: kept {len(kept)} samples / {sum(kept)} values; excluded {len(excluded)} "
              f"vehicles ({sum(e['values'] for e in excluded)} values); {len(no_value)} vehicles never report it",
              flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n",
                                                   encoding="utf-8")
    totals = {sid: (sum(1 for r in rows if r["series_id"] == sid),
                    sum(r["sample_size_bytes"] for r in rows if r["series_id"] == sid)) for sid, _, _ in SERIES}
    print("summary:", json.dumps(totals))
    return 0


if __name__ == "__main__":
    os.umask(0o022)
    sys.exit(main())
