#!/usr/bin/env python3
"""Author-time selection probe for recordings.tsv (not run by download/build/verify).

Documents how the 13 pinned recordings were chosen. Network access goes through
curl subprocesses; everything is cached under WORK_DIR. Usage:

  python3 -I probe_selection.py WORK_DIR > recordings.tsv

Inputs fetched (small): the DANDI asset listing with per-asset metadata, the
Neurosift LINDI reference index of each examined asset (a third-party index of
the HDF5 layout, used here only to find candidates; download.sh never uses it
and re-derives every layout pin with the recipe's own HDF5 walk), and a
400,000-byte range of the first chunk of each candidate recording (lattice
check).

Deterministic rule:
  1. Sensor groups in descending cell-file count: jGCaMP8s (49), jGCaMP8m (47),
     jGCaMP8f (40), jGCaMP7f (23), XCaMPgf (11).
  2. Within a group, animals (ANM number) ascending. For each animal, the first
     cell file (cell number ascending) holding any 'loose seal recording for
     movie M' whose neurodata_type is CurrentClampSeries; within it, the
     CurrentClampSeries with the smallest M. Cells holding only
     VoltageClampSeries recordings are skipped.
  3. The candidate must show the pinned regime: unit 'volts', rate 50 kHz,
     gain 0.02, unfiltered 2,500,000-value chunks, and a first-chunk window
     whose nearest level gap is 3.28896e-5 V with no float32-exact value.
  4. Round-robin over the groups (one animal per group per round) until 13
     recordings: rounds 1-2 take 10 (2 per group), round 3 takes the third
     animal of jGCaMP8s, jGCaMP8m and jGCaMP8f. 13 whole recordings are about
     878 MB; a 14th (about 67 MB) would leave little headroom under the 1 GB
     cap, so the count is capped at 13 (the source has 30 animals).
"""

from __future__ import annotations

import base64
import collections
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

API = "https://api.dandiarchive.org/api/dandisets/000168/versions/draft/assets/?page_size=200&order=path&metadata=true"
LINDI = "https://lindi.neurosift.org/dandi/dandisets/000168/assets/{aid}/nwb.lindi.json"
S3 = "https://dandiarchive.s3.amazonaws.com/blobs/{a}/{b}/{blob}"
GROUP_ORDER = ("jGCaMP8s", "jGCaMP8m", "jGCaMP8f", "jGCaMP7f", "XCaMPgf")
TARGET = 13
PATH_RE = re.compile(r"([^/]+)/\1_ANM(\d{6})_cell(\d{2})\.nwb")
SERIES_RE = re.compile(r"acquisition/(loose seal recording for movie (\d+))/\.zattrs")


def curl(url: str, out: Path, rng: str | None = None) -> bytes:
    if not out.exists():
        cmd = ["curl", "-fsSL", "--retry", "3", "--max-time", "300", "-o", str(out)]
        if rng:
            cmd += ["-r", rng]
        subprocess.run(cmd + [url], check=True)
    return out.read_bytes()


def scalar_from_lindi(ref) -> float | None:
    # Small scalar chunks are inlined as base64 blosc frames whose last 8 bytes are the raw value.
    if isinstance(ref, str) and ref.startswith("base64:"):
        return struct.unpack("<d", base64.b64decode(ref[7:])[-8:])[0]
    return None


def candidate(work: Path, asset: dict) -> dict | None:
    aid = asset["asset_id"]
    refs = json.loads(curl(LINDI.format(aid=aid), work / f"lindi_{aid}.json"))["refs"]
    series = sorted(((int(m.group(2)), m.group(1)) for k in refs if (m := SERIES_RE.fullmatch(k))))
    for movie, name in series:
        if refs[f"acquisition/{name}/.zattrs"].get("neurodata_type") != "CurrentClampSeries":
            continue
        arr = refs[f"acquisition/{name}/data/.zarray"]
        unit = refs[f"acquisition/{name}/data/.zattrs"].get("unit")
        rate = refs[f"acquisition/{name}/starting_time/.zattrs"].get("rate")
        gain = scalar_from_lindi(refs.get(f"acquisition/{name}/gain/0"))
        if (arr["chunks"] != [2500000] or arr["filters"] or arr["compressor"] or arr["dtype"] != "<f8"
                or unit != "volts" or rate != 50000.0 or gain != 0.02):
            raise SystemExit(f"{asset['path']} {name}: unexpected regime {arr} {unit} {rate} {gain}")
        rows = arr["shape"][0]
        nchunks = -(-rows // 2500000)
        addresses = [refs[f"acquisition/{name}/data/{k}"][1] for k in range(nchunks)]
        blob = asset["blob"]
        raw = curl(S3.format(a=blob[:3], b=blob[3:6], blob=blob), work / f"win_{aid}_{movie}.bin",
                   f"{addresses[0]}-{addresses[0] + 399999}")
        vals = struct.unpack("<50000d", raw)
        levels = sorted(set(vals))
        gap = min(b - a for a, b in zip(levels, levels[1:]))
        f32 = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        if not 3.28890e-5 <= gap <= 3.28902e-5 or f32:
            raise SystemExit(f"{asset['path']} {name}: gap {gap} f32 {f32}")
        return {"movie": movie, "series": name, "rows": rows, "addresses": addresses}
    return None


def main() -> int:
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    assets = json.loads(curl(API, work / "assets_meta.json"))["results"]
    by_group: dict[str, dict[str, list]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for asset in assets:
        m = PATH_RE.fullmatch(asset["path"])
        if not m:
            raise SystemExit(f"unexpected asset path {asset['path']}")
        by_group[m.group(1)][m.group(2)].append((m.group(3), asset))
    counts = {g: sum(len(v) for v in by_group[g].values()) for g in by_group}
    if tuple(sorted(counts, key=lambda g: -counts[g])) != GROUP_ORDER:
        raise SystemExit(f"group order changed: {counts}")
    queues: dict[str, list] = {}
    for group in GROUP_ORDER:
        picks = []
        for animal in sorted(by_group[group]):
            for cell, asset in sorted(by_group[group][animal]):
                found = candidate(work, asset)
                if found:
                    picks.append((group, animal, cell, asset, found))
                    break
                print(f"skip {asset['path']}: no CurrentClampSeries", file=sys.stderr)
            if len(picks) == 3:
                break
        queues[group] = picks
    chosen = []
    for rnd in range(3):
        for group in GROUP_ORDER:
            if len(chosen) < TARGET and rnd < len(queues[group]):
                chosen.append(queues[group][rnd])
    cols = ["order", "group", "animal", "cell", "movie", "label", "path", "asset_id", "blob_id", "size_bytes",
            "dandi_etag", "sha256", "subject", "series", "rows", "chunk_addresses"]
    print("\t".join(cols))
    total = 0
    for order, (group, animal, cell, asset, found) in enumerate(chosen, 1):
        md = asset["metadata"]
        total += 8 * found["rows"]
        row = [order, group, animal, cell, found["movie"], f"{group}_ANM{animal}_cell{cell}_movie{found['movie']}",
               asset["path"], asset["asset_id"], asset["blob"], md["contentSize"], md["digest"]["dandi:dandi-etag"],
               md["digest"]["dandi:sha2-256"], md["wasAttributedTo"][0]["identifier"], found["series"],
               found["rows"], ",".join(map(str, found["addresses"]))]
        print("\t".join(map(str, row)))
    print(f"selected {len(chosen)} recordings, {total} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
