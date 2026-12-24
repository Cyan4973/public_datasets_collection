"""Build: decode the OpenMapTiles v2.0 glyph PBFs into one uint8 SDF sample per fontstack.

Pure standard library. ZIP access via zipfile; the protobuf walker below is
the build-side implementation (verify has its own).

Mapbox glyphs.proto (fontnik):
  glyphs   { repeated fontstack stacks = 1; }
  fontstack{ required string name = 1; required string range = 2; repeated glyph glyphs = 3; }
  glyph    { required uint32 id = 1; optional bytes bitmap = 2; required uint32 width = 3;
             required uint32 height = 4; required sint32 left = 5; required sint32 top = 6;
             required uint32 advance = 7; }
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

GLYPH_PAD = 6  # fontnik 3 px buffer on each side


class PbfError(ValueError):
    pass


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise PbfError("truncated varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise PbfError("varint too long")


def iter_fields(buf: bytes):
    pos = 0
    end = len(buf)
    while pos < end:
        key, pos = read_varint(buf, pos)
        field, wire = key >> 3, key & 7
        if field == 0:
            raise PbfError("field number 0")
        if wire == 0:
            value, pos = read_varint(buf, pos)
        elif wire == 2:
            length, pos = read_varint(buf, pos)
            if pos + length > end:
                raise PbfError("length-delimited field overruns buffer")
            value = buf[pos:pos + length]
            pos += length
        else:
            raise PbfError(f"unexpected wire type {wire} for field {field}")
        yield field, wire, value


def unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


GLYPH_WIRE = {1: 0, 2: 2, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0}


def decode_range_pbf(pbf: bytes, fontstack: str, lo: int, hi: int) -> list[dict]:
    """Return the glyphs of one range file, in stored order."""
    if pbf[:2] == b"\x1f\x8b":
        pbf = gzip.decompress(pbf)
    glyphs: list[dict] = []
    stacks = 0
    for field, wire, value in iter_fields(pbf):
        if field != 1 or wire != 2:
            raise PbfError(f"unexpected top-level field {field}/{wire}")
        stacks += 1
        name = rng = None
        for f2, w2, v2 in iter_fields(value):
            if f2 == 1 and w2 == 2:
                name = v2.decode("utf-8")
            elif f2 == 2 and w2 == 2:
                rng = v2.decode("ascii")
            elif f2 == 3 and w2 == 2:
                g: dict = {}
                for f3, w3, v3 in iter_fields(v2):
                    if GLYPH_WIRE.get(f3) != w3 or f3 in g:
                        raise PbfError(f"unexpected/duplicate glyph field {f3}/{w3}")
                    g[f3] = v3
                for req in (1, 3, 4, 5, 6, 7):
                    if req not in g:
                        raise PbfError(f"glyph missing required field {req}")
                glyphs.append({
                    "id": g[1], "width": g[3], "height": g[4],
                    "left": unzigzag(g[5]), "top": unzigzag(g[6]), "advance": g[7],
                    "bitmap": g.get(2),
                })
            else:
                raise PbfError(f"unexpected fontstack field {f2}/{w2}")
        # fontnik writes the comma-joined list of source font names; merged
        # stacks (Noto Sans + script fallbacks) list the primary font first.
        primary = C.HEADER_NAME_ALIASES.get(fontstack, fontstack)
        if name is None or (name != primary and not name.startswith(primary + ", ")) \
                or rng != f"{lo}-{hi}":
            raise PbfError(f"fontstack header mismatch: {name!r} {rng!r}")
    if stacks != 1:
        raise PbfError(f"expected exactly one fontstack message, found {stacks}")
    prev = -1
    for g in glyphs:
        if not (lo <= g["id"] <= hi) or g["id"] <= prev:
            raise PbfError(f"glyph id {g['id']} out of range or out of order")
        prev = g["id"]
        bm = g["bitmap"]
        if bm is None:
            if g["width"] != 0 and g["height"] != 0:
                raise PbfError(f"glyph {g['id']} has extent but no bitmap")
        elif len(bm) != (g["width"] + GLYPH_PAD) * (g["height"] + GLYPH_PAD):
            raise PbfError(f"glyph {g['id']} bitmap length mismatch")
    return glyphs


def decode_fontstack(zf: zipfile.ZipFile, fontstack: str) -> dict:
    payload = bytearray()
    geometry = ["id\twidth\theight\tleft\ttop\tadvance\tbitmap_offset\tbitmap_len"]
    glyph_keys: dict[int, tuple] = {}
    n_glyphs = n_bitmap = n_empty_glyph = ranges_with_glyphs = gz_members = 0
    for lo in C.RANGE_STARTS:
        hi = lo + 255
        raw = zf.read(f"{fontstack}/{lo}-{hi}.pbf")
        if raw[:2] == b"\x1f\x8b":
            gz_members += 1
        glyphs = decode_range_pbf(raw, fontstack, lo, hi)
        if glyphs:
            ranges_with_glyphs += 1
        for g in glyphs:
            n_glyphs += 1
            bm = g["bitmap"]
            if bm is None:
                n_empty_glyph += 1
                continue
            n_bitmap += 1
            geometry.append("\t".join(str(x) for x in (
                g["id"], g["width"], g["height"], g["left"], g["top"], g["advance"],
                len(payload), len(bm))))
            payload += bm
            glyph_keys[g["id"]] = (g["width"], g["height"], g["left"], g["top"], g["advance"],
                                   hashlib.sha1(bm).digest(), len(bm))
    return {
        "payload": bytes(payload), "geometry": "\n".join(geometry) + "\n", "keys": glyph_keys,
        "glyphs": n_glyphs, "glyphs_with_bitmap": n_bitmap, "glyphs_without_bitmap": n_empty_glyph,
        "range_files_with_glyphs": ranges_with_glyphs, "gzip_members": gz_members,
    }


def shared_bytes(a: dict, b: dict) -> int:
    return sum(k[6] for cp, k in a.items() if b.get(cp) == k)


def value_stats(data: bytes) -> dict:
    counts = [0] * 256
    for v in range(256):
        counts[v] = data.count(bytes((v,)))
    n = len(data)
    return {
        "distinct_values": sum(1 for c in counts if c),
        "min": min(v for v in range(256) if counts[v]),
        "max": max(v for v in range(256) if counts[v]),
        "zero_fraction": round(counts[0] / n, 6),
        "modal_value": max(range(256), key=lambda v: counts[v]),
        "modal_fraction": round(max(counts) / n, 6),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--fontstacks", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    data_root = args.data_root
    samples_dir = data_root / "samples" / C.DATASET_ID / C.SERIES_ID
    geom_dir = data_root / "filtered" / C.DATASET_ID / "glyph_geometry"
    index_path = data_root / "index" / C.DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / C.DATASET_ID / "ingest_stats.json"

    C.check_docs(args.downloads / "docs")
    rows = C.load_fontstacks(args.fontstacks)
    zip_path = args.downloads / C.ZIP_NAME
    if zip_path.stat().st_size != C.ZIP_BYTES:
        raise SystemExit("zip size mismatch")
    with open(zip_path, "rb") as fh:
        fh.seek(C.ZIP_CD_OFFSET)
        if hashlib.sha256(fh.read()).hexdigest() != C.ZIP_CD_SHA256:
            raise SystemExit("zip central directory SHA-256 mismatch")
    if C.ZIP_SHA256:
        h = hashlib.sha256()
        with open(zip_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != C.ZIP_SHA256:
            raise SystemExit("zip SHA-256 mismatch")

    names = [r["fontstack"] for r in rows]
    decoded: dict[str, dict] = {}
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) != C.ZIP_ENTRIES:
            raise SystemExit(f"unexpected zip entry count {len(infos)}")
        expected = {f"{n}/" for n in names} | {f"{n}/{r}" for n in names for r in C.RANGE_FILES}
        if {i.filename for i in infos} != expected:
            raise SystemExit("zip member names differ from the pinned fontstack x range layout")
        for name in names:
            decoded[name] = decode_fontstack(zf, name)
            d = decoded[name]
            print(f"decoded fontstack={name!r} glyphs={d['glyphs']} bitmaps={d['glyphs_with_bitmap']} "
                  f"bytes={len(d['payload'])}", flush=True)

    # Byte-identical aliases are dropped (name order, first kept); partial
    # glyph overlap is reported only.
    kept: list[str] = []
    excluded: list[dict] = []
    first_by_sha: dict[str, str] = {}
    for name in names:
        d = decoded[name]
        if not d["payload"]:
            excluded.append({"fontstack": name, "reason": "no_glyph_bitmaps"})
            continue
        sha = hashlib.sha256(d["payload"]).hexdigest()
        if sha in first_by_sha:
            excluded.append({"fontstack": name, "reason": "byte_identical_alias",
                             "duplicate_of": first_by_sha[sha]})
            continue
        first_by_sha[sha] = name
        kept.append(name)
    # Pinned near-duplicates (see common.NEAR_DUPLICATE_DROPS): asserted, then
    # dropped whole.
    for drop, keeper in C.NEAR_DUPLICATE_DROPS.items():
        if drop not in kept or keeper not in kept:
            raise SystemExit(f"near-duplicate pin refers to a missing fontstack: {drop}/{keeper}")
        frac = shared_bytes(decoded[drop]["keys"], decoded[keeper]["keys"]) / len(decoded[drop]["payload"])
        if frac < C.NEAR_DUPLICATE_SHARE:
            raise SystemExit(f"pinned near-duplicate {drop!r} shares only {frac:.4f} with {keeper!r}")
        kept.remove(drop)
        excluded.append({"fontstack": drop, "reason": "near_duplicate", "duplicate_of": keeper,
                         "shared_fraction": round(frac, 6)})
    overlap = []
    for name in kept:
        total = len(decoded[name]["payload"])
        best = (0, None)  # first other fontstack (name order) wins ties
        for other in kept:
            if other != name:
                s = shared_bytes(decoded[name]["keys"], decoded[other]["keys"])
                if s > best[0]:
                    best = (s, other)
        overlap.append({"fontstack": name, "max_overlap_with": best[1], "shared_bytes": best[0],
                        "shared_fraction": round(best[0] / total, 6)})
        if best[0] / total >= C.NEAR_DUPLICATE_SHARE:
            raise SystemExit(f"unpinned near-duplicate: {name!r} shares {best[0] / total:.4f} with {best[1]!r}")

    for p in (samples_dir, geom_dir):
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)

    by_name = {r["fontstack"]: r for r in rows}
    index_rows = []
    agg = hashlib.sha256()
    per_stack = []
    for name in kept:
        d = decoded[name]
        data = d["payload"]
        st = value_stats(data)
        if st["distinct_values"] < C.MIN_DISTINCT_VALUES or st["modal_fraction"] > C.MAX_MODAL_SHARE:
            raise SystemExit(f"degenerate sample {name}: {st}")
        fn = C.sample_filename(name)
        (samples_dir / fn).write_bytes(data)
        (geom_dir / (fn[:-4] + ".tsv")).write_text(d["geometry"], encoding="utf-8")
        sha = hashlib.sha256(data).hexdigest()
        agg.update(f"{fn}\t{sha}\n".encode())
        r = by_name[name]
        row = {
            "dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID,
            "sample_path": f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{fn}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "fontstack": name, "family_dir": r["family_dir"], "license_spdx": r["license_spdx"],
            "glyphs": d["glyphs"], "glyphs_with_bitmap": d["glyphs_with_bitmap"],
            "range_files_with_glyphs": d["range_files_with_glyphs"],
            "sha256": sha, **st,
        }
        index_rows.append(row)
        per_stack.append({k: row[k] for k in ("fontstack", "sample_size_bytes", "glyphs", "glyphs_with_bitmap",
                                              "range_files_with_glyphs", "distinct_values", "zero_fraction")})
    with open(index_path, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    sizes = sorted(r["sample_size_bytes"] for r in index_rows)
    n = len(sizes)
    median = sizes[n // 2] if n % 2 else (sizes[n // 2 - 1] + sizes[n // 2]) / 2
    stats = {
        "dataset_id": C.DATASET_ID, "zip_bytes": C.ZIP_BYTES, "zip_cd_sha256": C.ZIP_CD_SHA256,
        "fontstacks_in_zip": len(names), "kept": n, "excluded": excluded,
        "glyph_overlap_report": overlap,
        "total_size_bytes": sum(sizes), "median_sample_bytes": median,
        "min_sample_bytes": sizes[0], "max_sample_bytes": sizes[-1],
        "gzip_members": sum(d["gzip_members"] for d in decoded.values()),
        "glyphs_without_bitmap_total": sum(decoded[k]["glyphs_without_bitmap"] for k in kept),
        "aggregate_sha256": agg.hexdigest(), "per_fontstack": per_stack,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_fontstack"}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
