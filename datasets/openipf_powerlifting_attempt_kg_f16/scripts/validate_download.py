#!/usr/bin/env python3
"""Semantic validation of the downloaded OpenIPF weekly 'latest' zip.

Called by download.sh after curl finishes. Checks that the zip opens and every
member passes its CRC, that it holds exactly one dated snapshot CSV with the
expected header, that the bundled LICENSE.txt carries the public-domain waiver,
and that the snapshot identity matches the pinned one (unless drift is
explicitly allowed). Writes snapshot.json next to the zip.

Pure standard library.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openipf_schema import EXPECTED_HEADER, LICENSE_PATTERNS, SNAPSHOT_MEMBER_RE  # noqa: E402


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fail(message: str) -> None:
    print(f"FATAL: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True, type=Path)
    ap.add_argument("--print-html", required=True, type=Path)
    ap.add_argument("--snapshot-json", required=True, type=Path)
    ap.add_argument("--expected-snapshot", required=True)
    ap.add_argument("--expected-zip-bytes", required=True, type=int)
    ap.add_argument("--expected-csv-bytes", required=True, type=int)
    ap.add_argument("--expected-csv-crc", required=True)
    ap.add_argument("--allow-drift", action="store_true")
    ap.add_argument("--source-url", required=True)
    ap.add_argument("--http-last-modified", default="")
    ap.add_argument("--http-etag", default="")
    args = ap.parse_args()

    # Rights evidence on the opl-csv documentation page.
    page = args.print_html.read_text(encoding="utf-8", errors="replace")
    page_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    for pattern in (r"contributed to the Public Domain", r"waived of all copyright and related or neighboring rights"):
        if not re.search(pattern, page_text, flags=re.IGNORECASE):
            fail(f"opl-csv print.html lacks the public-domain statement /{pattern}/")

    zip_bytes = args.zip.stat().st_size
    try:
        zf = zipfile.ZipFile(args.zip)
    except zipfile.BadZipFile as exc:
        fail(f"downloaded payload is not a zip archive: {exc}")
    with zf:
        bad = zf.testzip()
        if bad is not None:
            fail(f"zip member {bad!r} fails its CRC check")
        names = zf.namelist()
        csv_members = [n for n in names if n.endswith(".csv")]
        if len(csv_members) != 1:
            fail(f"expected exactly one CSV member, found {csv_members}")
        csv_member = csv_members[0]
        match = SNAPSHOT_MEMBER_RE.fullmatch(csv_member)
        if not match:
            fail(f"CSV member name {csv_member!r} does not look like openipf-YYYY-MM-DD/openipf-YYYY-MM-DD-<hash>.csv")
        snapshot = match.group("snapshot")
        license_members = [n for n in names if n.rsplit("/", 1)[-1] == "LICENSE.txt"]
        if len(license_members) != 1:
            fail(f"expected exactly one LICENSE.txt member, found {license_members}")
        license_text = re.sub(r"\s+", " ", zf.read(license_members[0]).decode("utf-8", errors="replace"))
        for pattern in LICENSE_PATTERNS:
            if not re.search(pattern, license_text, flags=re.IGNORECASE):
                fail(f"bundled LICENSE.txt lacks the public-domain waiver /{pattern}/")
        info = zf.getinfo(csv_member)
        with zf.open(csv_member) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
            header = next(csv.reader(text))
            if header != EXPECTED_HEADER:
                fail(f"CSV header changed upstream: {header}")
            # Sanity: read a few thousand rows to prove the body parses.
            reader = csv.reader(text)
            rows = 0
            for row in reader:
                if len(row) != len(EXPECTED_HEADER):
                    fail(f"CSV row {rows + 2} has {len(row)} fields, expected {len(EXPECTED_HEADER)}")
                rows += 1
                if rows >= 5000:
                    break
            if rows < 5000:
                fail(f"CSV body too short: {rows} rows")

    record = {
        "source_url": args.source_url,
        "zip_file": args.zip.name,
        "zip_bytes": zip_bytes,
        "zip_sha256": sha256_file(args.zip),
        "csv_member": csv_member,
        "csv_bytes": info.file_size,
        "csv_crc32": f"{info.CRC:08x}",
        "snapshot": snapshot,
        "license_member": license_members[0],
        "http_last_modified": args.http_last_modified,
        "http_etag": args.http_etag,
        "pinned_snapshot": args.expected_snapshot,
        "drift_allowed": bool(args.allow_drift),
    }
    pinned = (
        snapshot == args.expected_snapshot
        and zip_bytes == args.expected_zip_bytes
        and info.file_size == args.expected_csv_bytes
        and f"{info.CRC:08x}" == args.expected_csv_crc.lower()
    )
    record["matches_pin"] = pinned
    args.snapshot_json.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=2))
    if not pinned:
        msg = (
            "upstream snapshot drift: the weekly openipf-latest.zip now holds "
            f"{snapshot} (zip {zip_bytes} B, csv {info.file_size} B, crc {info.CRC:08x}); the recipe is pinned to "
            f"{args.expected_snapshot} (zip {args.expected_zip_bytes} B, csv {args.expected_csv_bytes} B, "
            f"crc {args.expected_csv_crc}). OpenPowerlifting publishes no dated archive, so re-pin the EXPECTED_* "
            "values in download.sh and the manifest counts after a rebuild, or rerun with OPENIPF_ALLOW_DRIFT=1."
        )
        if not args.allow_drift:
            fail(msg)
        print(f"WARNING: {msg}", file=sys.stderr)
    print(f"validation=ok snapshot={snapshot} matches_pin={pinned}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
