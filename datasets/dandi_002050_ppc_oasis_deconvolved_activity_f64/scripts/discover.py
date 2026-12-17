#!/usr/bin/env python3
"""Author-time discovery of the pins in sessions.tsv and chunks.tsv (not run by download/build).

Selection rule: every NWB asset of DANDI:002050 version 0.261105.1344 (39
sessions, 7 subjects), in asset-path order. For each asset it fetches the asset
JSON with curl, then walks the HDF5 metadata with ppc_deconv.read_layout over
64 KiB blocks fetched by curl range GET into CACHE_DIR, and records the blocks
used, the NWB identifier, the Deconvolved shape and chunk-tree facts, the suite2p
ROI ids of the first K columns, and the address/size of every row chunk of
column block 0 (columns 0-63).

usage: discover.py CACHE_DIR RECIPE_DIR
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import ppc_deconv as P  # noqa: E402

API = f"https://api.dandiarchive.org/api/dandisets/{P.DANDISET}/versions/{P.VERSION}"
PATH_RE = re.compile(r"^sub-([A-Za-z0-9-]+)/sub-\1_ses-([0-9]{8})_behavior\+ophys\.nwb$")


def curl_json(url: str, out: Path) -> dict:
    if not out.is_file():
        subprocess.run(["curl", "-sfL", "--max-time", "120", "-o", str(out), url], check=True)
    return json.loads(out.read_text())


def main() -> int:
    cache, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    listing = curl_json(f"{API}/assets/?page_size=1000&order=path", cache / "assets_listing.json")
    if listing["count"] != P.EXPECTED_ASSET_COUNT or listing.get("next"):
        raise SystemExit(f"unexpected listing count {listing['count']}")
    sessions, chunk_rows = [], []
    for order, row in enumerate(sorted(listing["results"], key=lambda r: r["path"]), 1):
        match = PATH_RE.match(row["path"])
        if not match:
            raise SystemExit(f"unexpected asset path {row['path']}")
        aid, size = row["asset_id"], int(row["size"])
        asset = curl_json(f"{API}/assets/{aid}/", cache / f"asset_{aid}.json")
        blob = [u for u in asset["contentUrl"] if u.startswith("https://dandiarchive.s3.amazonaws.com/blobs/")][0]
        store = H.BlockStore(cache / aid, size)
        for _ in range(500):
            try:
                layout = P.read_layout(H.H5File(store, size))
                break
            except H.MissingBlock as exc:
                start, end = store.block_span(exc.index)
                store.directory.mkdir(parents=True, exist_ok=True)
                subprocess.run(["curl", "-sfL", "--max-time", "120", "-r", f"{start}-{end - 1}",
                                "-o", str(store.block_path(exc.index)), blob], check=True)
        else:
            raise SystemExit(f"{aid}: walk did not converge")
        sessions.append([order, match.group(1), match.group(2), aid, row["path"], blob, size,
                         asset["digest"]["dandi:dandi-etag"], asset["digest"]["dandi:sha2-256"],
                         layout["identifier"], layout["frames"], layout["cells"], layout["rois"],
                         layout["chunk_btree"], layout["chunk_count"],
                         ",".join(str(i) for i in layout["selected_roi_ids"]),
                         ",".join(str(b) for b in sorted(store.used))])
        for r0, address, stored in layout["col0"]:
            chunk_rows.append([aid, r0, address, stored])
        col0_bytes = sum(c[2] for c in layout["col0"])
        print(f"{order:2d} {row['path']} frames={layout['frames']} cells={layout['cells']} rois={layout['rois']} "
              f"chunks={layout['chunk_count']} col0={len(layout['col0'])}/{col0_bytes}B blocks={len(store.used)}",
              flush=True)
    P.write_tsv(recipe / "sessions.tsv", P.SESSION_HEADER, sessions)
    P.write_tsv(recipe / "chunks.tsv", P.CHUNK_HEADER, chunk_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
