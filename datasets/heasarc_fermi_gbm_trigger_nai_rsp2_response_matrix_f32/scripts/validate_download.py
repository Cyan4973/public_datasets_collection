#!/usr/bin/env python3
"""Semantic validation of downloaded GBM trigger CSPEC n0 rsp2 files (used by download.sh).

Modes:
  inventory SOURCES                 check the pinned sources.tsv itself
  file SOURCES TRIGGER PATH         validate one downloaded file
  summary SOURCES DOWNLOAD_DIR      re-validate all files, write inventory JSON

Per-file checks: exact pinned size; MD5 equal to the pinned single-part S3
ETag; pinned SHA-256 when sources.tsv carries one; FITS magic; complete HDU
walk with gbm_rsp2.decode_file (PRIMARY GLAST/GBM/NAI_00/'GBM DRM'/CSPEC/
FILENAME, EBOUNDS 128 channels, exactly DRM_NUM 'SPECRESP MATRIX' HDUs with
RSP_NUM 1..N, each NAXIS2 = NUMEBINS = 140 and DETCHANS 128, every row's
heap descriptors in bounds and sum(N_CHAN[:N_GRP]) == MATRIX count, exact end
of file); DRM_NUM equal to the pinned value; no NaN/Inf in MATRIX.
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gbm_rsp2 import DATASET_ID, KEY_RE, Invalid, decode_file, load_sources  # noqa: E402

EXPECTED_FILES = 300
EXPECTED_BYTES = 340_007_040
EXPECTED_MATRICES = 4_085


def load(path: Path) -> list[dict[str, str]]:
    rows = load_sources(path)
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(rows)} triggers, expected {EXPECTED_FILES}")
    if sum(int(r["bytes"]) for r in rows) != EXPECTED_BYTES:
        raise SystemExit("sources.tsv aggregate size changed")
    if sum(int(r["drm_num"]) for r in rows) != EXPECTED_MATRICES:
        raise SystemExit("sources.tsv aggregate matrix count changed")
    seen = set()
    for row in rows:
        m = KEY_RE.fullmatch(row["key"])
        if not m or m.group(2) != row["trigger"] or m.group(3) != row["trigger"]:
            raise SystemExit(f"{row['trigger']}: key {row['key']!r} is not an n0 CSPEC rsp2 of this trigger")
        if row["trigger"] in seen:
            raise SystemExit(f"{row['trigger']}: duplicated")
        seen.add(row["trigger"])
        if not re.fullmatch(r"[0-9a-f]{32}", row["s3_etag"]):
            raise SystemExit(f"{row['trigger']}: ETag is not a single-part MD5")
        if row.get("sha256") and not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise SystemExit(f"{row['trigger']}: malformed pinned SHA-256")
    return rows


def validate_file(row: dict[str, str], path: Path) -> dict[str, object]:
    name = Path(row["key"]).name
    buf = path.read_bytes()
    if len(buf) != int(row["bytes"]):
        raise SystemExit(f"{name}: size {len(buf)} != pinned {row['bytes']}")
    if not buf.startswith(b"SIMPLE  =                    T"):
        raise SystemExit(f"{name}: not a FITS file (missing SIMPLE = T magic)")
    md5 = hashlib.md5(buf).hexdigest()
    if md5 != row["s3_etag"]:
        raise SystemExit(f"{name}: MD5 {md5} != pinned ETag {row['s3_etag']}")
    sha256 = hashlib.sha256(buf).hexdigest()
    if row.get("sha256") and sha256 != row["sha256"]:
        raise SystemExit(f"{name}: SHA-256 {sha256} != pinned {row['sha256']}")
    try:
        values, meta = decode_file(buf, name)
    except Invalid as exc:
        raise SystemExit(f"{name}: invalid rsp2: {exc}") from None
    if int(meta["drm_num"]) != int(row["drm_num"]):
        raise SystemExit(f"{name}: DRM_NUM {meta['drm_num']} != pinned {row['drm_num']}")
    arr = array.array("f")
    arr.frombytes(values)
    if sys.byteorder == "little":
        arr.byteswap()
    if any(not math.isfinite(v) for v in arr):
        raise SystemExit(f"{name}: non-finite MATRIX element")
    return {"trigger": row["trigger"], "key": row["key"], "filename": name, "bytes": len(buf),
            "md5": md5, "sha256": sha256, "drm_num": meta["drm_num"], "values": len(arr),
            "creator": meta["creator"], "date_obs": meta["date_obs"], "object": meta["object"]}


def main() -> None:
    mode = sys.argv[1]
    rows = load(Path(sys.argv[2]))
    if mode == "inventory":
        print(f"source_inventory=ok triggers={len(rows)} bytes={EXPECTED_BYTES} matrices={EXPECTED_MATRICES}")
    elif mode == "file":
        row = next(item for item in rows if item["trigger"] == sys.argv[3])
        record = validate_file(row, Path(sys.argv[4]))
        print(f"validated trigger={record['trigger']} matrices={record['drm_num']} values={record['values']} "
              f"md5={record['md5']} sha256={record['sha256']}")
    elif mode == "summary":
        download_dir = Path(sys.argv[3])
        records = [validate_file(row, download_dir / Path(row["key"]).name) for row in rows]
        expected = {Path(row["key"]).name for row in rows}
        unexpected = sorted(p.name for p in download_dir.glob("*.rsp2") if p.name not in expected)
        if unexpected:
            raise SystemExit(f"unexpected files in download dir: {unexpected}")
        payload = {"dataset_id": DATASET_ID, "triggers": len(records),
                   "source_bytes": sum(r["bytes"] for r in records),
                   "matrices": sum(r["drm_num"] for r in records),
                   "values": sum(r["values"] for r in records), "records": records}
        (download_dir / "download_inventory.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"download_inventory=ok triggers={payload['triggers']} bytes={payload['source_bytes']} "
              f"matrices={payload['matrices']} values={payload['values']}")
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
