#!/usr/bin/env python3
"""Recursively crawl the NCNR DCS JSON-LD directory listings (author-time).

Network I/O is delegated to curl (one small GET per directory listing,
`<dir>/?format=jsonld`). Each listing is cached as a JSON file under the
output directory, named after its path with '/' replaced by '__'. Re-runs
reuse cached listings.

Output: <out>/files.tsv with every `*.dcs.gz` run file found, with listed
contentSize, server sha256, dateModified and contentUrl.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://www.ncnr.nist.gov/pub/ncnrdata/dcs/"
UA = "openzl-public-datasets-ncnr-dcs-discover/1.0"
WORKERS = 4


def fetch(rel: str, out_dir: Path) -> dict:
    name = ("root" if rel == "" else rel.rstrip("/").replace("/", "__")) + ".json"
    path = out_dir / name
    if not path.exists() or path.stat().st_size == 0:
        url = BASE + rel + "?format=jsonld"
        part = path.with_suffix(".part")
        for attempt in range(5):
            rc = subprocess.run(
                ["curl", "--fail", "--silent", "--show-error", "--location", "--globoff",
                 "--max-time", "120", "--user-agent", UA, "--output", str(part), url],
                check=False,
            ).returncode
            if rc == 0:
                break
            time.sleep(3 * (attempt + 1))
        else:
            raise SystemExit(f"listing fetch failed: {url}")
        part.rename(path)
        time.sleep(0.2)
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    frontier = [""]
    n_dirs = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        while frontier:
            docs = list(pool.map(lambda r: (r, fetch(r, out_dir)), frontier))
            frontier = []
            for rel, doc in docs:
                n_dirs += 1
                for part in doc.get("hasPart", []) or []:
                    sub = str(part["name"])
                    if "/" in sub or sub in (".", ".."):
                        raise SystemExit(f"odd subdirectory name {sub!r} in {rel!r}")
                    frontier.append(rel + sub + "/")
                for item in doc.get("distribution", []) or []:
                    nm = str(item.get("name", ""))
                    if nm.lower().endswith(".dcs.gz"):
                        files.append((rel + nm, int(item.get("contentSize") or -1),
                                      str(item.get("sha256") or "").lower(),
                                      str(item.get("dateModified", "")),
                                      str(item.get("contentUrl", ""))))
            print(f"dirs={n_dirs} next_level={len(frontier)} dcs_so_far={len(files)}", flush=True)
    files.sort()
    with (out_dir / "files.tsv").open("w", encoding="utf-8") as handle:
        handle.write("path\tsize_bytes\tsha256\tdate_modified\turl\n")
        for row in files:
            handle.write("\t".join(str(v) for v in row) + "\n")
    print(f"crawl done dirs={n_dirs} dcs_files={len(files)} bytes={sum(r[1] for r in files)}")


if __name__ == "__main__":
    main()
