#!/usr/bin/env python3
"""Author-time discovery of the pins in files.tsv and chunks.tsv (not run by download/build).

Selection rule (content-blind, deterministic): list every asset of DANDI:001337
version 0.250814.1917 (223 NWB files, one per imaging plane of one fish), sort
by asset path, and take the N_SELECT = 20 files at sorted positions
(2*i + 1) * 223 // 40 for i = 0..19 (the midpoints of 20 equal strata). Assert
that the selection covers all 13 fish. Every selected file must pass every
structural pin of zf2p.read_layout; a file that does not is a fatal error
(no silent replacement).

For each selected asset it fetches the asset JSON with curl, walks the HDF5
metadata over 64 KiB blocks fetched by curl range GET into CACHE_DIR, and
records the blocks used, NWB identifier, series name, subject id, genotype,
indicator, chunk B-tree address and the address/size of each of the 256
time-row-0 chunks. As a sanity probe it inflates one tile (t0 = 0, y0 = x0 =
256) and prints its value range. It also cross-checks the chunk addresses of
the first selected file against its LINDI index when CHECK_LINDI=1.

usage: discover.py CACHE_DIR RECIPE_DIR
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import zf2p as Z  # noqa: E402

API = f"https://api.dandiarchive.org/api/dandisets/{Z.DANDISET}/versions/{Z.VERSION}"
N_SELECT = 20
EXPECTED_FISH = 13
PATH_RE = re.compile(
    r"^sub-(?P<date>\d{6})-(?P<fish>Fish\d+)-(?P<line>GCaMP|GCaMP-vglut)-HB-(?P<dpf>\d)dpf-FlowExperiment-"
    r"warner-temp-stim(?:-trial\d)?-Z-(?P<z>\d+)-0/[^/]+_ophys\.nwb$")


def curl(args: list[str]) -> None:
    subprocess.run(["curl", "-sfL", "--retry", "5", "--max-time", "300", *args], check=True)


def curl_json(url: str, out: Path) -> dict:
    if not out.is_file():
        curl(["-o", str(out), url])
    return json.loads(out.read_text())


def listing(cache: Path) -> list[dict]:
    rows, page = [], 1
    while True:
        data = curl_json(f"{API}/assets/?page_size=1000&order=path&page={page}", cache / f"assets_p{page}.json")
        rows += data["results"]
        if not data.get("next"):
            break
        page += 1
    if len(rows) != Z.EXPECTED_ASSET_COUNT:
        raise SystemExit(f"listing has {len(rows)} assets")
    return rows


def select(rows: list[dict]) -> list[dict]:
    rows = sorted(rows, key=lambda r: r["path"])
    n = len(rows)
    picked = [rows[(2 * i + 1) * n // (2 * N_SELECT)] for i in range(N_SELECT)]
    all_fish = set()
    for r in rows:
        m = re.search(r"-(Fish\d+)-", r["path"])
        if not m:
            raise SystemExit(f"no fish id in {r['path']}")
        all_fish.add(m.group(1))
    got = {re.search(r"-(Fish\d+)-", r["path"]).group(1) for r in picked}
    if len(all_fish) != EXPECTED_FISH or got != all_fish:
        raise SystemExit(f"selection covers {sorted(got)} of {sorted(all_fish)}")
    return picked


def walk(cache: Path, aid: str, size: int, blob: str) -> tuple[dict, H.BlockStore]:
    store = H.BlockStore(cache / aid, size)
    for _ in range(500):
        try:
            return Z.read_layout(H.H5File(store, size)), store
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            store.directory.mkdir(parents=True, exist_ok=True)
            curl(["-r", f"{start}-{end - 1}", "-o", str(store.block_path(exc.index)), blob])
    raise SystemExit(f"{aid}: walk did not converge")


def lindi_check(cache: Path, aid: str, series: str, prefix: list[tuple[int, int, int, int, int]]) -> None:
    url = f"https://lindi.neurosift.org/dandi/dandisets/{Z.DANDISET}/assets/{aid}/nwb.lindi.json"
    refs = curl_json(url, cache / f"lindi_{aid}.json")["refs"]
    bad = 0
    for t0, y0, x0, address, stored in prefix:
        key = f"acquisition/{series}/data/{t0 // Z.CHUNK_T}.{y0 // Z.TILE}.{x0 // Z.TILE}"
        ref = refs.get(key)
        if not ref or ref[1] != address or ref[2] != stored:
            bad += 1
    print(f"lindi cross-check {aid}: {len(prefix) - bad}/{len(prefix)} chunk refs agree", flush=True)
    if bad:
        raise SystemExit("LINDI disagrees with the HDF5 B-tree walk")


def main() -> int:
    cache, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    picked = select(listing(cache))
    files, chunk_rows = [], []
    for order, row in enumerate(picked, 1):
        match = PATH_RE.match(row["path"])
        if not match:
            raise SystemExit(f"unexpected path {row['path']}")
        aid, size = row["asset_id"], int(row["size"])
        asset = curl_json(f"{API}/assets/{aid}/", cache / f"asset_{aid}.json")
        blob = [u for u in asset["contentUrl"] if u.startswith("https://dandiarchive.s3.amazonaws.com/blobs/")][0]
        layout, store = walk(cache, aid, size, blob)
        fish = f"{match.group('date')}-{match.group('fish')}"
        files.append([order, fish, int(match.group("z")), aid, row["path"], blob, size,
                      asset["digest"]["dandi:dandi-etag"], asset["digest"]["dandi:sha2-256"],
                      layout["series_name"], layout["identifier"], layout["subject_id"], layout["genotype"],
                      layout["indicator"], layout["frames"], layout["chunk_btree"],
                      ",".join(str(b) for b in sorted(store.used))])
        for t0, y0, x0, address, stored in layout["prefix"]:
            chunk_rows.append([aid, t0, y0, x0, address, stored])
        if order == 1 and os.environ.get("CHECK_LINDI") == "1":
            lindi_check(cache, aid, layout["series_name"], layout["prefix"])
        centre = [r for r in layout["prefix"] if r[:3] == (0, 256, 256)][0]
        probe = cache / aid / "centre_tile.zlib"
        if not probe.is_file():
            curl(["-r", f"{centre[3]}-{centre[3] + centre[4] - 1}", "-o", str(probe), blob])
        tile = H.inflate_exact(probe.read_bytes(), Z.tile_bytes())
        hist = Z.histogram(tile)
        nz = [v for v in range(256) if hist[v]]
        spans = Z.coalesce([{"address": a, "stored_bytes": s} for _, _, _, a, s in layout["prefix"]])
        print(f"{order:2d} {fish:14s} Z{int(match.group('z')):02d} {layout['indicator']:12s} "
              f"chunks={len(layout['prefix'])}/{sum(r[4] for r in layout['prefix'])}B "
              f"spans={len(spans)}/{sum(e - s + 1 for s, e in spans)}B blocks={len(store.used)} "
              f"centre: zero={hist[0] / len(tile):.3f} max={nz[-1]} distinct={len(nz)}", flush=True)
    Z.write_tsv(recipe / "files.tsv", Z.FILE_HEADER, files)
    Z.write_tsv(recipe / "chunks.tsv", Z.CHUNK_HEADER, chunk_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
