#!/usr/bin/env python3
"""Author-time discovery of the pins in sessions.tsv and planes.tsv (not run by download/build).

Selection rule: in DANDI:001461 version 0.260918.1833, take the first
`*_ophys.nwb` asset (path order = chronological) of each subject, for the first
SUBJECTS subjects in subject-id order. For each selected asset it fetches the
asset JSON with curl, then walks the HDF5 metadata with texture_events.read_layout
over 64 KiB blocks fetched by curl range GET into CACHE_DIR, and records the
blocks used, the NWB identifier and every plane's event_timeseries/data layout.

usage: discover.py CACHE_DIR RECIPE_DIR [SUBJECTS]
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402
import texture_events as T  # noqa: E402

API = f"https://api.dandiarchive.org/api/dandisets/{T.DANDISET}/versions/{T.VERSION}"


def curl_json(url: str, out: Path) -> dict:
    subprocess.run(["curl", "-sfL", "--max-time", "120", "-o", str(out), url], check=True)
    return json.loads(out.read_text())


def main() -> int:
    cache, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    n_subjects = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    cache.mkdir(parents=True, exist_ok=True)
    listing = curl_json(f"{API}/assets/?page_size=1000&order=path", cache / "assets_listing.json")
    first: dict[str, dict] = {}
    for row in sorted(listing["results"], key=lambda r: r["path"]):
        if row["path"].endswith("_ophys.nwb"):
            first.setdefault(row["path"].split("/")[0], row)
    chosen = [first[sub] for sub in sorted(first)[:n_subjects]]
    sessions, planes = [], []
    for order, row in enumerate(chosen, 1):
        aid, size = row["asset_id"], int(row["size"])
        asset = curl_json(f"{API}/assets/{aid}/", cache / f"asset_{aid}.json")
        blob = [u for u in asset["contentUrl"] if u.startswith("https://dandiarchive.s3.amazonaws.com/blobs/")][0]
        store = H.BlockStore(cache / aid, size)
        for _ in range(500):
            try:
                layout = T.read_layout(H.H5File(store, size))
                break
            except H.MissingBlock as exc:
                start, end = store.block_span(exc.index)
                store.directory.mkdir(parents=True, exist_ok=True)
                subprocess.run(["curl", "-sfL", "--max-time", "120", "-r", f"{start}-{end - 1}",
                                "-o", str(store.block_path(exc.index)), blob], check=True)
        else:
            raise SystemExit(f"{aid}: walk did not converge")
        subject = row["path"].split("/")[0].removeprefix("sub-")
        pl = layout["planes"]
        frames = next(iter(pl.values()))["frames"]
        sessions.append([order, subject, aid, row["path"], blob, size, asset["digest"]["dandi:dandi-etag"],
                         asset["digest"]["dandi:sha2-256"], layout["identifier"], frames, len(pl),
                         sum(p["rois"] for p in pl.values()), sum(p["nbytes"] for p in pl.values()),
                         ",".join(str(b) for b in sorted(store.used))])
        for name, p in sorted(pl.items()):
            planes.append([aid, name, p["frames"], p["rois"], p["address"], p["nbytes"]])
        print(f"{subject} {aid} planes={len(pl)} frames={frames} rois={sessions[-1][11]} bytes={sessions[-1][12]}")
    T.write_tsv(recipe / "sessions.tsv",
                ["order", "subject_id", "asset_id", "path", "blob_url", "size_bytes", "dandi_etag", "dandi_sha256",
                 "nwb_identifier", "frames", "planes", "rois", "event_bytes", "meta_blocks"], sessions)
    T.write_tsv(recipe / "planes.tsv",
                ["asset_id", "plane", "frames", "rois", "data_address", "data_bytes"], planes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
