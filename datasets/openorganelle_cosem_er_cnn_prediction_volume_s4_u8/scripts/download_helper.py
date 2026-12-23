#!/usr/bin/env python3
"""Download-side checks for the OpenOrganelle COSEM er_pred s4 uint8 recipe.

Self-contained (run with ``python3 -I``). Subcommands:

* ``next-token``: print the NextContinuationToken of one S3 ListObjectsV2
  page (empty when the page is the last one); download.sh uses it to page
  through listings with curl.
* ``pins``: print the volumes.tsv pin line (dims, blockSize, grid blocks,
  listed block objects, byte total, SHA-256 of the sorted
  ``ix/iy/iz<TAB>size<TAB>etag`` lines) of each fetched listing (used at
  authoring time to write scripts/volumes.tsv).
* ``check-meta``: semantic checks of each volume's s4 attributes.json (uint8,
  gzip RFC1952, pinned dimensions and blockSize) and of the S3 listing pages
  (last page not truncated, every key a block inside the grid, single-part
  MD5 ETags, pinned count/bytes/SHA-256). Blocks absent from the listing are
  N5 fill (0) and their number is part of the pin.
* ``plan``: write a curl ``--config`` file for every listed block that is
  missing or fails its size/MD5 check; print how many were listed.
* ``validate``: every listed block matches its listed size and ETag MD5, has
  a valid N5 default-mode header (mode 0, ndim 3, dims equal to the in-bounds
  or the full block size) and gunzips to exactly prod(block dims) bytes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

ARRAY = "labels/er_pred/s4"


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def read_volumes(path: Path) -> list[dict]:
    vols = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        ds, dims, block, ngrid, nobj, nbytes, sha = line.split("\t")
        vols.append({
            "dataset": ds,
            "dims": [int(v) for v in dims.split("x")],      # N5 order: x, y, z
            "block": [int(v) for v in block.split("x")],
            "grid_blocks": int(ngrid), "objects": int(nobj), "bytes": int(nbytes),
            "listing_sha256": sha,
        })
    return vols


def s4_key(ds: str) -> str:
    return f"{ds}/{ds}.n5/{ARRAY}"


def grid_of(dims: list[int], block: list[int]) -> list[int]:
    return [(d + b - 1) // b for d, b in zip(dims, block)]


def expected_block_dims(idx: list[int], dims: list[int], block: list[int]) -> list[int]:
    return [min(b, d - i * b) for i, d, b in zip(idx, dims, block)]


def listing_pages(d: Path) -> list[Path]:
    pages = sorted(d.glob("listing.*.xml"), key=lambda p: int(p.name.split(".")[1]))
    if not pages or [int(p.name.split(".")[1]) for p in pages] != list(range(len(pages))):
        fail(f"{d}: listing pages missing or not numbered 0..n-1")
    return pages


def next_token(path: Path) -> str:
    text = path.read_text()
    if "<ListBucketResult" not in text:
        fail(f"{path}: not an S3 ListBucketResult")
    trunc = re.findall(r"<IsTruncated>([^<]*)</IsTruncated>", text)
    tok = re.findall(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", text)
    if trunc == ["false"] and not tok:
        return ""
    if trunc == ["true"] and len(tok) == 1:
        return html.unescape(tok[0])
    fail(f"{path}: inconsistent IsTruncated={trunc} / NextContinuationToken")
    return ""


def parse_listing(d: Path, ds: str) -> list[tuple[str, int, str]]:
    pages = listing_pages(d)
    prefix = s4_key(ds) + "/"
    out = []
    for i, page in enumerate(pages):
        tok = next_token(page)
        if (tok == "") != (i == len(pages) - 1):
            fail(f"{page}: continuation token does not match the number of fetched pages")
        text = page.read_text()
        for blk in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = html.unescape(re.search(r"<Key>([^<]*)</Key>", blk).group(1))
            etag = html.unescape(re.search(r"<ETag>([^<]*)</ETag>", blk).group(1)).strip('"')
            size = int(re.search(r"<Size>(\d+)</Size>", blk).group(1))
            if not key.startswith(prefix):
                fail(f"{page}: unexpected key {key}")
            rel = key[len(prefix):]
            if rel == "attributes.json":
                continue
            out.append((rel, size, etag))
    out.sort()
    if len({r for r, _, _ in out}) != len(out):
        fail(f"{d}: duplicate keys across listing pages")
    return out


def listing_digest(entries: list[tuple[str, int, str]]) -> tuple[int, int, str]:
    digest = hashlib.sha256("".join(f"{k}\t{s}\t{e}\n" for k, s, e in entries).encode()).hexdigest()
    return len(entries), sum(s for _, s, _ in entries), digest


def check_attributes(v: dict, path: Path) -> None:
    a = json.loads(path.read_text())
    if a.get("dataType") != "uint8":
        fail(f"{v['dataset']}: dataType {a.get('dataType')!r} is not uint8")
    comp = a.get("compression") or {}
    if comp.get("type") != "gzip" or comp.get("useZlib", False):
        fail(f"{v['dataset']}: compression {comp!r} is not gzip (RFC1952, useZlib false)")
    if a.get("dimensions") != v["dims"]:
        fail(f"{v['dataset']}: dimensions {a.get('dimensions')} != pinned {v['dims']}")
    if a.get("blockSize") != v["block"]:
        fail(f"{v['dataset']}: blockSize {a.get('blockSize')} != pinned {v['block']}")
    res = (a.get("pixelResolution") or {}).get("dimensions") or []
    if len(res) != 3 or abs(res[0] - 64.0) > 1e-6 or abs(res[1] - 64.0) > 1e-6:
        fail(f"{v['dataset']}: pixelResolution {res} is not 64 nm in-plane (s4 of 4 nm)")


def check_listing(v: dict, entries: list[tuple[str, int, str]]) -> None:
    grid = grid_of(v["dims"], v["block"])
    for rel, size, etag in entries:
        m = re.fullmatch(r"(\d+)/(\d+)/(\d+)", rel)
        if not m or any(int(x) >= g for x, g in zip(m.groups(), grid)):
            fail(f"{v['dataset']}: key {rel!r} is not a block inside grid {grid}")
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            fail(f"{v['dataset']}: block {rel} has non-MD5 (multipart?) ETag {etag}")
        if size <= 0:
            fail(f"{v['dataset']}: block {rel} is empty")
    n_grid = grid[0] * grid[1] * grid[2]
    if n_grid != v["grid_blocks"]:
        fail(f"{v['dataset']}: grid {grid} has {n_grid} blocks, pinned {v['grid_blocks']}")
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
    if bdims != want and bdims != v["block"]:
        fail(f"{v['dataset']}: block {rel} header dims {bdims} are neither in-bounds {want} nor blockSize {v['block']}")
    if data[16:18] != b"\x1f\x8b":
        fail(f"{v['dataset']}: block {rel} payload is not a gzip (RFC1952) stream")
    raw = gzip.decompress(data[16:])
    if len(raw) != bdims[0] * bdims[1] * bdims[2]:
        fail(f"{v['dataset']}: block {rel} gunzips to {len(raw)} bytes, expected {bdims[0] * bdims[1] * bdims[2]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["next-token", "pins", "check-meta", "plan", "validate"])
    ap.add_argument("--volumes", type=Path)
    ap.add_argument("--download-dir", type=Path)
    ap.add_argument("--page", type=Path)
    ap.add_argument("--datasets", nargs="*", default=[])
    ap.add_argument("--bucket")
    ap.add_argument("--config", type=Path)
    args = ap.parse_args()

    if args.cmd == "next-token":
        print(next_token(args.page))
        return

    if args.cmd == "pins":
        for ds in args.datasets:
            d = args.download_dir / ds
            a = json.loads((d / "attributes.json").read_text())
            n, b, sha = listing_digest(parse_listing(d, ds))
            g = grid_of(a["dimensions"], a["blockSize"])
            print("\t".join([ds, "x".join(map(str, a["dimensions"])), "x".join(map(str, a["blockSize"])),
                             str(g[0] * g[1] * g[2]), str(n), str(b), sha]))
        return

    vols = read_volumes(args.volumes)
    lines: list[str] = []
    n_blocks = 0
    for v in vols:
        d = args.download_dir / v["dataset"]
        check_attributes(v, d / "attributes.json")
        entries = parse_listing(d, v["dataset"])
        check_listing(v, entries)
        if args.cmd == "check-meta":
            print(f"meta_ok {v['dataset']} dims={v['dims']} block={v['block']} "
                  f"grid={grid_of(v['dims'], v['block'])} listed_blocks={len(entries)} "
                  f"absent_blocks={v['grid_blocks'] - len(entries)} bytes={v['bytes']}")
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
