#!/usr/bin/env python3
"""Metadata validation and deterministic region selection for download.sh.

Subcommands
  select CATALOG MANIFEST REGIONS OUT_TSV STRIDE EXPECTED_SELECTION_SHA256
      Validate the pinned catalog/manifest/regions index, sort every world
      region by numeric (x, z), take every STRIDE-th one starting at index 0,
      cross-check bytes/sha256 between manifest.json and regions.json, and
      write `path<TAB>bytes<TAB>sha256<TAB>chunks<TAB>bitmap_b64`.
  check-region FILE BYTES SHA256 BITMAP_B64
      Size + SHA-256 check, then a semantic check of the Anvil header: the set
      of present chunks must equal regions.json's chunk_bitmap, every location
      must lie inside the file, and every present chunk must declare
      compression type 2 (zlib). Types 1/3/4/127 are rejected.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import sys
from pathlib import Path

DATA_VERSION_WORLD = 4556
SOURCE_REVISION = "4a54a0f100baf891f7e258d67b0410fd196635a7"
REGION_FILES = 10083
MANIFEST_SHA256 = "487361a8a0a2ae94c9367174d325e1d342a9306684d316d5711d1ffac7caa301"
REGIONS_SHA256 = "d379659d98daf5785ab158c070975d5a6515b1a6f976c08d1d47d22d49d50aec"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(8 << 20):
            h.update(block)
    return h.hexdigest()


def cmd_select(catalog_p, manifest_p, regions_p, out_p, stride_s, expect_sel) -> None:
    catalog = json.loads(Path(catalog_p).read_text(encoding="utf-8"))
    manifest = json.loads(Path(manifest_p).read_text(encoding="utf-8"))
    regions_doc = json.loads(Path(regions_p).read_text(encoding="utf-8"))
    stride = int(stride_s)

    if catalog.get("publication_allowed") is not True:
        raise SystemExit("catalog.json publication_allowed is not true")
    world = catalog.get("world") or {}
    checks = {
        "world.data_version": (world.get("data_version"), DATA_VERSION_WORLD),
        "world.source_revision": (world.get("source_revision"), SOURCE_REVISION),
        "world.region_files": (world.get("region_files"), REGION_FILES),
        "world.minecraft_version": (world.get("minecraft_version"), "1.21.10"),
        "world.manifest.sha256": ((world.get("manifest") or {}).get("sha256"), MANIFEST_SHA256),
        "world.regions_index.sha256": ((world.get("regions_index") or {}).get("sha256"), REGIONS_SHA256),
        "manifest.source_revision": (manifest.get("source_revision"), SOURCE_REVISION),
        "manifest.data_version": (manifest.get("data_version"), DATA_VERSION_WORLD),
        "manifest.frame.dimension_height": ((manifest.get("frame") or {}).get("dimension_height"), 1024),
        "manifest.frame.dimension_min_y": ((manifest.get("frame") or {}).get("dimension_min_y"), -64),
        "manifest.frame.metres_per_block": (manifest.get("metres_per_block"), 1),
    }
    for key, (got, want) in checks.items():
        if got != want:
            raise SystemExit(f"pinned metadata mismatch {key}: {got!r} != {want!r}")
    licenses = {str(a.get("license")) for a in catalog.get("attribution", [])}
    if "ODbL-1.0" not in licenses:
        raise SystemExit("catalog attribution no longer lists ODbL-1.0")
    if sha256_file(Path(manifest_p)) != MANIFEST_SHA256 or sha256_file(Path(regions_p)) != REGIONS_SHA256:
        raise SystemExit("manifest.json / regions.json SHA-256 mismatch")

    files = [f for f in manifest.get("files", []) if f.get("kind") == "region"]
    if len(files) != REGION_FILES:
        raise SystemExit(f"manifest lists {len(files)} region files, expected {REGION_FILES}")
    by_path = {r["path"]: r for r in regions_doc.get("regions", [])}
    if len(by_path) != REGION_FILES:
        raise SystemExit("regions.json region count mismatch")
    rows = []
    for f in files:
        r = by_path.get(f["path"])
        if r is None or r["bytes"] != f["bytes"] or r["sha256"] != f["sha256"]:
            raise SystemExit(f"manifest/regions disagreement for {f['path']}")
        x, z = int(r["x"]), int(r["z"])
        if f["path"] != f"world/region/{x // 16}/r.{x}.{z}.mca":
            raise SystemExit(f"unexpected region path layout {f['path']}")
        rows.append((x, z, r))
    rows.sort(key=lambda t: (t[0], t[1]))
    picked = [t[2] for t in rows[::stride]]
    listing = "".join(p["path"] + "\n" for p in picked)
    digest = hashlib.sha256(listing.encode()).hexdigest()
    if digest != expect_sel:
        raise SystemExit(f"selection digest {digest} != pinned {expect_sel}")
    with open(out_p, "w", encoding="utf-8") as out:
        for p in picked:
            out.write(f"{p['path']}\t{p['bytes']}\t{p['sha256']}\t{p['chunks']}\t{p['chunk_bitmap']}\n")
    total = sum(p["bytes"] for p in picked)
    print(f"selection ok regions={len(picked)} stride={stride} bytes={total} digest={digest}")


def cmd_check_region(path_s, bytes_s, sha_s, bitmap_b64) -> None:
    path = Path(path_s)
    size = path.stat().st_size
    if size != int(bytes_s):
        raise SystemExit(f"{path.name}: size {size} != {bytes_s}")
    if sha256_file(path) != sha_s:
        raise SystemExit(f"{path.name}: SHA-256 mismatch")
    data = path.read_bytes()
    if size < 8192 or size % 4096:
        raise SystemExit(f"{path.name}: not a sector-aligned Anvil file")
    present = []
    for i in range(1024):
        (entry,) = struct.unpack_from(">I", data, 4 * i)
        if entry == 0:
            present.append(False)
            continue
        sector, count = entry >> 8, entry & 0xFF
        if sector < 2 or count == 0 or (sector + count) * 4096 > size:
            raise SystemExit(f"{path.name}: chunk {i} bad location {sector}/{count}")
        length, ctype = struct.unpack_from(">IB", data, sector * 4096)
        if length < 2 or length + 4 > count * 4096:
            raise SystemExit(f"{path.name}: chunk {i} bad length {length}")
        if ctype != 2:
            raise SystemExit(f"{path.name}: chunk {i} compression type {ctype} (only 2=zlib accepted)")
        present.append(True)
    bm = base64.b64decode(bitmap_b64)
    lsb = [bool((bm[i >> 3] >> (i & 7)) & 1) for i in range(1024)]
    msb = [bool((bm[i >> 3] >> (7 - (i & 7))) & 1) for i in range(1024)]
    if present != lsb and present != msb:
        raise SystemExit(f"{path.name}: chunk table disagrees with regions.json chunk_bitmap")
    print(f"region ok {path.name} bytes={size} chunks={sum(present)} zlib_only=yes")


if __name__ == "__main__":
    if len(sys.argv) == 8 and sys.argv[1] == "select":
        cmd_select(*sys.argv[2:])
    elif len(sys.argv) == 6 and sys.argv[1] == "check-region":
        cmd_check_region(*sys.argv[2:])
    else:
        raise SystemExit(__doc__)
