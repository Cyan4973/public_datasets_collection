#!/usr/bin/env python3
"""10x Chromium 3' v3/v3.1 filtered_feature_bc_matrix -> per-library uint16 UMI counts.

Subcommands:
  check-pages  validate the pinned Wayback license snapshots (download.sh)
  check-tar    validate one downloaded tarball semantically (download.sh)
  build        decode every library and emit samples + index + stats
  verify       independently re-derive every sample and check the index
  selftest     exercise both decoders on a synthetic tarball

Pure standard library. One sample = every nonzero 'Gene Expression' entry of
one library's Cell Ranger filtered matrix (matrix.mtx.gz, Matrix Market
coordinate integer), in the stored file order, never re-sorted: column-major
by cell barcode; within each cell the feature rows are strictly monotonic in
one direction per library (descending in the 10 Gene-Expression-only Cell
Ranger 3.0.0/3.0.2 libraries, ascending in the 12 others). Build and verify
both derive that direction per library, fail on any non-monotonic cell or a
library mixing directions, and record it in the index. Rows whose features.tsv.gz
feature_type (column 3) is not 'Gene Expression' (Antibody Capture etc.) are
dropped. Values must satisfy 1 <= v <= 65535; anything else is fatal (no
clipping). The entry count must equal the Matrix Market header nnz.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "tenx_chromium_3p_v3_filtered_umi_counts_u16"
SERIES_ID = "chromium_3p_gex_umi_count_u16"
MEMBERS = ("matrix.mtx.gz", "features.tsv.gz", "barcodes.tsv.gz")
MM_HEADER = b"%%MatrixMarket matrix coordinate integer general"
GEX = b"Gene Expression"
ALLOWED_TYPES = {b"Gene Expression", b"Antibody Capture", b"CRISPR Guide Capture", b"Custom"}
MIN_GENE_ROWS = 20_000
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
MIN_VALUES = 100_000
LICENSE_RE = re.compile(
    r"This dataset is licensed under the Creative Commons Attribution 4\.0 "
    r"International \( ?CC BY 4\.0 ?\) ?license"
)
CHUNK = 1 << 22
BASE_URL = "https://cf.10xgenomics.com/samples/cell-exp"


class MtxError(Exception):
    pass


def read_tsv(path: Path) -> list[list[str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rows.append(line.split("\t"))
    return rows


def libraries(recipe_scripts: Path) -> list[dict]:
    out = []
    for lib, ver, slug, size, etag, sha in read_tsv(recipe_scripts / "libraries.tsv"):
        out.append({"lib": lib, "ver": ver, "slug": slug, "size": int(size), "etag": etag, "sha": sha})
    return out


def tar_name(lib: str) -> str:
    return f"{lib}_filtered_feature_bc_matrix.tar.gz"


def source_url(lib: dict) -> str:
    return f"{BASE_URL}/{lib['ver']}/{lib['lib']}/{tar_name(lib['lib'])}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def page_plain(text: str) -> str:
    text = re.sub(r"(?s)<(style|script)[^>]*>.*?</\1>", "", text)
    text = re.sub(r"(?s)<!--.*?-->|<[^>]*>", " ", text)
    return re.sub(r"\s+", " ", text)


# ------------------------------------------------------------ build decoder

def open_members(tar_path: Path) -> dict[str, bytes]:
    """Random-access read of the three members (compressed bytes)."""
    with tarfile.open(tar_path, "r:gz") as t:
        files = {}
        for m in t.getmembers():
            if m.isdir():
                continue
            if not m.isfile():
                raise MtxError(f"{tar_path.name}: non-regular member {m.name}")
            parts = m.name.split("/")
            if len(parts) != 2 or parts[0] != "filtered_feature_bc_matrix" or parts[1] not in MEMBERS:
                raise MtxError(f"{tar_path.name}: unexpected member {m.name}")
            if parts[1] in files:
                raise MtxError(f"{tar_path.name}: duplicate member {m.name}")
            files[parts[1]] = t.extractfile(m).read()
    missing = [n for n in MEMBERS if n not in files]
    if missing:
        raise MtxError(f"{tar_path.name}: missing members {missing}")
    return files


def feature_types(features_gz: bytes) -> list[bytes]:
    types = []
    for line in gzip.decompress(features_gz).splitlines():
        cols = line.split(b"\t")
        if len(cols) < 3:
            raise MtxError(f"features.tsv.gz row with {len(cols)} columns")
        ft = cols[2].strip()
        if ft not in ALLOWED_TYPES:
            raise MtxError(f"unknown feature_type {ft!r}")
        types.append(ft)
    return types


def count_lines_gz(data_gz: bytes) -> int:
    return sum(1 for line in gzip.decompress(data_gz).splitlines() if line.strip())


def decode_library(tar_path: Path) -> tuple[array, dict]:
    files = open_members(tar_path)
    ftypes = feature_types(files["features.tsv.gz"])
    n_barcodes = count_lines_gz(files["barcodes.tsv.gz"])
    # mask[0] = 2 and any index outside 1..nrows trips the check below.
    mask = bytearray([2]) + bytearray(1 if t == GEX else 0 for t in ftypes)
    n_gene_rows = sum(1 for t in ftypes if t == GEX)
    if n_gene_rows < MIN_GENE_ROWS:
        raise MtxError(f"{tar_path.name}: only {n_gene_rows} Gene Expression features")
    meta = {}
    out = array("H")
    append = out.append
    with gzip.GzipFile(fileobj=io.BytesIO(files["matrix.mtx.gz"])) as fh:
        first = fh.readline().rstrip(b"\r\n")
        if first != MM_HEADER:
            raise MtxError(f"{tar_path.name}: Matrix Market header {first!r}")
        line = fh.readline()
        while line.startswith(b"%"):
            m = re.match(rb"%metadata_json:\s*(\{.*\})\s*$", line)
            if m:
                meta = json.loads(m.group(1))
            line = fh.readline()
        dims = line.split()
        if len(dims) != 3:
            raise MtxError(f"{tar_path.name}: bad dims line {line!r}")
        nrows, ncols, nnz = (int(x) for x in dims)
        if nrows != len(ftypes) or ncols != n_barcodes:
            raise MtxError(f"{tar_path.name}: dims {nrows}x{ncols} vs {len(ftypes)} features x {n_barcodes} barcodes")
        entries = 0
        dropped = 0
        last_col = 0
        prev_row = 0
        n_asc = 0
        n_desc = 0
        carry = b""
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            buf = carry + block
            lines = buf.split(b"\n")
            carry = lines.pop()
            for ln in lines:
                r, c, v = ln.split(b" ")
                ri = int(r)
                if ri < 1:
                    raise MtxError(f"{tar_path.name}: row index {ri}")
                k = mask[ri]  # IndexError if ri > nrows
                ci = int(c)
                if ci == last_col:
                    if ri > prev_row:
                        n_asc += 1
                    elif ri < prev_row:
                        n_desc += 1
                    else:
                        raise MtxError(f"{tar_path.name}: duplicate row {ri} in column {ci}")
                elif ci < last_col or ci > ncols:
                    raise MtxError(f"{tar_path.name}: column {ci} out of order/range")
                last_col = ci
                prev_row = ri
                if k == 1:
                    vi = int(v)
                    if vi < 1 or vi > 65535:
                        raise MtxError(f"{tar_path.name}: value {vi} outside [1, 65535]")
                    append(vi)
                else:
                    dropped += 1
            entries += len(lines)
        if carry.strip():
            raise MtxError(f"{tar_path.name}: trailing data without newline")
    if entries != nnz:
        raise MtxError(f"{tar_path.name}: {entries} entries, header nnz {nnz}")
    if n_asc and n_desc:
        raise MtxError(f"{tar_path.name}: within-cell row order not monotonic in one direction "
                       f"({n_asc} ascending, {n_desc} descending steps)")
    if not (n_asc or n_desc):
        raise MtxError(f"{tar_path.name}: no multi-entry cell")
    if sys.byteorder != "little":
        out.byteswap()
    info = {
        "nrows": nrows, "ncols": ncols, "nnz_total": nnz, "nnz_non_gex_dropped": dropped,
        "n_gene_features": n_gene_rows, "n_barcodes": n_barcodes,
        "software_version": str(meta.get("software_version", "")),
        "feature_types": sorted({t.decode() for t in ftypes}),
        "within_cell_row_order": "ascending" if n_asc else "descending",
    }
    return out, info


def value_order(direction: str) -> str:
    return ("stored matrix.mtx.gz order, not re-sorted (column-major by cell barcode; "
            f"gene rows {direction} within each cell)")


def stats_of(raw: bytes) -> dict:
    vals = array("H")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    counts: dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    mode_v, mode_c = max(counts.items(), key=lambda kv: kv[1])
    return {
        "value_count": n,
        "min": min(counts),
        "max": max(counts),
        "distinct": len(counts),
        "frac_ones": counts.get(1, 0) / n if n else 0.0,
        "mode_value": mode_v,
        "mode_fraction": mode_c / n if n else 0.0,
        "mean": sum(v * c for v, c in counts.items()) / n if n else 0.0,
    }


# --------------------------------------------------------- verify decoder

def rederive(tar_path: Path) -> tuple[bytes, dict]:
    """Independent path: streaming tar ('r|gz'), zlib inflate of the matrix,
    text-based features parse, struct-free little-endian packing via
    int.to_bytes, and a row-set lookup instead of a byte mask."""
    blobs: dict[str, bytes] = {}
    with tarfile.open(tar_path, "r|gz") as t:
        for m in t:
            if m.isfile():
                blobs[m.name.rsplit("/", 1)[-1]] = t.extractfile(m).read()
    if sorted(blobs) != sorted(MEMBERS):
        raise SystemExit(f"FATAL: {tar_path.name}: members {sorted(blobs)}")
    feat = zlib.decompress(blobs["features.tsv.gz"], 47).decode("utf-8")
    gene_rows = set()
    n_feat = 0
    for i, line in enumerate(feat.split("\n")):
        if not line:
            continue
        n_feat += 1
        if line.split("\t")[2] == "Gene Expression":
            gene_rows.add(i + 1)
    d = zlib.decompressobj(47)
    out = bytearray()
    enc = {}
    carry = b""
    header_done = False
    dims = None
    count = 0
    steps = {"ascending": 0, "descending": 0}
    prev_col = b""
    prev_r = 0
    mv = memoryview(blobs["matrix.mtx.gz"])
    for off in range(0, len(mv), CHUNK * 4):
        buf = carry + d.decompress(mv[off: off + CHUNK * 4])
        parts = buf.split(b"\n")
        carry = parts.pop()
        start = 0
        if not header_done:
            while start < len(parts) and parts[start].startswith(b"%"):
                start += 1
            if start >= len(parts):
                carry = b"\n".join(parts) + b"\n" + carry
                continue
            dims = tuple(int(x) for x in parts[start].split())
            start += 1
            header_done = True
        for ln in parts[start:]:
            sp1 = ln.index(b" ")
            sp2 = ln.index(b" ", sp1 + 1)
            r = int(ln[:sp1])
            col = ln[sp1 + 1:sp2]
            if col == prev_col:
                if r == prev_r:
                    raise SystemExit(f"FATAL: {tar_path.name}: repeated row {r} in column {col!r}")
                steps["ascending" if r > prev_r else "descending"] += 1
            prev_col = col
            prev_r = r
            if r in gene_rows:
                tok = ln[sp2 + 1:]
                b = enc.get(tok)
                if b is None:
                    v = int(tok)
                    if not 1 <= v <= 65535:
                        raise SystemExit(f"FATAL: {tar_path.name}: value {v}")
                    b = v.to_bytes(2, "little")
                    enc[tok] = b
                out += b
            count += 1
    buf = carry + d.flush()
    if buf.strip():
        raise SystemExit(f"FATAL: {tar_path.name}: trailing matrix data")
    if not d.eof:
        raise SystemExit(f"FATAL: {tar_path.name}: truncated matrix.mtx.gz")
    if dims is None or dims[2] != count or dims[0] != n_feat:
        raise SystemExit(f"FATAL: {tar_path.name}: dims {dims} vs entries {count}, features {n_feat}")
    seen = [k for k, n in steps.items() if n]
    if len(seen) != 1:
        raise SystemExit(f"FATAL: {tar_path.name}: within-cell row steps {steps}")
    return bytes(out), {"nnz_total": count, "n_gene_features": len(gene_rows), "within_cell_row_order": seen[0]}


# ------------------------------------------------------------------ commands

def cmd_check_pages(args) -> int:
    libs = libraries(Path(args.scripts))
    pages_dir = Path(args.pages_dir)
    for lib in libs:
        page = pages_dir / f"{lib['slug']}.html"
        text = page.read_text(encoding="utf-8", errors="replace")
        plain = page_plain(text)
        if not LICENSE_RE.search(plain) or "https://creativecommons.org/licenses/by/4.0/" not in text:
            raise SystemExit(f"FATAL: CC BY 4.0 statement not found on {lib['slug']}")
        if source_url(lib) not in text:
            raise SystemExit(f"FATAL: page {lib['slug']} does not link {source_url(lib)}")
        if f"Cell Ranger {lib['ver']}" not in plain:
            raise SystemExit(f"FATAL: page {lib['slug']} does not state Cell Ranger {lib['ver']}")
        print(f"license_ok lib={lib['lib']} page={lib['slug']} license=CC-BY-4.0 cellranger={lib['ver']}")
    return 0


def cmd_check_tar(args) -> int:
    path = Path(args.tar)
    with path.open("rb") as fh:
        if fh.read(3) != b"\x1f\x8b\x08":
            raise SystemExit(f"FATAL: {path.name} is not gzip")
    # Full outer gzip integrity (CRC/length) at C speed.
    d = zlib.decompressobj(31)
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            d.decompress(block)
    if not d.eof:
        raise SystemExit(f"FATAL: {path.name}: truncated gzip stream")
    files = open_members(path)
    ftypes = feature_types(files["features.tsv.gz"])
    ngex = sum(1 for t in ftypes if t == GEX)
    if ngex < MIN_GENE_ROWS:
        raise SystemExit(f"FATAL: {path.name}: only {ngex} Gene Expression features")
    nbc = count_lines_gz(files["barcodes.tsv.gz"])
    head = zlib.decompressobj(31).decompress(files["matrix.mtx.gz"][: 1 << 16])
    lines = head.split(b"\n")
    if lines[0].rstrip(b"\r") != MM_HEADER:
        raise SystemExit(f"FATAL: {path.name}: Matrix Market header {lines[0][:80]!r}")
    i = 1
    meta = {}
    while lines[i].startswith(b"%"):
        m = re.match(rb"%metadata_json:\s*(\{.*\})\s*$", lines[i])
        if m:
            meta = json.loads(m.group(1))
        i += 1
    nrows, ncols, nnz = (int(x) for x in lines[i].split())
    if nrows != len(ftypes) or ncols != nbc or nnz < 100_000:
        raise SystemExit(f"FATAL: {path.name}: dims {nrows} {ncols} {nnz} vs {len(ftypes)} features {nbc} barcodes")
    sv = str(meta.get("software_version", ""))
    if not sv.endswith(args.ver):
        print(f"WARN: {path.name}: matrix software_version {sv!r} differs from pinned directory version {args.ver}")
    digest = sha256_file(path)
    if args.expected_sha256 not in ("", "-") and digest != args.expected_sha256:
        raise SystemExit(f"FATAL: {path.name}: sha256 {digest} != pinned {args.expected_sha256}")
    print(f"tar_ok lib={args.lib} bytes={path.stat().st_size} dims={nrows}x{ncols} nnz={nnz} "
          f"gex_features={ngex} software_version={sv} sha256={digest}")
    return 0


def cmd_build(args) -> int:
    scripts = Path(__file__).resolve().parent
    libs = libraries(scripts)
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "matrices"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u16"):
        old.unlink()
    rows = []
    per_lib = []
    for lib in libs:
        tar_path = dl / tar_name(lib["lib"])
        if not tar_path.is_file() or tar_path.stat().st_size != lib["size"]:
            raise SystemExit(f"FATAL: missing or wrong-size tarball for {lib['lib']}: {tar_path}")
        tar_sha = sha256_file(tar_path)
        if lib["sha"] not in ("", "-") and tar_sha != lib["sha"]:
            raise SystemExit(f"FATAL: tar sha256 mismatch for {lib['lib']}")
        vals, info = decode_library(tar_path)
        raw = vals.tobytes()
        del vals
        st = stats_of(raw)
        if st["frac_ones"] >= FILL_LIMIT or st["distinct"] < MIN_DISTINCT or st["value_count"] < MIN_VALUES:
            raise SystemExit(f"FATAL: {lib['lib']} degenerate: {st}")
        sample = out_dir / f"{lib['lib']}.u16"
        sample.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "library_id": lib["lib"],
            "cellranger_dir_version": lib["ver"],
            "matrix_software_version": info["software_version"],
            "dataset_page": f"https://www.10xgenomics.com/datasets/{lib['slug']}",
            "source_url": source_url(lib),
            "source_bytes": lib["size"],
            "source_etag": lib["etag"],
            "source_sha256": tar_sha,
            "matrix_rows_features": info["nrows"],
            "matrix_cols_barcodes": info["ncols"],
            "matrix_nnz_total": info["nnz_total"],
            "nnz_non_gex_dropped": info["nnz_non_gex_dropped"],
            "n_gene_expression_features": info["n_gene_features"],
            "feature_types": info["feature_types"],
            "within_cell_row_order": info["within_cell_row_order"],
            "value_order": value_order(info["within_cell_row_order"]),
            "sha256": digest,
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "frac_ones": round(st["frac_ones"], 6),
        }
        rows.append(row)
        per_lib.append({"library_id": lib["lib"], **info, **st, "sha256": digest, "source_sha256": tar_sha})
        print(f"sample lib={lib['lib']} order={info['within_cell_row_order']} cr={info['software_version']} cells={info['ncols']} values={st['value_count']} "
              f"dropped_non_gex={info['nnz_non_gex_dropped']} bytes={len(raw)} min={st['min']} max={st['max']} "
              f"ones={st['frac_ones']:.4f} distinct={st['distinct']} tar_sha256={tar_sha}", flush=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
        "total_values": total_values, "total_size_bytes": total_bytes, "per_library": per_lib,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


def manifest_counts(manifest: Path) -> tuple[int, int]:
    import tomllib

    m = tomllib.loads(manifest.read_text(encoding="utf-8"))
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return int(s["sample_count"]), int(s["total_size_bytes"])
    raise SystemExit("FATAL: series missing from manifest")


def cmd_verify(args) -> int:
    scripts = Path(__file__).resolve().parent
    libs = libraries(scripts)
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID / "matrices"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r["library_id"] for r in rows] != [l["lib"] for l in libs]:
        raise SystemExit("FATAL: index libraries differ from pinned library list")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{l['lib']}.u16" for l in libs):
        raise SystemExit(f"FATAL: unexpected files in sample dir: {on_disk}")
    total = 0
    sigs: dict[str, str] = {}
    for row, lib in zip(rows, libs):
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(key) != want:
                raise SystemExit(f"FATAL: {lib['lib']}: index {key}={row.get(key)!r}")
        raw = (data_root / row["sample_path"]).read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 2 * row["value_count"]:
            raise SystemExit(f"FATAL: {lib['lib']}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: {lib['lib']}: sample sha256 mismatch")
        tar_path = dl / tar_name(lib["lib"])
        if tar_path.stat().st_size != lib["size"] or sha256_file(tar_path) != row["source_sha256"]:
            raise SystemExit(f"FATAL: {lib['lib']}: source tarball differs from index")
        if lib["sha"] not in ("", "-") and row["source_sha256"] != lib["sha"]:
            raise SystemExit(f"FATAL: {lib['lib']}: source sha256 differs from pinned value")
        again, info = rederive(tar_path)
        if again != raw:
            raise SystemExit(f"FATAL: {lib['lib']}: re-derived UMI stream differs from sample")
        if info["nnz_total"] != row["matrix_nnz_total"] or info["n_gene_features"] != row["n_gene_expression_features"]:
            raise SystemExit(f"FATAL: {lib['lib']}: matrix metadata differs from index")
        if (row.get("within_cell_row_order") != info["within_cell_row_order"]
                or row.get("value_order") != value_order(info["within_cell_row_order"])):
            raise SystemExit(f"FATAL: {lib['lib']}: within-cell row order {info['within_cell_row_order']} "
                             f"differs from index {row.get('within_cell_row_order')!r}")
        if row["value_count"] + row["nnz_non_gex_dropped"] != row["matrix_nnz_total"]:
            raise SystemExit(f"FATAL: {lib['lib']}: kept + dropped != nnz")
        st = stats_of(raw)
        if st["min"] < 1 or st["max"] == st["min"] or st["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"FATAL: {lib['lib']}: degenerate series {st}")
        if st["frac_ones"] >= FILL_LIMIT:
            raise SystemExit(f"FATAL: {lib['lib']}: fraction of ones {st['frac_ones']:.4f}")
        if st["value_count"] < MIN_VALUES:
            raise SystemExit(f"FATAL: {lib['lib']}: only {st['value_count']} values")
        if st["min"] != row["min"] or st["max"] != row["max"] or st["distinct"] != row["distinct_values"]:
            raise SystemExit(f"FATAL: {lib['lib']}: index stats differ from recomputed stats")
        sig = hashlib.sha256(raw[: 1 << 20]).hexdigest()
        if sig in sigs:
            raise SystemExit(f"FATAL: {lib['lib']}: duplicate leading content with {sigs[sig]}")
        sigs[sig] = lib["lib"]
        total += len(raw)
        print(f"verified lib={lib['lib']} order={info['within_cell_row_order']} values={st['value_count']} ones={st['frac_ones']:.4f} "
              f"max={st['max']} distinct={st['distinct']} mean={st['mean']:.4f}", flush=True)
    m_count, m_bytes = manifest_counts(scripts.parent / "manifest.toml")
    if m_count != len(rows) or m_bytes != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {m_count}/{m_bytes} != realized {len(rows)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("FATAL: primary output exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} bytes={total}")
    return 0


def _synthetic_tar(path: Path, rnd, ncells: int, ngenes: int, nab: int, bad: str = "",
                   descending: bool = False) -> bytes:
    """Write a synthetic filtered_feature_bc_matrix tarball; return expected LE uint16 bytes."""
    feats = [f"ENSG{i:011d}\tG{i}\tGene Expression" for i in range(ngenes)]
    feats += [f"AB{i}\tAB{i}\tAntibody Capture" for i in range(nab)]
    barcodes = [f"AAAC{i:012d}-1" for i in range(ncells)]
    entries = []
    expect = bytearray()
    for c in range(1, ncells + 1):
        rows = sorted(rnd.sample(range(1, ngenes + nab + 1), 300), reverse=descending)
        if bad == "mixdir" and c == 2:
            rows.reverse()  # one cell in the opposite direction
        if bad == "nonmono" and c == 3:
            rows[0], rows[1] = rows[1], rows[0]  # one cell not monotonic
        if bad == "duprow" and c == 4:
            rows[1] = rows[0]
        for r in rows:
            v = 1 if rnd.random() < 0.6 else min(65535, int(rnd.paretovariate(1.1)) + 1)
            if r > ngenes:
                v = rnd.randint(1, 200000)  # antibody counts may exceed u16; must be dropped
            entries.append((r, c, v))
            if r <= ngenes:
                expect += v.to_bytes(2, "little")
    if bad in ("big", "zero"):
        i = next(i for i in range(5, len(entries)) if entries[i][0] <= ngenes)
        r, c, _ = entries[i]
        entries[i] = (r, c, 70000 if bad == "big" else 0)
    nnz = len(entries) + (1 if bad == "nnz" else 0)
    mtx = [MM_HEADER.decode(), '%metadata_json: {"software_version": "cellranger-6.0.0", "format_version": 2}',
           f"{ngenes + nab} {ncells} {nnz}"] + [f"{r} {c} {v}" for r, c, v in entries]
    blobs = {
        "features.tsv.gz": gzip.compress(("\n".join(feats) + "\n").encode()),
        "matrix.mtx.gz": gzip.compress(("\n".join(mtx) + "\n").encode()),
        "barcodes.tsv.gz": gzip.compress(("\n".join(barcodes) + "\n").encode()),
    }
    with tarfile.open(path, "w:gz") as t:
        d = tarfile.TarInfo("filtered_feature_bc_matrix")
        d.type = tarfile.DIRTYPE
        t.addfile(d)
        for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
            ti = tarfile.TarInfo(f"filtered_feature_bc_matrix/{name}")
            ti.size = len(blobs[name])
            t.addfile(ti, io.BytesIO(blobs[name]))
    return bytes(expect)


def cmd_selftest(args) -> int:
    import random
    import tempfile

    rnd = random.Random(11)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "ok.tar.gz"
        expect = _synthetic_tar(p, rnd, ncells=400, ngenes=25_000, nab=12)
        vals, info = decode_library(p)
        got = vals.tobytes()
        again, info2 = rederive(p)
        if got != expect:
            raise SystemExit("selftest: build decoder differs from synthetic truth")
        if again != expect:
            raise SystemExit("selftest: verify decoder differs from synthetic truth")
        if info["nnz_non_gex_dropped"] == 0 or info["n_gene_features"] != 25_000 or info2["n_gene_features"] != 25_000:
            raise SystemExit(f"selftest: unexpected metadata {info}")
        if info["software_version"] != "cellranger-6.0.0":
            raise SystemExit("selftest: metadata_json not parsed")
        if info["within_cell_row_order"] != "ascending" or info2["within_cell_row_order"] != "ascending":
            raise SystemExit("selftest: ascending order not detected")
        pd = Path(td) / "desc.tar.gz"
        expect_d = _synthetic_tar(pd, random.Random(5), ncells=120, ngenes=25_000, nab=8, descending=True)
        vd, infod = decode_library(pd)
        againd, infod2 = rederive(pd)
        if vd.tobytes() != expect_d or againd != expect_d:
            raise SystemExit("selftest: descending synthetic decode differs from truth")
        if infod["within_cell_row_order"] != "descending" or infod2["within_cell_row_order"] != "descending":
            raise SystemExit("selftest: descending order not detected")
        for bad in ("big", "zero", "nnz", "mixdir", "nonmono", "duprow"):
            q = Path(td) / f"{bad}.tar.gz"
            _synthetic_tar(q, random.Random(3), ncells=50, ngenes=25_000, nab=5, bad=bad)
            try:
                decode_library(q)
            except MtxError:
                pass
            else:
                raise SystemExit(f"selftest: build decoder accepted bad input {bad!r}")
            try:
                rederive(q)
            except SystemExit:
                pass
            else:
                raise SystemExit(f"selftest: verify decoder accepted bad input {bad!r}")
    print(f"selftest_ok values={len(got) // 2} dropped_non_gex={info['nnz_non_gex_dropped']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-pages")
    a.add_argument("--scripts", required=True)
    a.add_argument("--pages-dir", required=True)
    a = sub.add_parser("check-tar")
    a.add_argument("--tar", required=True)
    a.add_argument("--lib", required=True)
    a.add_argument("--ver", required=True)
    a.add_argument("--expected-sha256", default="-")
    for name in ("build", "verify"):
        a = sub.add_parser(name)
        a.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {
        "check-pages": cmd_check_pages,
        "check-tar": cmd_check_tar,
        "build": cmd_build,
        "verify": cmd_verify,
        "selftest": cmd_selftest,
    }[args.cmd](args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MtxError as exc:
        raise SystemExit(f"FATAL: {exc}")
