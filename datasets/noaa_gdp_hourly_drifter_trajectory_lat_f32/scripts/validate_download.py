#!/usr/bin/env python3
"""Semantic validation of the downloaded GDP zarr objects.

usage: validate_download.py <resources.tsv> <download_dir>

- every pinned object exists with the pinned size and MD5 (S3 single-part ETag);
- .zmetadata parses, the lat/lon/rowsize/location_type/id/end_date .zarray
  contracts and the attributes the selection depends on are unchanged;
- the per-trajectory arrays decode and the metadata selection still yields the
  pinned chunk set exactly;
- every lat/lon chunk is a well-formed c-blosc v1 LZ4 frame that decodes to
  385,186 float64 values (header nbytes/typesize checked, blocks tile the
  frame), with lat in [-90, 90] and lon in [-180, 360] or NaN.
Writes <download_dir>/validated.json on success.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdp_zarr as gz  # noqa: E402
import selection as S  # noqa: E402


def main() -> None:
    rows = [r for r in csv.DictReader((l for l in open(sys.argv[1]) if not l.startswith("#")), delimiter="\t")]
    ddir = Path(sys.argv[2])
    zdir = ddir / "zarr"
    total = 0
    for r in rows:
        p = zdir / r["path"]
        if not p.is_file():
            raise SystemExit(f"FATAL: missing {p}")
        data = p.read_bytes()
        if len(data) != int(r["size_bytes"]):
            raise SystemExit(f"FATAL: {r['path']} size {len(data)} != {r['size_bytes']}")
        if hashlib.md5(data).hexdigest() != r["md5"]:
            raise SystemExit(f"FATAL: {r['path']} md5 mismatch")
        total += len(data)
    meta = json.loads((zdir / ".zmetadata").read_text())["metadata"]
    arrays = {}
    for var, (dtype, itemsize, fmt) in S.TRAJ_VARS.items():
        n, chunk = gz.check_zarray(meta[f"{var}/.zarray"], dtype)
        if (n, chunk) != (S.N_TRAJ, S.N_TRAJ):
            raise SystemExit(f"FATAL: {var} shape/chunks {n}/{chunk}")
        raw, _ = gz.decode_chunk((zdir / var / "0").read_bytes(), itemsize, n)
        arrays[var] = struct.unpack(f"<{n}{fmt}", raw)
    for var in S.OBS_VARS:
        n, chunk = gz.check_zarray(meta[f"{var}/.zarray"], "<f8")
        if (n, chunk) != (S.N_OBS, S.CHUNK) or meta[f"{var}/.zarray"].get("fill_value") != "NaN":
            raise SystemExit(f"FATAL: {var} .zarray changed")
    sel = S.select(arrays, meta)
    need = sorted({c for t in sel["kept"] for c in range(t["start"] // S.CHUNK, (t["start"] + t["count"] - 1) // S.CHUNK + 1)})
    pinned = {var: sorted(int(r["path"].split("/")[1]) for r in rows if r["kind"] == "obs_chunk" and r["path"].startswith(var + "/"))
              for var in S.OBS_VARS}
    for var in S.OBS_VARS:
        if pinned[var] != need:
            raise SystemExit(f"FATAL: pinned {var} chunks differ from the selection's chunk set")
    shapes = collections.Counter()
    for var in S.OBS_VARS:
        lo, hi = (-90.0, 90.0) if var == "lat" else (-180.0, 360.0)
        for c in need:
            frame = (zdir / var / str(c)).read_bytes()
            raw, info = gz.decode_chunk(frame, 8, S.CHUNK)
            shapes[(var, info["blocksize"], info["nblocks"], info["split_blocks"], info["memcpyed"])] += 1
            vals = struct.unpack(f"<{S.CHUNK}d", raw)
            for v in vals:
                if v == v and not (lo <= v <= hi):
                    raise SystemExit(f"FATAL: {var}/{c} value {v} out of range")
    out = {"objects": len(rows), "bytes": total, "selected_trajectories": len(sel["kept"]),
           "selection_counts": sel["counts"], "chunks_per_var": len(need),
           "frame_shapes": {"|".join(map(str, k)): v for k, v in sorted(shapes.items())}}
    (ddir / "validated.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
