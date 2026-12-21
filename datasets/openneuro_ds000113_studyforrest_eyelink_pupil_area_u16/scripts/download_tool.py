#!/usr/bin/env python3
"""Validation helper for download.sh (no network I/O; curl does the fetching).

Subcommands:
  listing-next <page.xml>          print the URL-encoded continuation token ('' when done)
  check-listing --download-dir D --recipe-dir R
                                   live ses-movie eyegaze key set == runs.tsv (key, size, ETag)
  check-metadata --download-dir D  BIDS sidecar / dataset description / README / CHANGES / license page
  requests --recipe-dir R          print 'url<TAB>local_name<TAB>size<TAB>etag' per pinned run
  check-file --path P --size N --etag E
                                   size, MD5 == ETag, full gzip decode, 4 tab fields per row,
                                   integer pupil area in 0..65535, >= MIN_ROWS rows
  inventory --download-dir D --recipe-dir R
                                   write download_inventory.json (size, md5, sha256 per run)
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import urllib.parse
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eyegaze_common import (  # noqa: E402
    BUCKET,
    DATASET_ID,
    EXPECTED_DOWNLOAD_BYTES,
    EXPECTED_RUNS,
    EXPECTED_SUBJECTS,
    MIN_ROWS,
    file_digest,
    load_runs,
    local_name,
    movie_runs_from_objects,
    parse_listing,
    parse_pupil_field,
)

EXPECTED_COLUMNS = ["x", "y", "pupil_dil", "movieframe_idx"]


def cmd_listing_next(args) -> int:
    _, token = parse_listing(Path(args.page).read_text(encoding="utf-8"))
    print(urllib.parse.quote(token, safe="") if token else "")
    return 0


def cmd_check_listing(args) -> int:
    download_dir = Path(args.download_dir)
    pages = sorted((download_dir / "metadata").glob("listing_*.xml"))
    if not pages:
        raise SystemExit("no S3 listing pages found")
    objects = []
    for page in pages:
        objs, _ = parse_listing(page.read_text(encoding="utf-8"))
        objects.extend(objs)
    keys = [o["key"] for o in objects]
    if len(keys) != len(set(keys)):
        raise SystemExit("S3 listing pages overlap (pagination error)")
    live = {r["key"]: r for r in movie_runs_from_objects(objects)}
    pinned = {r["key"]: r for r in load_runs(Path(args.recipe_dir))}
    if set(live) != set(pinned):
        missing = sorted(set(pinned) - set(live))[:5]
        extra = sorted(set(live) - set(pinned))[:5]
        raise SystemExit(f"ses-movie eyegaze key set changed: missing={missing} extra={extra}")
    for key, row in pinned.items():
        for field in ("size", "etag"):
            if live[key][field] != row[field]:
                raise SystemExit(f"{key}: live {field} {live[key][field]} != pinned {row[field]}")
    subjects = {r["subject"] for r in pinned.values()}
    if len(subjects) != EXPECTED_SUBJECTS:
        raise SystemExit(f"expected {EXPECTED_SUBJECTS} subjects, found {len(subjects)}")
    beh = sum(1 for k in keys if "/beh/" in k and "recording-eyegaze" in k)
    print(
        f"listing ok: pages={len(pages)} objects={len(objects)} ses-movie eyegaze runs={len(live)} "
        f"(excluded in-lab beh eyegaze files={beh})"
    )
    return 0


def cmd_check_metadata(args) -> int:
    meta = Path(args.download_dir) / "metadata"
    sidecar = json.loads((meta / "recording-eyegaze_physio.json").read_text(encoding="utf-8"))
    if sidecar.get("Columns") != EXPECTED_COLUMNS:
        raise SystemExit(f"eyegaze sidecar Columns {sidecar.get('Columns')} != {EXPECTED_COLUMNS}")
    if float(sidecar.get("SamplingFrequency", 0)) != 1000.0:
        raise SystemExit(f"eyegaze sidecar SamplingFrequency {sidecar.get('SamplingFrequency')} != 1000")
    desc = json.loads((meta / "dataset_description.json").read_text(encoding="utf-8"))
    if desc.get("Name") != "Forrest Gump":
        raise SystemExit(f"dataset_description Name {desc.get('Name')!r} != 'Forrest Gump'")
    readme = (meta / "README").read_text(encoding="utf-8", errors="replace")
    if "1000 Hz" not in readme or "eyetracking" not in readme:
        raise SystemExit("README no longer describes the 1000 Hz in-scanner eyetracking")
    changes = (meta / "CHANGES").read_text(encoding="utf-8", errors="replace")
    if not changes.lstrip().startswith("1.3.0"):
        raise SystemExit("CHANGES does not start with the pinned 1.3.0 snapshot")
    access = meta / "studyforrest_access.html"
    if access.is_file() and "Public Domain Dedication and Licence (PDDL)" in access.read_text(
        encoding="utf-8", errors="replace"
    ):
        print("license page: studyforrest.org/access.html states ODC PDDL")
    else:
        print("WARNING: studyforrest.org/access.html not fetched or PDDL text not found; "
              "license evidence remains the data paper (Sci Data 3:160092, PDDL) and README links")
    print("metadata ok: sidecar columns x,y,pupil_dil,movieframe_idx at 1000 Hz; snapshot 1.3.0")
    return 0


def cmd_requests(args) -> int:
    for row in load_runs(Path(args.recipe_dir)):
        print(f"{BUCKET}/{row['key']}\t{local_name(row)}\t{row['size']}\t{row['etag']}")
    return 0


def check_payload(path: Path, size: int, etag: str) -> dict[str, int]:
    if path.stat().st_size != size:
        raise SystemExit(f"{path.name}: size {path.stat().st_size} != pinned {size}")
    md5 = file_digest(path, "md5")
    if md5 != etag:
        raise SystemExit(f"{path.name}: md5 {md5} != pinned ETag {etag}")
    try:
        raw = gzip.decompress(path.read_bytes())
    except (OSError, EOFError, zlib.error) as exc:
        raise SystemExit(f"{path.name}: gzip decode failed: {exc}") from None
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if len(lines) < MIN_ROWS:
        raise SystemExit(f"{path.name}: only {len(lines)} rows")
    zeros = 0
    for i, line in enumerate(lines):
        fields = line.split(b"\t")
        if len(fields) != 4:
            raise SystemExit(f"{path.name}: row {i} has {len(fields)} fields")
        if parse_pupil_field(fields[2], f"{path.name}:{i}") == 0:
            zeros += 1
    return {"rows": len(lines), "zeros": zeros}


def cmd_check_file(args) -> int:
    stats = check_payload(Path(args.path), int(args.size), args.etag)
    print(f"ok {Path(args.path).name} rows={stats['rows']} zero_fraction={stats['zeros'] / stats['rows']:.4f}")
    return 0


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    runs = load_runs(Path(args.recipe_dir))
    records = []
    for row in runs:
        path = download_dir / "runs" / local_name(row)
        if path.stat().st_size != int(row["size"]) or file_digest(path, "md5") != row["etag"]:
            raise SystemExit(f"{path.name}: size/md5 differs from pin")
        records.append(
            {
                "subject": row["subject"],
                "run": int(row["run"]),
                "key": row["key"],
                "local_path": f"runs/{local_name(row)}",
                "size": int(row["size"]),
                "md5": row["etag"],
                "sha256": file_digest(path, "sha256"),
            }
        )
    total = sum(r["size"] for r in records)
    if len(records) != EXPECTED_RUNS or total != EXPECTED_DOWNLOAD_BYTES:
        raise SystemExit("inventory does not match pinned scope")
    out = {"dataset_id": DATASET_ID, "runs": len(records), "bytes": total, "records": records}
    (download_dir / "download_inventory.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"inventory ok: runs={len(records)} bytes={total}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listing-next")
    p.add_argument("page")
    for name in ("check-listing", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("check-metadata")
    p.add_argument("--download-dir", required=True)
    p = sub.add_parser("requests")
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--path", required=True)
    p.add_argument("--size", required=True)
    p.add_argument("--etag", required=True)
    args = parser.parse_args()
    return {
        "listing-next": cmd_listing_next,
        "check-listing": cmd_check_listing,
        "check-metadata": cmd_check_metadata,
        "requests": cmd_requests,
        "check-file": cmd_check_file,
        "inventory": cmd_inventory,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
