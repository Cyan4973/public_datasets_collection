"""Shared constants and the pinned day table reader for the NSO drive-torque recipe."""

from __future__ import annotations

from pathlib import Path

DATASET_ID = "nrel_oedi_nso_trough_drive_torque_f64"
SERIES_ID = "r1_do_torque_knm_f64"
COLUMN = "R1_DO_Torque"
BUCKET_URL = "https://oedi-data-lake.s3.amazonaws.com/"
CREATED_BY = "parquet-cpp-arrow version 11.0.0"
MIN_DISTINCT = 100
LATTICE = 1000  # values are rounded to 0.001 kN*m by the NREL processing


def load_days(recipe_dir) -> list[dict]:
    rows = []
    header = None
    for line in (Path(recipe_dir) / "days.tsv").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if header is None:
            header = parts
            continue
        if len(parts) != len(header):
            raise SystemExit(f"FATAL: malformed days.tsv row: {line!r}")
        r = dict(zip(header, parts))
        for k in ("size", "footer_len", "chunk_start", "chunk_len", "num_values", "null_count"):
            r[k] = int(r[k])
        for k in ("stat_min", "stat_max"):
            r[k] = float(r[k])
        rows.append(r)
    dates = [r["date"] for r in rows]
    if dates != sorted(set(dates)):
        raise SystemExit("FATAL: days.tsv dates must be unique and chronological")
    for r in rows:
        name = r["key"].rsplit("/", 1)[-1]
        if not name.startswith(f"Loads_20Hz_{r['date']}_00h_to_") or not name.endswith("_00h.parquet"):
            raise SystemExit(f"FATAL: {name} is not a complete 00h-to-00h daily file for {r['date']}")
    return rows


def paths(data_root, date: str) -> dict:
    dl = Path(data_root) / "downloads" / DATASET_ID
    return {
        "tail": dl / "tails" / f"{date}.footer_tail",
        "chunk": dl / "chunks" / f"{date}.{COLUMN}.chunk",
        "ok": dl / "chunks" / f"{date}.ok.json",
        "sample_rel": f"samples/{DATASET_ID}/{SERIES_ID}/{date}.bin",
    }


def check_info(info: dict, r: dict) -> None:
    """Compare a parsed footer column summary with the pinned day row."""
    want = {
        "physical_type": 5,
        "codec": 1,
        "chunk_start": r["chunk_start"],
        "chunk_len": r["chunk_len"],
        "num_values": r["num_values"],
        "num_rows": r["num_values"],
        "file_rows": r["num_values"],
        "created_by": CREATED_BY,
        "stat_null_count": r["null_count"],
        "stat_min": r["stat_min"],
        "stat_max": r["stat_max"],
    }
    for k, v in want.items():
        if info.get(k) != v:
            raise SystemExit(f"FATAL: {r['date']}: footer {k}={info.get(k)!r}, pinned {v!r}")
