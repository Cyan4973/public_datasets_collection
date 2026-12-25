#!/usr/bin/env python3
"""Independent verification of the DANDI:001211 body-accelerometer voltage samples.

Re-derives every sample without the build code path: it navigates the cached
HDF5 metadata itself (only the low-level nwb_hdf5 primitives are shared),
locates the leading chunks inside the fetched run file by its file name,
inflates with ``zlib.decompress``, splits value/padding pairs with
``struct.iter_unpack`` (not the build's array slicing), re-applies the value,
lattice, flatline and duplicate rules with its own code (``collections.Counter``,
``struct``, ``math``), then byte-compares every kept sample, recomputes every
index field and checks the file set, the dropped list, the ingest stats and the
manifest counts.
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001211_mouse_body_accelerometer_voltage_lattice_f64"
SERIES_ID = "body_accelerometer_voltage_f64"
ACCEL = ("processing", "behavior", "BehavioralTimeSeries", "accelerometer")
EXPECTED_SESSIONS = 77
RUN_VALUES = 750_000
RATE = 30000.0
F64_TYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
VOLT_LIMIT = 10.5
ZERO_LIMIT = 0.5
STEP_NOMINAL = 0.000322
STEP_TOL = 0.005
LATTICE_TOL = 1e-3
FLAT_SHARE = 0.80
MIN_DISTINCT = 16
NEAR_EQUAL = 0.5
NEAR_DIFF = 0.98


class VerifyError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def walk(f: H.H5File) -> tuple[dict, float]:
    """Follow the symbol-table links step by step; return (data info, starting_time)."""
    address = f.root_header
    for name in ACCEL:
        links = f.group_links(address)
        check(links.get(name) is not None, f"link {name!r} missing")
        address = links[name]
    attrs = f.attributes(f.messages(address))
    check(attrs.get("neurodata_type") == "TimeSeries", "accelerometer is not a TimeSeries")
    check(attrs.get("description") == "body movement of the subject measured over time",
          "accelerometer description changed")
    links = f.group_links(address)
    check(set(links) == {"data", "starting_time"}, f"accelerometer members {sorted(links)}")
    data = f.dataset(links["data"])
    dtype = bytes(data["datatype"])
    check(dtype[:20] == F64_TYPE and not any(dtype[20:]), "data is not little-endian float64")
    check(data["layout_class"] == 2 and len(data["shape"]) == 2 and data["shape"][1] == 1, "data is not chunked (N, 1)")
    check(len(data["filters"]) == 1 and data["filters"][0][0] == 1 and data["filters"][0][2] == (3,),
          f"filters changed: {data['filters']}")
    check(data["chunk_shape"][1] in (1, 2) and int(data["element_size"]) == 8, "chunk geometry changed")
    a = data["attributes"]
    check((a.get("unit"), a.get("conversion"), a.get("offset"), a.get("resolution")) == ("V", 1.0, 0.0, -1.0),
          "data unit/conversion/offset/resolution changed")
    st = f.dataset(links["starting_time"])
    check(st["shape"] == () and st["layout_class"] == 1, "starting_time is not a contiguous scalar")
    check(st["attributes"].get("rate") == RATE and st["attributes"].get("unit") == "seconds",
          "starting_time rate/unit changed")
    (t0,) = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))
    check(math.isfinite(t0) and 0.0 <= t0 < 1.0, f"starting_time {t0}")
    return data, t0


def independent_decode(download_dir: Path, session: dict, pins: list[dict]) -> tuple[bytes, dict]:
    size = int(session["size_bytes"])
    sdir = download_dir / "sessions" / session["asset_id"]
    f = H.H5File(H.BlockStore(sdir / "meta", size, 4096), size)
    data, t0 = walk(f)
    n, c, cols = int(data["shape"][0]), int(data["chunk_shape"][0]), int(data["chunk_shape"][1])
    check((n, c, cols) == (int(session["rows"]), int(session["chunk_rows"]), int(session["chunk_cols"])),
          "rows/chunk geometry differ from sessions.tsv")
    keyed = {}
    for entry in f.chunks(int(data["chunk_btree"]), 2):
        offs = tuple(entry["offsets"])
        check(offs[1:] == (0, 0) and offs[0] % c == 0, f"chunk offset {offs}")
        check(offs[0] not in keyed and entry["filter_mask"] == 0, "duplicate or filter-skipping chunk")
        keyed[offs[0]] = (int(entry["address"]), int(entry["stored_bytes"]))
    check(sorted(keyed) == list(range(0, n, c)), "chunk grid incomplete")
    lead = math.ceil(RUN_VALUES / c)
    check(lead == int(session["lead_chunks"]) == len(pins), "leading chunk count differs from pins")
    runs = sorted(sdir.glob("lead_run_*.bin"))
    check(len(runs) == 1, f"expected one run file, found {len(runs)}")
    base = int(runs[0].stem.rsplit("_", 1)[1])
    blob = runs[0].read_bytes()
    check(base == int(session["lead_start"]) and base + len(blob) == int(session["lead_end"]),
          "run file span differs from sessions.tsv")
    values: list[float] = []
    for index in range(lead):
        address, stored = keyed[index * c]
        pin = pins[index]
        check((int(pin["row_offset"]), int(pin["address"]), int(pin["stored_bytes"])) == (index * c, address, stored),
              f"chunk {index} differs from chunks.tsv")
        check(base <= address and address + stored <= base + len(blob), f"chunk {index} outside the run file")
        packed = blob[address - base : address - base + stored]
        if pin["sha256"] not in ("", "-"):  # "-" = not pinned
            check(hashlib.sha256(packed).hexdigest() == pin["sha256"], f"chunk {index} sha256 differs from pin")
        try:
            plain = zlib.decompress(packed)
        except zlib.error as exc:
            raise VerifyError(f"chunk {index}: {exc}") from exc
        check(len(plain) == 8 * c * cols, f"chunk {index} inflated to {len(plain)} bytes")
        if cols == 2:
            pairs = list(struct.iter_unpack("<dQ", plain))
            check(all(pad == 0 for _, pad in pairs), f"chunk {index} padding column holds nonzero bits")
            column = [v for v, _ in pairs]
        else:
            column = [v for (v,) in struct.iter_unpack("<d", plain)]
        values.extend(column[: min(c, n - index * c)])
        if len(values) >= RUN_VALUES:
            break
    check(len(values) >= RUN_VALUES, "leading chunks too short")
    values = values[:RUN_VALUES]
    return struct.pack(f"<{RUN_VALUES}d", *values), {"starting_time_s": t0, "source_rows": n, "chunk_rows": c,
                                                     "chunk_cols": cols, "lead_chunks": lead}


def policy(raw: bytes) -> tuple[dict, list[int] | None, list[str]]:
    vals = [v for (v,) in struct.iter_unpack("<d", raw)]
    n = len(vals)
    check(n == RUN_VALUES, f"{n} values")
    for i, v in enumerate(vals):
        check(math.isfinite(v) and -VOLT_LIMIT <= v <= VOLT_LIMIT, f"value {v!r} at {i} non-finite or out of range")
    zeros = sum(1 for v in vals if v == 0.0)
    check(zeros < ZERO_LIMIT * n, f"zero share {zeros / n}")
    counts = collections.Counter(vals)
    keys = sorted(counts)
    lo, hi = keys[0], keys[-1]
    (top_value, top), = counts.most_common(1)
    rails = counts[lo] + counts[hi] if hi != lo else counts[lo]
    reasons = []
    if top > FLAT_SHARE * n:
        reasons.append(f"top value share {top / n:.4f} > {FLAT_SHARE}")
    if rails > FLAT_SHARE * n:
        reasons.append(f"min/max rail share {rails / n:.4f} > {FLAT_SHARE}")
    if len(keys) < MIN_DISTINCT:
        reasons.append(f"{len(keys)} distinct values < {MIN_DISTINCT}")
    stats = {
        "min": lo, "max": hi, "distinct_values": len(keys), "top_value_share": round(top / n, 8),
        "rail_value_share": round(rails / n, 8), "zero_count": zeros,
        "float32_exact_values": sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v),
        "repeated_consecutive_values": sum(1 for a, b in zip(vals, vals[1:]) if a == b),
        "value_sum": math.fsum(vals),
    }
    if len(keys) < 2:
        stats.update({"lattice_step_v": None, "lattice_span_steps": 0})
        return stats, None, reasons
    g0 = min(keys[i + 1] - keys[i] for i in range(len(keys) - 1))
    span = round((hi - lo) / g0)
    step = (hi - lo) / span
    check(abs(step - STEP_NOMINAL) <= STEP_TOL * STEP_NOMINAL, f"lattice step {step!r} off nominal")
    codes = {}
    for v in keys:
        q = (v - lo) / step
        k = math.floor(q + 0.5)
        check(abs(q - k) <= LATTICE_TOL, f"value {v!r} off the lattice ({q - k:.2e} steps)")
        codes[v] = k
    seq = [codes[v] for v in vals]
    diffs = [b - a for a, b in zip(seq, seq[1:])]
    stats.update({"lattice_step_v": step, "lattice_span_steps": span})
    return stats, diffs, reasons


def same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and float(a) == float(b)
    return a == b


def verify(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sessions = read_tsv(recipe_dir / "sessions.tsv")
    check(len(sessions) == EXPECTED_SESSIONS, "sessions.tsv size changed")
    check([s["path"] for s in sessions] == sorted(s["path"] for s in sessions), "sessions.tsv not path-ordered")
    pins: dict[str, list[dict]] = {}
    for row in read_tsv(recipe_dir / "chunks.tsv"):
        pins.setdefault(row["asset_id"], []).append(row)
    records: list[dict] = []
    kept: list[dict] = []
    for session in sessions:
        label = session["session_label"]
        try:
            raw, meta = independent_decode(download_dir, session, pins.get(session["asset_id"], []))
            stats, diffs, reasons = policy(raw)
        except (VerifyError, ValueError, H.MissingBlock) as exc:
            raise SystemExit(f"VERIFY FAILED {label}: {exc}")
        rec = {"label": label, "subject": session["subject"], "session": session, "meta": meta,
               "digest": hashlib.sha256(raw).hexdigest(), "stats": stats, "diffs": diffs, "reasons": reasons,
               "vals": array.array("d", raw) if sys.byteorder == "little" else None}
        if rec["vals"] is None:
            rec["vals"] = [v for (v,) in struct.iter_unpack("<d", raw)]
        records.append(rec)
        verdict(kept, rec)
        if rec["drop"]:
            rec["vals"] = rec["diffs"] = None
        else:
            kept.append(rec)
            path = sample_dir / f"{session['sample_name']}.bin"
            check(path.is_file(), f"missing sample {path.name}")
            check(path.read_bytes() == raw, f"sample {path.name} differs from the independently decoded source")
        del raw
        print(f"checked {label} distinct={stats['distinct_values']} step={stats['lattice_step_v']} "
              f"{'KEEP' if rec['drop'] == '' else 'DROP ' + rec['drop']}")
    check(len(rows) == len(kept), f"index has {len(rows)} rows, expected {len(kept)}")
    names = sorted(p.name for p in sample_dir.iterdir())
    check(names == sorted(f"{r['session']['sample_name']}.bin" for r in kept), "sample file set differs")
    total = 0
    for rec, row in zip(kept, rows):
        s = rec["session"]
        size = RUN_VALUES * 8
        expected = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{s['sample_name']}.bin",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": size, "value_count": RUN_VALUES, "sha256": rec["digest"],
            "shape": [RUN_VALUES], "axes": ["daq_sample_30khz"], "unit": "V", "sampling_rate_hz": RATE,
            "duration_s": RUN_VALUES / RATE, "session_label": rec["label"], "subject": s["subject"],
            "session_start": s["session_start"], "asset_id": s["asset_id"], "order": int(s["order"]),
            **rec["meta"], **rec["stats"],
        }
        check(set(row) == set(expected), f"{rec['label']}: index fields differ {sorted(set(row) ^ set(expected))}")
        for key, want in expected.items():
            check(same(row[key], want), f"{rec['label']}: index {key}={row[key]!r} != recomputed {want!r}")
        total += size
    ingest = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    check(ingest["samples"] == len(rows) and ingest["bytes"] == total, "ingest_stats counts differ")
    check([d["session_label"] for d in ingest["dropped"]] == [r["label"] for r in records if r["drop"]],
          "ingest_stats dropped list differs")
    aggregate = hashlib.sha256("".join(r["digest"] for r in kept).encode("ascii")).hexdigest()
    check(ingest["aggregate_sha256"] == aggregate, "aggregate sha256 differs")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    check(len(series) == 1, "manifest series missing")
    check(series[0]["sample_count"] == len(rows), f"manifest sample_count {series[0]['sample_count']} != {len(rows)}")
    check(series[0]["total_size_bytes"] == total, f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total}")
    pinned_aggregate = manifest["processing"].get("expected_aggregate_sha256", "")
    check(pinned_aggregate in ("", aggregate), f"aggregate {aggregate} != manifest expected_aggregate_sha256 {pinned_aggregate}")
    print(f"verify ok: {len(rows)} samples kept of {len(records)}, {total} bytes, aggregate {aggregate}")


def verdict(kept: list[dict], rec: dict) -> None:
    """Flatline/duplicate rule for ``rec`` against the sessions kept so far (in path order).

    Sets rec['drop'] ("" = keep) and, for a kept record, its same-subject pair shares.
    """
    if rec["reasons"]:
        rec["drop"] = "flatline: " + "; ".join(rec["reasons"])
        return
    for other in kept:
        if other["digest"] == rec["digest"]:
            rec["drop"] = f"duplicate: identical bytes to {other['label']}"
            return
    rec["diff_digest"] = hashlib.sha256(struct.pack(f"<{len(rec['diffs'])}q", *rec["diffs"])).hexdigest()
    for other in kept:
        if other["diff_digest"] == rec["diff_digest"]:
            rec["drop"] = f"duplicate: identical lattice-difference sequence to {other['label']}"
            return
    best_eq = best_step = 0.0
    for other in kept:
        if other["subject"] != rec["subject"]:
            continue
        eq = sum(1 for a, b in zip(rec["vals"], other["vals"]) if a == b) / len(rec["vals"])
        st = sum(1 for a, b in zip(rec["diffs"], other["diffs"]) if a == b) / len(rec["diffs"])
        best_eq, best_step = max(best_eq, eq), max(best_step, st)
        if eq >= NEAR_EQUAL or st >= NEAR_DIFF:
            rec["drop"] = (f"duplicate: near-identical to {other['label']} (equal values {eq:.4f}, "
                           f"equal steps {st:.4f})")
            return
    rec["drop"] = ""
    rec["stats"]["max_same_subject_equal_value_share"] = round(best_eq, 8)
    rec["stats"]["max_same_subject_equal_step_share"] = round(best_step, 8)
    for other in kept:
        if other["subject"] != rec["subject"]:
            other["vals"] = other["diffs"] = None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        verify(args.data_root, args.recipe_dir)
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
