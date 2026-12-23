#!/usr/bin/env python3
"""NESDIS GMGSI legacy longwave-IR global mosaics -> native uint8 brightness counts.

Subcommands
  plan             finalize complete ``.part`` files, write a curl config for
                   the pinned files that are still missing
  check-downloads  size + MD5 (= single-part S3 ETag) + full decode/profile of
                   every pinned file; writes downloads/<id>/md5.tsv
  build            decode every pinned file and emit one raw uint8 sample per
                   hourly mosaic plus index/<id>/samples.jsonl
  verify           independent re-decode (different link walk, un-shuffle,
                   integrality test and chunk assembler), byte compare,
                   index/profile/floor/cap/manifest checks
  selftest         synthetic HDF5 round trip and rejection tests

Source variable: ``data`` (long_name '0-255 Brightness Temperature', float32
little-endian, shape (time=1, yc=3000, xc=4999), chunks (1, 793, 1322) with
shuffle(4) + deflate, indexed by a version-1 chunk B-tree).  Every in-grid
value must be an exact integer in 0..255 (anything else, including the
-9999 _FillValue, NaN or a fraction, is fatal); the padding of the edge chunks
beyond row 2999 / column 4998 must hold only the HDF5 fill value 9.969e36 and
is discarded.  The grid is written unchanged in stored row-major (yc, xc)
order as uint8.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import itertools
import json
import re
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8"
SERIES_ID = "lw_ir_brightness_count_u8"
BUCKET = "https://noaa-gmgsi-pds.s3.amazonaws.com"
HDF5_SIGNATURE = h5lite.HDF5_SIGNATURE
F32_LE = bytes.fromhex("11201f000400000000002000170800177f000000")
LONG_NAME = "0-255 Brightness Temperature"
FILL_ATTR = -9999.0
PAD_VALUE = struct.unpack("<f", struct.pack("<I", 0x7CF00000))[0]  # netCDF default float fill 9.969e36
EXPECTED_LINKS = {"data", "lat", "lon", "time", "xc", "yc"}
N_SELECTED = 47


class Geometry:
    def __init__(self, ny: int, nx: int, cr: int, cc: int):
        self.ny, self.nx, self.cr, self.cc = ny, nx, cr, cc

    def lattice(self) -> set[tuple[int, int]]:
        return {(r, c) for r in range(0, self.ny, self.cr) for c in range(0, self.nx, self.cc)}


REAL = Geometry(3000, 4999, 793, 1322)

# Degeneracy thresholds (build, verify and check-downloads alike).
MIN_DISTINCT = 64
MAX_TOP_SHARE = 0.80
MAX_ZERO_SHARE = 0.005      # value 0 = no satellite coverage (outage); normal mosaics have none
LONG_RUN = 32               # horizontal run length counted as "constant area"
MAX_LONG_RUN_SHARE = 0.05   # normal mosaics ~0.5-1.5 % (polar 255 caps); outage hour 2021071518: 13.2 %
_RUN_RE = re.compile(rb"(.)\1{%d,}" % (LONG_RUN - 1), re.DOTALL)


class RecipeError(Exception):
    pass


# ------------------------------------------------------------- selection
def load_selection(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "selection.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["month", "target_hour", "stamp", "fallback_steps", "key", "size", "etag_md5",
            "last_modified", "day_median_size"]
    if header != want:
        raise RecipeError(f"selection.tsv header {header} != {want}")
    out = []
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t")))
        stamp = row["stamp"]
        key = f"GMGSI_LW/{stamp[0:4]}/{stamp[4:6]}/{stamp[6:8]}/{stamp[8:10]}/GLOBCOMPLIR_nc.{stamp}"
        if row["key"] != key or not re.fullmatch(r"[0-9a-f]{32}", row["etag_md5"]):
            raise RecipeError(f"malformed selection row {line!r}")
        out.append({
            "stamp": stamp,
            "key": key,
            "filename": f"GLOBCOMPLIR_nc.{stamp}",
            "url": f"{BUCKET}/{key}",
            "size": int(row["size"]),
            "md5": row["etag_md5"],
            "time": f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}T{stamp[8:10]}:00:00",
            "month": row["month"],
        })
    stamps = [e["stamp"] for e in out]
    if len(out) != N_SELECTED or stamps != sorted(set(stamps)):
        raise RecipeError(f"selection.tsv must list {N_SELECTED} unique stamps in order")
    if not ("2021071200" <= stamps[0] and stamps[-1] <= "2025060320"):
        raise RecipeError("selection leaves the legacy GLOBCOMPLIR_nc period")
    return out


def sample_name(entry: dict) -> str:
    return f"{entry['filename']}.u8"


def file_path(downloads: Path, entry: dict) -> Path:
    return downloads / "files" / entry["filename"]


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- decode
def _check_globals(f: h5lite.H5File, entry: dict) -> dict:
    g = f.attributes(f.root_addr)
    expect = {"instrument_name": "GLOBCOMPLIR", "Source": "McIDAS Area File",
              "Conventions": "CF-1.4", "time_coverage_start": entry["time"]}
    for key, value in expect.items():
        if g.get(key) != value:
            raise RecipeError(f"{entry['filename']}: global {key}={g.get(key)!r}, expected {value!r}")
    return g


def _links(f: h5lite.H5File, mode: str, name: str) -> dict[str, int]:
    if mode == "build":
        links = f.links(f.root_addr, "name")
    else:
        # verify: decode the root group's compact Link messages directly and
        # require that no dense (fractal heap) link storage is in use.
        links = {}
        for kind, _flags, payload in f.messages(f.root_addr):
            if kind == h5lite.MSG_LINK_INFO:
                pos = 2 + (8 if payload[1] & 0x01 else 0)
                if struct.unpack_from("<Q", payload, pos)[0] != h5lite.UNDEF:
                    raise RecipeError(f"{name}: unexpected dense link storage")
            elif kind == h5lite.MSG_LINK:
                lname, target = h5lite.decode_link(payload)
                if lname in links:
                    raise RecipeError(f"{name}: duplicate link {lname}")
                links[lname] = target
    if set(links) != EXPECTED_LINKS:
        raise RecipeError(f"{name}: root links {sorted(links)} != {sorted(EXPECTED_LINKS)}")
    return links


def _variable(f: h5lite.H5File, addr: int, geo: Geometry, name: str) -> dict:
    ds = f.dataset(addr)
    if ds["shape"] != (1, geo.ny, geo.nx):
        raise RecipeError(f"{name}: data shape {ds['shape']} != (1, {geo.ny}, {geo.nx})")
    if ds["datatype"] != F32_LE:
        raise RecipeError(f"{name}: data datatype {ds['datatype'].hex()} is not IEEE float32 little-endian")
    if ds["layout_class"] != 2 or tuple(ds["chunk_dims"]) != (1, geo.cr, geo.cc, 4):
        raise RecipeError(f"{name}: unexpected layout {ds['layout_class']} {ds.get('chunk_dims')}")
    pipeline = [(fid, vals[:1]) for fid, _fl, vals in ds["filters"]]
    if len(pipeline) != 2 or pipeline[0] != (2, (4,)) or pipeline[1][0] != 1:
        raise RecipeError(f"{name}: filter pipeline {ds['filters']} is not shuffle(4)+deflate")
    attrs = f.attributes(addr)
    if attrs.get("long_name") != LONG_NAME or attrs.get("units") != "none" \
            or attrs.get("_FillValue") != [FILL_ATTR]:
        raise RecipeError(f"{name}: data attributes {attrs.get('long_name')!r} {attrs.get('units')!r} "
                          f"{attrs.get('_FillValue')!r} differ from the legacy product")
    for banned in ("scale_factor", "add_offset"):
        if banned in attrs:
            raise RecipeError(f"{name}: unexpected {banned}")
    ds["deflate_level"] = ds["filters"][1][2][0] if ds["filters"][1][2] else None
    return ds


def _chunks(f: h5lite.H5File, ds: dict, geo: Geometry, name: str) -> list[tuple[int, int, int, int]]:
    entries, _final = f.chunk_index(ds["chunk_btree"], 4)
    out = []
    for size, mask, offsets, addr in entries:
        if mask != 0:
            raise RecipeError(f"{name}: chunk {offsets} has filter mask {mask}")
        if offsets[0] != 0 or offsets[3] != 0:
            raise RecipeError(f"{name}: unexpected chunk offset {offsets}")
        if size <= 0 or addr == h5lite.UNDEF or addr + size > len(f.raw):
            raise RecipeError(f"{name}: chunk {offsets} extent outside file")
        out.append((offsets[1], offsets[2], addr, size))
    keys = [(r, c) for r, c, _a, _s in out]
    if len(keys) != len(set(keys)) or set(keys) != geo.lattice():
        raise RecipeError(f"{name}: chunk set does not equal the full {len(geo.lattice())}-chunk lattice")
    return out


def _inflate(raw: bytes, addr: int, size: int, expected: int, name: str) -> bytes:
    d = zlib.decompressobj()
    try:
        out = d.decompress(raw[addr:addr + size])
    except zlib.error as exc:
        raise RecipeError(f"{name}: deflate error at {addr}: {exc}") from exc
    if not d.eof or d.unused_data or len(out) != expected:
        raise RecipeError(f"{name}: chunk at {addr} inflated to {len(out)} bytes (expected {expected}) "
                          f"eof={d.eof} trailing={len(d.unused_data)}")
    return out


def _unshuffle_a(data: bytes, n: int) -> array:
    lanes = bytearray(4 * n)
    for k in range(4):
        lanes[k::4] = data[k * n:(k + 1) * n]
    a = array("f")
    a.frombytes(bytes(lanes))
    if sys.byteorder != "little":
        a.byteswap()
    return a


def _unshuffle_b(data: bytes, n: int) -> array:
    mv = memoryview(data)
    inter = bytes(itertools.chain.from_iterable(zip(mv[0:n], mv[n:2 * n], mv[2 * n:3 * n], mv[3 * n:4 * n])))
    a = array("f")
    a.frombytes(inter)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def _to_u8_a(vals: array, name: str) -> bytes:
    try:
        ints = list(map(int, vals))
        out = bytes(ints)
    except (ValueError, OverflowError) as exc:
        raise RecipeError(f"{name}: in-grid value outside 0..255 or non-finite ({exc})") from exc
    if array("f", ints) != vals:
        raise RecipeError(f"{name}: non-integral in-grid value")
    return out


def _to_u8_b(vals: array, name: str) -> bytes:
    lo, hi = min(vals), max(vals)
    if not (0.0 <= lo and hi <= 255.0):  # NaN compares false -> rejected
        raise RecipeError(f"{name}: in-grid value range {lo}..{hi} outside 0..255")
    if not all(v.is_integer() for v in vals):
        raise RecipeError(f"{name}: non-integral in-grid value")
    return bytes(int(v) for v in vals)


def _check_pad(a: array, geo: Geometry, r0: int, c0: int, name: str) -> None:
    rows_in = min(geo.cr, geo.ny - r0)
    cols_in = min(geo.cc, geo.nx - c0)
    pad = set()
    if cols_in < geo.cc:
        for r in range(rows_in):
            pad.update(a[r * geo.cc + cols_in:(r + 1) * geo.cc])
    if rows_in < geo.cr:
        pad.update(a[rows_in * geo.cc:])
    if pad and pad != {PAD_VALUE}:
        raise RecipeError(f"{name}: edge-chunk padding holds {sorted(pad)[:4]} instead of the 9.969e36 fill")


def decode_file(raw: bytes, entry: dict, mode: str = "build", geo: Geometry = REAL) -> tuple[bytes, dict]:
    name = entry["filename"]
    if len(raw) != entry["size"]:
        raise RecipeError(f"{name}: size {len(raw)} != pinned {entry['size']}")
    try:
        f = h5lite.H5File(raw)
        _check_globals(f, entry)
        links = _links(f, mode, name)
        ds = _variable(f, links["data"], geo, name)
        chunks = _chunks(f, ds, geo, name)
        n = geo.cr * geo.cc
        img = bytearray(geo.ny * geo.nx)
        if mode == "build":
            # scatter chunks in B-tree order
            for r0, c0, addr, size in chunks:
                a = _unshuffle_a(_inflate(raw, addr, size, 4 * n, name), n)
                _check_pad(a, geo, r0, c0, name)
                cols = min(geo.cc, geo.nx - c0)
                for r in range(min(geo.cr, geo.ny - r0)):
                    seg = _to_u8_a(a[r * geo.cc:r * geo.cc + cols], name)
                    pos = (r0 + r) * geo.nx + c0
                    img[pos:pos + cols] = seg
        elif mode == "verify":
            # assemble band by band from the sorted lattice, appending rows
            by_key = {(r0, c0): (addr, size) for r0, c0, addr, size in chunks}
            out = bytearray()
            for r0 in range(0, geo.ny, geo.cr):
                band = []
                for c0 in range(0, geo.nx, geo.cc):
                    addr, size = by_key[(r0, c0)]
                    a = _unshuffle_b(_inflate(raw, addr, size, 4 * n, name), n)
                    _check_pad(a, geo, r0, c0, name)
                    band.append((c0, a))
                for r in range(min(geo.cr, geo.ny - r0)):
                    for c0, a in band:
                        cols = min(geo.cc, geo.nx - c0)
                        out += _to_u8_b(a[r * geo.cc:r * geo.cc + cols], name)
            if len(out) != len(img):
                raise RecipeError(f"{name}: verify assembly produced {len(out)} values")
            img = out
        else:
            raise RecipeError(f"unknown decode mode {mode}")
    except h5lite.H5Error as exc:
        raise RecipeError(f"{name}: HDF5 structure error: {exc}") from exc
    except (struct.error, IndexError, KeyError) as exc:
        raise RecipeError(f"{name}: malformed HDF5 ({type(exc).__name__}: {exc})") from exc
    meta = {"chunks": len(chunks), "deflate_level": ds["deflate_level"],
            "checked_metadata_blocks": f.checked_blocks}
    return bytes(img), meta


def profile(grid: bytes, name: str) -> dict:
    total = len(grid)
    counts = collections.Counter(grid)
    top_value, top_count = counts.most_common(1)[0]
    long_run = sum(m.end() - m.start() for m in _RUN_RE.finditer(grid))
    nonzero = [v for v in counts if v]
    stats = {
        "min": min(counts), "max": max(counts),
        "min_nonzero": min(nonzero) if nonzero else None,
        "distinct": len(counts),
        "top_value": top_value, "top_share": round(top_count / total, 6),
        "zero_share": round(counts.get(0, 0) / total, 6),
        "share_255": round(counts.get(255, 0) / total, 6),
        "long_run_share": round(long_run / total, 6),
    }
    if stats["distinct"] < MIN_DISTINCT:
        raise RecipeError(f"{name}: only {stats['distinct']} distinct counts (degenerate)")
    if top_count / total >= MAX_TOP_SHARE:
        raise RecipeError(f"{name}: value {top_value} fills {top_count / total:.3f} of the mosaic (degenerate)")
    if counts.get(0, 0) / total > MAX_ZERO_SHARE:
        raise RecipeError(f"{name}: zero (no-coverage) share {counts.get(0, 0) / total:.4f} > {MAX_ZERO_SHARE} "
                          "(satellite outage)")
    if long_run / total > MAX_LONG_RUN_SHARE:
        raise RecipeError(f"{name}: {long_run / total:.4f} of pixels lie in constant runs >= {LONG_RUN} "
                          f"(> {MAX_LONG_RUN_SHARE}; outage stripe or blank area)")
    return stats


# -------------------------------------------------------------- commands
def cmd_plan(args) -> None:
    downloads = Path(args.downloads)
    (downloads / "files").mkdir(parents=True, exist_ok=True)
    selection = load_selection(Path(args.recipe))
    lines = []
    finalized = 0
    for entry in selection:
        final = file_path(downloads, entry)
        part = final.with_name(final.name + ".part")
        if final.exists():
            if final.stat().st_size == entry["size"]:
                continue
            print(f"removing wrong-size {final.name} ({final.stat().st_size} != {entry['size']})")
            final.unlink()
        if part.exists():
            size = part.stat().st_size
            if size == entry["size"]:
                with part.open("rb") as fh:
                    head = fh.read(8)
                if head != HDF5_SIGNATURE:
                    print(f"removing non-HDF5 payload {part.name}")
                    part.unlink()
                else:
                    part.rename(final)
                    finalized += 1
                    continue
            elif size > entry["size"]:
                print(f"removing oversized {part.name} ({size} > {entry['size']})")
                part.unlink()
        lines.append(f'url = "{entry["url"]}"\noutput = "{part}"\n')
    Path(args.config).write_text("".join(lines), encoding="utf-8")
    print(f"plan: pinned={len(selection)} finalized_now={finalized} pending={len(lines)}")


def cmd_check_downloads(args) -> None:
    downloads = Path(args.downloads)
    selection = load_selection(Path(args.recipe))
    ledger = ["filename\tsize_bytes\tmd5"]
    for entry in selection:
        path = file_path(downloads, entry)
        if not path.is_file():
            raise RecipeError(f"missing download {path}")
        digest = md5_file(path)
        if digest != entry["md5"]:
            path.unlink()
            raise RecipeError(f"{entry['filename']}: md5 {digest} != pinned ETag {entry['md5']} (file removed)")
        grid, meta = decode_file(path.read_bytes(), entry, "build")
        stats = profile(grid, entry["filename"])
        ledger.append(f"{entry['filename']}\t{entry['size']}\t{digest}")
        print(f"ok {entry['filename']} chunks={meta['chunks']} distinct={stats['distinct']} "
              f"top={stats['top_value']}@{stats['top_share']:.4f} zero={stats['zero_share']:.4f} "
              f"runs={stats['long_run_share']:.4f}")
    (downloads / "md5.tsv").write_text("\n".join(ledger) + "\n", encoding="utf-8")
    print(f"check-downloads: {len(selection)} files valid; ledger written to {downloads / 'md5.tsv'}")


def _paths(args) -> tuple[Path, Path, Path, Path, Path]:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples = data_root / "samples" / DATASET_ID / SERIES_ID
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    filtered = data_root / "filtered" / DATASET_ID
    return data_root, downloads, samples, index, filtered


def _ledger_check(downloads: Path, selection: list[dict]) -> None:
    ledger_path = downloads / "md5.tsv"
    if not ledger_path.is_file():
        raise RecipeError("md5 ledger missing; run download.sh first")
    ledger = {}
    for line in ledger_path.read_text(encoding="utf-8").splitlines()[1:]:
        fname, size, digest = line.split("\t")
        ledger[fname] = (int(size), digest)
    for entry in selection:
        if ledger.get(entry["filename"]) != (entry["size"], entry["md5"]):
            raise RecipeError(f"{entry['filename']}: md5 ledger disagrees with selection.tsv")


STAT_KEYS = ("min", "max", "min_nonzero", "distinct", "top_value", "top_share", "zero_share",
             "share_255", "long_run_share")


def cmd_build(args) -> None:
    data_root, downloads, samples, index_path, filtered = _paths(args)
    recipe = Path(args.recipe)
    selection = load_selection(recipe)
    _ledger_check(downloads, selection)
    samples.mkdir(parents=True, exist_ok=True)
    for stale in samples.iterdir():
        stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)
    rows, per_file = [], []
    for entry in selection:
        raw = file_path(downloads, entry).read_bytes()
        digest = hashlib.md5(raw).hexdigest()
        if digest != entry["md5"]:
            raise RecipeError(f"{entry['filename']}: md5 mismatch against selection.tsv")
        grid, meta = decode_file(raw, entry, "build")
        stats = profile(grid, entry["filename"])
        out = samples / sample_name(entry)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_bytes(grid)
        tmp.rename(out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(grid),
            "value_count": len(grid),
            "shape": [REAL.ny, REAL.nx],
            "axes": ["yc", "xc"],
            "source_key": entry["key"],
            "source_md5": digest,
            "time_utc": entry["time"],
            "sample_sha256": hashlib.sha256(grid).hexdigest(),
            **{k: stats[k] for k in STAT_KEYS},
        }
        rows.append(row)
        per_file.append({"file": entry["filename"], **meta, **stats})
        print(f"sample {out.name} values={len(grid)} distinct={stats['distinct']} "
              f"range={stats['min']}..{stats['max']} top={stats['top_value']}@{stats['top_share']:.4f} "
              f"255={stats['share_255']:.4f} runs={stats['long_run_share']:.4f}")
    index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    totals = _totals(rows)
    (filtered / "ingest_stats.json").write_text(json.dumps({"totals": totals, "files": per_file}, indent=1),
                                                encoding="utf-8")
    print(f"build totals: {json.dumps(totals, sort_keys=True)}")
    _check_manifest(recipe, totals, strict=False)


def _totals(rows: list[dict]) -> dict:
    return {
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "max_top_share": max(r["top_share"] for r in rows),
        "max_long_run_share": max(r["long_run_share"] for r in rows),
        "max_share_255": max(r["share_255"] for r in rows),
        "hours_covered": len({r["time_utc"][11:13] for r in rows}),
    }


def _check_manifest(recipe: Path, totals: dict, strict: bool) -> None:
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len(manifest.get("series", [])) != 1:
        raise RecipeError("manifest must declare exactly one series " + SERIES_ID)
    s = series[0]
    ok = s.get("sample_count") == totals["samples"] and s.get("total_size_bytes") == totals["bytes"]
    msg = (f"manifest sample_count={s.get('sample_count')} total_size_bytes={s.get('total_size_bytes')} "
           f"realized samples={totals['samples']} bytes={totals['bytes']}")
    if not ok:
        if strict:
            raise RecipeError("manifest mismatch: " + msg)
        print("WARNING " + msg)
    else:
        print("manifest totals match realized output")


def cmd_verify(args) -> None:
    data_root, downloads, samples, index_path, _filtered = _paths(args)
    recipe = Path(args.recipe)
    selection = load_selection(recipe)
    _ledger_check(downloads, selection)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(selection):
        raise RecipeError(f"index has {len(rows)} rows, selection has {len(selection)}")
    expected_files = {sample_name(e) for e in selection}
    actual_files = {p.name for p in samples.iterdir()}
    if actual_files != expected_files:
        raise RecipeError(f"sample directory mismatch: extra={sorted(actual_files - expected_files)[:5]} "
                          f"missing={sorted(expected_files - actual_files)[:5]}")
    digests = set()
    for entry, row in zip(selection, rows):
        name = entry["filename"]
        raw = file_path(downloads, entry).read_bytes()
        digest = hashlib.md5(raw).hexdigest()
        if digest != entry["md5"] or digest != row.get("source_md5"):
            raise RecipeError(f"{name}: source md5 changed since build")
        grid, _meta = decode_file(raw, entry, "verify")
        stats = profile(grid, name)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(entry)}"
        if row.get("sample_path") != rel:
            raise RecipeError(f"{name}: unexpected sample_path {row.get('sample_path')}")
        stored = (data_root / rel).read_bytes()
        if stored != grid:
            raise RecipeError(f"{name}: sample bytes differ from the independent decode")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": REAL.ny * REAL.nx,
            "value_count": REAL.ny * REAL.nx, "shape": [REAL.ny, REAL.nx], "axes": ["yc", "xc"],
            "source_key": entry["key"], "time_utc": entry["time"],
            "sample_sha256": hashlib.sha256(stored).hexdigest(),
            **{k: stats[k] for k in STAT_KEYS},
        }
        for key, value in expect.items():
            if row.get(key) != value:
                raise RecipeError(f"{name}: index {key}={row.get(key)!r}, expected {value!r}")
        if expect["sample_sha256"] in digests:
            raise RecipeError(f"{name}: duplicate sample content")
        digests.add(expect["sample_sha256"])
        print(f"verified {rel} distinct={stats['distinct']} top={stats['top_value']}@{stats['top_share']:.4f} "
              f"zero={stats['zero_share']:.4f} runs={stats['long_run_share']:.4f}")
    totals = _totals(rows)
    if totals["values"] < 10_000 or totals["median_values"] < 1_000:
        raise RecipeError("primary floor not met")
    if totals["bytes"] > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")
    if totals["hours_covered"] != 24:
        raise RecipeError(f"selection covers {totals['hours_covered']} UTC hours, expected 24")
    _check_manifest(recipe, totals, strict=True)
    print(f"verify totals: {json.dumps(totals, sort_keys=True)}")


def cmd_selftest(_args) -> None:
    import selftest_h5

    selftest_h5.main()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--recipe", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--recipe", required=True)
    p.add_argument("--downloads", required=True)
    for cmd in ("build", "verify"):
        p = sub.add_parser(cmd)
        p.add_argument("--recipe", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    try:
        {
            "plan": cmd_plan,
            "check-downloads": cmd_check_downloads,
            "build": cmd_build,
            "verify": cmd_verify,
            "selftest": cmd_selftest,
        }[args.cmd](args)
    except RecipeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
