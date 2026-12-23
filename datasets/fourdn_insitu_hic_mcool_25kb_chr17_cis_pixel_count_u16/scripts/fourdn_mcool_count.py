#!/usr/bin/env python3
"""Recipe tool for fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16 (stdlib only).

Adapted from the accepted recipe
datasets/fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32/scripts/fourdn_mcool.py
(same BlockStore walk, same HDF5 reader mcool_h5.py). Differences: a
different, multi-lab file selection; the pixels/count column is fetched too;
headers written by cooler 0.7.x (format v2), 0.8.x and 0.9.x are accepted;
only the cis prefix of each chr17 row is emitted.

Subcommands (no network access; download.sh does all I/O with curl):

  check-license    require the 4DN data-use sentence in the AWS Open Data
                   Registry entry
  check-portal     re-apply the selection rule to the current portal JSON,
                   require every pinned file to qualify unchanged, and
                   require that no pinned accession appears in the accepted
                   4DN recipes
  meta-plan        walk each pinned mcool through a BlockStore of fetched
                   128 KiB blocks and list the blocks still needed (exit 3
                   while blocks are missing, 0 when every file resolves)
  inventory        decode and validate every file, classify it
                   (keep / skip_duplicate_pixels / skip_unsorted_rows /
                   skip_overflow / skip_hollow), write inventory.tsv
  build            write one little-endian uint16 sample per kept file + index
  verify           re-decode, re-validate and compare with the build output

Natural record: one released 4DN mcool (one lab x biosource x condition,
merged replicates) at its 25 kb resolution; the sample is the count column of
the cooler-native chr17 x chr17 (cis) block: for every chr17 row bin1, in
stored order, the counts of the leading pixels with bin2_id < first chr18 bin.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import re
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcool_h5 as H  # noqa: E402

DATASET_ID = "fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16"
SERIES = "hic_25kb_chr17_cis_pixel_count_u16"
BLOCK_SIZE = 1 << 17  # 128 KiB aligned range blocks
N_FILES = 77
MIN_FILE_SIZE = 1_000_000_000
U16_MAX = 65535
HOLLOW_MAX = 256  # a file whose largest cis count is below this is skipped (upper byte unused)
LICENSE_SENTENCE = ("External data users may freely download, analyze, and publish results based on "
                    "any 4DN data provided here without restrictions.")
MIN_VALUES = 1000
MIN_DISTINCT = 100

# Labs / biosources excluded by rule: the Dixon lab (all its mcools: the
# accepted bin2_id recipe's RPE-1 series and its b-ALL patient material), the
# Casellas lab and every HCT116 RAD21-AID biosource (the accepted .pairs
# recipe's series and its Aiden-lab counterpart), and primary human donor
# tissue (heart donors, olfactory epithelium).
EXCLUDED_LABS = {"Jesse Dixon, SALK", "Rafael Casellas, NIH"}
EXCLUDED_BIOSOURCE_SUBSTRINGS = ("AID-tagged RAD21",)
EXCLUDED_BIOSOURCES = {"heart left atrium", "heart left ventricle", "olfactory receptor cell"}
# Non-crosslinked Hi-C (a negative-control protocol with a different generation
# process) is excluded by condition text, case-insensitive.
EXCLUDED_CONDITION_SUBSTRINGS = ("w/out crosslinking", "without crosslinking")
ACCEPTED_4DN_RECIPES = ("fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32",
                        "fourdn_hct116_rad21aid_hic_pairs_positions_i32")

# GRCh38 primary assembly as stored in the 4DN DCIC chromsizes (chr1-22, X, Y).
GRCH38 = [
    ("chr1", 248956422), ("chr2", 242193529), ("chr3", 198295559), ("chr4", 190214555),
    ("chr5", 181538259), ("chr6", 170805979), ("chr7", 159345973), ("chr8", 145138636),
    ("chr9", 138394717), ("chr10", 133797422), ("chr11", 135086622), ("chr12", 133275309),
    ("chr13", 114364328), ("chr14", 107043718), ("chr15", 101991189), ("chr16", 90338345),
    ("chr17", 83257441), ("chr18", 80373285), ("chr19", 58617616), ("chr20", 64444167),
    ("chr21", 46709983), ("chr22", 50818468), ("chrX", 156040895), ("chrY", 57227415),
]
REAL_SPEC = {"resolution": 25000, "chroms": GRCH38, "target": "chr17", "nbins": 123541}
COLUMNS = ("pixels/bin2_id", "pixels/count")

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host")


def log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------ sources
SELECTION_FIELDS = ["ordinal", "accession", "lab", "biosource", "condition", "replicate_info",
                    "date_created", "file_size", "md5sum", "etag", "url"]


def load_selection(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "scripts" / "selection.tsv").open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
        if reader.fieldnames != SELECTION_FIELDS:
            raise SystemExit(f"selection.tsv header {reader.fieldnames}")
        rows = list(reader)
    if len(rows) != N_FILES or len({r["accession"] for r in rows}) != N_FILES:
        raise SystemExit(f"selection.tsv must list {N_FILES} distinct files, found {len(rows)}")
    for i, r in enumerate(rows, 1):
        if r["ordinal"] != f"{i:02d}":
            raise SystemExit(f"selection.tsv ordinal {r['ordinal']} out of order")
        if not re.fullmatch(r"https://4dn-open-data-public\.s3\.amazonaws\.com/fourfront-webprod/wfoutput/"
                            r"[0-9a-f-]{36}/" + r["accession"] + r"\.mcool", r["url"]):
            raise SystemExit(f"unexpected URL for {r['accession']}")
        r["file_size"] = int(r["file_size"])
        r["slug"] = re.sub(r"[^a-z0-9]+", "", r["lab"].split(",")[0].split()[-1].lower())
    keys = [(r["lab"], r["biosource"], r["condition"]) for r in rows]
    if len(set(keys)) != len(keys):
        raise SystemExit("two pinned files share one (lab, biosource, condition)")
    return rows


def qualifies(item: dict) -> bool:
    """Per-file rule; group_select() then keeps one file per condition."""
    t = item.get("track_and_facet_info", {})
    bio = t.get("biosource_name", "")
    return (t.get("experiment_type") == "in situ Hi-C"
            and t.get("lab_name") == "4DN DCIC, HMS"
            and t.get("experimental_lab") not in EXCLUDED_LABS
            and not any(s in bio for s in EXCLUDED_BIOSOURCE_SUBSTRINGS)
            and bio not in EXCLUDED_BIOSOURCES
            and not any(s in (t.get("condition") or "").lower() for s in EXCLUDED_CONDITION_SUBSTRINGS)
            and t.get("replicate_info") == "merged replicates"
            and item.get("genome_assembly") == "GRCh38"
            and item.get("file_type") == "contact matrix"
            and item.get("status") == "released"
            and int(item.get("file_size") or 0) >= MIN_FILE_SIZE)


def group_select(graph: list[dict], excluded: set[str]) -> dict[str, dict]:
    """One merged-replicates mcool per (experimental_lab, biosource, condition):
    the most recently created one (the 2024 DCIC re-processing where a group
    has both an original and a re-processed merged file of the same reads).
    Accessions named anywhere in the accepted 4DN recipes are removed first
    (this drops 4DNFIUMP8ZZ6, WTC-11 undifferentiated, which the bin2_id
    recipe's README mentions as a scouting file)."""
    groups: dict[tuple, list] = {}
    for g in graph:
        if qualifies(g) and g["accession"] not in excluded:
            t = g["track_and_facet_info"]
            groups.setdefault((t["experimental_lab"], t["biosource_name"], t["condition"]), []).append(g)
    out = {}
    for items in groups.values():
        items.sort(key=lambda g: (g["date_created"], g["accession"]), reverse=True)
        out[items[0]["accession"]] = items[0]
    return out


def accepted_recipe_accessions(repo_root: Path) -> tuple[set[str], list[str]]:
    found: set[str] = set()
    seen = []
    for rid in ACCEPTED_4DN_RECIPES:
        rdir = repo_root / "datasets" / rid
        if not rdir.is_dir():
            continue
        seen.append(rid)
        for path in rdir.rglob("*"):
            if path.is_file() and path.suffix in (".tsv", ".toml", ".md", ".py", ".sh", ".txt", ".json"):
                found |= set(re.findall(r"4DNF[A-Z0-9]{8}", path.read_text(encoding="utf-8", errors="replace")))
    return found, seen


# ------------------------------------------------------------- mcool access
class Resolver:
    """Resolves the structures of one file step by step; every independent
    step that hits a MissingBlock records it and the walk goes on, so one
    download round can fetch several blocks of the same file."""

    def __init__(self, h5: H.H5File, spec: dict) -> None:
        self.h5 = h5
        self.spec = spec
        self.missing: set[int] = set()
        self.base = f"/resolutions/{spec['resolution']}"

    def attempt(self, fn):
        try:
            return fn()
        except H.MissingBlock as exc:
            self.missing.add(exc.index)
            return None

    def layout(self) -> dict | None:
        h5 = self.h5
        root_attrs = self.attempt(lambda: h5.attributes(h5.messages(h5.root_header)))
        res_attrs = self.attempt(lambda: h5.attributes(h5.messages(h5.resolve(self.base))))
        names = ["chroms/name", "chroms/length", "indexes/chrom_offset", "indexes/bin1_offset", *COLUMNS]
        infos = {n: self.attempt(lambda n=n: h5.dataset(h5.resolve(f"{self.base}/{n}"))) for n in names}
        if root_attrs is None or res_attrs is None or any(v is None for v in infos.values()):
            return None
        small = {n: self.attempt(lambda n=n: H.read_small_1d(h5, infos[n])) for n in names[:4]}
        if any(v is None for v in small.values()):
            return None
        out = {"root_attrs": root_attrs, "res_attrs": res_attrs, "infos": infos,
               "chrom_names": small["chroms/name"], "chrom_lengths": small["chroms/length"],
               "chrom_offset": small["indexes/chrom_offset"], "bin1_offset": small["indexes/bin1_offset"]}
        check_header(out, self.spec)
        k = [c for c, _ in self.spec["chroms"]].index(self.spec["target"])
        lo, hi = out["chrom_offset"][k], out["chrom_offset"][k + 1]
        first, stop = out["bin1_offset"][lo], out["bin1_offset"][hi]
        if stop - first < MIN_VALUES:
            raise H.H5Error(f"{self.spec['target']} row block has only {stop - first} pixels")
        out.update(row_lo=lo, row_hi=hi, first=first, stop=stop)
        # Breadth-first prefetch: list every missing B-tree node of the span
        # in one round (deep files have hundreds of leaves in the chr17 span);
        # the validated chunk list then comes from the unchanged reader.
        pending = set()
        for n in COLUMNS:
            pending |= btree_missing_nodes(h5, infos[n], first, stop)
        if pending:
            self.missing |= pending
            return None
        chunks = {n: self.attempt(lambda n=n: H.chunks_in_range(h5, infos[n], first, stop)) for n in COLUMNS}
        if any(v is None for v in chunks.values()):
            return None
        out["chunks"] = chunks
        return out


def btree_missing_nodes(h5: H.H5File, info: dict, first: int, stop: int) -> set[int]:
    """Block indices of every not-yet-fetched v1 chunk B-tree node reachable
    in the descent toward elements [first, stop), found breadth-first: a node
    whose block is missing is recorded and its siblings are still visited.
    Only a fetch planner; H.chunks_in_range does the validated walk."""
    (chunk,) = tuple(info["chunk_shape"])
    lo = (first // chunk) * chunk
    hi = ((stop - 1) // chunk) * chunk
    key_size = 24
    missing: set[int] = set()
    frontier = [int(info["chunk_btree"])]
    seen: set[int] = set()
    while frontier:
        nxt = []
        for node in frontier:
            if node in seen:
                continue
            seen.add(node)
            try:
                header = h5.read(node, 24)
                if header[:4] != b"TREE" or header[4] != 1:
                    return missing  # let chunks_in_range report the structural error
                level, entries = header[5], H.u16(header, 6)
                body = h5.read(node + 24, entries * (key_size + 8) + key_size)
            except H.MissingBlock as exc:
                missing.add(exc.index)
                continue
            if level == 0:
                continue  # leaf: its children are data chunks (payload_blocks)
            offs = [H.u64(body, i * (key_size + 8) + 8) for i in range(entries)]
            for i in range(entries):
                upper = offs[i + 1] if i + 1 < entries else None
                if offs[i] <= hi and (upper is None or upper > lo):
                    nxt.append(H.u64(body, i * (key_size + 8) + key_size))
        frontier = nxt
    return missing


def format_version(sa: dict) -> int:
    raw = sa.get("format-version")
    if raw not in (2, 3, "2", "3"):
        raise H.H5Error(f"cooler format-version {raw!r}")
    return int(raw)


def check_header(lay: dict, spec: dict) -> None:
    ra, sa = lay["root_attrs"], lay["res_attrs"]
    if ra.get("format") != "HDF5::MCOOL":
        raise H.H5Error(f"root format attribute {ra.get('format')!r}")
    fv = format_version(sa)
    # Cooler format v2 (cooler 0.7.x) has no storage-mode attribute: v2
    # matrices are always stored as the symmetric upper triangle. v3 must say so.
    if fv == 3 and sa.get("storage-mode") != "symmetric-upper":
        raise H.H5Error(f"storage-mode {sa.get('storage-mode')!r}, expected 'symmetric-upper'")
    if fv == 2 and "storage-mode" in sa:
        raise H.H5Error("format v2 header unexpectedly carries storage-mode")
    want = {"format": "HDF5::Cooler", "bin-type": "fixed", "bin-size": spec["resolution"],
            "nchroms": len(spec["chroms"]), "nbins": spec["nbins"]}
    for key, value in want.items():
        if sa.get(key) != value:
            raise H.H5Error(f"resolution attribute {key}={sa.get(key)!r}, expected {value!r}")
    if not str(sa.get("generated-by", "")).startswith("cooler-"):
        raise H.H5Error(f"generated-by {sa.get('generated-by')!r}")
    names = [c for c, _ in spec["chroms"]]
    lengths = [n for _, n in spec["chroms"]]
    if lay["chrom_names"] != names or lay["chrom_lengths"] != lengths:
        raise H.H5Error("chroms/name or chroms/length differ from the pinned assembly")
    co = lay["chrom_offset"]
    expect = [0]
    for n in lengths:
        expect.append(expect[-1] + -(-n // spec["resolution"]))
    if co != expect or co[-1] != spec["nbins"]:
        raise H.H5Error("indexes/chrom_offset does not match the fixed-bin lattice")
    b1 = lay["bin1_offset"]
    nnz = sa.get("nnz")
    info = lay["infos"]["pixels/bin2_id"]
    if H.element_format(info["datatype"]) != "q" or tuple(info["shape"]) != (nnz,):
        raise H.H5Error(f"pixels/bin2_id is not int64[{nnz}]")
    H.validate_filters(info["filters"])
    info = lay["infos"]["pixels/count"]
    dtype = bytes(info["datatype"])
    if dtype[0] & 0x0F != 0:
        # Balanced or aggregated coolers can carry float counts: abort, never round.
        raise H.H5Error(f"pixels/count is not an integer datatype (class {dtype[0] & 0x0F}); refusing to round")
    if H.element_format(dtype) not in ("i", "q") or tuple(info["shape"]) != (nnz,):
        raise H.H5Error(f"pixels/count is not int32/int64[{nnz}]")
    H.validate_filters(info["filters"])
    if len(b1) != spec["nbins"] + 1 or b1[0] != 0 or b1[-1] != nnz:
        raise H.H5Error("indexes/bin1_offset framing (length, first, last != nnz)")
    if any(b1[i] > b1[i + 1] for i in range(len(b1) - 1)):
        raise H.H5Error("indexes/bin1_offset is not monotone")


def payload_blocks(store: H.BlockStore, lay: dict) -> set[int]:
    need: set[int] = set()
    for items in lay["chunks"].values():
        for item in items:
            need.update(store.blocks_for(int(item["address"]), int(item["stored_bytes"])))
    return need


def cis_extract(bin2: array, count: array, b1off: list, lo: int, hi: int, nbins: int) -> tuple[array, dict]:
    """Row-by-row checks of the chr17 CSR row block and extraction of the cis
    prefix of every row (leading pixels with bin2 < first bin of chr18).

    The cooler spec sorts pixels by (bin1, bin2), so a row must be strictly
    increasing in bin2 and its first pixel must be >= the diagonal
    (symmetric-upper storage). Rows that violate the order are counted, not
    repaired: rows_unsorted (e.g. the 25 kb level of mcools coarsened by
    cooler 0.7.x stores rows as concatenations of disjoint ascending runs)
    and duplicate_pixels (the same (bin1, bin2) stored twice, a cooler 0.8.x
    coarsening artifact). classify() skips such files whole; they are never
    re-sorted, summed or dropped pixel by pixel, so every emitted sample is
    in stored order. (For an unsorted row the statistics below use its
    bin2-sorted cis part, only to report max/ones of skipped files.)
    Returns (cis counts, same typecode as count; statistics)."""
    first = b1off[lo]
    n = b1off[hi] - first
    if len(bin2) != n or len(count) != n:
        raise H.H5Error("decoded span length != bin1_offset difference")
    out = array(count.typecode)
    nonempty = cis_rows = diag_rows = unsorted = dups = 0
    for row in range(lo, hi):
        a, b = b1off[row] - first, b1off[row + 1] - first
        if a == b:
            continue
        nonempty += 1
        ordered = all(bin2[i] < bin2[i + 1] for i in range(a, b - 1))
        if ordered:
            cols = bin2[a:b]
            vals = count[a:b]
        else:
            unsorted += 1
            pairs = sorted(zip(bin2[a:b], count[a:b]))
            cols = array("q", [c for c, _ in pairs])
            vals = array(count.typecode, [v for _, v in pairs])
            dups += sum(1 for i in range(len(cols) - 1) if cols[i] == cols[i + 1])
        if cols[0] < row:
            raise H.H5Error(f"row {row}: bin2 {cols[0]} below the diagonal (not upper triangle)")
        if cols[-1] >= nbins:
            raise H.H5Error(f"row {row}: bin2 {cols[-1]} >= nbins {nbins}")
        k = bisect.bisect_left(cols, hi)
        if k:
            cis_rows += 1
            diag_rows += cols[0] == row
            out.extend(vals[:k])
    if len(out) < MIN_VALUES:
        raise H.H5Error(f"only {len(out)} cis pixels")
    lo_v, hi_v = min(out), max(out)
    if lo_v < 1:
        raise H.H5Error(f"stored pixel with count {lo_v} (< 1)")
    ones = out.count(1)
    distinct = len(set(out))
    return out, {"row_pixels": n, "cis_pixels": len(out), "trans_pixels": n - len(out), "rows": hi - lo,
                 "nonempty_rows": nonempty, "cis_rows": cis_rows, "diag_rows": diag_rows,
                 "rows_unsorted": unsorted, "duplicate_pixels": dups,
                 "min": lo_v, "max": hi_v, "ones": ones, "distinct": distinct, "sum": sum(out)}


def classify(stats: dict) -> str:
    if stats["duplicate_pixels"]:
        return "skip_duplicate_pixels"
    if stats["rows_unsorted"]:
        return "skip_unsorted_rows"
    if stats["max"] > U16_MAX:
        return "skip_overflow"
    if stats["max"] < HOLLOW_MAX:
        return "skip_hollow"
    if stats["distinct"] < MIN_DISTINCT:
        raise H.H5Error(f"only {stats['distinct']} distinct counts")
    return "keep"


def decode_file(raw, size: int, spec: dict = REAL_SPEC) -> dict:
    h5 = H.H5File(raw, size)
    res = Resolver(h5, spec)
    lay = res.layout()
    if lay is None:
        raise H.MissingBlock(min(res.missing))
    first, stop = lay["first"], lay["stop"]
    _, raw2 = H.read_range_1d(h5, lay["infos"]["pixels/bin2_id"], first, stop)
    bin2 = array("q")
    bin2.frombytes(raw2)
    del raw2
    code, rawc = H.read_range_1d(h5, lay["infos"]["pixels/count"], first, stop)
    count = array(code)
    count.frombytes(rawc)
    del rawc
    cis, stats = cis_extract(bin2, count, lay["bin1_offset"], lay["row_lo"], lay["row_hi"], spec["nbins"])
    status = classify(stats)
    return {"layout": lay, "bin2": bin2, "count": count, "cis": cis, "stats": stats, "status": status,
            "count_code": code}


def block_dir(downloads: Path, src: dict) -> Path:
    return downloads / "blocks" / src["accession"]


def open_store(downloads: Path, src: dict) -> H.BlockStore:
    return H.BlockStore(block_dir(downloads, src), src["file_size"], BLOCK_SIZE)


# ----------------------------------------------------------- subcommands
def cmd_check_license(args) -> int:
    text = Path(args.yaml).read_text(encoding="utf-8", errors="replace")
    if "License: " + LICENSE_SENTENCE not in text or "4dn-open-data-public" not in text:
        raise SystemExit("AWS registry entry lacks the 4DN unrestricted-use License sentence")
    log("license ok: 4DN open data, unrestricted use (AWS Open Data Registry entry)")
    return 0


def cmd_check_portal(args) -> int:
    graph = json.load(open(args.json, encoding="utf-8"))["@graph"]
    accepted, seen = accepted_recipe_accessions(Path(args.repo_root))
    chosen = group_select(graph, accepted)
    rows = load_selection(Path(args.recipe_dir))
    for r in rows:
        g = chosen.get(r["accession"])
        if g is None:
            raise SystemExit(f"pinned {r['accession']} no longer qualifies or is no longer the chosen file of its group")
        t = g["track_and_facet_info"]
        if (g["file_size"] != r["file_size"] or g["md5sum"] != r["md5sum"] or g["open_data_url"] != r["url"]
                or t["experimental_lab"] != r["lab"] or t["biosource_name"] != r["biosource"]
                or t["condition"] != r["condition"] or t["replicate_info"] != r["replicate_info"]):
            raise SystemExit(f"pinned {r['accession']} changed in the portal")
    extra = sorted(set(chosen) - {r["accession"] for r in rows})
    if extra:
        log(f"WARNING: portal now selects {len(extra)} further files (not collected): {extra}")
    overlap = sorted(accepted & {r["accession"] for r in rows})
    if overlap:
        raise SystemExit(f"pinned accessions already used by accepted 4DN recipes: {overlap}")
    missing = sorted(set(ACCEPTED_4DN_RECIPES) - set(seen))
    if missing:
        log(f"WARNING: accepted 4DN recipe directories not found (lab/biosource rule still applies): {missing}")
    log(f"portal ok: {len(rows)} pinned GRCh38 in situ Hi-C mcools qualify unchanged; "
        f"no overlap with {len(accepted)} accessions of {seen}")
    return 0


def cmd_meta_plan(args) -> int:
    downloads = Path(args.downloads)
    sources = load_selection(Path(args.recipe_dir))
    requests = []
    resolved = 0
    for src in sources:
        bdir = block_dir(downloads, src)
        bdir.mkdir(parents=True, exist_ok=True)
        store = open_store(downloads, src)
        missing: set[int] = set()
        try:
            res = Resolver(H.H5File(store, src["file_size"]), REAL_SPEC)
            lay = res.layout()
            missing |= res.missing
            if lay is not None:
                missing |= {i for i in payload_blocks(store, lay) if not store.block_path(i).is_file()}
        except H.MissingBlock as exc:
            missing.add(exc.index)
        except H.H5Error as exc:
            raise SystemExit(f"{src['accession']}: invalid payload: {exc}")
        if not missing:
            resolved += 1
        for index in sorted(missing):
            start, end = store.block_span(index)
            requests.append((src["url"], start, end - 1, str(store.block_path(index)), src["etag"], src["file_size"]))
    with (downloads / "block_requests.tsv").open("w", encoding="utf-8") as fh:
        for row in requests:
            fh.write("\t".join(str(v) for v in row) + "\n")
    log(f"meta-plan resolved={resolved}/{len(sources)} block_requests={len(requests)}")
    return 0 if not requests else 3


INVENTORY_FIELDS = ["ordinal", "accession", "status", "generated_by", "format_version", "count_dtype", "nnz_total",
                    "cooler_sum", "row_pixels", "cis_pixels", "trans_pixels", "nonempty_rows", "diag_rows",
                    "rows_unsorted", "duplicate_pixels",
                    "min", "max", "ones", "distinct", "cis_sum"]


def inventory_row(src: dict, dec: dict) -> list:
    st, sa = dec["stats"], dec["layout"]["res_attrs"]
    return [src["ordinal"], src["accession"], dec["status"], sa.get("generated-by"), sa.get("format-version"),
            {"i": "int32", "q": "int64"}[dec["count_code"]], sa.get("nnz"), sa.get("sum"), st["row_pixels"],
            st["cis_pixels"], st["trans_pixels"], st["nonempty_rows"], st["diag_rows"], st["rows_unsorted"],
            st["duplicate_pixels"], st["min"], st["max"],
            st["ones"], st["distinct"], st["sum"]]


def read_inventory(downloads: Path) -> dict[str, dict]:
    with (downloads / "inventory.tsv").open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        if reader.fieldnames != INVENTORY_FIELDS:
            raise SystemExit("inventory.tsv header mismatch; rerun download.sh")
        return {r["accession"]: r for r in reader}


def cmd_inventory(args) -> int:
    downloads = Path(args.downloads)
    sources = load_selection(Path(args.recipe_dir))
    rows = []
    for src in sources:
        store = open_store(downloads, src)
        try:
            dec = decode_file(store, src["file_size"])
        except H.MissingBlock as exc:
            raise SystemExit(f"{src['accession']}: block {exc.index} missing; rerun download.sh")
        except H.H5Error as exc:
            raise SystemExit(f"{src['accession']}: invalid payload: {exc}")
        row = inventory_row(src, dec)
        rows.append(row)
        st = dec["stats"]
        log(f"inventory {src['ordinal']} {src['accession']} {dec['status']} cis={st['cis_pixels']} "
            f"trans={st['trans_pixels']} max={st['max']} ones={st['ones'] / st['cis_pixels']:.3f} "
            f"unsorted_rows={st['rows_unsorted']} dup={st['duplicate_pixels']} "
            f"generated_by={row[3]}")
    with (downloads / "inventory.tsv").open("w", encoding="utf-8") as fh:
        fh.write("\t".join(INVENTORY_FIELDS) + "\n")
        for r in rows:
            fh.write("\t".join(str(v) for v in r) + "\n")
    kept = [r for r in rows if r[2] == "keep"]
    log(f"inventory ok: {len(rows)} files, keep={len(kept)} "
        f"skip_overflow={sum(r[2] == 'skip_overflow' for r in rows)} "
        f"skip_hollow={sum(r[2] == 'skip_hollow' for r in rows)} "
        f"skip_duplicate_pixels={sum(r[2] == 'skip_duplicate_pixels' for r in rows)} "
        f"skip_unsorted_rows={sum(r[2] == 'skip_unsorted_rows' for r in rows)}, "
        f"kept cis pixels={sum(r[9] for r in kept)}")
    if len(kept) < 20:
        raise SystemExit(f"only {len(kept)} files kept")
    return 0


def sample_rel(src: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES}/{src['ordinal']}_{src['accession']}_{src['slug']}.u16"


def cmd_build(args) -> int:
    root = Path(args.data_root)
    downloads = root / "downloads" / DATASET_ID
    sources = load_selection(Path(args.recipe_dir))
    inventory = read_inventory(downloads)
    out_dir = root / "samples" / DATASET_ID / SERIES
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    skipped = []
    total_ones = 0
    for src in sources:
        dec = decode_file(open_store(downloads, src), src["file_size"])
        inv = inventory.get(src["accession"])
        if inv is None or [str(v) for v in inventory_row(src, dec)] != [inv[k] for k in INVENTORY_FIELDS]:
            raise SystemExit(f"{src['accession']}: decode differs from inventory.tsv; rerun download.sh")
        st = dec["stats"]
        if dec["status"] != "keep":
            skipped.append((src["accession"], dec["status"], st["max"]))
            log(f"build {src['ordinal']} {src['accession']} SKIPPED {dec['status']} max={st['max']}")
            continue
        values = array("H", dec["cis"])  # lossless: classify() guaranteed 1 <= v <= 65535
        rel = sample_rel(src)
        (root / rel).write_bytes(values.tobytes())
        total_ones += st["ones"]
        lay = dec["layout"]
        rows.append({"dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": rel,
                     "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                     "element_size_bytes": 2, "sample_size_bytes": 2 * len(values),
                     "value_count": len(values), "min": min(values), "max": max(values),
                     "accession": src["accession"], "lab": src["lab"], "biosource": src["biosource"],
                     "condition": src["condition"], "chromosome": REAL_SPEC["target"],
                     "resolution_bp": REAL_SPEC["resolution"], "row_bin_lo": lay["row_lo"],
                     "row_bin_hi": lay["row_hi"], "nonempty_rows": st["nonempty_rows"],
                     "trans_pixels_dropped": st["trans_pixels"],
                     "fraction_ones": round(st["ones"] / len(values), 6),
                     "generated_by": lay["res_attrs"].get("generated-by"),
                     "source_count_dtype": {"i": "int32", "q": "int64"}[dec["count_code"]],
                     "source_element_span": [lay["first"], lay["stop"]]})
        log(f"build {src['ordinal']} {src['accession']} values={len(values)} max={st['max']} "
            f"ones={st['ones'] / len(values):.3f} -> {rel}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    vals = sorted(r["value_count"] for r in rows)
    log(f"build skipped={skipped}")
    log(f"build ok: samples={len(rows)} values={sum(vals)} bytes={total} median_values={vals[len(vals) // 2]} "
        f"fraction_ones={total_ones / sum(vals):.4f}")
    return 0


def independent_cis(bin2: array, count: array, b1off: list, lo: int, hi: int) -> tuple[array, int, int]:
    """Second, differently coded extraction used by verify: per row, a dict
    bin2 -> count over the cis pixels (bin2 < hi), emitted in sorted key order,
    plus an independent count of rows whose stored bin2 sequence is not
    strictly increasing. For a file with no unsorted row the sorted-key order
    is the stored order. Returns (cis counts, duplicated cis pixels,
    unsorted rows)."""
    first = b1off[lo]
    out = array(count.typecode)
    dups = 0
    unsorted = 0
    for row in range(lo, hi):
        a, b = b1off[row] - first, b1off[row + 1] - first
        cells: dict[int, int] = {}
        for i in range(a, b):
            c = bin2[i]
            if c < hi:
                if c in cells:
                    dups += 1
                cells[c] = count[i]
        seq = bin2[a:b]
        if any(x >= y for x, y in zip(seq, seq[1:])):
            unsorted += 1
        out.extend(cells[c] for c in sorted(cells))
    return out, dups, unsorted


def cmd_verify(args) -> int:
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    downloads = root / "downloads" / DATASET_ID
    sources = load_selection(recipe)
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in the index")
    total_bytes = 0
    hashes = set()
    kept_paths = []
    for src in sources:
        rel = sample_rel(src)
        dec = decode_file(open_store(downloads, src), src["file_size"])
        lay = dec["layout"]
        alt, alt_dups, alt_unsorted = independent_cis(dec["bin2"], dec["count"], lay["bin1_offset"],
                                                      lay["row_lo"], lay["row_hi"])
        if alt_dups:
            expect = "skip_duplicate_pixels"
        elif alt_unsorted:
            expect = "skip_unsorted_rows"
        else:
            if alt != dec["cis"]:
                raise SystemExit(f"{src['accession']}: cis extraction disagrees between the two methods")
            mx = max(alt)
            expect = "skip_overflow" if mx > U16_MAX else "skip_hollow" if mx < HOLLOW_MAX else "keep"
        if expect != dec["status"]:
            raise SystemExit(f"{src['accession']}: status {dec['status']} but max {mx}")
        if expect != "keep":
            if rel in by_path or (root / rel).exists():
                raise SystemExit(f"{src['accession']}: skipped file ({expect}) has a sample")
            log(f"verify {src['ordinal']} {src['accession']} skipped ok ({expect})")
            continue
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"{src['accession']}: kept file missing from the index")
        kept_paths.append(rel)
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES:
            raise SystemExit(f"index row mismatch for {src['accession']}")
        for key, value in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little"),
                           ("element_size_bytes", 2)):
            if row[key] != value:
                raise SystemExit(f"{src['accession']}: index {key}={row[key]!r}")
        data = (root / rel).read_bytes()
        if len(data) != row["sample_size_bytes"] or len(data) != 2 * row["value_count"]:
            raise SystemExit(f"{src['accession']}: sample size disagrees with the index")
        stored = array("H")
        stored.frombytes(data)
        if len(stored) != len(alt) or any(a != b for a, b in zip(stored, alt)):
            raise SystemExit(f"{src['accession']}: sample differs from the re-decoded chr17 cis count block")
        smin, smax = min(stored), max(stored)
        if (smin, smax) != (row["min"], row["max"]):
            raise SystemExit(f"{src['accession']}: index min/max differ from the stored uint16 values")
        if smin < 1 or smax < HOLLOW_MAX or smin == smax:
            raise SystemExit(f"{src['accession']}: degenerate or hollow sample (min {smin}, max {smax})")
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            raise SystemExit(f"{src['accession']}: duplicate sample content")
        hashes.add(digest)
        total_bytes += len(data)
        log(f"verify {src['ordinal']} {src['accession']} ok values={len(stored)} max={smax} "
            f"ones={stored.count(1) / len(stored):.3f}")
    if sorted(kept_paths) != sorted(by_path):
        raise SystemExit("index lists samples that are not kept files")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES).glob("*"))
    if on_disk != sorted(Path(p).name for p in kept_paths):
        raise SystemExit("sample directory content does not match the kept files")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    (series,) = [s for s in manifest["series"] if s["id"] == SERIES]
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes ({series['sample_count']}, "
                         f"{series['total_size_bytes']}) != realized ({len(rows)}, {total_bytes})")
    vals = sorted(r["value_count"] for r in rows)
    log(f"verify ok: samples={len(rows)} values={sum(vals)} bytes={total_bytes} median_values={vals[len(vals) // 2]}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("yaml"); p.set_defaults(fn=cmd_check_license)
    p = sub.add_parser("check-portal"); p.add_argument("json"); p.add_argument("--recipe-dir", required=True)
    p.add_argument("--repo-root", required=True); p.set_defaults(fn=cmd_check_portal)
    for name, fn in (("meta-plan", cmd_meta_plan), ("inventory", cmd_inventory)):
        p = sub.add_parser(name); p.add_argument("--downloads", required=True)
        p.add_argument("--recipe-dir", required=True); p.set_defaults(fn=fn)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name); p.add_argument("--data-root", required=True)
        p.add_argument("--recipe-dir", required=True); p.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
