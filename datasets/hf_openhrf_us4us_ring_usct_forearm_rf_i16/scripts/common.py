#!/usr/bin/env python3
"""Shared constants, plan loading and content rules for build and verify."""
from __future__ import annotations

import array
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import us4us_plan as up  # noqa: E402

DATASET_ID = "hf_openhrf_us4us_ring_usct_forearm_rf_i16"
SERIES_ID = "us4us_ring_usct_forearm_rf_i16"
SAMPLE_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
DOWNLOAD_REL = f"downloads/{DATASET_ID}"

# --- content rules (identical in build and verify) -------------------------
# Excluded, logged, not fatal: an event without a transmitted pulse (max |x|
# below NO_TX_MAX_ABS; the card's damaged transmitters give max |x| ~44, real
# events 18,000-27,000 in probes). The planned chunks avoid every documented
# damaged transmitter, so this only catches undocumented ones.
NO_TX_MAX_ABS = 1000
# Fatal on a kept event (regime / degeneracy guards):
LATTICE = 4                  # every probed value is a multiple of 4 (14-bit ADC on a x4 lattice)
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.30
ZERO_SHARE_RANGE = (0.03, 0.25)      # probes: 0.10-0.11
ABS_MEDIAN_RANGE = (4, 64)           # probes: 12
ABS_P99_RANGE = (1000, 16000)        # probes: 3,752-5,336
# Absolute receive-column checks (tx and the column -> element mapping):
DAMAGED_COLUMN_MAX_ABS = 100         # a damaged receiver column must peak below this (realized <= 56)
MIN_MEDIAN_COLUMN_MAX = 1000         # median over the 512 columns of the per-column max |x|


def rx_aperture(tx: int) -> list[int]:
    """Ring elements stored in receive columns 0..511 of transmit event tx.

    The aperture is A(tx) = {(tx + 256 + m) mod 1024 : m = 0..511}; the source
    stores its elements in ascending absolute element order, so column j holds
    sorted(A(tx))[j]. For tx <= 256 or tx >= 768 this equals (tx + 256 + j) mod
    1024; for 257 <= tx <= 767 the aperture wraps past element 1023 and columns
    0..tx-257 hold elements 0..tx-257, columns tx-256..511 hold tx+256..1023.
    """
    return sorted((tx + 256 + m) % up.N_TX for m in range(up.N_RX))


def rx_column0_element(tx: int) -> int:
    return rx_aperture(tx)[0]


def rx_seam_column(tx: int) -> int | None:
    """First column after the wrap (element jump), or None for a contiguous aperture."""
    return tx - 256 if 257 <= tx <= 767 else None


def check_columns(name: str, event: bytes, tx: int) -> dict:
    """Fatal absolute check of tx and the column mapping via the README-damaged receivers."""
    values = array.array("h")
    values.frombytes(event)
    if sys.byteorder != "little":
        values.byteswap()
    col_max = []
    for j in range(up.N_RX):
        col = values[j::up.N_RX]
        col_max.append(max(max(col), -min(col)))
    problems = []
    damaged_cols = []
    for j, element in enumerate(rx_aperture(tx)):
        if element in up.DAMAGED:
            damaged_cols.append(j)
            if col_max[j] >= DAMAGED_COLUMN_MAX_ABS:
                problems.append(f"column {j} (damaged element {element}) peaks at {col_max[j]}")
    median_col_max = sorted(col_max)[up.N_RX // 2]
    if median_col_max < MIN_MEDIAN_COLUMN_MAX:
        problems.append(f"median column max |x| {median_col_max} < {MIN_MEDIAN_COLUMN_MAX}")
    if problems:
        raise SystemExit(f"FATAL {name} (tx {tx}): " + "; ".join(problems))
    return {"damaged_columns": len(damaged_cols),
            "damaged_column_peak": max((col_max[j] for j in damaged_cols), default=None),
            "median_column_max": median_col_max}


def chunk_rel(item: dict) -> str:
    return f"{DOWNLOAD_REL}/chunks/{item['chunk_name']}.blosc"


def load_plan(recipe_dir: Path, data_root: Path) -> list[dict]:
    """plan.tsv written by download.sh, cross-checked against files.tsv and the plan rule."""
    files = up.read_files(recipe_dir / "files.tsv")
    position = {f["file"]: i for i, f in enumerate(files)}
    expected = {(f["file"], s, c) for i, f in enumerate(files) for s, c in up.planned_chunks(i)}
    items = []
    for line in (data_root / DOWNLOAD_REL / "plan.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, slice_, chunk_index, tx_start, addr, size = line.split("\t")
        if name not in position:
            raise SystemExit(f"FATAL plan row for unpinned file {name}")
        if int(tx_start) != int(chunk_index) * up.TX_PER_CHUNK:
            raise SystemExit(f"FATAL plan row {name}: tx_start {tx_start} != 17 * chunk {chunk_index}")
        stem = name.removesuffix(".hdf5")
        items.append({"file": name, "stem": stem, "file_pos": position[name], "slice": int(slice_),
                      "chunk_index": int(chunk_index), "tx_start": int(tx_start),
                      "chunk_addr": int(addr), "chunk_size": int(size),
                      "chunk_name": f"{stem}_sl{int(slice_)}_c{int(chunk_index):02d}"})
    if {(i["file"], i["slice"], i["chunk_index"]) for i in items} != expected or len(items) != len(expected):
        raise SystemExit("FATAL plan.tsv does not hold exactly the planned chunks of the pinned files")
    items.sort(key=lambda i: (i["file_pos"], i["slice"], i["chunk_index"]))
    return items


def event_name(item: dict, k: int) -> str:
    return f"{item['stem']}_sl{item['slice']}_tx{item['tx_start'] + k:04d}"


def event_stats(event: bytes) -> dict:
    values = array.array("h")
    values.frombytes(event)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != up.N_T * up.N_RX:
        raise SystemExit(f"FATAL event holds {len(values)} values, expected {up.N_T * up.N_RX}")
    counts = collections.Counter(values)
    n = len(values)
    abs_counts: collections.Counter = collections.Counter()
    for v, c in counts.items():
        abs_counts[abs(v)] += c

    def abs_quantile(q: float) -> int:
        target = int(q * n)
        run = 0
        for v in sorted(abs_counts):
            run += abs_counts[v]
            if run > target:
                return v
        return max(abs_counts)

    mode_value, mode_count = counts.most_common(1)[0]
    return {
        "value_count": n, "min": min(counts), "max": max(counts), "distinct": len(counts),
        "zeros": counts.get(0, 0), "mode_value": mode_value, "mode_share": round(mode_count / n, 6),
        "max_abs": max(abs_counts), "abs_p50": abs_quantile(0.5), "abs_p99": abs_quantile(0.99),
        "off_lattice": sum(c for v, c in counts.items() if v % LATTICE),
    }


def is_no_transmit(stats: dict) -> bool:
    return stats["max_abs"] < NO_TX_MAX_ABS


def check_event(name: str, stats: dict) -> None:
    """Fatal regime / degeneracy rules for a kept event."""
    problems = []
    if stats["off_lattice"]:
        problems.append(f"{stats['off_lattice']} values off the x{LATTICE} lattice")
    if stats["distinct"] < MIN_DISTINCT:
        problems.append(f"only {stats['distinct']} distinct values")
    if stats["mode_share"] > MAX_MODE_SHARE:
        problems.append(f"modal value {stats['mode_value']} covers {stats['mode_share']:.3f}")
    if stats["min"] == stats["max"]:
        problems.append("constant")
    zero_share = stats["zeros"] / stats["value_count"]
    if not ZERO_SHARE_RANGE[0] <= zero_share <= ZERO_SHARE_RANGE[1]:
        problems.append(f"zero share {zero_share:.3f} outside {ZERO_SHARE_RANGE}")
    if not ABS_MEDIAN_RANGE[0] <= stats["abs_p50"] <= ABS_MEDIAN_RANGE[1]:
        problems.append(f"median |x| {stats['abs_p50']} outside {ABS_MEDIAN_RANGE}")
    if not ABS_P99_RANGE[0] <= stats["abs_p99"] <= ABS_P99_RANGE[1]:
        problems.append(f"p99 |x| {stats['abs_p99']} outside {ABS_P99_RANGE}")
    if problems:
        raise SystemExit(f"FATAL {name}: " + "; ".join(problems))


def index_row(item: dict, k: int, stats: dict, digest: str, size: int) -> dict:
    tx = item["tx_start"] + k
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"{SAMPLE_REL}/{event_name(item, k)}.bin",
        "numeric_kind": "int", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": size, "value_count": stats["value_count"],
        "sample_shape": [up.N_T, up.N_RX], "sample_axes": ["time_sample", "receive_aperture_element"],
        "source_file": item["file"], "slice": item["slice"], "transmit_element": tx,
        "rx_column0_element": rx_column0_element(tx), "rx_seam_column": rx_seam_column(tx),
        "chunk_addr": item["chunk_addr"], "chunk_size": item["chunk_size"], "event_in_chunk": k,
        "min": stats["min"], "max": stats["max"], "distinct": stats["distinct"], "zeros": stats["zeros"],
        "mode_share": stats["mode_share"], "abs_p50": stats["abs_p50"], "abs_p99": stats["abs_p99"],
        "sha256": digest,
    }
