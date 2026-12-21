#!/usr/bin/env python3
"""Recipe tool for cellxgene_tabula_muris_senis_facs_smartseq2_raw_read_counts_f32.

Subcommands (all standard library, no network access):

  check-license  check the CELLxGENE Data Submission Policy page for the CC-BY 4.0 grant
  check-api      check that the current curation-API collection record still
                 lists every pinned dataset version with the pinned size/assay
  meta-plan      walk each pinned h5ad through a BlockStore and write the next
                 byte blocks download.sh must fetch (exit 3 while blocks are
                 missing, 0 when every tissue is fully resolvable)
  inventory      decode and semantically validate every tissue from its
                 fetched blocks, cross-check the control file, write
                 inventory.tsv (download.sh's payload validation)
  build          emit the raw/X/data float32 samples, auxiliary raw/X/indptr
                 samples and the sample index
  verify         re-decode independently of build's outputs and check them

Natural record: one Tabula Muris Senis FACS Smart-seq2 tissue dataset = one
CELLxGENE dataset version = one h5ad file; the primary sample is that file's
complete raw/X/data array (integer read counts stored as float32). The
log-normalized top-level X and raw/X/indices are never read.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import mmap
import re
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5ad_reader as H  # noqa: E402

DATASET_ID = "cellxgene_tabula_muris_senis_facs_smartseq2_raw_read_counts_f32"
PRIMARY = "raw_read_counts_f32"
AUX = "raw_indptr_i64"
BLOCK_SIZE = 1 << 18  # 256 KiB aligned range blocks
N_TISSUES = 21
CONTROL_TISSUE = "aorta"
N_VAR = 21025
SCHEMA = "7.1.0"
F32_EXACT_LIMIT = float(1 << 24)  # every integer below 2^24 is exact in float32
GENES_PER_CELL = (300.0, 12000.0)  # plausible mean nonzeros per Smart-seq2 cell
MIN_DISTINCT = 1000  # per tissue; real tissues have ~10^4
LICENSE_PHRASE = ("anyone will be able to access it subject to a CC-BY 4.0 license, meaning they can "
                  "download, share, and use the data without restriction beyond providing attribution "
                  "to the original data contributor(s)")
COLLECTION_ID = "0b9d8a04-bb9d-44da-aa27-705bb65b54eb"

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host")


def log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------ sources
def load_sources(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != N_TISSUES or len({r["tissue"] for r in rows}) != N_TISSUES:
        raise SystemExit(f"sources.tsv must list {N_TISSUES} distinct tissues, found {len(rows)}")
    for r in rows:
        if r["url"] != f"https://datasets.cellxgene.cziscience.com/{r['dataset_version_id']}.h5ad":
            raise SystemExit(f"unexpected URL for {r['tissue']}")
        r["filesize"] = int(r["filesize"])
        r["cell_count"] = int(r["cell_count"])
    return rows


def block_dir(downloads: Path, src: dict) -> Path:
    return downloads / "blocks" / src["dataset_version_id"]


def control_path(downloads: Path, sources: list[dict]) -> tuple[dict, Path]:
    src = next(s for s in sources if s["tissue"] == CONTROL_TISSUE)
    return src, downloads / "control" / f"{src['dataset_version_id']}.h5ad"


# ------------------------------------------------------------- h5ad access
def tissue_layout(h5: H.H5File) -> dict:
    """Resolve every structure the recipe needs (raw/X only); raises
    MissingBlock when a BlockStore lacks a block."""
    x_addr = h5.resolve("raw/X")
    x_msgs = h5.messages(x_addr)
    if not any(kind == H.MSG_SYMBOL_TABLE for kind, _, _ in x_msgs):
        raise H.H5Error("raw/X is not a group")
    attrs = h5.attributes(x_msgs)
    if attrs.get("encoding-type") != "csr_matrix":
        raise H.H5Error(f"raw/X encoding-type {attrs.get('encoding-type')!r} != 'csr_matrix'")
    shape = attrs.get("shape")
    if not isinstance(shape, list) or len(shape) != 2:
        raise H.H5Error(f"raw/X shape attribute {shape!r}")
    links = h5.group_links(x_addr)
    if sorted(links) != ["data", "indices", "indptr"]:
        raise H.H5Error(f"raw/X members {sorted(links)}")
    data_info = h5.dataset(links["data"])
    indptr_info = h5.dataset(links["indptr"])
    if H.element_format(data_info["datatype"]) != "f":
        raise H.H5Error("raw/X/data is not H5T_IEEE_F32LE")
    if H.element_format(indptr_info["datatype"]) not in ("q", "i"):
        raise H.H5Error("raw/X/indptr is not a signed little-endian integer")
    data_chunks = H.chunk_plan(h5, data_info)
    indptr_chunks = H.chunk_plan(h5, indptr_info)
    H.validate_filters(data_info["filters"])
    H.validate_filters(indptr_info["filters"])
    schema = h5.scalar_string(h5.resolve("uns/schema_version"))
    title = h5.scalar_string(h5.resolve("uns/title"))
    return {"shape": tuple(int(v) for v in shape), "data_info": data_info, "indptr_info": indptr_info,
            "data_chunks": data_chunks, "indptr_chunks": indptr_chunks, "schema": schema, "title": title}


def payload_blocks(store: H.BlockStore, layout: dict) -> set[int]:
    need: set[int] = set()
    for item in layout["data_chunks"] + layout["indptr_chunks"]:
        need.update(store.blocks_for(int(item["address"]), int(item["stored_bytes"])))
    return need


def count_stats(values: array) -> dict:
    """Missing-value / integrality policy shared by download, build and verify."""
    nonfinite = nonpositive = nonintegral = too_big = 0
    lo, hi = math.inf, -math.inf
    for v in values:
        if not math.isfinite(v):
            nonfinite += 1
            continue
        if v < lo:
            lo = v
        if v > hi:
            hi = v
        if v <= 0.0:
            nonpositive += 1
        elif not v.is_integer():
            nonintegral += 1
        elif v >= F32_EXACT_LIMIT:
            too_big += 1
    return {"nonfinite": nonfinite, "nonpositive": nonpositive, "nonintegral": nonintegral,
            "too_big": too_big, "distinct": len(set(values)),
            "min": lo if lo != math.inf else None, "max": hi if hi != -math.inf else None,
            "above_u16": sum(1 for v in values if v > 65535.0)}


def check_stats(label: str, st: dict) -> None:
    if st["nonfinite"] or st["nonpositive"] or st["nonintegral"] or st["too_big"]:
        raise H.H5Error(f"{label}: raw/X/data must hold positive finite integers < 2^24: "
                        f"nonfinite={st['nonfinite']} nonpositive={st['nonpositive']} "
                        f"nonintegral={st['nonintegral']} >=2^24={st['too_big']}")
    if st["distinct"] < MIN_DISTINCT:
        raise H.H5Error(f"{label}: only {st['distinct']} distinct values")


def decode_tissue(raw, size: int, src: dict) -> dict:
    """Decode and semantically validate one tissue dataset from ``raw``."""
    h5 = H.H5File(raw, size)
    layout = tissue_layout(h5)
    if layout["schema"] != SCHEMA:
        raise H.H5Error(f"{src['tissue']}: uns/schema_version {layout['schema']!r}")
    if layout["title"] != src["title"]:
        raise H.H5Error(f"{src['tissue']}: uns/title {layout['title']!r} != pinned {src['title']!r}")
    n_obs, n_var = layout["shape"]
    if n_obs != int(src["cell_count"]) or n_var != N_VAR:
        raise H.H5Error(f"{src['tissue']}: raw/X shape {layout['shape']} vs pinned cells {src['cell_count']} x {N_VAR}")
    _, data_bytes = H.read_1d(h5, layout["data_info"])
    icode, indptr_raw = H.read_1d(h5, layout["indptr_info"])
    indptr = array("q") if icode == "q" else array("i")
    indptr.frombytes(indptr_raw)
    indptr = array("q", indptr)
    nnz = len(data_bytes) // 4
    if len(indptr) != n_obs + 1 or indptr[0] != 0 or indptr[-1] != nnz:
        raise H.H5Error(f"{src['tissue']}: indptr length {len(indptr)} first {indptr[0]} last {indptr[-1]} nnz {nnz}")
    if any(indptr[i] > indptr[i + 1] for i in range(n_obs)):
        raise H.H5Error(f"{src['tissue']}: indptr not monotone")
    if any(indptr[i + 1] - indptr[i] > n_var for i in range(n_obs)):
        raise H.H5Error(f"{src['tissue']}: a cell has more nonzeros than genes")
    per_cell = nnz / n_obs
    if not GENES_PER_CELL[0] <= per_cell <= GENES_PER_CELL[1]:
        raise H.H5Error(f"{src['tissue']}: implausible {per_cell:.0f} nonzero genes per cell")
    values = array("f")
    values.frombytes(data_bytes)
    stats = count_stats(values)
    check_stats(src["tissue"], stats)
    empty = sum(1 for i in range(n_obs) if indptr[i + 1] == indptr[i])
    return {"layout": layout, "data_bytes": data_bytes, "indptr": indptr, "nnz": nnz, "n_var": n_var,
            "n_obs": n_obs, "empty_cells": empty, "stats": stats,
            "used_blocks": sorted(getattr(raw, "used", set()))}


# ----------------------------------------------------------- subcommands
def cmd_check_license(args) -> int:
    text = Path(args.page).read_text(encoding="utf-8", errors="replace")
    flat = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if "Data Submission Policy" not in flat or LICENSE_PHRASE not in flat:
        raise SystemExit("license page lacks the CELLxGENE Data Submission Policy CC-BY 4.0 grant")
    log("license ok: CELLxGENE Data Submission Policy grants CC-BY 4.0 access to published data")
    return 0


def cmd_check_api(args) -> int:
    coll = json.loads(Path(args.collection).read_text(encoding="utf-8"))
    if coll.get("collection_id") != COLLECTION_ID:
        raise SystemExit("unexpected collection id")
    listed = {d["dataset_version_id"]: d for d in coll["datasets"]}
    sources = load_sources(Path(args.recipe_dir))
    for r in sources:
        d = listed.get(r["dataset_version_id"])
        if d is None:
            raise SystemExit(f"pinned dataset version {r['dataset_version_id']} ({r['tissue']}) no longer listed")
        sizes = [a["filesize"] for a in d["assets"] if a["filetype"] == "H5AD"]
        assay = [a["label"] for a in d["assay"]]
        if (sizes != [r["filesize"]] or assay != ["Smart-seq2"] or d.get("cell_count") != r["cell_count"]
                or d.get("title") != r["title"] or d.get("raw_data_location") != "raw.X"):
            raise SystemExit(f"{r['tissue']}: curation API size/assay/cells/title/raw location changed")
    log(f"curation API ok: {len(sources)} pinned Smart-seq2 dataset versions listed")
    return 0


def cmd_meta_plan(args) -> int:
    downloads = Path(args.downloads)
    sources = load_sources(Path(args.recipe_dir))
    requests: list[tuple] = []
    resolved = 0
    for src in sources:
        bdir = block_dir(downloads, src)
        bdir.mkdir(parents=True, exist_ok=True)
        store = H.BlockStore(bdir, src["filesize"], BLOCK_SIZE)
        try:
            h5 = H.H5File(store, src["filesize"])
            layout = tissue_layout(h5)
            missing = sorted(i for i in payload_blocks(store, layout) if not store.block_path(i).is_file())
        except H.MissingBlock as exc:
            missing = [exc.index]
        if not missing:
            resolved += 1
        for index in missing:
            start, end = store.block_span(index)
            requests.append((src["url"], start, end - 1, str(store.block_path(index)),
                             src["etag"], src["filesize"]))
    out = downloads / "block_requests.tsv"
    with out.open("w", encoding="utf-8") as fh:
        for row in requests:
            fh.write("\t".join(str(v) for v in row) + "\n")
    log(f"meta-plan resolved={resolved}/{len(sources)} block_requests={len(requests)}")
    return 0 if not requests else 3


def cmd_inventory(args) -> int:
    downloads = Path(args.downloads)
    sources = load_sources(Path(args.recipe_dir))
    rows = []
    decoded: dict[str, dict] = {}
    for src in sources:
        store = H.BlockStore(block_dir(downloads, src), src["filesize"], BLOCK_SIZE)
        try:
            sec = decode_tissue(store, src["filesize"], src)
        except H.MissingBlock as exc:
            raise SystemExit(f"{src['tissue']}: block {exc.index} missing; rerun download.sh")
        st = sec["stats"]
        rows.append([src["tissue"], src["dataset_version_id"], sec["nnz"], sec["n_obs"], len(sec["used_blocks"]),
                     hashlib.sha256(sec["data_bytes"]).hexdigest(), f"{st['min']:.9g}", f"{st['max']:.9g}",
                     st["distinct"], st["above_u16"]])
        if src["tissue"] == CONTROL_TISSUE:
            decoded[src["tissue"]] = sec
        log(f"inventory {src['tissue']} cells={sec['n_obs']} nnz={sec['nnz']} blocks={len(sec['used_blocks'])} "
            f"min={st['min']:.9g} max={st['max']:.9g} distinct={st['distinct']} above_u16={st['above_u16']} "
            f"empty_cells={sec['empty_cells']}")
    check_control(downloads, sources, decoded)
    with (downloads / "inventory.tsv").open("w", encoding="utf-8") as fh:
        fh.write("tissue\tdataset_version_id\tnnz\tcells\tblocks\tdata_sha256\tmin\tmax\tdistinct\tabove_u16\n")
        for r in rows:
            fh.write("\t".join(str(v) for v in r) + "\n")
    log(f"inventory ok tissues={len(rows)} nnz_total={sum(r[2] for r in rows)}")
    return 0


def check_control(downloads: Path, sources: list[dict], decoded: dict[str, dict]) -> None:
    """The control tissue, decoded from the complete file, must match its block
    decode byte for byte, and every fetched block must equal the control
    file's bytes at that offset."""
    src, path = control_path(downloads, sources)
    if not path.is_file() or path.stat().st_size != src["filesize"]:
        raise SystemExit(f"control file {path} missing or wrong size")
    with path.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        whole = decode_tissue(mm, src["filesize"], src)
        block = decoded[src["tissue"]]
        if whole["data_bytes"] != block["data_bytes"] or whole["indptr"] != block["indptr"]:
            raise SystemExit("control: block decode differs from whole-file decode")
        store = H.BlockStore(block_dir(downloads, src), src["filesize"], BLOCK_SIZE)
        fetched = sorted(int(p.stem[4:]) for p in store.directory.glob("blk_*.bin"))
        for index in fetched:
            start, end = store.block_span(index)
            if store.block(index) != mm[start:end]:
                raise SystemExit(f"control: fetched block {index} differs from the whole file")
    log(f"control ok tissue={src['tissue']} blocks_compared={len(fetched)}")


def tissue_sample_paths(src: dict) -> tuple[str, str]:
    return (f"samples/{DATASET_ID}/{PRIMARY}/{src['tissue']}.f32",
            f"samples/{DATASET_ID}/{AUX}/{src['tissue']}.i64")


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    sources = load_sources(Path(args.recipe_dir))
    for sub in (PRIMARY, AUX):
        d = data_root / "samples" / DATASET_ID / sub
        d.mkdir(parents=True, exist_ok=True)
        for old in d.iterdir():
            old.unlink()
    index_dir = data_root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for src in sources:
        store = H.BlockStore(block_dir(downloads, src), src["filesize"], BLOCK_SIZE)
        try:
            sec = decode_tissue(store, src["filesize"], src)
        except H.MissingBlock as exc:
            raise SystemExit(f"{src['tissue']}: block {exc.index} missing; run download.sh")
        p_rel, a_rel = tissue_sample_paths(src)
        (data_root / p_rel).write_bytes(sec["data_bytes"])
        aux_bytes = sec["indptr"].tobytes()
        (data_root / a_rel).write_bytes(aux_bytes)
        st = sec["stats"]
        common = {"dataset_id": DATASET_ID, "endianness": "little", "tissue": src["tissue"],
                  "dataset_version_id": src["dataset_version_id"], "source_url": src["url"]}
        rows.append({**common, "series_id": PRIMARY, "sample_path": p_rel, "numeric_kind": "float",
                     "bit_width": 32, "float_format": "ieee754", "element_size_bytes": 4,
                     "sample_size_bytes": len(sec["data_bytes"]), "value_count": sec["nnz"],
                     "source_field": "raw/X/data", "cells": sec["n_obs"], "genes": sec["n_var"],
                     "empty_cells": sec["empty_cells"], "min": st["min"], "max": st["max"],
                     "distinct_values": st["distinct"], "values_above_65535": st["above_u16"],
                     "sha256": hashlib.sha256(sec["data_bytes"]).hexdigest()})
        rows.append({**common, "series_id": AUX, "sample_path": a_rel, "numeric_kind": "int",
                     "bit_width": 64, "element_size_bytes": 8, "sample_size_bytes": len(aux_bytes),
                     "value_count": len(sec["indptr"]), "source_field": "raw/X/indptr",
                     "sha256": hashlib.sha256(aux_bytes).hexdigest()})
        log(f"build {src['tissue']} cells={sec['n_obs']} values={sec['nnz']} min={st['min']:.9g} "
            f"max={st['max']:.9g} distinct={st['distinct']} above_u16={st['above_u16']}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [r for r in rows if r["series_id"] == PRIMARY]
    aux = [r for r in rows if r["series_id"] == AUX]
    log(f"build ok primary_samples={len(prim)} primary_values={sum(r['value_count'] for r in prim)} "
        f"primary_bytes={sum(r['sample_size_bytes'] for r in prim)} aux_bytes={sum(r['sample_size_bytes'] for r in aux)}")
    return 0


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    downloads = data_root / "downloads" / DATASET_ID
    sources = load_sources(recipe_dir)
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = {s["id"]: s for s in manifest["series"]}
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {(r["series_id"], r["tissue"]): r for r in rows}
    if len(by_key) != len(rows) or len(rows) != 2 * len(sources):
        raise SystemExit(f"index has {len(rows)} rows, expected {2 * len(sources)} unique")
    expected_files = {data_root / r["sample_path"] for r in rows}
    actual_files = set((data_root / "samples" / DATASET_ID).rglob("*.*"))
    if expected_files != actual_files:
        raise SystemExit(f"sample tree differs from index: extra={sorted(actual_files - expected_files)[:3]}")
    decoded: dict[str, dict] = {}
    seen_hashes: set[str] = set()
    for src in sources:
        prow, arow = by_key[(PRIMARY, src["tissue"])], by_key[(AUX, src["tissue"])]
        p_rel, a_rel = tissue_sample_paths(src)
        if prow["sample_path"] != p_rel or arow["sample_path"] != a_rel:
            raise SystemExit(f"{src['tissue']}: unexpected sample paths")
        sample = (data_root / p_rel).read_bytes()
        aux = (data_root / a_rel).read_bytes()
        store = H.BlockStore(block_dir(downloads, src), src["filesize"], BLOCK_SIZE)
        sec = decode_tissue(store, src["filesize"], src)
        if src["tissue"] == CONTROL_TISSUE:
            decoded[src["tissue"]] = sec
        if sample != sec["data_bytes"] or aux != sec["indptr"].tobytes():
            raise SystemExit(f"{src['tissue']}: sample bytes differ from a fresh decode")
        del sec
        digest = hashlib.sha256(sample).hexdigest()
        if digest != prow["sha256"] or digest in seen_hashes:
            raise SystemExit(f"{src['tissue']}: sha256 mismatch or duplicate sample")
        seen_hashes.add(digest)
        values = array("f")
        values.frombytes(sample)
        indptr = array("q")
        indptr.frombytes(aux)
        for row, n, esz, kind, width in ((prow, len(values), 4, "float", 32), (arow, len(indptr), 8, "int", 64)):
            if (row["value_count"], row["sample_size_bytes"], row["element_size_bytes"], row["numeric_kind"],
                    row["bit_width"], row["endianness"], row["dataset_id"]) != (n, n * esz, esz, kind, width,
                                                                                 "little", DATASET_ID):
                raise SystemExit(f"{src['tissue']}: index row fields wrong for {row['series_id']}")
        if prow.get("float_format") != "ieee754":
            raise SystemExit(f"{src['tissue']}: float_format missing")
        if indptr[0] != 0 or indptr[-1] != len(values) or len(indptr) != src["cell_count"] + 1:
            raise SystemExit(f"{src['tissue']}: indptr does not frame raw/X/data")
        # Independent re-derivation of the value policy from the written sample
        # (stored float32 values, not a source float64).
        st = count_stats(values)
        check_stats(src["tissue"], st)
        if (st["min"], st["max"], st["distinct"], st["above_u16"]) != (
                prow["min"], prow["max"], prow["distinct_values"], prow["values_above_65535"]):
            raise SystemExit(f"{src['tissue']}: index min/max/distinct disagree with the sample")
        if st["min"] != 1.0:
            raise SystemExit(f"{src['tissue']}: smallest count {st['min']} != 1 (not raw counts?)")
        if len(values) < 1000:
            raise SystemExit(f"{src['tissue']}: only {len(values)} values")
        log(f"verify {src['tissue']} values={len(values)} cells={len(indptr) - 1} distinct={st['distinct']} "
            f"min={st['min']:.9g} max={st['max']:.9g} above_u16={st['above_u16']}")
    check_control(downloads, sources, decoded)
    for sid in (PRIMARY, AUX):
        srows = [r for r in rows if r["series_id"] == sid]
        total = sum(r["sample_size_bytes"] for r in srows)
        if series[sid]["sample_count"] != len(srows) or series[sid]["total_size_bytes"] != total:
            raise SystemExit(f"manifest {sid}: sample_count/total_size_bytes {series[sid]['sample_count']}/"
                             f"{series[sid]['total_size_bytes']} != realized {len(srows)}/{total}")
    prim = [r for r in rows if r["series_id"] == PRIMARY]
    total_bytes = sum(r["sample_size_bytes"] for r in prim)
    counts = sorted(r["value_count"] for r in prim)
    if total_bytes > 1_000_000_000 or counts[len(counts) // 2] < 1000:
        raise SystemExit("primary output outside repository bounds")
    log(f"verify ok tissues={len(prim)} primary_values={sum(counts)} primary_bytes={total_bytes}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license")
    p.add_argument("page")
    p = sub.add_parser("check-api")
    p.add_argument("collection")
    p.add_argument("--recipe-dir", required=True)
    for name in ("meta-plan", "inventory"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--recipe-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    return {"check-license": cmd_check_license, "check-api": cmd_check_api, "meta-plan": cmd_meta_plan,
            "inventory": cmd_inventory, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
