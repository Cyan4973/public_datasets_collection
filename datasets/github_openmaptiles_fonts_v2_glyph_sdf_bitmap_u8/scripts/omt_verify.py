"""Verify: independently re-derive every sample from the release ZIP.

Independent of omt_build.py: the ZIP is read with a hand-written
central-directory / local-header reader plus raw zlib inflate (no zipfile),
and the protobuf is decoded with a separate offset-based parser. The
duplicate-fontstack rule, every sample's bytes, the geometry sidecars, the
index rows, ingest stats and the manifest counts are all re-checked.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


# ---------------------------------------------------------------- ZIP reader
def read_central_directory(blob: bytes) -> dict[str, tuple[int, int, int, int, int]]:
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit("no end-of-central-directory record")
    (_, _, _, _, count, cd_size, cd_off, _) = struct.unpack_from("<IHHHHIIH", blob, eocd)
    entries = {}
    p = cd_off
    for _ in range(count):
        (sig, _, _, flags, method, _, _, crc, csize, usize, nlen, xlen, clen,
         _, _, _, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", blob, p)
        if sig != 0x02014B50:
            raise SystemExit("bad central directory signature")
        name = blob[p + 46:p + 46 + nlen].decode("ascii")
        entries[name] = (method, crc, csize, usize, lho)
        p += 46 + nlen + xlen + clen
    if p != cd_off + cd_size:
        raise SystemExit("central directory size mismatch")
    return entries


def read_member(blob: bytes, entry: tuple[int, int, int, int, int]) -> bytes:
    method, crc, csize, usize, lho = entry
    sig, = struct.unpack_from("<I", blob, lho)
    if sig != 0x04034B50:
        raise SystemExit("bad local header signature")
    nlen, xlen = struct.unpack_from("<HH", blob, lho + 26)
    start = lho + 30 + nlen + xlen
    comp = blob[start:start + csize]
    if method == 8:
        d = zlib.decompressobj(-15)
        out = d.decompress(comp) + d.flush()
        if not d.eof:
            raise SystemExit("incomplete deflate stream")
    elif method == 0:
        out = comp
    else:
        raise SystemExit(f"unsupported zip method {method}")
    if len(out) != usize or (zlib.crc32(out) & 0xFFFFFFFF) != crc:
        raise SystemExit("member size/CRC mismatch")
    return out


# ---------------------------------------------------------- protobuf parser
def varint_at(mv: memoryview, i: int) -> tuple[int, int]:
    value = 0
    for k in range(10):
        b = mv[i + k]
        value |= (b & 0x7F) << (7 * k)
        if not b & 0x80:
            return value, i + k + 1
    raise ValueError("varint longer than 10 bytes")


def message(mv: memoryview) -> list[tuple[int, int, object]]:
    out = []
    i, n = 0, len(mv)
    while i < n:
        tag, i = varint_at(mv, i)
        if tag & 7 == 0:
            v, i = varint_at(mv, i)
        elif tag & 7 == 2:
            ln, i = varint_at(mv, i)
            if i + ln > n:
                raise ValueError("overrun")
            v = mv[i:i + ln]
            i += ln
        else:
            raise ValueError("wire type")
        out.append((tag >> 3, tag & 7, v))
    return out


def glyphs_of(pbf: bytes, fontstack: str, lo: int) -> list[tuple]:
    """Return (id, w, h, left, top, advance, bitmap|None) in stored order."""
    if pbf.startswith(b"\x1f\x8b"):
        pbf = gzip.decompress(pbf)
    top = message(memoryview(pbf))
    if len(top) != 1 or top[0][:2] != (1, 2):
        raise ValueError("expected exactly one fontstack")
    out = []
    header = {}
    for f, w, v in message(top[0][2]):
        if f in (1, 2) and w == 2:
            header[f] = bytes(v).decode()
        elif f == 3 and w == 2:
            fields = {}
            for f3, w3, v3 in message(v):
                if f3 in fields or f3 < 1 or f3 > 7 or (w3 == 2) != (f3 == 2):
                    raise ValueError("glyph field")
                fields[f3] = v3
            zz = [(fields[k] >> 1) ^ -(fields[k] & 1) for k in (5, 6)]
            bm = bytes(fields[2]) if 2 in fields else None
            out.append((fields[1], fields[3], fields[4], zz[0], zz[1], fields[7], bm))
        else:
            raise ValueError("fontstack field")
    if set(header) != {1, 2} or header[2] != f"{lo}-{lo + 255}" \
            or header[1].split(", ")[0] != C.HEADER_NAME_ALIASES.get(fontstack, fontstack):
        raise ValueError("fontstack header")
    ids = [g[0] for g in out]
    if ids != sorted(set(ids)) or any(not lo <= i <= lo + 255 for i in ids):
        raise ValueError("glyph ids")
    for g in out:
        if g[6] is None:
            if g[1] and g[2]:
                raise ValueError("extent without bitmap")
        elif len(g[6]) != (g[1] + 6) * (g[2] + 6):
            raise ValueError("bitmap length")
    return out


# -------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--fontstacks", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    sdir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    gdir = root / "filtered" / C.DATASET_ID / "glyph_geometry"
    index_path = root / "index" / C.DATASET_ID / "samples.jsonl"
    stats = json.loads((root / "filtered" / C.DATASET_ID / "ingest_stats.json").read_text())

    C.check_docs(args.downloads / "docs")
    rows = C.load_fontstacks(args.fontstacks)
    names = [r["fontstack"] for r in rows]
    blob = (args.downloads / C.ZIP_NAME).read_bytes()
    if len(blob) != C.ZIP_BYTES or hashlib.sha256(blob[C.ZIP_CD_OFFSET:]).hexdigest() != C.ZIP_CD_SHA256:
        raise SystemExit("zip size or central-directory hash mismatch")
    if C.ZIP_SHA256 and hashlib.sha256(blob).hexdigest() != C.ZIP_SHA256:
        raise SystemExit("zip SHA-256 mismatch")
    entries = read_central_directory(blob)
    if len(entries) != C.ZIP_ENTRIES:
        raise SystemExit("zip entry count")

    payload_sha: dict[str, str] = {}
    payload_len: dict[str, int] = {}
    geom_sha: dict[str, str] = {}
    keys: dict[str, dict[int, tuple]] = {}
    hist: dict[str, Counter] = {}
    meta: dict[str, dict] = {}
    for name in names:
        h = hashlib.sha256()
        lines = ["id\twidth\theight\tleft\ttop\tadvance\tbitmap_offset\tbitmap_len"]
        k: dict[int, tuple] = {}
        cnt: Counter = Counter()
        offset = n_glyphs = n_bm = ranges = 0
        for lo in C.RANGE_STARTS:
            gl = glyphs_of(read_member(blob, entries[f"{name}/{lo}-{lo + 255}.pbf"]), name, lo)
            ranges += bool(gl)
            for gid, w, hh, left, top, adv, bm in gl:
                n_glyphs += 1
                if bm is None:
                    continue
                n_bm += 1
                lines.append(f"{gid}\t{w}\t{hh}\t{left}\t{top}\t{adv}\t{offset}\t{len(bm)}")
                offset += len(bm)
                h.update(bm)
                cnt.update(bm)
                k[gid] = (w, hh, left, top, adv, hashlib.sha1(bm).digest(), len(bm))
        payload_sha[name] = h.hexdigest()
        payload_len[name] = offset
        geom_sha[name] = hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
        keys[name] = k
        hist[name] = cnt
        meta[name] = {"glyphs": n_glyphs, "glyphs_with_bitmap": n_bm, "range_files_with_glyphs": ranges}

    # Alias rule, re-derived: drop a fontstack whose payload equals an earlier one.
    kept: list[str] = []
    excluded = {}
    seen: dict[str, str] = {}
    for name in names:
        if payload_len[name] == 0:
            excluded[name] = "no_glyph_bitmaps"
        elif payload_sha[name] in seen:
            excluded[name] = f"byte_identical_alias:{seen[payload_sha[name]]}"
        else:
            seen[payload_sha[name]] = name
            kept.append(name)
    # Near-duplicate rule, re-derived.
    def shared_with(a: str, b: str) -> int:
        return sum(v[6] for cp, v in keys[a].items() if keys[b].get(cp) == v)
    for drop, keeper in C.NEAR_DUPLICATE_DROPS.items():
        if drop not in kept or keeper not in kept:
            raise SystemExit("near-duplicate pin refers to a missing fontstack")
        if shared_with(drop, keeper) < C.NEAR_DUPLICATE_SHARE * payload_len[drop]:
            raise SystemExit(f"pinned near-duplicate {drop} below threshold")
        kept.remove(drop)
        excluded[drop] = f"near_duplicate:{keeper}"
    for a in kept:
        for b in kept:
            if a != b and shared_with(a, b) >= C.NEAR_DUPLICATE_SHARE * payload_len[a]:
                raise SystemExit(f"unpinned near-duplicate {a} ~ {b}")
    # Overlap report, re-derived.
    for rep in stats["glyph_overlap_report"]:
        name, other = rep["fontstack"], rep["max_overlap_with"]
        shared = 0 if other is None else sum(
            v[6] for cp, v in keys[name].items() if keys[other].get(cp) == v)
        best = max((sum(v[6] for cp, v in keys[name].items() if keys[o].get(cp) == v)
                    for o in kept if o != name), default=0)
        if shared != rep["shared_bytes"] or shared != best:
            raise SystemExit(f"glyph overlap report mismatch for {name}")
    if [r["fontstack"] for r in stats["glyph_overlap_report"]] != kept:
        raise SystemExit("glyph overlap report does not cover kept fontstacks")
    stats_excl = {e["fontstack"]: e["reason"] + (f":{e['duplicate_of']}" if "duplicate_of" in e else "")
                  for e in stats["excluded"]}
    if stats_excl != excluded:
        raise SystemExit(f"exclusions differ: stats={stats_excl} verify={excluded}")

    # Samples, sidecars, index.
    expected_files = {C.sample_filename(n) for n in kept}
    if {p.name for p in sdir.iterdir()} != expected_files:
        raise SystemExit("sample directory content mismatch")
    if {p.name for p in gdir.iterdir()} != {f[:-4] + ".tsv" for f in expected_files}:
        raise SystemExit("geometry directory content mismatch")
    index = [json.loads(line) for line in index_path.read_text().splitlines()]
    if [r["fontstack"] for r in index] != kept:
        raise SystemExit("index rows do not match kept fontstacks")
    by_name = {r["fontstack"]: r for r in rows}
    agg = hashlib.sha256()
    for row in index:
        name = row["fontstack"]
        fn = C.sample_filename(name)
        data = (sdir / fn).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != payload_sha[name] or len(data) != payload_len[name]:
            raise SystemExit(f"sample bytes differ from re-derivation: {name}")
        if hashlib.sha256((gdir / (fn[:-4] + ".tsv")).read_bytes()).hexdigest() != geom_sha[name]:
            raise SystemExit(f"geometry sidecar differs: {name}")
        cnt = hist[name]
        n = len(data)
        distinct = len(cnt)
        modal_v, modal_c = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
        if distinct < C.MIN_DISTINCT_VALUES or modal_c / n > C.MAX_MODAL_SHARE:
            raise SystemExit(f"degenerate sample {name}")
        want = {
            "dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID,
            "sample_path": f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{fn}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "family_dir": by_name[name]["family_dir"], "license_spdx": by_name[name]["license_spdx"],
            "sha256": sha, "distinct_values": distinct, "min": min(cnt), "max": max(cnt),
            "zero_fraction": round(cnt.get(0, 0) / n, 6), "modal_value": modal_v,
            "modal_fraction": round(modal_c / n, 6), **meta[name],
        }
        for key, val in want.items():
            if row.get(key) != val:
                raise SystemExit(f"index field {key} mismatch for {name}: {row.get(key)!r} != {val!r}")
        agg.update(f"{fn}\t{sha}\n".encode())
    if stats["aggregate_sha256"] != agg.hexdigest():
        raise SystemExit("aggregate SHA-256 mismatch")

    total = sum(payload_len[n] for n in kept)
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == C.SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest counts differ: realized samples={len(kept)} bytes={total}")
    if stats["total_size_bytes"] != total or stats["kept"] != len(kept):
        raise SystemExit("ingest stats totals differ")
    sizes = sorted(payload_len[n] for n in kept)
    print(json.dumps({"verify": "ok", "samples": len(kept), "total_size_bytes": total,
                      "median_sample_bytes": sizes[len(sizes) // 2], "excluded": excluded,
                      "aggregate_sha256": agg.hexdigest()}, indent=1))


if __name__ == "__main__":
    main()
