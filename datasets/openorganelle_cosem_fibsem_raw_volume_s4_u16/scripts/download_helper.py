#!/usr/bin/env python3
"""Download-side checks for the OpenOrganelle COSEM FIB-SEM s4 uint16 recipe.

Self-contained (run with ``python3 -I``). Subcommands:

* ``pins``: print the volumes.tsv pin line (block count, byte total, SHA-256
  of the sorted ``ix/iy/iz<TAB>size<TAB>etag`` lines) of each fetched listing
  (used at authoring time to write scripts/volumes.tsv).
* ``check-meta``: semantic checks of each volume's s4 attributes.json (uint16,
  gzip RFC1952, pinned dimensions and blockSize) and of the S3 listing (not
  truncated, every key a block inside the grid, single-part MD5 ETags, full
  grid present, pinned count/bytes/SHA-256).
* ``plan``: write a curl ``--config`` file for every block that is missing or
  fails its size/MD5 check; print how many were listed.
* ``validate``: every block matches its listed size and ETag MD5, has a valid
  N5 default-mode header with the expected (edge-truncated) block dims, and
  gunzips to exactly 2 * prod(block dims) bytes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
from pathlib import Path


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def read_volumes(path: Path) -> list[dict]:
    vols = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        ds, dims, block, nobj, nbytes, sha = line.split("\t")
        vols.append({
            "dataset": ds,
            "dims": [int(v) for v in dims.split("x")],      # N5 order: x, y, z
            "block": [int(v) for v in block.split("x")],
            "objects": int(nobj), "bytes": int(nbytes), "listing_sha256": sha,
        })
    return vols


def s4_key(ds: str) -> str:
    return f"{ds}/{ds}.n5/em/fibsem-uint16/s4"


def grid_of(dims: list[int], block: list[int]) -> list[int]:
    return [(d + b - 1) // b for d, b in zip(dims, block)]


def expected_block_dims(idx: list[int], dims: list[int], block: list[int]) -> list[int]:
    return [min(b, d - i * b) for i, d, b in zip(idx, dims, block)]


def parse_listing(path: Path, ds: str) -> list[tuple[str, int, str]]:
    text = path.read_text()
    if "<ListBucketResult" not in text:
        fail(f"{path}: not an S3 ListBucketResult")
    if re.findall(r"<IsTruncated>([^<]*)</IsTruncated>", text) != ["false"]:
        fail(f"{path}: listing truncated or malformed")
    prefix = s4_key(ds) + "/"
    out = []
    for blk in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>([^<]*)</Key>", blk).group(1)
        etag = re.search(r"<ETag>([^<]*)</ETag>", blk).group(1).replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", blk).group(1))
        if not key.startswith(prefix):
            fail(f"{path}: unexpected key {key}")
        rel = key[len(prefix):]
        if rel == "attributes.json":
            continue
        out.append((rel, size, etag))
    out.sort()
    return out


def listing_digest(entries: list[tuple[str, int, str]]) -> tuple[int, int, str]:
    digest = hashlib.sha256("".join(f"{k}\t{s}\t{e}\n" for k, s, e in entries).encode()).hexdigest()
    return len(entries), sum(s for _, s, _ in entries), digest


def check_attributes(v: dict, path: Path) -> None:
    a = json.loads(path.read_text())
    if a.get("dataType") != "uint16":
        fail(f"{v['dataset']}: dataType {a.get('dataType')!r} is not uint16")
    comp = a.get("compression") or {}
    if comp.get("type") != "gzip" or comp.get("useZlib", False):
        fail(f"{v['dataset']}: compression {comp!r} is not gzip (RFC1952, useZlib false)")
    if a.get("dimensions") != v["dims"]:
        fail(f"{v['dataset']}: dimensions {a.get('dimensions')} != pinned {v['dims']}")
    if a.get("blockSize") != v["block"]:
        fail(f"{v['dataset']}: blockSize {a.get('blockSize')} != pinned {v['block']}")


def check_listing(v: dict, entries: list[tuple[str, int, str]]) -> None:
    grid = grid_of(v["dims"], v["block"])
    seen = set()
    for rel, size, etag in entries:
        m = re.fullmatch(r"(\d+)/(\d+)/(\d+)", rel)
        if not m or any(int(x) >= g for x, g in zip(m.groups(), grid)):
            fail(f"{v['dataset']}: key {rel!r} is not a block inside grid {grid}")
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            fail(f"{v['dataset']}: block {rel} has non-MD5 (multipart?) ETag {etag}")
        if size <= 0:
            fail(f"{v['dataset']}: block {rel} is empty")
        seen.add(rel)
    n_grid = grid[0] * grid[1] * grid[2]
    if len(seen) != n_grid:
        # The pinned volumes have every grid block stored. An absent block would
        # be all-zero by N5 convention; the build supports that, but a change in
        # the listing is treated as upstream drift here.
        fail(f"{v['dataset']}: {len(seen)} blocks listed, grid {grid} has {n_grid}")
    got = listing_digest(entries)
    want = (v["objects"], v["bytes"], v["listing_sha256"])
    if got != want:
        fail(f"{v['dataset']}: listing changed: objects/bytes/sha256={got} pinned={want}")


def block_file_ok(path: Path, size: int, etag: str) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return len(data) == size and hashlib.md5(data).hexdigest() == etag


def check_block_payload(v: dict, rel: str, data: bytes) -> None:
    idx = [int(x) for x in rel.split("/")]
    want = expected_block_dims(idx, v["dims"], v["block"])
    if len(data) < 16:
        fail(f"{v['dataset']}: block {rel} shorter than an N5 header")
    mode, ndim = struct.unpack(">HH", data[:4])
    if mode != 0 or ndim != 3:
        fail(f"{v['dataset']}: block {rel} N5 header mode={mode} ndim={ndim}, expected 0/3")
    bdims = list(struct.unpack(">3I", data[4:16]))
    # Edge blocks may be stored truncated (N5 spec) or at full blockSize with
    # zero padding (what the janelia-cosem s4 writers produced); build.sh crops
    # and checks that the padding is zero.
    if bdims != want and bdims != v["block"]:
        fail(f"{v['dataset']}: block {rel} header dims {bdims} are neither in-bounds {want} nor blockSize {v['block']}")
    if data[16:18] != b"\x1f\x8b":
        fail(f"{v['dataset']}: block {rel} payload is not a gzip (RFC1952) stream")
    raw = gzip.decompress(data[16:])
    if len(raw) != 2 * bdims[0] * bdims[1] * bdims[2]:
        fail(f"{v['dataset']}: block {rel} gunzips to {len(raw)} bytes, expected {2 * bdims[0] * bdims[1] * bdims[2]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["pins", "check-meta", "plan", "validate"])
    ap.add_argument("--volumes", type=Path)
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--datasets", nargs="*", default=[])
    ap.add_argument("--bucket")
    ap.add_argument("--config", type=Path)
    args = ap.parse_args()

    if args.cmd == "pins":
        for ds in args.datasets:
            d = args.download_dir / ds
            a = json.loads((d / "attributes.json").read_text())
            n, b, sha = listing_digest(parse_listing(d / "listing.xml", ds))
            print("\t".join([ds, "x".join(map(str, a["dimensions"])), "x".join(map(str, a["blockSize"])),
                             str(n), str(b), sha]))
        return

    vols = read_volumes(args.volumes)
    lines: list[str] = []
    n_blocks = 0
    for v in vols:
        d = args.download_dir / v["dataset"]
        check_attributes(v, d / "attributes.json")
        entries = parse_listing(d / "listing.xml", v["dataset"])
        check_listing(v, entries)
        if args.cmd == "check-meta":
            print(f"meta_ok {v['dataset']} dims={v['dims']} block={v['block']} "
                  f"grid={grid_of(v['dims'], v['block'])} blocks={len(entries)} bytes={v['bytes']}")
            continue
        for rel, size, etag in entries:
            p = d / "s4" / rel
            if not block_file_ok(p, size, etag):
                if args.cmd == "validate":
                    fail(f"{v['dataset']}: block {rel} missing or size/MD5 mismatch")
                p.unlink(missing_ok=True)
                lines += [f'url = "{args.bucket}/{s4_key(v["dataset"])}/{rel}"', f'output = "{p}"']
                continue
            if args.cmd == "validate":
                check_block_payload(v, rel, p.read_bytes())
            n_blocks += 1
        if args.cmd == "validate":
            print(f"validate_ok {v['dataset']} blocks={len(entries)}")
    if args.cmd == "plan":
        args.config.write_text("".join(x + "\n" for x in lines))
        print(len(lines) // 2)
    elif args.cmd == "validate":
        print(f"validate_ok volumes={len(vols)} blocks={n_blocks} block_bytes={sum(v['bytes'] for v in vols)}")


if __name__ == "__main__":
    main()
