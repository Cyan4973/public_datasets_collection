#!/usr/bin/env python3
"""Validate downloaded Cremona allcurves tables against the pinned commit tree.

For every file listed in resources.tsv: exact byte size, git blob SHA-1 (as
recorded in the tree of commit 6fedd3ab), and every line must match
'N class num [a1,a2,a3,a4,a6] r t' with N inside the file's conductor range,
conductors non-decreasing, a1,a3 in {0,1} and a2 in {-1,0,1}. Writes per-file
SHA-256, row counts and conductor bounds to a JSON report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

LINE_RE = re.compile(
    rb"^([0-9]+) ([a-z]+) ([0-9]+) \[(-?[0-9]+),(-?[0-9]+),(-?[0-9]+),(-?[0-9]+),(-?[0-9]+)\] ([0-9]+) ([0-9]+)$"
)


def load_resources(path: Path) -> list[tuple[str, int, int, int, str, str]]:
    rows = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        name, n0, n1, size, blob, sha256 = line.split("\t")
        rows.append((name, int(n0), int(n1), int(size), blob, sha256))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    resources = load_resources(args.resources)
    if len(resources) != 50:
        raise SystemExit(f"expected 50 resources, got {len(resources)}")
    report = {"files": [], "total_rows": 0, "total_bytes": 0}
    for name, n0, n1, size, blob, pinned_sha256 in resources:
        data = (args.download_dir / name).read_bytes()
        if len(data) != size:
            raise SystemExit(f"{name}: size {len(data)} != pinned {size}")
        git_sha1 = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if git_sha1 != blob:
            raise SystemExit(f"{name}: git blob sha1 {git_sha1} != pinned {blob}")
        sha256 = hashlib.sha256(data).hexdigest()
        if sha256 != pinned_sha256:
            raise SystemExit(f"{name}: sha256 {sha256} != pinned {pinned_sha256}")
        if not data.endswith(b"\n"):
            raise SystemExit(f"{name}: missing trailing newline")
        rows = 0
        last_n = -1
        first_n = None
        for lineno, line in enumerate(data[:-1].split(b"\n"), 1):
            m = LINE_RE.match(line)
            if not m:
                raise SystemExit(f"{name}:{lineno}: malformed row {line[:120]!r}")
            n = int(m.group(1))
            if not (n0 <= n <= n1):
                raise SystemExit(f"{name}:{lineno}: conductor {n} outside [{n0},{n1}]")
            if n < last_n:
                raise SystemExit(f"{name}:{lineno}: conductor {n} decreases after {last_n}")
            a1, a2, a3 = int(m.group(4)), int(m.group(5)), int(m.group(6))
            if a1 not in (0, 1) or a3 not in (0, 1) or a2 not in (-1, 0, 1):
                raise SystemExit(f"{name}:{lineno}: non-reduced a1/a2/a3 {line[:120]!r}")
            if first_n is None:
                first_n = n
            last_n = n
            rows += 1
        if rows < 1000:
            raise SystemExit(f"{name}: only {rows} rows")
        report["files"].append(
            {
                "file": name,
                "size_bytes": size,
                "git_blob_sha1": blob,
                "sha256": hashlib.sha256(data).hexdigest(),
                "rows": rows,
                "first_conductor": first_n,
                "last_conductor": last_n,
            }
        )
        report["total_rows"] += rows
        report["total_bytes"] += size
        print(f"validated {name} rows={rows} conductors={first_n}..{last_n}")
    args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"validation_ok=1 files={len(resources)} rows={report['total_rows']} bytes={report['total_bytes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
