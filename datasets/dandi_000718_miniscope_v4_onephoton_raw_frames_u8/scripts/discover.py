#!/usr/bin/env python3
"""Author-time discovery of the pins in sessions.tsv and chunks.tsv (not run by download/build).

Selection rule (content-blind, deterministic): every NWB asset of DANDI:000718
version 0.261122.2159, in asset-path order, whose HDF5 layout passes every
structural pin of miniscope.read_layout (Miniscope V4 device attributes,
OnePhotonSeries attributes, u8 [T, 608, 608] data in deflate(4) chunks of
[27, 608, 608], complete chunk grid). The one NWB without an OnePhotonSeries
(sub-Ca-EEG2-1_ses-Week.nwb) fails the walk and is logged as skipped. The .wmv
behaviour videos are not candidates.

For each kept asset it fetches the asset JSON with curl, walks the HDF5 metadata
over 64 KiB blocks fetched by curl range GET (through the API download URL,
-L) into CACHE_DIR, and records the blocks used, NWB identifier, frame count,
led0, chunk B-tree address and the address/size of the block chunks
(chunk indices START_CHUNK .. START_CHUNK + BLOCK_CHUNKS - 1). As an
independent cross-check it fetches the third-party LINDI index of the asset
(lindi.neurosift.org) and requires its [offset, size] for every block chunk
and its chunk count to equal the B-tree walk. Compressed-chunk SHA-256 values
are left as '-' here (except where already known) and were filled in chunks.tsv
from the first driver download's inventory.tsv.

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
import miniscope as M  # noqa: E402

API = f"https://api.dandiarchive.org/api/dandisets/{M.DANDISET}/versions/{M.VERSION}"
LINDI = f"https://lindi.neurosift.org/dandi/dandisets/{M.DANDISET}/assets/{{aid}}/nwb.lindi.json"
PATH_RE = re.compile(r"^sub-(?P<subject>[A-Za-z0-9-]+)/sub-(?P=subject)_ses-(?P<session>[A-Za-z0-9]+)(_[a-z+]+)?\.nwb$")


def curl(args: list[str]) -> None:
    subprocess.run(["curl", "-sfL", "--retry", "5", "--max-time", "300", *args], check=True)


def curl_json(url: str, out: Path) -> dict:
    if not out.is_file():
        curl(["-o", str(out), url])
    return json.loads(out.read_text())


def walk(cache: Path, aid: str, size: int) -> tuple[dict, H.BlockStore]:
    store = H.BlockStore(cache / aid, size)
    url = M.API_DOWNLOAD.format(aid=aid)
    for _ in range(500):
        try:
            return M.read_layout(H.H5File(store, size)), store
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            store.directory.mkdir(parents=True, exist_ok=True)
            curl(["-r", f"{start}-{end - 1}", "-o", str(store.block_path(exc.index)), url])
    raise SystemExit(f"{aid}: walk did not converge")


def main() -> int:
    cache, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    listing = curl_json(f"{API}/assets/?page_size=100&order=path", cache / "assets.json")
    if listing["count"] != M.EXPECTED_ASSET_COUNT or listing.get("next"):
        raise SystemExit(f"listing has {listing['count']} assets")
    sessions, chunk_rows = [], []
    for row in sorted(listing["results"], key=lambda r: r["path"]):
        if not row["path"].endswith(".nwb"):
            continue
        match = PATH_RE.match(row["path"])
        if not match:
            raise SystemExit(f"unexpected NWB path {row['path']}")
        aid, size = row["asset_id"], int(row["size"])
        asset = curl_json(f"{API}/assets/{aid}/", cache / f"asset_{aid}.json")
        try:
            layout, store = walk(cache, aid, size)
        except ValueError as exc:
            print(f"skip {row['path']}: {exc}", flush=True)
            continue
        lindi = curl_json(LINDI.format(aid=aid), cache / f"lindi_{aid}.json")["refs"]
        zarray = lindi["acquisition/OnePhotonSeries/data/.zarray"]
        if isinstance(zarray, str):
            zarray = json.loads(zarray)
        if zarray["shape"] != [layout["frames"], M.SIDE, M.SIDE] or zarray["chunks"] != [M.CHUNK_FRAMES, M.SIDE, M.SIDE]:
            raise SystemExit(f"{aid}: LINDI .zarray disagrees: {zarray}")
        n_lindi = sum(1 for k in lindi if re.fullmatch(r"acquisition/OnePhotonSeries/data/\d+\.0\.0", k))
        if n_lindi != layout["grid_chunks"]:
            raise SystemExit(f"{aid}: LINDI lists {n_lindi} chunks, B-tree {layout['grid_chunks']}")
        for index, t0, address, stored in layout["block"]:
            ref = lindi[f"acquisition/OnePhotonSeries/data/{index}.0.0"]
            if [int(ref[1]), int(ref[2])] != [address, stored]:
                raise SystemExit(f"{aid}: chunk {index} LINDI {ref[1:]} != B-tree {[address, stored]}")
            chunk_rows.append([aid, index, t0, address, stored, M.UNPINNED])
        order = len(sessions) + 1
        sessions.append([order, match.group("subject"), match.group("session"), aid, row["path"], size,
                         asset["digest"]["dandi:dandi-etag"], asset["digest"]["dandi:sha2-256"],
                         layout["identifier"], layout["frames"], layout["led0"], layout["chunk_btree"],
                         ",".join(str(b) for b in sorted(store.used))])
        addrs = [a for _, _, a, _ in layout["block"]]
        contiguous = all(addrs[k] + layout["block"][k][3] == addrs[k + 1] for k in range(len(addrs) - 1))
        print(f"{order:2d} {row['path']:60s} frames={layout['frames']} led0={layout['led0']} "
              f"grid={layout['grid_chunks']} block_bytes={sum(r[3] for r in layout['block'])} "
              f"contiguous={contiguous} blocks={len(store.used)} lindi=ok", flush=True)
    M.write_tsv(recipe / "sessions.tsv", M.SESSION_HEADER, sessions)
    M.write_tsv(recipe / "chunks.tsv", M.CHUNK_HEADER, chunk_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
