#!/usr/bin/env python3
"""Independent verifier for bkg_igs_galileo_broadcast_ephemeris_f64.

Re-derives every sample from the downloaded gzip RINEX files without importing
galnav.py. Each record is flattened into one 589-character payload (line 0
after column 23 padded to 57, lines 1-7 after column 4 padded to 76) and cut
into 31 fixed 19-character fields. The same policy is applied: keep records
whose data-sources word has bit 9 set, bit 8 clear and bit 0 or 2 set (I/NAV),
drop records with a blank emitted field, drop exact repeats of
(PRN, Toc, IODnav, emitted tokens), sort by (PRN, Toc, IODnav, file position).

Checks: byte equality with every sample file, '%.12e' of each stored value
reproduces the source token, finite values, no constant sample, index row
fields, one sample per (series, source day), manifest sample_count and
total_size_bytes per series, and the median floor.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "bkg_igs_galileo_broadcast_ephemeris_f64"
# series id -> flat field position in the 31-field record payload
SERIES_FIELDS = {
    "galileo_inav_af0_clock_bias_s_f64": 0,
    "galileo_inav_af1_clock_drift_s_per_s_f64": 1,
    "galileo_inav_delta_n_rad_per_s_f64": 5,
    "galileo_inav_m0_mean_anomaly_rad_f64": 6,
    "galileo_inav_cuc_rad_f64": 7,
    "galileo_inav_eccentricity_f64": 8,
    "galileo_inav_cus_rad_f64": 9,
    "galileo_inav_sqrt_a_sqrt_m_f64": 10,
    "galileo_inav_cic_rad_f64": 12,
    "galileo_inav_omega0_rad_f64": 13,
    "galileo_inav_cis_rad_f64": 14,
    "galileo_inav_i0_inclination_rad_f64": 15,
    "galileo_inav_omega_arg_perigee_rad_f64": 17,
    "galileo_inav_omega_dot_rad_per_s_f64": 18,
    "galileo_inav_idot_rad_per_s_f64": 19,
    "galileo_inav_bgd_e5a_e1_s_f64": 25,
    "galileo_inav_bgd_e5b_e1_s_f64": 26,
}
POS_IODNAV, POS_DATA_SOURCES = 3, 20
EMITTED = sorted(set(SERIES_FIELDS.values()))
MEDIAN_FLOOR = 1000


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def check_token(token: str) -> bool:
    if len(token) != 19 or token[0] not in " -" or token[2] != "." or token[15] not in "eEdD":
        return False
    return token[1].isdigit() and token[3:15].isdigit() and token[16] in "+-" and token[17:].isdigit()


def records_of(text: str, doy: int):
    lines = text.rstrip("\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines[0].startswith("     3.0") or lines[0][20:21] != "N" or lines[0][40:41] != "E":
        fail(f"doy {doy}: header line 1 is not a RINEX 3 Galileo NAV header")
    try:
        end = next(i for i, line in enumerate(lines) if line.rstrip().endswith("END OF HEADER"))
    except StopIteration:
        fail(f"doy {doy}: END OF HEADER missing")
    body = lines[end + 1:]
    if len(body) % 8:
        fail(f"doy {doy}: record body is {len(body)} lines")
    for position in range(len(body) // 8):
        group = body[8 * position:8 * position + 8]
        first = group[0]
        if first[0] != "E" or not first[1:3].isdigit():
            fail(f"doy {doy}: record {position} starts with {first[:4]!r}")
        epoch = tuple(int(part) for part in first[4:23].split())
        if len(epoch) != 6 or epoch[0] not in (2023, 2024, 2025):
            fail(f"doy {doy}: record {position} epoch {first[4:23]!r}")
        payload = first[23:].ljust(57) + "".join(line[4:].ljust(76) for line in group[1:])
        if len(payload) != 589:
            fail(f"doy {doy}: record {position} payload length {len(payload)}")
        fields = [payload[19 * k:19 * k + 19] for k in range(31)]
        yield position, int(first[1:3]), epoch, fields


def derive_day(text: str, doy: int) -> dict[str, tuple[list[float], list[str]]]:
    seen: set[tuple] = set()
    chosen = []
    for position, prn, epoch, fields in records_of(text, doy):
        for k, field in enumerate(fields):
            if field.strip() and not check_token(field):
                fail(f"doy {doy}: record {position} field {k} malformed {field!r}")
        ds_field = fields[POS_DATA_SOURCES]
        if not ds_field.strip() or not fields[POS_IODNAV].strip():
            fail(f"doy {doy}: record {position} lacks data sources or IODnav")
        word = float(ds_field.replace("D", "E").replace("d", "e"))
        if word != int(word):
            fail(f"doy {doy}: record {position} data sources {word}")
        word = int(word)
        if not (word >> 9) & 1 or (word >> 8) & 1 or not (word & 1 or (word >> 2) & 1):
            continue
        if any(not fields[k].strip() for k in EMITTED):
            continue
        iod = int(float(fields[POS_IODNAV].replace("D", "E").replace("d", "e")))
        tokens = tuple(fields[k].strip().upper().replace("D", "E") for k in EMITTED)
        key = (prn, epoch, iod, tokens)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((prn, epoch, iod, position, fields))
    chosen.sort(key=lambda item: item[:4])
    if not chosen:
        fail(f"doy {doy}: no I/NAV records")
    out = {}
    for series_id, k in SERIES_FIELDS.items():
        tokens = [item[4][k].strip() for item in chosen]
        values = [float(tok.replace("D", "E").replace("d", "e")) for tok in tokens]
        out[series_id] = (values, tokens)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    repo_root = Path(args.repo_root).resolve()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = repo_root / data_root
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))

    src_lines = (recipe / "sources.tsv").read_text(encoding="utf-8").rstrip("\n").split("\n")
    cols = src_lines[0].split("\t")
    sources = [dict(zip(cols, line.split("\t"))) for line in src_lines[1:]]

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = (row["series_id"], row["doy"])
        if key in index:
            fail(f"duplicate index row {key}")
        index[key] = row
    if len(index) != len(sources) * len(SERIES_FIELDS):
        fail(f"index has {len(index)} rows, expected {len(sources) * len(SERIES_FIELDS)}")
    on_disk = sorted(p for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if len(on_disk) != len(index):
        fail(f"{len(on_disk)} sample files on disk, {len(index)} index rows")

    realized = {sid: [0, 0, []] for sid in SERIES_FIELDS}
    for src in sources:
        doy = int(src["doy"])
        path = data_root / "downloads" / DATASET_ID / "nav" / src["filename"]
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{path.name}: size {len(raw)} != {src['size_bytes']}")
        if src["sha256"] and hashlib.sha256(raw).hexdigest() != src["sha256"]:
            fail(f"{path.name}: sha256 mismatch")
        derived = derive_day(gzip.decompress(raw).decode("ascii"), doy)
        for series_id, (values, tokens) in derived.items():
            row = index.get((series_id, doy))
            if row is None:
                fail(f"no index row for {series_id} doy {doy}")
            for value, token in zip(values, tokens):
                if not math.isfinite(value):
                    fail(f"{series_id} doy {doy}: non-finite {token}")
                if f"{value:.12e}" != token.lower().replace("d", "e").lstrip():
                    fail(f"{series_id} doy {doy}: {value!r} does not reproduce token {token}")
            expected = struct.pack(f"<{len(values)}d", *values)
            sample = data_root / row["sample_path"]
            if sample.read_bytes() != expected:
                fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
            if len(set(values)) < 2:
                fail(f"{row['sample_path']}: constant sample")
            want = {
                "dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(expected), "value_count": len(values),
                "sha256": hashlib.sha256(expected).hexdigest(),
                "min": min(values), "max": max(values), "source_file": src["filename"],
            }
            for field, value in want.items():
                if row.get(field) != value:
                    fail(f"{row['sample_path']}: index {field}={row.get(field)!r}, expected {value!r}")
            if row["sample_path"] != f"samples/{DATASET_ID}/{series_id}/2024_{doy:03d}.bin":
                fail(f"unexpected sample path {row['sample_path']}")
            acc = realized[series_id]
            acc[0] += 1
            acc[1] += len(expected)
            acc[2].append(len(values))

    declared = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(declared) != set(SERIES_FIELDS):
        fail(f"manifest primary series {sorted(declared)} differ from verifier set")
    total_values = 0
    for series_id, (count, size, counts) in realized.items():
        spec = declared[series_id]
        if spec["sample_count"] != count or spec["total_size_bytes"] != size:
            fail(f"{series_id}: manifest {spec['sample_count']}/{spec['total_size_bytes']} "
                 f"!= realized {count}/{size}")
        counts.sort()
        median = counts[len(counts) // 2]
        if median < MEDIAN_FLOOR:
            fail(f"{series_id}: median sample {median} values below floor")
        total_values += sum(counts)
        print(f"series {series_id} samples={count} bytes={size} median_values={median} "
              f"min_values={counts[0]} max_values={counts[-1]}")
    print(f"verify ok files={len(sources)} samples={len(index)} values={total_values} "
          f"bytes={8 * total_values}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
