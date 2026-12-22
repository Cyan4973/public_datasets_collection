#!/usr/bin/env python3
"""NOAA@NSIDC G10022 ESSA AVCS film mosaics: vis_brightness_raw (uint8).

Sub-commands (all local-only except that ``plan`` writes a curl config that
download.sh feeds to curl):

  plan             finalize complete ``.part`` files, write a curl config for
                   the pinned files that are still missing
  check-downloads  size / sha256 / full semantic decode of every pinned file,
                   writes the sha256 ledger downloads/<id>/sha256.tsv
  build            decode vis_brightness_raw (name link index, assembler A)
                   and write one raw uint8 sample per file plus the index
  verify           re-decode independently (creation-order link index,
                   assembler B), byte-compare samples, re-check index/manifest
  selftest         synthetic HDF5 self-test (scripts/selftest_h5.py)

Pure standard library.  The pinned file list is ``selection.tsv`` in the
recipe directory.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "nsidc_g10022_poes_film_vis_brightness_counts_u8"
SERIES_ID = "vis_brightness_raw_u8"
BASE_URL = "https://noaadata.apps.nsidc.org/NOAA/G10022"
VARIABLE = "vis_brightness_raw"
U8_DATATYPE = bytes.fromhex("100000000100000000000800")  # fixed-point, LE, unsigned, size 1, precision 8
HDF5_SIGNATURE = h5lite.HDF5_SIGNATURE
FILENAME_RE = re.compile(r"^poes\.(ESSA-[3579])\.film\.north\.VIS\.(\d{4})\.(\d\d)\.(\d\d)\.nc$")
MIN_RAW_DIM = 2400  # high-resolution film-scan regime (see README)
EXPECTED_GLOBALS = {
    "media": "film_or_glossy_print",
    "instrument": "AVCS",
    "license": "No constraints on data access or use.",
    "data": "digitization of film or paper products",
    "creator_url": "https://doi.org/10.7265/N5PN93TV",
}
EXPECTED_VARIABLE_ATTRS = {
    "long_name": "Digitized raw brightness count",
    "_Unsigned": "true",
    "grid_mapping": "crs_raw",
}
MIN_DISTINCT = 32
MAX_TOP_SHARE = 0.90  # fatal (degenerate); the gate separately reports >= 0.80
FILL_WARN_SHARE = 0.80


class RecipeError(RuntimeError):
    pass


# --------------------------------------------------------------- selection
def load_selection(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "selection.tsv"
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["month", "filename", "size_bytes", "ny", "nx", "sha256"]:
        raise RecipeError(f"unexpected selection.tsv header {header}")
    out = []
    seen_months = set()
    for line in lines[1:]:
        if not line.strip():
            continue
        month, filename, size, ny, nx, sha = (line.split("\t") + [""])[:6]
        m = FILENAME_RE.match(filename)
        if not m:
            raise RecipeError(f"selection: unexpected filename {filename}")
        sat, year, mon, day = m.groups()
        if month != f"{year}_{mon}":
            raise RecipeError(f"selection: month {month} does not match {filename}")
        if month in seen_months:
            raise RecipeError(f"selection: duplicate month {month}")
        seen_months.add(month)
        ny_i, nx_i = int(ny), int(nx)
        if min(ny_i, nx_i) < MIN_RAW_DIM:
            raise RecipeError(f"selection: {filename} below the high-resolution scan regime")
        if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise RecipeError(f"selection: bad sha256 for {filename}")
        out.append({
            "month": month,
            "filename": filename,
            "size": int(size),
            "ny": ny_i,
            "nx": nx_i,
            "sha256": sha,
            "satellite": sat,
            "date": f"{year}-{mon}-{day}",
            "url": f"{BASE_URL}/{month}/{filename}",
        })
    if [e["month"] for e in out] != sorted(seen_months):
        raise RecipeError("selection.tsv is not sorted by month")
    return out


def sample_name(entry: dict) -> str:
    return f"{entry['date']}_{entry['satellite']}_{entry['ny']}x{entry['nx']}.u8"


def file_path(downloads: Path, entry: dict) -> Path:
    return downloads / "files" / entry["filename"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ decode
def _check_globals(f: h5lite.H5File, entry: dict) -> dict:
    g = f.attributes(f.root_addr)
    for key, value in EXPECTED_GLOBALS.items():
        if g.get(key) != value:
            raise RecipeError(f"{entry['filename']}: global {key}={g.get(key)!r}, expected {value!r}")
    for key in ("platform", "satellite"):
        if g.get(key) != entry["satellite"]:
            raise RecipeError(f"{entry['filename']}: global {key}={g.get(key)!r} != {entry['satellite']}")
    if g.get("id") != entry["filename"]:
        raise RecipeError(f"{entry['filename']}: global id={g.get('id')!r}")
    start = str(g.get("time_coverage_start", ""))
    try:
        start_date = dt.date.fromisoformat(start[:10])
    except ValueError as exc:
        raise RecipeError(f"{entry['filename']}: bad time_coverage_start {start!r}") from exc
    lag = (start_date - dt.date.fromisoformat(entry["date"])).days
    if not 0 <= lag <= 3:
        raise RecipeError(f"{entry['filename']}: time_coverage_start {start} is {lag} days from the filename date")
    return {
        "time_coverage_start": start,
        "time_coverage_end": str(g.get("time_coverage_end", "")),
        "nc_properties": str(g.get("_NCProperties", "")),
        "date_created": str(g.get("date_created", "")),
    }


def _variable_header(f: h5lite.H5File, addr: int, entry: dict) -> tuple[dict, dict]:
    ds = f.dataset(addr)
    attrs = f.attributes(addr)
    name = entry["filename"]
    for key, value in EXPECTED_VARIABLE_ATTRS.items():
        if attrs.get(key) != value:
            raise RecipeError(f"{name}: {VARIABLE}.{key}={attrs.get(key)!r}, expected {value!r}")
    for forbidden in ("_FillValue", "scale_factor", "add_offset", "missing_value"):
        if forbidden in attrs:
            raise RecipeError(f"{name}: {VARIABLE} unexpectedly carries {forbidden}")
    if ds["datatype"][:12] != U8_DATATYPE or len(ds["datatype"]) != 12:
        raise RecipeError(f"{name}: {VARIABLE} datatype {ds['datatype'].hex()} is not little-endian unsigned 8-bit")
    if ds["shape"] != (1, entry["ny"], entry["nx"]):
        raise RecipeError(f"{name}: {VARIABLE} shape {ds['shape']} != pinned (1, {entry['ny']}, {entry['nx']})")
    if ds["layout_class"] != 2:
        raise RecipeError(f"{name}: {VARIABLE} is not chunked")
    cdims = tuple(ds["chunk_dims"])
    if len(cdims) != 4 or cdims[0] != 1 or cdims[3] != 1 or cdims[1] < 1 or cdims[2] < 1:
        raise RecipeError(f"{name}: unexpected chunk dims {cdims}")
    filters = ds["filters"]
    if len(filters) != 2 or filters[0][0] != 2 or tuple(filters[0][2]) != (1,) or filters[1][0] != 1 \
            or len(filters[1][2]) != 1 or not 1 <= filters[1][2][0] <= 9:
        raise RecipeError(f"{name}: unexpected filter pipeline {filters} (want shuffle(1 byte) + deflate)")
    meta = {
        "chunk_rows": cdims[1],
        "chunk_cols": cdims[2],
        "deflate_level": filters[1][2][0],
        "icent": attrs.get("icent", [None])[0],
        "jcent": attrs.get("jcent", [None])[0],
        "image_radius": attrs.get("image_radius", [None])[0],
        "rotation_deg": attrs.get("rotation_deg", [None])[0],
    }
    return ds, meta


def _inflate(raw: bytes, addr: int, size: int, expected: int, name: str) -> bytes:
    if addr == h5lite.UNDEF or addr + size > len(raw) or size <= 0:
        raise RecipeError(f"{name}: chunk extent out of file")
    d = zlib.decompressobj()
    try:
        out = d.decompress(raw[addr:addr + size]) + d.flush()
    except zlib.error as exc:
        raise RecipeError(f"{name}: chunk at {addr} does not inflate: {exc}") from exc
    if not d.eof or d.unused_data:
        raise RecipeError(f"{name}: chunk at {addr} is truncated or has trailing bytes")
    if len(out) != expected:
        raise RecipeError(f"{name}: chunk at {addr} inflates to {len(out)} bytes, expected {expected}")
    # Shuffle with element size 1 is the identity permutation.
    return out


def _chunk_entries(f: h5lite.H5File, ds: dict, entry: dict) -> list[tuple[int, int, int, int, int]]:
    """(row0, col0, stored size, filter mask, address) from the v1 chunk B-tree."""
    entries, _final = f.chunk_index(ds["chunk_btree"], 4)
    out = []
    for size, mask, offsets, addr in entries:
        if mask != 0:
            raise RecipeError(f"{entry['filename']}: chunk {offsets} has filter mask {mask}")
        if offsets[0] != 0 or offsets[3] != 0:
            raise RecipeError(f"{entry['filename']}: chunk offsets {offsets} outside the time/element axes")
        out.append((offsets[1], offsets[2], size, mask, addr))
    return out


def assemble_a(raw: bytes, chunks: list, ny: int, nx: int, cr: int, cc: int, name: str) -> bytes:
    """Build assembler: scatter chunks in B-tree order into a row-major grid."""
    grid = bytearray(ny * nx)
    filled = set()
    for r0, c0, size, _mask, addr in chunks:
        if r0 % cr or c0 % cc or r0 >= ny or c0 >= nx:
            raise RecipeError(f"{name}: misaligned chunk offset ({r0}, {c0})")
        if (r0, c0) in filled:
            raise RecipeError(f"{name}: duplicate chunk ({r0}, {c0})")
        filled.add((r0, c0))
        buf = _inflate(raw, addr, size, cr * cc, name)
        rows = min(cr, ny - r0)
        cols = min(cc, nx - c0)
        for r in range(rows):
            dst = (r0 + r) * nx + c0
            grid[dst:dst + cols] = buf[r * cc:r * cc + cols]
    need = -(-ny // cr) * -(-nx // cc)
    if len(filled) != need:
        raise RecipeError(f"{name}: {len(filled)} chunks present, {need} required (no fill substitution)")
    return bytes(grid)


def assemble_b(raw: bytes, chunks: list, ny: int, nx: int, cr: int, cc: int, name: str) -> bytes:
    """Verify assembler: walk the expected chunk lattice row band by row band."""
    by_offset = {}
    for r0, c0, size, _mask, addr in chunks:
        if (r0, c0) in by_offset:
            raise RecipeError(f"{name}: duplicate chunk ({r0}, {c0})")
        by_offset[(r0, c0)] = (addr, size)
    lattice = [(r0, c0) for r0 in range(0, ny, cr) for c0 in range(0, nx, cc)]
    if sorted(by_offset) != lattice:
        raise RecipeError(f"{name}: chunk set does not match the {len(lattice)}-chunk lattice")
    out = []
    for r0 in range(0, ny, cr):
        band = [_inflate(raw, *by_offset[(r0, c0)], cr * cc, name) for c0 in range(0, nx, cc)]
        for r in range(min(cr, ny - r0)):
            row = b"".join(buf[r * cc:(r + 1) * cc] for buf in band)
            out.append(row[:nx])
    grid = b"".join(out)
    if len(grid) != ny * nx:
        raise RecipeError(f"{name}: assembled {len(grid)} bytes, expected {ny * nx}")
    return grid


def decode_file(raw: bytes, entry: dict, mode: str = "build") -> tuple[bytes, dict]:
    name = entry["filename"]
    if len(raw) != entry["size"]:
        raise RecipeError(f"{name}: size {len(raw)} != pinned {entry['size']}")
    if raw[:8] != HDF5_SIGNATURE:
        raise RecipeError(f"{name}: missing HDF5 signature")
    try:
        f = h5lite.H5File(raw)
        meta = _check_globals(f, entry)
        index = "name" if mode == "build" else "creation_order"
        links = f.links(f.root_addr, index)
        if VARIABLE not in links:
            raise RecipeError(f"{name}: no {VARIABLE} link")
        ds, vmeta = _variable_header(f, links[VARIABLE], entry)
        chunks = _chunk_entries(f, ds, entry)
        assemble = assemble_a if mode == "build" else assemble_b
        grid = assemble(raw, chunks, entry["ny"], entry["nx"], vmeta["chunk_rows"], vmeta["chunk_cols"], name)
    except h5lite.H5Error as exc:
        raise RecipeError(f"{name}: HDF5 structure error: {exc}") from exc
    meta.update(vmeta)
    meta["superblock_version"] = f.superblock_version
    meta["chunks"] = len(chunks)
    meta["checked_metadata_blocks"] = f.checked_blocks
    return grid, meta


def profile(grid: bytes, name: str) -> dict:
    counts = collections.Counter(grid)
    total = len(grid)
    top_value, top_count = counts.most_common(1)[0]
    stats = {
        "min": min(counts),
        "max": max(counts),
        "distinct": len(counts),
        "top_value": top_value,
        "top_share": round(top_count / total, 6),
        "mean": round(sum(v * c for v, c in counts.items()) / total, 4),
    }
    if stats["distinct"] < MIN_DISTINCT:
        raise RecipeError(f"{name}: only {stats['distinct']} distinct counts (degenerate)")
    if top_count / total >= MAX_TOP_SHARE:
        raise RecipeError(f"{name}: value {top_value} fills {top_count / total:.3f} of the image (degenerate)")
    return stats


# --------------------------------------------------------------- commands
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
                    if fh.read(8) != HDF5_SIGNATURE:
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
    ledger = ["filename\tsize_bytes\tsha256"]
    for entry in selection:
        path = file_path(downloads, entry)
        if not path.is_file():
            raise RecipeError(f"missing download {path}")
        digest = sha256_file(path)
        if entry["sha256"] and digest != entry["sha256"]:
            path.unlink()
            raise RecipeError(f"{entry['filename']}: sha256 {digest} != pinned {entry['sha256']} (file removed)")
        grid, meta = decode_file(path.read_bytes(), entry, "build")
        stats = profile(grid, entry["filename"])
        ledger.append(f"{entry['filename']}\t{entry['size']}\t{digest}")
        print(f"ok {entry['filename']} {entry['ny']}x{entry['nx']} chunks={meta['chunks']} "
              f"distinct={stats['distinct']} top={stats['top_value']}@{stats['top_share']:.3f} "
              f"sha256={digest[:16]}{'' if entry['sha256'] else ' (unpinned)'}")
    (downloads / "sha256.tsv").write_text("\n".join(ledger) + "\n", encoding="utf-8")
    print(f"check-downloads: {len(selection)} files valid; ledger written to {downloads / 'sha256.tsv'}")


def _paths(args) -> tuple[Path, Path, Path, Path, Path]:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples = data_root / "samples" / DATASET_ID / SERIES_ID
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    filtered = data_root / "filtered" / DATASET_ID
    return data_root, downloads, samples, index, filtered


def _ledger_check(downloads: Path, selection: list[dict]) -> None:
    ledger_path = downloads / "sha256.tsv"
    if not ledger_path.is_file():
        raise RecipeError("sha256 ledger missing; run download.sh first")
    ledger = {}
    for line in ledger_path.read_text(encoding="utf-8").splitlines()[1:]:
        name, size, digest = line.split("\t")
        ledger[name] = (int(size), digest)
    for entry in selection:
        if entry["filename"] not in ledger:
            raise RecipeError(f"{entry['filename']} not in sha256 ledger")
        size, digest = ledger[entry["filename"]]
        if size != entry["size"] or (entry["sha256"] and digest != entry["sha256"]):
            raise RecipeError(f"{entry['filename']}: ledger disagrees with selection.tsv")


def cmd_build(args) -> None:
    data_root, downloads, samples, index_path, filtered = _paths(args)
    recipe = Path(args.recipe)
    selection = load_selection(recipe)
    _ledger_check(downloads, selection)
    samples.mkdir(parents=True, exist_ok=True)
    for stale in samples.glob("*.u8"):
        stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)
    rows = []
    per_file = []
    for entry in selection:
        src = file_path(downloads, entry)
        raw = src.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if entry["sha256"] and digest != entry["sha256"]:
            raise RecipeError(f"{entry['filename']}: sha256 mismatch against selection.tsv")
        grid, meta = decode_file(raw, entry, "build")
        stats = profile(grid, entry["filename"])
        out = samples / sample_name(entry)
        out.write_bytes(grid)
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
            "shape": [entry["ny"], entry["nx"]],
            "axes": ["raw_y", "raw_x"],
            "source_file": entry["filename"],
            "source_sha256": digest,
            "satellite": entry["satellite"],
            "file_date": entry["date"],
            "sample_sha256": hashlib.sha256(grid).hexdigest(),
            **{k: stats[k] for k in ("min", "max", "distinct", "top_value", "top_share")},
        }
        rows.append(row)
        per_file.append({"file": entry["filename"], **meta, **stats})
        warn = " FILL_WARNING" if stats["top_share"] >= FILL_WARN_SHARE else ""
        print(f"sample {out.name} values={len(grid)} distinct={stats['distinct']} "
              f"range={stats['min']}..{stats['max']} top={stats['top_value']}@{stats['top_share']:.3f}{warn}")
    index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    totals = {
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "max_top_share": max(r["top_share"] for r in rows),
        "satellites": dict(collections.Counter(r["satellite"] for r in rows)),
    }
    (filtered / "ingest_stats.json").write_text(json.dumps({"totals": totals, "files": per_file}, indent=1), encoding="utf-8")
    print(f"build totals: {json.dumps(totals, sort_keys=True)}")
    _check_manifest(recipe, totals, strict=False)


def _check_manifest(recipe: Path, totals: dict, strict: bool) -> None:
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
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
    data_root, downloads, samples, index_path, filtered = _paths(args)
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
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row["source_sha256"] or (entry["sha256"] and digest != entry["sha256"]):
            raise RecipeError(f"{name}: source sha256 changed since build")
        grid, _meta = decode_file(raw, entry, "verify")
        stats = profile(grid, name)
        sample = data_root / row["sample_path"]
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(entry)}":
            raise RecipeError(f"{name}: unexpected sample_path {row['sample_path']}")
        stored = sample.read_bytes()
        if stored != grid:
            raise RecipeError(f"{name}: sample bytes differ from the independent decode")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(grid),
            "value_count": entry["ny"] * entry["nx"], "shape": [entry["ny"], entry["nx"]],
            "source_file": name, "satellite": entry["satellite"], "file_date": entry["date"],
            "sample_sha256": hashlib.sha256(stored).hexdigest(),
            **{k: stats[k] for k in ("min", "max", "distinct", "top_value", "top_share")},
        }
        for key, value in expect.items():
            if row.get(key) != value:
                raise RecipeError(f"{name}: index {key}={row.get(key)!r}, expected {value!r}")
        if expect["sample_sha256"] in digests:
            raise RecipeError(f"{name}: duplicate sample content")
        digests.add(expect["sample_sha256"])
        print(f"verified {sample.name} distinct={stats['distinct']} top={stats['top_value']}@{stats['top_share']:.3f}")
    totals = {
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
    }
    if totals["values"] < 10_000 or sorted(r["value_count"] for r in rows)[len(rows) // 2] < 1_000:
        raise RecipeError("primary floor not met")
    if totals["bytes"] > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")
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
    for name in ("build", "verify"):
        p = sub.add_parser(name)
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
