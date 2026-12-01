#!/usr/bin/env python3
"""Pin a deterministic, spread-out selection of NG7 SANS VAX raw files.

Input: the JSON-LD directory listings saved by discover.sh
(`<cycle>.json`, `<cycle>__<experiment>__data.json`).
Output: sources.tsv with one pinned file per row.

Selection rule (fixed, documented in README/manifest):
  * cycles 200901..201512 only (VAX era of the NG7 30-m SANS);
  * files in `<cycle>/<experiment>/data/` whose name contains `.SA2_`
    (NG7 raw 2-D SANS file), whose listed contentSize is exactly 33316 bytes
    and which carry a server-side sha256 (files without one are skipped);
  * per experiment, sort eligible names (byte order) and take up to
    PER_EXPERIMENT evenly spaced files: index floor((i + 0.5) * n / K).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PER_EXPERIMENT = 20
FILE_BYTES = 33316
NAME_RE = re.compile(r"^[A-Za-z0-9_]+\.SA2_[A-Za-z0-9_]+$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
BASE = "https://www.ncnr.nist.gov/pub/ncnrdata/ng7sans/"


def main() -> None:
    listings = Path(sys.argv[1])
    out = Path(sys.argv[2])
    rows = []
    seen_sha = set()
    per_cycle = {}
    exp_count = 0
    for path in sorted(listings.glob("*__*__data.json")):
        cycle, experiment, _ = path.name.split("__")
        if not (cycle.isdigit() and "200901" <= cycle <= "201512"):
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        eligible = []
        for item in doc.get("distribution", []) or []:
            name = str(item.get("name", ""))
            sha = str(item.get("sha256") or "").lower()
            url = str(item.get("contentUrl", ""))
            if not NAME_RE.match(name) or int(item.get("contentSize") or -1) != FILE_BYTES:
                continue
            if not SHA_RE.match(sha):
                continue
            if url != f"{BASE}{cycle}/{experiment}/data/{name}":
                raise SystemExit(f"unexpected contentUrl {url!r}")
            eligible.append((name, sha, str(item.get("dateModified", "")), url))
        eligible.sort()
        n = len(eligible)
        if n == 0:
            continue
        exp_count += 1
        k = min(PER_EXPERIMENT, n)
        for i in range(k):
            name, sha, mtime, url = eligible[((2 * i + 1) * n) // (2 * k)]
            if sha in seen_sha:
                continue
            seen_sha.add(sha)
            rows.append((cycle, experiment, name, FILE_BYTES, sha, mtime, url))
            per_cycle[cycle] = per_cycle.get(cycle, 0) + 1
    with out.open("w", encoding="utf-8") as handle:
        handle.write("cycle\texperiment\tfilename\tsize_bytes\tsha256\tdate_modified\turl\n")
        for row in rows:
            handle.write("\t".join(str(v) for v in row) + "\n")
    print(
        f"selected files={len(rows)} experiments={exp_count} cycles={len(per_cycle)} "
        f"bytes={len(rows) * FILE_BYTES}"
    )
    for cycle in sorted(per_cycle):
        print(f"  cycle={cycle} files={per_cycle[cycle]}")


if __name__ == "__main__":
    main()
