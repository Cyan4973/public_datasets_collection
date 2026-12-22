#!/usr/bin/env python3
"""Resolve the pinned resource list (resources.tsv) for the GDP hourly lat/lon recipe.

Input: a directory filled by discover.sh with
  - zmetadata.json                     consolidated zarr metadata
  - list_<var>.xml                     S3 ListObjectsV2 pages (lat, lon, rowsize,
                                       location_type, id, end_date, root)
  - <var>_0.bin                        the single chunk of rowsize, location_type,
                                       id and end_date
Output: resources.tsv (path, size_bytes, md5, kind) on stdout.

Selection (documented in README.md / manifest.toml):
  location_type == 1 (GPS, per the array's own `comments` attribute "0 (Argos), 1 (GPS)"),
  rowsize >= MIN_POINTS, end_date finite and < END_BEFORE (2020-01-01T00:00:00Z).
Every lat/lon chunk that overlaps any selected trajectory is pinned.
"""
from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdp_zarr as gz  # noqa: E402
import selection  # noqa: E402

ZARR_PREFIX = "latest/gdp-v2.01.1.zarr/"


def listing(path: Path) -> dict[str, tuple[int, str]]:
    text = path.read_text()
    if "<IsTruncated>false</IsTruncated>" not in text:
        raise SystemExit(f"{path}: listing truncated or malformed")
    out = {}
    for key, etag, size in re.findall(r"<Key>(.*?)</Key>.*?<ETag>(.*?)</ETag><Size>(\d+)</Size>", text, re.S):
        etag = etag.replace("&quot;", "").replace('"', "")
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"{key}: ETag {etag!r} is not a single-part MD5")
        out[key[len(ZARR_PREFIX):]] = (int(size), etag)
    return out


def main() -> None:
    d = Path(sys.argv[1])
    meta = json.loads((d / "zmetadata.json").read_text())["metadata"]
    objs: dict[str, tuple[int, str]] = {}
    for f in sorted(d.glob("list_*.xml")):
        objs.update(listing(f))
    arrays = {}
    for var in selection.TRAJ_VARS:
        dtype, itemsize, fmt = selection.TRAJ_VARS[var]
        n, chunk = gz.check_zarray(meta[f"{var}/.zarray"], dtype)
        if n != selection.N_TRAJ or chunk != selection.N_TRAJ:
            raise SystemExit(f"{var}: unexpected shape/chunks {n}/{chunk}")
        raw, _ = gz.decode_chunk((d / f"{var}_0.bin").read_bytes(), itemsize, n)
        arrays[var] = struct.unpack(f"<{n}{fmt}", raw)
    for var in selection.OBS_VARS:
        n, chunk = gz.check_zarray(meta[f"{var}/.zarray"], "<f8")
        if n != selection.N_OBS or chunk != selection.CHUNK:
            raise SystemExit(f"{var}: unexpected shape/chunks {n}/{chunk}")
    sel = selection.select(arrays, meta)
    chunks = sorted({c for t in sel["kept"] for c in range(t["start"] // selection.CHUNK,
                                                        (t["start"] + t["count"] - 1) // selection.CHUNK + 1)})
    print("path\tsize_bytes\tmd5\tkind")
    rows = [(".zmetadata", "metadata")] + [(f"{v}/0", "traj_array") for v in selection.TRAJ_VARS]
    rows += [(f"{v}/{c}", "obs_chunk") for v in selection.OBS_VARS for c in chunks]
    total = 0
    for path, kind in rows:
        size, md5 = objs[path]
        total += size
        print(f"{path}\t{size}\t{md5}\t{kind}")
    print(f"# kept={len(sel['kept'])} values={sum(t['count'] for t in sel['kept'])} chunks={len(chunks)} "
          f"[{chunks[0]}..{chunks[-1]}] bytes={total}", file=sys.stderr)


if __name__ == "__main__":
    main()
