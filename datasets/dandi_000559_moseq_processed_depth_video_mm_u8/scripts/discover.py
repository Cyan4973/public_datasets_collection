#!/usr/bin/env python3
"""Author-time discovery of the pins in sessions.tsv and chunks.tsv (not run by download/build).

Selection rule (content-blind, deterministic), over the NWB assets of DANDI:000559
version 0.261113.1911 whose file suffix starts with ``behavior`` (behaviour
sessions; the 8 ophys-only / keypoint image+ophys files are not candidates):

  * each subject is assigned to an experiment family read from the session name
    (``ses-<family>-<uuid>``): velocity-modulation, reinforcement-photometry,
    reinforcement, photometry;
  * velocity-modulation: every subject that has such sessions (9);
    reinforcement-photometry: every subject (8);
    reinforcement: the subjects not already used for velocity-modulation (28),
    sorted by id, every third one (ranks 0, 3, ..., 27 -> 10);
    photometry: all 18 subjects sorted by id, every second one (ranks 0, 2,
    ..., 16 -> 9);
  * per chosen subject: its sessions of that family in asset-path order (the
    path embeds the session UUID); the first one whose HDF5 layout passes every
    structural pin of moseq_depth.read_layout (extraction parameters, dtype,
    shape, chunking, deflate) is kept, the others are logged as skipped.

For each kept asset it fetches the asset JSON with curl, walks the HDF5 metadata
over 64 KiB blocks fetched by curl range GET into CACHE_DIR, and records the
blocks used, NWB identifier, frame count, chunk_t, distant_depth, chunk B-tree
address and the address/size of every chunk whose time range intersects
frames 0-2999 (256 chunks when chunk_t >= 3000). As a sanity probe it also
inflates the centre tile (t0 = 0, y0 = x0 = 40) and prints its value range.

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
import moseq_depth as M  # noqa: E402

API = f"https://api.dandiarchive.org/api/dandisets/{M.DANDISET}/versions/{M.VERSION}"
PATH_RE = re.compile(
    r"^sub-(?P<subject>[A-Za-z0-9-]+)/sub-(?P=subject)_ses-"
    r"(?P<family>reinforcement-photometry|reinforcement|photometry|velocity-modulation)-"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_(?P<suffix>[a-z+]+)\.nwb$")
FAMILY_ORDER = ["velocity-modulation", "reinforcement-photometry", "reinforcement", "photometry"]
STRIDE = {"reinforcement": 3, "photometry": 2}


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
    if len(rows) != M.EXPECTED_ASSET_COUNT:
        raise SystemExit(f"listing has {len(rows)} assets")
    return rows


def walk(cache: Path, aid: str, size: int, blob: str) -> tuple[dict, H.BlockStore]:
    store = H.BlockStore(cache / aid, size)
    for _ in range(500):
        try:
            return M.read_layout(H.H5File(store, size)), store
        except H.MissingBlock as exc:
            start, end = store.block_span(exc.index)
            store.directory.mkdir(parents=True, exist_ok=True)
            curl(["-r", f"{start}-{end - 1}", "-o", str(store.block_path(exc.index)), blob])
    raise SystemExit(f"{aid}: walk did not converge")


def main() -> int:
    cache, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    by_family: dict[str, dict[str, list[dict]]] = {f: {} for f in FAMILY_ORDER}
    for row in sorted(listing(cache), key=lambda r: r["path"]):
        match = PATH_RE.match(row["path"])
        if not match or not match.group("suffix").startswith("behavior"):
            continue
        by_family[match.group("family")].setdefault(match.group("subject"), []).append(row)
    vm = sorted(by_family["velocity-modulation"])
    chosen = [("velocity-modulation", s) for s in vm]
    chosen += [("reinforcement-photometry", s) for s in sorted(by_family["reinforcement-photometry"])]
    rein = sorted(s for s in by_family["reinforcement"] if s not in vm)
    chosen += [("reinforcement", s) for s in rein[::STRIDE["reinforcement"]]]
    chosen += [("photometry", s) for s in sorted(by_family["photometry"])[::STRIDE["photometry"]]]
    print(f"subjects: vm={len(vm)} rp={len(by_family['reinforcement-photometry'])} "
          f"reinforcement={len(rein)} photometry={len(by_family['photometry'])} chosen={len(chosen)}", flush=True)
    sessions, chunk_rows = [], []
    for order, (family, subject) in enumerate(chosen, 1):
        for row in by_family[family][subject]:
            aid, size = row["asset_id"], int(row["size"])
            asset = curl_json(f"{API}/assets/{aid}/", cache / f"asset_{aid}.json")
            blob = [u for u in asset["contentUrl"] if u.startswith("https://dandiarchive.s3.amazonaws.com/blobs/")][0]
            try:
                layout, store = walk(cache, aid, size, blob)
            except ValueError as exc:
                print(f"skip {row['path']}: {exc}", flush=True)
                continue
            break
        else:
            print(f"no usable session for {family} {subject}", flush=True)
            continue
        sessions.append([order, family, subject, aid, row["path"], blob, size,
                         asset["digest"]["dandi:dandi-etag"], asset["digest"]["dandi:sha2-256"],
                         layout["identifier"], layout["frames"], layout["chunk_t"], layout["distant_depth"],
                         layout["chunk_btree"],
                         ",".join(str(b) for b in sorted(store.used))])
        for t0, y0, x0, address, stored in layout["prefix"]:
            chunk_rows.append([aid, t0, y0, x0, address, stored])
        centre = [r for r in layout["prefix"] if r[:3] == (0, 40, 40)][0]
        probe = cache / aid / "centre_tile.zlib"
        if not probe.is_file():
            curl(["-r", f"{centre[3]}-{centre[3] + centre[4] - 1}", "-o", str(probe), blob])
        tile = H.inflate_exact(probe.read_bytes(), layout["chunk_t"] * M.TILE * M.TILE)
        hist = M.histogram(tile)
        nz = [v for v in range(256) if hist[v]]
        spans = M.coalesce([{"address": a, "stored_bytes": s} for _, _, _, a, s in layout["prefix"]])
        print(f"{order:2d} {family:24s} {subject:22s} frames={layout['frames']} chunk_t={layout['chunk_t']} "
              f"dd={layout['distant_depth']} chunks={len(layout['prefix'])}/{sum(r[4] for r in layout['prefix'])}B spans={len(spans)}/{sum(e - s + 1 for s, e in spans)}B "
              f"blocks={len(store.used)} centre: zero={hist[0] / len(tile):.3f} max={nz[-1]} "
              f"distinct={len(nz)} mode={max(range(1, 256), key=lambda v: hist[v])}", flush=True)
    M.write_tsv(recipe / "sessions.tsv", M.SESSION_HEADER, sessions)
    M.write_tsv(recipe / "chunks.tsv", M.CHUNK_HEADER, chunk_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
