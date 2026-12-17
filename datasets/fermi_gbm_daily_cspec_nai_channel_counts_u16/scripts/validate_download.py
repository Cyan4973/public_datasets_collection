#!/usr/bin/env python3
"""Semantic validation of downloaded GBM daily CSPEC n0 files (used by download.sh).

Modes:
  inventory SOURCES                 check the pinned sources.tsv itself
  file SOURCES DATE PATH            validate one downloaded file
  summary SOURCES DOWNLOAD_DIR      re-validate all files, write inventory JSON

Per-file checks: exact pinned size; MD5 equal to the pinned single-part S3
ETag; pinned SHA-256 when sources.tsv carries one; complete FITS HDU walk
(PRIMARY identity GLAST/GBM/NAI_00/CSPEC/FILENAME, EBOUNDS 128 channels,
SPECTRUM schema DETCHANS 128 / NAXIS1 278 / COUNTS 128I TZERO 32768, zero
table padding, trailing BINTABLEs, exact end of file) and NAXIS2 equal to the
pinned row count.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gbm_cspec import DATASET_ID, ROW_FLOOR, load_sources, locate  # noqa: E402

EXPECTED_DAYS = 72
EXPECTED_BYTES = 384_791_040
EXPECTED_ROWS = 1_376_310


def load(path: Path) -> list[dict[str, str]]:
    rows = load_sources(path)
    if len(rows) != EXPECTED_DAYS:
        raise SystemExit(f"sources.tsv has {len(rows)} days, expected {EXPECTED_DAYS}")
    if sum(int(r["bytes"]) for r in rows) != EXPECTED_BYTES:
        raise SystemExit("sources.tsv aggregate size changed")
    if sum(int(r["rows"]) for r in rows) != EXPECTED_ROWS:
        raise SystemExit("sources.tsv aggregate row count changed")
    for row in rows:
        if not re.fullmatch(r"[0-9a-f]{32}", row["s3_etag"]):
            raise SystemExit(f"{row['date']}: ETag is not a single-part MD5")
        if int(row["rows"]) < ROW_FLOOR:
            raise SystemExit(f"{row['date']}: pinned day below row floor")
        if row.get("sha256") and not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise SystemExit(f"{row['date']}: malformed pinned SHA-256")
    return rows


def validate_file(row: dict[str, str], path: Path) -> dict[str, object]:
    name = Path(row["key"]).name
    buf = path.read_bytes()
    if len(buf) != int(row["bytes"]):
        raise SystemExit(f"{name}: size {len(buf)} != pinned {row['bytes']}")
    md5 = hashlib.md5(buf).hexdigest()
    if md5 != row["s3_etag"]:
        raise SystemExit(f"{name}: MD5 {md5} != pinned ETag {row['s3_etag']}")
    sha256 = hashlib.sha256(buf).hexdigest()
    if row.get("sha256") and sha256 != row["sha256"]:
        raise SystemExit(f"{name}: SHA-256 {sha256} != pinned {row['sha256']}")
    info = locate(buf, name)
    if int(info["rows"]) != int(row["rows"]):
        raise SystemExit(f"{name}: NAXIS2 {info['rows']} != pinned {row['rows']}")
    return {"date": row["date"], "key": row["key"], "filename": name, "bytes": len(buf),
            "md5": md5, "sha256": sha256, "rows": int(info["rows"]),
            "trailing_hdus": info["trailing_hdus"], "date_obs": info["date_obs"],
            "date_end": info["date_end"], "creator": info["creator"]}


def main() -> None:
    mode = sys.argv[1]
    rows = load(Path(sys.argv[2]))
    if mode == "inventory":
        print(f"source_inventory=ok days={len(rows)} bytes={EXPECTED_BYTES} rows={EXPECTED_ROWS}")
    elif mode == "file":
        row = next(item for item in rows if item["date"] == sys.argv[3])
        record = validate_file(row, Path(sys.argv[4]))
        print(f"validated date={record['date']} rows={record['rows']} md5={record['md5']} "
              f"sha256={record['sha256']} trailing={record['trailing_hdus']}")
    elif mode == "summary":
        download_dir = Path(sys.argv[3])
        records = [validate_file(row, download_dir / Path(row["key"]).name) for row in rows]
        expected = {Path(row["key"]).name for row in rows}
        unexpected = sorted(p.name for p in download_dir.glob("*.pha") if p.name not in expected)
        if unexpected:
            raise SystemExit(f"unexpected files in download dir: {unexpected}")
        payload = {"dataset_id": DATASET_ID, "days": len(records),
                   "source_bytes": sum(r["bytes"] for r in records),
                   "rows": sum(r["rows"] for r in records), "records": records}
        (download_dir / "download_inventory.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"download_inventory=ok days={payload['days']} bytes={payload['source_bytes']} rows={payload['rows']}")
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
