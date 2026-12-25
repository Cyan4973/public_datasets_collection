#!/usr/bin/env python3
"""Independent verification of the DANDI:002010 EMG voltage samples.

Re-derives everything from the cached downloads with code paths separate from emg.py:
  * pins: own TSV parsing; cached license/listing re-checked;
  * layout: re-walks the HDF5 metadata (shared low-level reader nwb_hdf5.py, own validation) and requires the
    leading chunk B-tree entries and the electrodes-table locations to equal the pins;
  * decode: unshuffle by zipping the 8 byte planes (emg.py uses strided slice assignment), zlib.decompress
    (emg.py uses decompressobj + exact framing), struct.unpack (emg.py uses array.frombytes);
  * lattice: decimal.Decimal rounding at 1..9 significant digits (emg.py uses printf '%.*g') of the float32
    value, whose ADC code is checked exactly with fractions.Fraction;
  * rules: off-lattice, flatline and duplicate verdicts re-applied; every kept sample byte-compared;
    samples.jsonl rows, statistics, file set and manifest sample_count / total_size_bytes checked.
"""

from __future__ import annotations

import argparse
import collections
import csv
import decimal
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64"
RUN_ROWS = 1_250_000
RATE_HZ = 5000.0
WANT_LOCATION = {"TA_L": "tibialis_anterior_left", "GCN_L": "gastrocnemius_left"}
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "float_format", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


class VerifyError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


# ------------------------------------------------------------------------- decode
def plane_unshuffle(buf: bytes, element: int = 8) -> bytes:
    n = len(buf) // element
    planes = [buf[i * n:(i + 1) * n] for i in range(element)]
    body = b"".join(bytes(t) for t in zip(*planes)) if n else b""
    return body + buf[n * element:]


def decode_chunk(stored: bytes, rows: int, cols: int) -> tuple[float, ...]:
    raw = zlib.decompress(plane_unshuffle(stored, 8))
    check(len(raw) == rows * cols * 8, f"inflated chunk has {len(raw)} bytes, want {rows * cols * 8}")
    return struct.unpack(f"<{rows * cols}d", raw)


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


_MEMO: dict[float, bool] = {}


def on_lattice(x: float) -> bool:
    hit = _MEMO.get(x)
    if hit is not None:
        return hit
    ok = False
    if math.isfinite(x):
        v32 = f32(x)
        code = Fraction(v32) * 32768 / 10
        if code.denominator == 1 and abs(code.numerator) <= 32768:
            exact = decimal.Decimal(v32)
            for digits in range(1, 10):
                rounded = decimal.Context(prec=digits, rounding=decimal.ROUND_HALF_EVEN).plus(exact)
                if f32(float(rounded)) == v32:
                    ok = float(rounded) == x
                    break
    _MEMO[x] = ok
    return ok


# ------------------------------------------------------------------------- layout
def string_values(f: H.H5File, address: int) -> list[str]:
    info = f.dataset(address)
    (count,) = info["shape"]
    data = (f.read(int(info["contiguous_address"]), int(info["contiguous_size"])) if info["layout_class"] == 1
            else bytes(info["compact_data"]))
    step = len(data) // count
    return [str(f._decode_attribute_value(bytes(info["datatype"]), (), data[i * step:(i + 1) * step])).rstrip("\0")
            for i in range(count)]


def walk(f: H.H5File, session: dict[str, str]) -> dict[str, object]:
    es = f.resolve("/acquisition/ElectricalSeries")
    links = f.group_links(es)
    info = f.dataset(links["data"])
    rows, cols = int(session["rows"]), int(session["cols"])
    check(tuple(info["shape"]) == (rows, cols), f"data shape {info['shape']}")
    dtype = bytes(info["datatype"])
    check(dtype[:20] == H.H5T_IEEE_F64LE and not any(dtype[20:]), "data is not H5T_IEEE_F64LE")
    check(info["layout_class"] == 2 and tuple(info["chunk_shape"]) == (int(session["chunk_rows"]), cols),
          f"chunk shape {info.get('chunk_shape')}")
    check([(fid, tuple(v)) for fid, _, v in info["filters"]] == [(1, (3,)), (2, (8,))],
          f"filters {info['filters']}")
    attrs = info["attributes"]
    check(attrs.get("unit") == "volts" and attrs.get("conversion") == 1.0 and attrs.get("offset") == 0.0,
          f"data attributes {attrs}")
    st = f.dataset(links["starting_time"])
    check(st["attributes"].get("rate") == RATE_HZ, f"rate {st['attributes'].get('rate')}")
    electrodes = f.group_links(f.resolve("/general/extracellular_ephys/electrodes"))
    locations = string_values(f, electrodes["location"])
    check(",".join(locations) == session["locations"], f"locations {locations} != pinned {session['locations']}")
    entries = f.chunks(int(info["chunk_btree"]), 2)
    check(len(entries) == int(session["n_chunks"]), f"{len(entries)} chunks, pinned {session['n_chunks']}")
    check(all(int(e["filter_mask"]) == 0 for e in entries), "nonzero filter mask")
    by_row = {int(e["offsets"][0]): e for e in entries}
    return {"locations": locations, "by_row": by_row}


# ------------------------------------------------------------------------- verify
def verify(data_root: Path, recipe_dir: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    chunk_rows_tsv = read_tsv(recipe_dir / "chunks.tsv")
    pins = collections.defaultdict(list)
    for row in chunk_rows_tsv:
        pins[row["subject"]].append(row)

    version = json.loads((downloads / "metadata" / "dandiset_version.json").read_text(encoding="utf-8"))
    check(version.get("license") == ["spdx:CC-BY-4.0"], f"license {version.get('license')}")
    check(version.get("identifier") == "DANDI:002010", "dandiset identifier")
    listing = json.loads((downloads / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))
    assets = {r["asset_id"]: r for r in listing["results"]}

    expected: list[dict[str, object]] = []
    seen: dict[str, set[str]] = collections.defaultdict(set)
    report = []
    for session in sessions:
        subject = session["subject"]
        asset = assets.get(session["asset_id"])
        check(asset is not None, f"asset of sub-{subject} not listed")
        check(asset["size"] == int(session["size_bytes"]) and asset["blob"] == session["blob_id"]
              and asset["metadata"]["digest"]["dandi:sha2-256"] == session["sha256"],
              f"asset pins of sub-{subject} changed")
        size = int(session["size_bytes"])
        f = H.H5File(H.BlockStore(downloads / "files" / f"sub-{subject}" / "meta", size), size)
        layout = walk(f, session)
        lead_start, lead_end = int(session["lead_start"]), int(session["lead_end"])
        run = (downloads / "files" / f"sub-{subject}" / f"lead_{lead_start}_{lead_end}.bin").read_bytes()
        check(len(run) == lead_end - lead_start + 1, f"sub-{subject}: run length")
        rows, cols, chunk_rows = int(session["rows"]), int(session["cols"]), int(session["chunk_rows"])
        check(cols == 3 and chunk_rows == 416667, f"sub-{subject}: pinned geometry ({chunk_rows}, {cols})")
        check(sorted(session["locations"].split(",")) == ["GCN_L", "TA_L", "TA_R"], f"sub-{subject}: locations")
        check(len(pins[subject]) == -(-RUN_ROWS // chunk_rows), f"sub-{subject}: pinned chunk count")
        values: list[float] = []
        cursor = lead_start
        for pin in sorted(pins[subject], key=lambda p: int(p["row_offset"])):
            entry = layout["by_row"][int(pin["row_offset"])]
            address, stored_bytes = int(pin["address"]), int(pin["stored_bytes"])
            check(int(entry["address"]) == address and int(entry["stored_bytes"]) == stored_bytes,
                  f"sub-{subject}: chunk at row {pin['row_offset']} moved")
            check(address == cursor, f"sub-{subject}: leading run is not gap-free")
            cursor += stored_bytes
            stored = run[address - lead_start: address - lead_start + stored_bytes]
            check(pin["sha256"] != "-", f"sub-{subject}: chunk sha256 not pinned")
            check(hashlib.sha256(stored).hexdigest() == pin["sha256"], f"sub-{subject}: chunk sha256")
            values.extend(decode_chunk(stored, chunk_rows, cols))
        check(cursor == lead_end + 1, f"sub-{subject}: run end")
        del values[RUN_ROWS * cols:]
        check(len(values) == RUN_ROWS * cols and rows >= RUN_ROWS, f"sub-{subject}: decoded length")
        for k, location in enumerate(layout["locations"]):
            column = values[k::cols]
            check(all(math.isfinite(x) for x in column), f"sub-{subject}: non-finite value")
            series_id = WANT_LOCATION.get(location)
            if series_id is None:
                continue
            counts = collections.Counter(column)
            off = sum(c for x, c in counts.items() if not on_lattice(x))
            blob = struct.pack(f"<{len(column)}d", *column)
            sha = hashlib.sha256(blob).hexdigest()
            flat = max(counts.values()) / len(column) > 0.80 or len(counts) < 16
            duplicate = sha in seen[series_id]
            f32_exact = sum(c for x, c in counts.items() if f32(x) == x) / len(column)
            report.append(f"sub-{subject} {location}: f32_exact={f32_exact:.4f} distinct={len(counts)} off_lattice={off}")
            if off or flat or duplicate:
                continue
            seen[series_id].add(sha)
            expected.append({"series_id": series_id, "subject": subject, "sha": sha, "bytes": blob,
                             "min": min(counts), "max": max(counts), "distinct": len(counts),
                             "f32_exact": round(f32_exact, 6)})

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows_index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {row["sample_path"]: row for row in rows_index}
    check(len(by_path) == len(rows_index), "duplicate sample_path in samples.jsonl")
    check(len(rows_index) == len(expected), f"{len(rows_index)} index rows, re-derived {len(expected)} samples")
    for item in expected:
        rel = f"samples/{DATASET_ID}/{item['series_id']}/sub-{item['subject']}.bin"
        row = by_path.get(rel)
        check(row is not None, f"missing index row {rel}")
        check(INDEX_KEYS <= set(row), f"{rel}: index keys {sorted(INDEX_KEYS - set(row))} missing")
        check(row["dataset_id"] == DATASET_ID and row["series_id"] == item["series_id"]
              and row["numeric_kind"] == "float" and row["bit_width"] == 64 and row["float_format"] == "ieee754"
              and row["endianness"] == "little" and row["element_size_bytes"] == 8
              and row["value_count"] == RUN_ROWS and row["sample_size_bytes"] == RUN_ROWS * 8,
              f"{rel}: index fields {row}")
        check(row["min"] == item["min"] and row["max"] == item["max"] and row["distinct_values"] == item["distinct"]
              and row["f32_exact_fraction"] == item["f32_exact"] and row["sha256"] == item["sha"],
              f"{rel}: index statistics differ from the re-derived sample")
        data = (data_root / rel).read_bytes()
        check(data == item["bytes"], f"{rel}: sample bytes differ from the independent decode")
    on_disk = {f"samples/{DATASET_ID}/{p.parent.name}/{p.name}"
               for p in (data_root / "samples" / DATASET_ID).glob("*/*") if p.is_file()}
    check(on_disk == set(by_path), f"sample files on disk {sorted(on_disk ^ set(by_path))[:4]} not in index")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    check({s["id"] for s in primary} == set(WANT_LOCATION.values()), "manifest primary series ids")
    for s in primary:
        mine = [item for item in expected if item["series_id"] == s["id"]]
        check(s["sample_count"] == len(mine), f"{s['id']}: manifest sample_count {s['sample_count']} != {len(mine)}")
        check(s["total_size_bytes"] == sum(len(item["bytes"]) for item in mine),
              f"{s['id']}: manifest total_size_bytes {s['total_size_bytes']}")
        check(s["bit_width"] == 64 and s["numeric_kind"] == "float", f"{s['id']}: width")
        distinct_shas = {item["sha"] for item in mine}
        check(len(distinct_shas) == len(mine) and len(mine) >= 5, f"{s['id']}: too few or duplicated samples")
    for line in report:
        print(line)
    total = sum(len(item["bytes"]) for item in expected)
    check(total <= 1_000_000_000, "primary output exceeds 1 GB")
    print(f"verify ok: {len(expected)} samples, {total} bytes, "
          + ", ".join(f"{sid}={sum(1 for i in expected if i['series_id'] == sid)}" for sid in WANT_LOCATION.values()))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        verify(args.data_root, args.recipe_dir)
    except (VerifyError, ValueError, KeyError, OSError) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
