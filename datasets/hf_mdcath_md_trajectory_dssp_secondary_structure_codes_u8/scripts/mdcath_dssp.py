#!/usr/bin/env python3
"""mdCATH per-frame, per-residue DSSP codes: discovery, download planning and
validation, and build helpers (pure standard library, run with python3 -I).

Subcommands
-----------
discover         authoring time only: select domains from the pinned tree
                 listing, walk each file's HDF5 metadata over HTTP byte ranges
                 (curl subprocess) for all 25 (temperature, replica) groups and
                 write sources.tsv, trajectories.tsv and meta_ranges.tsv
check-repo       validate the HF revision JSON (identity, public, license) and
                 the tree listing (5,398 files; the selection rule reproduces
                 sources.tsv; pinned sizes / LFS sha256 / xet hashes)
plan             list the byte-range pieces still needed: pinned metadata
                 ranges, the pinned dssp reference extents, then the global
                 heap collections (GCOL) that those references point to
check-piece      validate one range response (206, exact Content-Range, pinned
                 revision and LFS sha256 from the resolver headers)
finish-piece     length / sha256 check of a fetched piece, then move it in place
check-downloads  re-walk every file's metadata from the local pieces only and
                 decode every trajectory (alphabet, vlen lengths, shapes)
build            emit samples, sample index and statistics

HDF5 path per sample: /<domain>/<temperature>/<replica>/dssp, a 2-D
(numFrames, numResidues) dataset of variable-length ASCII strings (datatype
class 9), contiguous layout.  Each stored element is a 16-byte reference
(u32 length, u64 global heap collection address, u32 object index); the
string bytes live in GCOL global heap collections.  Every string must be
exactly one byte of the DSSP alphabet; anything else is fatal.
"""
from __future__ import annotations

import argparse
import bisect
import concurrent.futures
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from h5range import UNDEF, H5Error, H5Reader, SparseFile, merge_ranges  # noqa: E402

DATASET_ID = "hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8"
SERIES_ID = "mdcath_md_frame_residue_dssp_code_u8"
REPO_ID = "compsciencelab/mdCATH"
REVISION = "5e3ed8aec62b689e01751db16275fdcdbc39e47f"
HF_LICENSE = "cc-by-4.0"
EXPECTED_FILES = 5398
# Population: the 2,700 smallest domain files (size <= the median file size).
SIZE_THRESHOLD = 564420972
EXPECTED_POPULATION = 2700
N_DOMAINS = 80
TEMPERATURES = ("320", "348", "379", "413", "450")
REPLICAS = ("0", "1", "2", "3", "4")
# H5T variable-length string (class 9 v1, type=string, null-term padding,
# ASCII), element size 16, base type 8-bit unsigned little-endian integer.
DSSP_DATATYPE = bytes.fromhex("1901000010000000100000000100000000000800")
REF_SIZE = 16
# DSSP 8-state alphabet plus PPII 'P' (DSSP >= 4) as one-byte ASCII.
ALPHABET = frozenset(b" HGIPEBTS")
FILE_RE = re.compile(r"^data/mdcath_dataset_([0-9a-zA-Z]{7})\.h5$")
RESOLVE = f"https://huggingface.co/datasets/{REPO_ID}/resolve/{REVISION}/"
META_MERGE_GAP = 4096
GCOL_GUESS = 65536          # first request per unseen collection
GCOL_MIN = 4096             # H5HG_MINSIZE
GCOL_MAX = 16 * 1024 * 1024  # sanity cap on a declared collection size

SOURCE_COLUMNS = [
    "domain_id", "path", "file_size", "lfs_sha256", "xet_hash", "population_index",
    "num_residues", "num_protein_atoms", "num_chains", "trajectories", "codes",
    "meta_ranges", "meta_bytes",
]
TRAJ_COLUMNS = ["domain_id", "temperature", "replica", "num_frames", "num_residues", "dssp_address", "dssp_bytes"]
META_COLUMNS = ["domain_id", "start", "end", "bytes", "sha256"]


def fail(message: str) -> None:
    print(f"FATAL: {message}", file=sys.stderr)
    raise SystemExit(1)


# --------------------------------------------------------------------------
# pinned inputs
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Source:
    domain_id: str
    path: str
    file_size: int
    lfs_sha256: str
    xet_hash: str
    population_index: int
    num_residues: int
    num_protein_atoms: int
    num_chains: int
    trajectories: int
    codes: int
    meta_ranges: int
    meta_bytes: int


@dataclass(frozen=True)
class Traj:
    domain_id: str
    temperature: str
    replica: str
    num_frames: int
    num_residues: int
    dssp_address: int
    dssp_bytes: int

    @property
    def key(self) -> str:
        return f"{self.domain_id}_{self.temperature}K_r{self.replica}"


@dataclass(frozen=True)
class MetaRange:
    domain_id: str
    start: int
    end: int  # inclusive
    bytes: int
    sha256: str


def read_tsv(path: Path, columns: list[str]) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != columns:
        fail(f"{path}: unexpected header")
    rows = [line.split("\t") for line in lines[1:] if line]
    for row in rows:
        if len(row) != len(columns):
            fail(f"{path}: malformed row {row!r}")
    return rows


def load_sources(path: Path) -> list[Source]:
    text = ("domain_id", "path", "lfs_sha256", "xet_hash")
    return [Source(**{k: (v if k in text else int(v)) for k, v in zip(SOURCE_COLUMNS, row)})
            for row in read_tsv(path, SOURCE_COLUMNS)]


def load_trajs(path: Path) -> dict[str, list[Traj]]:
    out: dict[str, list[Traj]] = {}
    for row in read_tsv(path, TRAJ_COLUMNS):
        t = Traj(row[0], row[1], row[2], *(int(v) for v in row[3:]))
        if t.dssp_bytes != t.num_frames * t.num_residues * REF_SIZE:
            fail(f"trajectory {t.key}: dssp_bytes != frames*residues*16")
        out.setdefault(t.domain_id, []).append(t)
    return out


def load_meta(path: Path) -> dict[str, list[MetaRange]]:
    out: dict[str, list[MetaRange]] = {}
    for row in read_tsv(path, META_COLUMNS):
        item = MetaRange(row[0], int(row[1]), int(row[2]), int(row[3]), row[4])
        if item.end - item.start + 1 != item.bytes:
            fail(f"meta range {row!r} has inconsistent length")
        out.setdefault(item.domain_id, []).append(item)
    return out


def load_pins(args: argparse.Namespace) -> tuple[list[Source], dict[str, list[Traj]], dict[str, list[MetaRange]]]:
    sources = load_sources(Path(args.sources))
    trajs = load_trajs(Path(args.trajectories))
    meta = load_meta(Path(args.meta_ranges))
    ids = [s.domain_id for s in sources]
    if set(trajs) != set(ids) or set(meta) != set(ids):
        fail("sources.tsv, trajectories.tsv and meta_ranges.tsv cover different domain sets")
    for s in sources:
        ts = trajs[s.domain_id]
        if [(t.temperature, t.replica) for t in ts] != [(T, r) for T in TEMPERATURES for r in REPLICAS]:
            fail(f"{s.domain_id}: trajectories.tsv does not list the 25 (temperature, replica) groups in order")
        if len(ts) != s.trajectories or sum(t.num_frames * t.num_residues for t in ts) != s.codes:
            fail(f"{s.domain_id}: trajectories.tsv disagrees with sources.tsv")
        if any(t.num_residues != s.num_residues for t in ts):
            fail(f"{s.domain_id}: residue count differs between trajectories")
        ms = meta[s.domain_id]
        if len(ms) != s.meta_ranges or sum(m.bytes for m in ms) != s.meta_bytes:
            fail(f"{s.domain_id}: meta_ranges.tsv disagrees with sources.tsv")
    return sources, trajs, meta


def load_tree(tree_dir: Path) -> dict[str, dict]:
    entries: list[dict] = []
    pages = sorted(tree_dir.glob("page_*.json"))
    if not pages:
        fail(f"no tree pages under {tree_dir}")
    for page in pages:
        data = json.loads(page.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            fail(f"{page}: tree page is not a JSON list")
        entries.extend(item for item in data if isinstance(item, dict))
    out: dict[str, dict] = {}
    for item in entries:
        path = str(item.get("path", ""))
        match = FILE_RE.match(path)
        if item.get("type") != "file" or not match:
            fail(f"unexpected tree entry under data/: {path!r}")
        if match.group(1) in out:
            fail(f"duplicate domain {match.group(1)}")
        out[match.group(1)] = item
    return out


def select_domains(domains: dict[str, dict], count: int = N_DOMAINS) -> list[tuple[int, str]]:
    """Evenly spaced, centred picks over the sorted IDs of the small-file half."""
    population = sorted(d for d, item in domains.items() if int(item["size"]) <= SIZE_THRESHOLD)
    if len(population) != EXPECTED_POPULATION:
        fail(f"population has {len(population)} files <= {SIZE_THRESHOLD} B, expected {EXPECTED_POPULATION}")
    n = len(population)
    picks = [((2 * i + 1) * n) // (2 * count) for i in range(count)]
    return [(index, population[index]) for index in picks]


# --------------------------------------------------------------------------
# HDF5 metadata walk (discover, check-downloads, build)
# --------------------------------------------------------------------------

def _scalar(attrs: dict, name: str, where: str) -> int:
    value = attrs.get(name)
    if not (isinstance(value, list) and len(value) == 1 and isinstance(value[0], int)):
        fail(f"{where}: attribute {name} is {value!r}, expected one integer")
    return value[0]


def walk_domain(reader: H5Reader, domain_id: str) -> dict:
    """Resolve all 25 /<domain>/<T>/<r>/dssp datasets and check invariants."""
    root_links = reader.links(reader.root_addr)
    if list(root_links) != [domain_id]:
        fail(f"{domain_id}: root group links {sorted(root_links)} != [{domain_id}]")
    dom = root_links[domain_id]
    dom_msgs = reader.messages(dom)
    dom_links = reader.links(dom, dom_msgs)
    dom_attrs = reader.attributes(dom, dom_msgs, wanted={"numProteinAtoms", "numResidues", "numChains"})
    residues = _scalar(dom_attrs, "numResidues", domain_id)
    temps = sorted(k for k in dom_links if k.isdigit())
    if tuple(temps) != TEMPERATURES:
        fail(f"{domain_id}: temperature groups {temps} != {list(TEMPERATURES)}")
    trajs = []
    for temp in TEMPERATURES:
        temp_links = reader.links(dom_links[temp])
        if tuple(sorted(temp_links)) != REPLICAS:
            fail(f"{domain_id}/{temp}: replica groups {sorted(temp_links)} != {list(REPLICAS)}")
        for rep in REPLICAS:
            where = f"{domain_id}/{temp}/{rep}"
            rep_addr = temp_links[rep]
            rep_msgs = reader.messages(rep_addr)
            rep_links = reader.links(rep_addr, rep_msgs)
            rep_attrs = reader.attributes(rep_addr, rep_msgs, wanted={"numFrames"})
            frames = _scalar(rep_attrs, "numFrames", where)
            if "dssp" not in rep_links:
                fail(f"{where}: no dssp dataset (links {sorted(rep_links)})")
            ds = reader.dataset(rep_links["dssp"])
            if ds["datatype"] != DSSP_DATATYPE:
                fail(f"{where}/dssp: datatype {ds['datatype'].hex()} is not the pinned vlen ASCII string type")
            if ds["filters"]:
                fail(f"{where}/dssp: unexpected filter pipeline {ds['filters']!r}")
            if ds["layout_class"] != 1:
                fail(f"{where}/dssp: layout class {ds['layout_class']} is not contiguous")
            if ds["shape"] != (frames, residues):
                fail(f"{where}/dssp: shape {ds['shape']} != (numFrames={frames}, numResidues={residues})")
            if frames < 1 or residues < 1:
                fail(f"{where}/dssp: empty dataset")
            if ds["storage_size"] != frames * residues * REF_SIZE:
                fail(f"{where}/dssp: storage {ds['storage_size']} != frames*residues*16")
            if ds["address"] == UNDEF or ds["address"] + ds["storage_size"] > reader.src.size:
                fail(f"{where}/dssp: storage extent outside the file")
            trajs.append(Traj(domain_id, temp, rep, frames, residues, ds["address"], ds["storage_size"]))
    return {
        "num_residues": residues,
        "num_protein_atoms": _scalar(dom_attrs, "numProteinAtoms", domain_id),
        "num_chains": _scalar(dom_attrs, "numChains", domain_id),
        "trajectories": trajs,
        "checked_blocks": reader.checked_blocks,
    }


# --------------------------------------------------------------------------
# local piece store
# --------------------------------------------------------------------------

PIECE_RE = re.compile(r"^(\d{12})-(\d{12})\.(meta|refs|gcol)$")


def piece_dir(root: Path, domain_id: str) -> Path:
    return root / "pieces" / domain_id


def piece_path(root: Path, domain_id: str, start: int, end_incl: int, kind: str) -> Path:
    return piece_dir(root, domain_id) / f"{start:012d}-{end_incl:012d}.{kind}"


def list_pieces(root: Path, domain_id: str) -> list[tuple[int, int, str, Path]]:
    """(start, end_exclusive, kind, path) of every complete piece file."""
    out = []
    folder = piece_dir(root, domain_id)
    if not folder.is_dir():
        return out
    for path in folder.iterdir():
        match = PIECE_RE.match(path.name)
        if not match:
            continue
        start, end = int(match.group(1)), int(match.group(2)) + 1
        if path.stat().st_size != end - start:
            fail(f"{path}: size {path.stat().st_size} != named length {end - start}")
        out.append((start, end, match.group(3), path))
    out.sort()
    for a, b in zip(out, out[1:]):
        if a[1] > b[0]:
            fail(f"{domain_id}: local pieces overlap: {a[3].name} and {b[3].name}")
    return out


def local_view(source: Source, pieces: list[tuple[int, int, str, Path]]) -> SparseFile:
    """SparseFile over the local pieces, coalescing adjacent ones."""
    segments: dict[int, bytes] = {}
    cur_start, cur = -1, bytearray()
    for start, end, _kind, path in pieces:
        blob = path.read_bytes()
        if cur_start >= 0 and start == cur_start + len(cur):
            cur += blob
            continue
        if cur_start >= 0:
            segments[cur_start] = bytes(cur)
        cur_start, cur = start, bytearray(blob)
    if cur_start >= 0:
        segments[cur_start] = bytes(cur)
    try:
        return SparseFile(source.file_size, segments)
    except H5Error as exc:
        fail(f"{source.domain_id}: {exc}")
        raise


def covered_intervals(pieces: list[tuple[int, int, str, Path]]) -> list[tuple[int, int]]:
    return merge_ranges([(s, e) for s, e, _k, _p in pieces])


def subtract(need: list[tuple[int, int]], have: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out = []
    for start, end in merge_ranges(need):
        pos = start
        for hs, he in have:
            if he <= pos:
                continue
            if hs >= end:
                break
            if hs > pos:
                out.append((pos, hs))
            pos = max(pos, he)
            if pos >= end:
                break
        if pos < end:
            out.append((pos, end))
    return out


def is_covered(have: list[tuple[int, int]], start: int, end: int) -> bool:
    starts = [s for s, _e in have]
    index = bisect.bisect_right(starts, start) - 1
    return index >= 0 and have[index][1] >= end


def validate_meta_pieces(root: Path, source: Source, meta: list[MetaRange]) -> None:
    for item in meta:
        path = piece_path(root, source.domain_id, item.start, item.end, "meta")
        blob = path.read_bytes()
        if len(blob) != item.bytes or hashlib.sha256(blob).hexdigest() != item.sha256:
            fail(f"{path}: metadata range length/sha256 mismatch")


def checked_walk(root: Path, source: Source, trajs: list[Traj], meta: list[MetaRange]) -> dict:
    """Strict metadata walk over the pinned metadata pieces only."""
    validate_meta_pieces(root, source, meta)
    segments = {m.start: piece_path(root, source.domain_id, m.start, m.end, "meta").read_bytes() for m in meta}
    try:
        info = walk_domain(H5Reader(SparseFile(source.file_size, segments)), source.domain_id)
    except H5Error as exc:
        fail(f"{source.domain_id}: {exc}")
        raise
    if info["trajectories"] != trajs:
        fail(f"{source.domain_id}: metadata walk disagrees with trajectories.tsv")
    if (info["num_residues"], info["num_protein_atoms"], info["num_chains"]) != \
            (source.num_residues, source.num_protein_atoms, source.num_chains):
        fail(f"{source.domain_id}: domain attributes disagree with sources.tsv")
    return info


# --------------------------------------------------------------------------
# vlen reference + global heap decode
# --------------------------------------------------------------------------

def parse_gcol(view: SparseFile, addr: int) -> dict[int, bytes]:
    """All objects of one global heap collection, index -> data."""
    try:
        head = view.read(addr, 16)
    except H5Error as exc:
        raise LookupError(f"GCOL header at {addr}: {exc}") from exc
    if head[:4] != b"GCOL" or head[4] != 1:
        fail(f"no version-1 GCOL collection at {addr} (got {head[:5]!r})")
    size = struct.unpack_from("<Q", head, 8)[0]
    if not GCOL_MIN <= size <= GCOL_MAX:
        fail(f"GCOL at {addr}: implausible collection size {size}")
    try:
        blob = view.read(addr, size)
    except H5Error as exc:
        raise LookupError(f"GCOL body {addr}+{size}: {exc}") from exc
    objects: dict[int, bytes] = {}
    pos = 16
    while pos + 16 <= size:
        index, _refcount, _reserved, osize = struct.unpack_from("<HHIQ", blob, pos)
        if index == 0:  # free-space object: rest of the collection
            if pos + osize > size:
                fail(f"GCOL at {addr}: free-space object overruns the collection")
            break
        end = pos + 16 + osize
        if end > size:
            fail(f"GCOL at {addr}: object {index} overruns the collection")
        if index in objects:
            fail(f"GCOL at {addr}: duplicate object index {index}")
        objects[index] = blob[pos + 16:end]
        pos += 16 + ((osize + 7) & ~7)
    return objects


def ref_collections(refs: bytes, where: str) -> set[int]:
    if len(refs) % REF_SIZE:
        fail(f"{where}: reference extent is not a whole number of 16-byte references")
    out = set()
    for length, addr, _index in struct.iter_unpack("<IQI", refs):
        if length != 1:
            fail(f"{where}: vlen string of length {length} (every DSSP code must be one byte)")
        out.add(addr)
    return out


def decode_refs(view: SparseFile, refs: bytes, cache: dict[int, dict[int, bytes]], where: str) -> bytes:
    out = bytearray(len(refs) // REF_SIZE)
    alphabet = ALPHABET
    for i, (length, addr, index) in enumerate(struct.iter_unpack("<IQI", refs)):
        objects = cache.get(addr)
        if objects is None:
            try:
                objects = parse_gcol(view, addr)
            except LookupError as exc:
                fail(f"{where}: {exc}")
            cache[addr] = objects
        data = objects.get(index)
        if data is None:
            fail(f"{where}: element {i}: object {index} missing from GCOL at {addr}")
        if length != 1 or len(data) != 1:
            fail(f"{where}: element {i}: string length {length}/{len(data)} != 1")
        if data[0] not in alphabet:
            fail(f"{where}: element {i}: byte {data[0]:#04x} is not a DSSP code")
        out[i] = data[0]
    return bytes(out)


def read_refs(root: Path, traj: Traj) -> bytes:
    path = piece_path(root, traj.domain_id, traj.dssp_address, traj.dssp_address + traj.dssp_bytes - 1, "refs")
    blob = path.read_bytes()
    if len(blob) != traj.dssp_bytes:
        fail(f"{path}: {len(blob)} bytes, expected {traj.dssp_bytes}")
    return blob


# --------------------------------------------------------------------------
# discover (authoring time)
# --------------------------------------------------------------------------

def curl_range(url: str, lo: int, hi: int) -> bytes:
    """Fetch bytes [lo, hi) with curl (authoring-time discovery only)."""
    result = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--location", "--globoff",
         "--retry", "5", "--retry-delay", "3", "--retry-all-errors", "--max-time", "300",
         "--range", f"{lo}-{hi - 1}", url],
        capture_output=True, check=False,
    )
    if result.returncode != 0:
        fail(f"curl range {lo}-{hi - 1} of {url} failed: {result.stderr.decode(errors='replace').strip()}")
    if len(result.stdout) != hi - lo:
        fail(f"curl range {lo}-{hi - 1} of {url} returned {len(result.stdout)} bytes")
    return result.stdout


def cmd_discover(args: argparse.Namespace) -> None:
    domains = load_tree(Path(args.tree_dir))
    if len(domains) != EXPECTED_FILES:
        fail(f"tree lists {len(domains)} domain files, expected {EXPECTED_FILES}")
    selected = select_domains(domains, args.count)
    source_rows = ["\t".join(SOURCE_COLUMNS)]
    traj_rows = ["\t".join(TRAJ_COLUMNS)]
    meta_rows = ["\t".join(META_COLUMNS)]
    total_codes = 0

    def discover_one(pick: tuple[int, str]) -> tuple[list[str], list[str], str, int, str]:
        index, domain_id = pick
        item = domains[domain_id]
        url = RESOLVE + item["path"]
        size = int(item["size"])
        src = SparseFile(size, fetch=lambda lo, hi, u=url: curl_range(u, lo, hi), fetch_block=16384)
        info = walk_domain(H5Reader(src), domain_id)
        extents = [(t.dssp_address, t.dssp_address + t.dssp_bytes) for t in info["trajectories"]]
        if any(a[1] > b[0] for a, b in zip(sorted(extents), sorted(extents)[1:])):
            fail(f"{domain_id}: dssp extents overlap")
        if any(s < e2 and e > s2 for s, e in merge_ranges(src.reads) for s2, e2 in extents):
            fail(f"{domain_id}: the metadata walk read bytes inside a dssp reference extent")
        # Merge the walk footprint, then carve out the reference extents so
        # metadata pieces and reference pieces never overlap.
        ranges = subtract(merge_ranges(src.reads, META_MERGE_GAP), merge_ranges(extents))
        strict = SparseFile(size, {s: src.read(s, e - s) for s, e in ranges})
        if walk_domain(H5Reader(strict), domain_id)["trajectories"] != info["trajectories"]:
            fail(f"{domain_id}: strict re-walk disagrees")
        metas, trows = [], []
        meta_bytes = 0
        for s, e in ranges:
            blob = strict.read(s, e - s)
            metas.append("\t".join([domain_id, str(s), str(e - 1), str(e - s), hashlib.sha256(blob).hexdigest()]))
            meta_bytes += e - s
        codes = 0
        for t in info["trajectories"]:
            trows.append("\t".join(str(v) for v in [t.domain_id, t.temperature, t.replica, t.num_frames,
                                                      t.num_residues, t.dssp_address, t.dssp_bytes]))
            codes += t.num_frames * t.num_residues
        lfs = item.get("lfs") or {}
        srow = "\t".join(str(v) for v in [
            domain_id, item["path"], size, lfs.get("oid", ""), item.get("xetHash", ""), index,
            info["num_residues"], info["num_protein_atoms"], info["num_chains"], len(info["trajectories"]), codes,
            len(ranges), meta_bytes,
        ])
        frames = sorted({t.num_frames for t in info["trajectories"]})
        line = (f"{domain_id} idx={index} file={size} residues={info['num_residues']} frames={frames} "
                f"codes={codes} meta_ranges={len(ranges)} meta_bytes={meta_bytes}")
        print(line, flush=True)
        return metas, trows, srow, codes, line

    # Domains are walked concurrently (each curl is a separate process); the
    # output keeps the selection order.
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(discover_one, selected))
    for metas, trows, srow, codes, _line in results:
        meta_rows.extend(metas)
        traj_rows.extend(trows)
        source_rows.append(srow)
        total_codes += codes
    Path(args.sources_out).write_text("\n".join(source_rows) + "\n", encoding="utf-8")
    Path(args.trajectories_out).write_text("\n".join(traj_rows) + "\n", encoding="utf-8")
    Path(args.meta_out).write_text("\n".join(meta_rows) + "\n", encoding="utf-8")
    print(f"discover_summary domains={len(selected)} trajectories={len(traj_rows) - 1} codes_total={total_codes}")


# --------------------------------------------------------------------------
# download-time commands
# --------------------------------------------------------------------------

def cmd_check_repo(args: argparse.Namespace) -> None:
    info = json.loads(Path(args.repo_json).read_text(encoding="utf-8"))
    if info.get("id") != REPO_ID or info.get("sha") != REVISION:
        fail(f"unexpected repo identity {info.get('id')!r}@{info.get('sha')!r}")
    if info.get("private") or info.get("gated") not in (False, None) or info.get("disabled"):
        fail(f"repo is not public/ungated: private={info.get('private')} gated={info.get('gated')}")
    card_license = (info.get("cardData") or {}).get("license")
    if card_license != HF_LICENSE or f"license:{HF_LICENSE}" not in (info.get("tags") or []):
        fail(f"HF dataset card license changed: {card_license!r}")
    domains = load_tree(Path(args.tree_dir))
    if len(domains) != EXPECTED_FILES:
        fail(f"tree lists {len(domains)} domain files, expected {EXPECTED_FILES}")
    sources, trajs, _meta = load_pins(args)
    if [(s.population_index, s.domain_id) for s in sources] != select_domains(domains):
        fail("sources.tsv does not match the selection rule applied to the pinned tree listing")
    for source in sources:
        item = domains[source.domain_id]
        lfs = item.get("lfs") or {}
        if (item.get("path") != source.path or int(item.get("size", -1)) != source.file_size
                or lfs.get("oid") != source.lfs_sha256 or item.get("xetHash") != source.xet_hash):
            fail(f"{source.domain_id}: path/size/LFS sha256/xet hash differ from sources.tsv")
    print(f"repo_validation=ok repo={REPO_ID} revision={REVISION} license={card_license} "
          f"tree_files={len(domains)} selected={len(sources)} "
          f"trajectories={sum(len(v) for v in trajs.values())} codes={sum(s.codes for s in sources)}")


def plan_domain(root: Path, source: Source, trajs: list[Traj], meta: list[MetaRange]) -> tuple[list, dict]:
    pieces = list_pieces(root, source.domain_id)
    have_names = {p.name for _s, _e, _k, p in pieces}
    jobs: list[list] = []
    for m in meta:
        path = piece_path(root, source.domain_id, m.start, m.end, "meta")
        if path.name in have_names:
            if hashlib.sha256(path.read_bytes()).hexdigest() == m.sha256:
                continue
            path.unlink()
        jobs.append(["meta", m.start, m.end, path, m.sha256])
    for t in trajs:
        end = t.dssp_address + t.dssp_bytes - 1
        path = piece_path(root, source.domain_id, t.dssp_address, end, "refs")
        if path.name not in have_names:
            jobs.append(["refs", t.dssp_address, end, path, "-"])
    stats = {"gcol_collections": 0, "gcol_known": 0}
    if jobs:
        return jobs, stats
    # All metadata and reference pieces are local: chase the collections.
    pieces = list_pieces(root, source.domain_id)
    have = covered_intervals(pieces)
    view = local_view(source, pieces)
    addrs: set[int] = set()
    for t in trajs:
        addrs |= ref_collections(read_refs(root, t), t.key)
    need = []
    for addr in sorted(addrs):
        if addr == UNDEF or addr + 16 > source.file_size:
            fail(f"{source.domain_id}: GCOL address {addr} outside the file")
        if is_covered(have, addr, addr + 16):
            head = view.read(addr, 16)
            if head[:4] != b"GCOL" or head[4] != 1:
                fail(f"{source.domain_id}: no version-1 GCOL at referenced address {addr}")
            size = struct.unpack_from("<Q", head, 8)[0]
            if not GCOL_MIN <= size <= GCOL_MAX or addr + size > source.file_size:
                fail(f"{source.domain_id}: GCOL at {addr} declares implausible size {size}")
            need.append((addr, addr + size))
            stats["gcol_known"] += 1
        else:
            need.append((addr, min(addr + GCOL_GUESS, source.file_size)))
    stats["gcol_collections"] = len(addrs)
    for start, end in subtract(need, have):
        jobs.append(["gcol", start, end - 1, piece_path(root, source.domain_id, start, end - 1, "gcol"), "-"])
    return jobs, stats


def cmd_plan(args: argparse.Namespace) -> None:
    """Emit TSV jobs: kind domain start end path file_size lfs_sha256 sha256."""
    root = Path(args.downloads)
    sources, trajs, meta = load_pins(args)
    rows = []
    kinds = {"meta": 0, "refs": 0, "gcol": 0}
    pending_bytes = 0
    for source in sources:
        jobs, _stats = plan_domain(root, source, trajs[source.domain_id], meta[source.domain_id])
        for kind, start, end, path, sha in jobs:
            kinds[kind] += 1
            pending_bytes += end - start + 1
            rows.append([kind, source.domain_id, start, end, path, source.file_size, source.lfs_sha256, sha])
    with open(args.out, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write("\t".join(str(v) for v in row) + "\n")
    print(f"plan pending={len(rows)} meta={kinds['meta']} refs={kinds['refs']} gcol={kinds['gcol']} "
          f"bytes={pending_bytes}")


def parse_header_blocks(text: str) -> list[tuple[int, dict[str, list[str]]]]:
    blocks: list[tuple[int, dict[str, list[str]]]] = []
    for chunk in re.split(r"(?=^HTTP/)", text, flags=re.M):
        lines = [line.rstrip("\r") for line in chunk.splitlines()]
        if not lines or not lines[0].startswith("HTTP/"):
            continue
        match = re.match(r"HTTP/\S+\s+(\d{3})", lines[0])
        status = int(match.group(1)) if match else 0
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers.setdefault(name.strip().lower(), []).append(value.strip())
        blocks.append((status, headers))
    return blocks


def cmd_check_piece(args: argparse.Namespace) -> None:
    """Validate one range response; exit 0 only for a complete 206 body."""
    text = Path(args.headers).read_text(encoding="iso-8859-1") if Path(args.headers).is_file() else ""
    blocks = parse_header_blocks(text)
    # Proxy CONNECT replies carry no content headers; ignore them.
    real = [(s, h) for s, h in blocks if not (s == 200 and "content-length" not in h and "content-range" not in h)]
    if not real:
        fail("no HTTP response headers captured")
    status, final = real[-1]
    if status != 206:
        fail(f"final response status {status}, expected 206 Partial Content")
    content_range = (final.get("content-range") or [""])[-1]
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
    if not match or tuple(map(int, match.groups())) != (args.start, args.end, args.size):
        fail(f"unexpected Content-Range {content_range!r}; wanted bytes {args.start}-{args.end}/{args.size}")
    commits = [v for _, h in blocks for v in h.get("x-repo-commit", [])]
    etags = [v.strip('"') for _, h in blocks for v in h.get("x-linked-etag", [])]
    sizes = [v for _, h in blocks for v in h.get("x-linked-size", [])]
    if not commits or any(c != REVISION for c in commits):
        fail(f"resolver did not confirm revision {REVISION}: {commits!r}")
    if not etags or any(e != args.etag for e in etags):
        fail(f"resolver x-linked-etag {etags!r} != pinned LFS sha256 {args.etag}")
    if sizes and any(int(s) != args.size for s in sizes):
        fail(f"resolver x-linked-size {sizes!r} != pinned size {args.size}")
    body = Path(args.body)
    got = body.stat().st_size if body.is_file() else 0
    want = args.end - args.start + 1
    if got != want:
        fail(f"{body}: {got} bytes, expected exactly {want}")
    print(got)


def cmd_finish_piece(args: argparse.Namespace) -> None:
    blob = Path(args.body).read_bytes()
    if len(blob) != args.bytes:
        fail(f"{args.body}: {len(blob)} bytes, expected {args.bytes}")
    if args.kind == "meta" and hashlib.sha256(blob).hexdigest() != args.sha256:
        fail(f"{args.body}: metadata range sha256 mismatch")
    if args.kind == "refs":
        try:
            ref_collections(blob, args.body)
        except SystemExit:
            raise SystemExit(2)  # semantic rejection: download.sh stops at once
    os.replace(args.body, args.out)


def decode_domain(root: Path, source: Source, trajs: list[Traj], meta: list[MetaRange]):
    """Yield (traj, codes) for every trajectory after a strict metadata walk."""
    checked_walk(root, source, trajs, meta)
    pieces = list_pieces(root, source.domain_id)
    view = local_view(source, pieces)
    cache: dict[int, dict[int, bytes]] = {}
    for t in trajs:
        codes = decode_refs(view, read_refs(root, t), cache, t.key)
        if len(codes) != t.num_frames * t.num_residues:
            fail(f"{t.key}: decoded {len(codes)} codes, expected frames*residues")
        yield t, codes


def code_stats(codes: bytes, residues: int) -> dict:
    counts = {chr(b): codes.count(b) for b in sorted(ALPHABET) if codes.count(b)}
    changed = sum(1 for i in range(residues, len(codes)) if codes[i] != codes[i - residues])
    cells = len(codes) - residues
    return {
        "symbol_counts": counts,
        "distinct_symbols": len(counts),
        "frame_change_fraction": round(changed / cells, 6) if cells else 0.0,
        "loop_fraction": round(codes.count(32) / len(codes), 6),
    }


def cmd_check_downloads(args: argparse.Namespace) -> None:
    root = Path(args.downloads)
    sources, trajs, meta = load_pins(args)
    total = 0
    piece_bytes = 0
    for source in sources:
        n = 0
        for _t, codes in decode_domain(root, source, trajs[source.domain_id], meta[source.domain_id]):
            total += len(codes)
            n += 1
        piece_bytes += sum(e - s for s, e, _k, _p in list_pieces(root, source.domain_id))
        print(f"ok {source.domain_id} trajectories={n} codes={source.codes}", flush=True)
    print(f"download_validation=ok domains={len(sources)} codes={total} piece_bytes={piece_bytes}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args: argparse.Namespace) -> None:
    data = Path(args.data_root)
    root = data / "downloads" / DATASET_ID
    samples = data / "samples" / DATASET_ID / SERIES_ID
    index = data / "index" / DATASET_ID / "samples.jsonl"
    filtered = data / "filtered" / DATASET_ID
    sources, trajs, meta = load_pins(args)
    samples.mkdir(parents=True, exist_ok=True)
    for stale in samples.iterdir():
        if stale.is_file():
            stale.unlink()
    index.parent.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)
    rows = []
    excluded = []
    for source in sources:
        for t, codes in decode_domain(root, source, trajs[source.domain_id], meta[source.domain_id]):
            stats = code_stats(codes, t.num_residues)
            if stats["distinct_symbols"] < 2:
                excluded.append({"trajectory": t.key, "reason": "fewer than 2 distinct DSSP codes"})
                print(f"exclude {t.key}: degenerate (one symbol)", flush=True)
                continue
            out = samples / f"{t.key}.u8"
            tmp = out.with_suffix(".part")
            tmp.write_bytes(codes)
            os.replace(tmp, out)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(codes),
                "value_count": len(codes),
                "shape": [t.num_frames, t.num_residues],
                "axes": ["frame_1ns", "residue"],
                "domain_id": t.domain_id,
                "temperature_K": int(t.temperature),
                "replica": int(t.replica),
                "num_frames": t.num_frames,
                "num_residues": t.num_residues,
                "source_path": source.path,
                "source_revision": REVISION,
                "source_lfs_sha256": source.lfs_sha256,
                "hdf5_dataset": f"/{t.domain_id}/{t.temperature}/{t.replica}/dssp",
                "hdf5_address": t.dssp_address,
                "payload_sha256": hashlib.sha256(codes).hexdigest(),
                "min": min(codes),
                "max": max(codes),
                **stats,
            })
        print(f"domain {source.domain_id} residues={source.num_residues} codes={source.codes} done", flush=True)
    tmp_index = index.with_suffix(".part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp_index, index)
    counts = sorted(r["value_count"] for r in rows)
    pooled: dict[str, int] = {}
    for r in rows:
        for k, v in r["symbol_counts"].items():
            pooled[k] = pooled.get(k, 0) + v
    by_temp = {}
    for temp in TEMPERATURES:
        sel = [r for r in rows if r["temperature_K"] == int(temp)]
        vals = sum(r["value_count"] for r in sel)
        by_temp[temp] = {
            "samples": len(sel),
            "values": vals,
            "loop_fraction": round(sum(r["symbol_counts"].get(" ", 0) for r in sel) / vals, 6) if vals else None,
            "mean_frame_change_fraction": round(sum(r["frame_change_fraction"] for r in sel) / len(sel), 6) if sel else None,
        }
    n = len(counts)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "revision": REVISION,
        "domains": len(sources),
        "samples": n,
        "excluded": excluded,
        "values": sum(counts),
        "bytes": sum(counts),
        "median_values": counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) // 2,
        "min_values": counts[0],
        "max_values": counts[-1],
        "pooled_symbol_counts": dict(sorted(pooled.items())),
        "pooled_loop_fraction": round(pooled.get(" ", 0) / sum(counts), 6),
        "by_temperature": by_temp,
    }
    (filtered / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(summary, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def pins(p: argparse.ArgumentParser) -> None:
        for name in ("--sources", "--trajectories", "--meta-ranges"):
            p.add_argument(name, required=True)

    p = sub.add_parser("discover")
    p.add_argument("--tree-dir", required=True)
    p.add_argument("--sources-out", required=True)
    p.add_argument("--trajectories-out", required=True)
    p.add_argument("--meta-out", required=True)
    p.add_argument("--count", type=int, default=N_DOMAINS)
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_discover)
    p = sub.add_parser("check-repo")
    pins(p)
    p.add_argument("--repo-json", required=True)
    p.add_argument("--tree-dir", required=True)
    p.set_defaults(func=cmd_check_repo)
    p = sub.add_parser("plan")
    pins(p)
    p.add_argument("--downloads", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("check-piece")
    p.add_argument("--headers", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--etag", required=True)
    p.set_defaults(func=cmd_check_piece)
    p = sub.add_parser("finish-piece")
    p.add_argument("--kind", required=True, choices=["meta", "refs", "gcol"])
    p.add_argument("--body", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--bytes", type=int, required=True)
    p.add_argument("--sha256", default="-")
    p.set_defaults(func=cmd_finish_piece)
    p = sub.add_parser("check-downloads")
    pins(p)
    p.add_argument("--downloads", required=True)
    p.set_defaults(func=cmd_check_downloads)
    p = sub.add_parser("build")
    pins(p)
    p.add_argument("--data-root", required=True)
    p.set_defaults(func=cmd_build)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
