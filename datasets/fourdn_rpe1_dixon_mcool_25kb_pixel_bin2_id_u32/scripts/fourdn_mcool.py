#!/usr/bin/env python3
"""Recipe tool for fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32 (stdlib only).

Subcommands (no network access; download.sh does all I/O with curl):

  check-license  require the 4DN data-use sentence in the AWS Open Data
                 Registry entry
  check-portal   re-apply the selection rule to the current portal JSON and
                 require every pinned file to qualify unchanged
  meta-plan      walk each pinned mcool through a BlockStore of fetched
                 128 KiB blocks and list the blocks still needed (exit 3 while
                 blocks are missing, 0 when every file resolves)
  inventory      decode and validate the chr17 row block of every file from
                 its blocks, write inventory.tsv (download payload check)
  build          write one little-endian uint32 sample per file + index
  verify         re-decode, re-validate and compare with the build output

Natural record: one released 4DN mcool (one experiment condition) at its
25 kb resolution; the sample is the cooler-native chr17 row block of
pixels/bin2_id, i.e. elements [bin1_offset[chrom_offset[16]],
bin1_offset[chrom_offset[17]]) in stored order.
"""
from __future__ import annotations

import argparse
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

DATASET_ID = "fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32"
SERIES = "hic_25kb_chr17_pixel_bin2_id_u32"
BLOCK_SIZE = 1 << 17  # 128 KiB aligned range blocks
N_FILES = 24
LICENSE_SENTENCE = ("External data users may freely download, analyze, and publish results based on "
                    "any 4DN data provided here without restrictions.")
MIN_VALUES = 1000
MIN_DISTINCT = 100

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

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host")


def log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------ sources
SELECTION_FIELDS = ["ordinal", "accession", "biosource", "condition", "replicate_info",
                    "file_size", "md5sum", "etag", "url"]


def load_selection(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "scripts" / "selection.tsv").open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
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
        r["slug"] = slug(r)
    return rows


def slug(r: dict) -> str:
    gene = "nipbl" if "NIPBL" in r["biosource"] else "rad21"
    text = f"{gene}_{r['condition']}".lower().replace("clone ", "").replace("post release ", "")
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def qualifies(item: dict) -> bool:
    t = item.get("track_and_facet_info", {})
    return (t.get("experimental_lab") == "Jesse Dixon, SALK"
            and t.get("biosource_name", "").startswith("dTAG-")
            and "hTERT-RPE-1" in t.get("biosource_name", "")
            and t.get("experiment_type") == "in situ Hi-C"
            and t.get("lab_name") == "4DN DCIC, HMS"
            and item.get("genome_assembly") == "GRCh38"
            and item.get("file_type") == "contact matrix"
            and item.get("status") == "released")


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
        names = ["chroms/name", "chroms/length", "indexes/chrom_offset", "indexes/bin1_offset",
                 "pixels/bin2_id"]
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
        chunks = {n: self.attempt(lambda n=n: H.chunks_in_range(h5, infos[n], first, stop))
                  for n in ("pixels/bin2_id",)}
        if any(v is None for v in chunks.values()):
            return None
        out["chunks"] = chunks
        return out


def check_header(lay: dict, spec: dict) -> None:
    ra, sa = lay["root_attrs"], lay["res_attrs"]
    if ra.get("format") != "HDF5::MCOOL":
        raise H.H5Error(f"root format attribute {ra.get('format')!r}")
    want = {"format": "HDF5::Cooler", "format-version": 3, "bin-type": "fixed",
            "bin-size": spec["resolution"], "storage-mode": "symmetric-upper",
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
    for key in ("pixels/bin2_id",):
        info = lay["infos"][key]
        if H.element_format(info["datatype"]) != "q" or tuple(info["shape"]) != (nnz,):
            raise H.H5Error(f"{key} is not int64[{nnz}]")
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


def validate_rows(bin2: array, b1off: list, lo: int, hi: int, nbins: int) -> dict:
    """Row-by-row checks of the CSR block. Returns statistics; raises H5Error."""
    first = b1off[lo]
    if len(bin2) != b1off[hi] - first:
        raise H.H5Error("decoded span length != bin1_offset difference")
    nonempty = 0
    cis = 0
    chrom_hi = hi
    for row in range(lo, hi):
        a, b = b1off[row] - first, b1off[row + 1] - first
        if a == b:
            continue
        nonempty += 1
        seg = bin2[a:b]
        if seg[0] < row:
            raise H.H5Error(f"row {row}: bin2 {seg[0]} below the diagonal (not upper triangle)")
        if seg[-1] >= nbins:
            raise H.H5Error(f"row {row}: bin2 {seg[-1]} >= nbins {nbins}")
        prev = -1
        for v in seg:
            if v <= prev:
                raise H.H5Error(f"row {row}: bin2 not strictly increasing ({prev} then {v})")
            prev = v
            if v < chrom_hi:
                cis += 1
    if len(bin2) < MIN_VALUES:
        raise H.H5Error(f"only {len(bin2)} pixels")
    distinct = len(set(bin2))
    if distinct < MIN_DISTINCT:
        raise H.H5Error(f"only {distinct} distinct bin2 values")
    return {"pixels": len(bin2), "rows": hi - lo, "nonempty_rows": nonempty, "cis_pixels": cis,
            "trans_pixels": len(bin2) - cis, "min": min(bin2), "max": max(bin2), "distinct": distinct}


def decode_file(raw, size: int, spec: dict = REAL_SPEC) -> dict:
    h5 = H.H5File(raw, size)
    res = Resolver(h5, spec)
    lay = res.layout()
    if lay is None:
        raise H.MissingBlock(min(res.missing))
    first, stop = lay["first"], lay["stop"]
    code2, raw2 = H.read_range_1d(h5, lay["infos"]["pixels/bin2_id"], first, stop)
    bin2 = array("q")
    bin2.frombytes(raw2)
    stats = validate_rows(bin2, lay["bin1_offset"], lay["row_lo"], lay["row_hi"], spec["nbins"])
    if stats["max"] > 0xFFFFFFFF or stats["min"] < 0:
        raise H.H5Error("bin2 outside uint32")
    return {"layout": lay, "bin2": bin2, "stats": stats,
            "used_blocks": sorted(getattr(raw, "used", set()))}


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
    qual = {g["accession"]: g for g in graph if qualifies(g)}
    rows = load_selection(Path(args.recipe_dir))
    for r in rows:
        g = qual.get(r["accession"])
        if g is None:
            raise SystemExit(f"pinned {r['accession']} no longer qualifies (or is not released)")
        t = g["track_and_facet_info"]
        if (g["file_size"] != r["file_size"] or g["md5sum"] != r["md5sum"] or g["open_data_url"] != r["url"]
                or t["condition"] != r["condition"] or t["biosource_name"] != r["biosource"]
                or t["replicate_info"] != r["replicate_info"]):
            raise SystemExit(f"pinned {r['accession']} changed in the portal")
    extra = sorted(set(qual) - {r["accession"] for r in rows})
    if extra:
        log(f"WARNING: portal now lists {len(extra)} further qualifying files (not collected): {extra}")
    conditions = [(r["biosource"], r["condition"]) for r in rows]
    if len(set(conditions)) != len(conditions):
        raise SystemExit("two pinned files share one biosource/condition (overlapping reads)")
    log(f"portal ok: {len(rows)} pinned RPE-1 GRCh38 mcools qualify unchanged")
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


INVENTORY_FIELDS = ["ordinal", "accession", "slug", "nnz_total", "row_lo", "row_hi", "pixels",
                    "nonempty_rows", "cis_pixels", "trans_pixels", "min", "max", "distinct",
                    "generated_by", "creation_date", "blocks_used"]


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
        st, lay = dec["stats"], dec["layout"]
        rows.append([src["ordinal"], src["accession"], src["slug"], lay["res_attrs"]["nnz"], lay["row_lo"],
                     lay["row_hi"], st["pixels"], st["nonempty_rows"], st["cis_pixels"], st["trans_pixels"],
                     st["min"], st["max"], st["distinct"], lay["res_attrs"].get("generated-by"),
                     lay["res_attrs"].get("creation-date"), len(dec["used_blocks"])])
        log(f"inventory {src['ordinal']} {src['accession']} pixels={st['pixels']} rows={st['nonempty_rows']}/"
            f"{st['rows']} cis={st['cis_pixels']} range=[{st['min']},{st['max']}] "
            f"generated_by={lay['res_attrs'].get('generated-by')}")
    with (downloads / "inventory.tsv").open("w", encoding="utf-8") as fh:
        fh.write("\t".join(INVENTORY_FIELDS) + "\n")
        for r in rows:
            fh.write("\t".join(str(v) for v in r) + "\n")
    log(f"inventory ok: {len(rows)} files, {sum(r[6] for r in rows)} chr17 pixels")
    return 0


def sample_rel(src: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES}/{src['ordinal']}_{src['accession']}_{src['slug']}.u32"


def cmd_build(args) -> int:
    root = Path(args.data_root)
    downloads = root / "downloads" / DATASET_ID
    sources = load_selection(Path(args.recipe_dir))
    out_dir = root / "samples" / DATASET_ID / SERIES
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u32"):
        stale.unlink()
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for src in sources:
        dec = decode_file(open_store(downloads, src), src["file_size"])
        values = array("I", dec["bin2"])  # lossless: validated 0 <= v < nbins
        rel = sample_rel(src)
        (root / rel).write_bytes(values.tobytes())
        st = dec["stats"]
        rows.append({"dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": rel,
                     "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                     "element_size_bytes": 4, "sample_size_bytes": 4 * len(values),
                     "value_count": len(values), "min": min(values), "max": max(values),
                     "accession": src["accession"], "biosource": src["biosource"],
                     "condition": src["condition"], "chromosome": REAL_SPEC["target"],
                     "resolution_bp": REAL_SPEC["resolution"], "row_bin_lo": dec["layout"]["row_lo"],
                     "row_bin_hi": dec["layout"]["row_hi"], "nonempty_rows": st["nonempty_rows"],
                     "cis_pixels": st["cis_pixels"], "trans_pixels": st["trans_pixels"],
                     "source_element_span": [dec["layout"]["first"], dec["layout"]["stop"]]})
        log(f"build {src['ordinal']} {src['accession']} values={len(values)} -> {rel}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    vals = sorted(r["value_count"] for r in rows)
    log(f"build ok: samples={len(rows)} values={sum(vals)} bytes={total} median_values={vals[len(vals) // 2]}")
    return 0


def cmd_verify(args) -> int:
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    downloads = root / "downloads" / DATASET_ID
    sources = load_selection(recipe)
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(sources)}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES).glob("*"))
    if on_disk != sorted(Path(sample_rel(s)).name for s in sources):
        raise SystemExit("sample directory content does not match the selection")
    total_bytes = 0
    hashes = set()
    for src, row in zip(sources, rows):
        rel = sample_rel(src)
        if row["sample_path"] != rel or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES:
            raise SystemExit(f"index row mismatch for {src['accession']}")
        for key, value in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"),
                           ("element_size_bytes", 4)):
            if row[key] != value:
                raise SystemExit(f"{src['accession']}: index {key}={row[key]!r}")
        data = (root / rel).read_bytes()
        if len(data) != row["sample_size_bytes"] or len(data) != 4 * row["value_count"]:
            raise SystemExit(f"{src['accession']}: sample size disagrees with the index")
        stored = array("I")
        stored.frombytes(data)
        # Independent re-derivation from the fetched blocks.
        dec = decode_file(open_store(downloads, src), src["file_size"])
        if list(dec["bin2"]) != list(stored):
            raise SystemExit(f"{src['accession']}: sample differs from the re-decoded chr17 bin2_id block")
        # Re-check the stored uint32 stream on its own: rows from the CSR pointer.
        lay = dec["layout"]
        st = validate_rows(stored, lay["bin1_offset"], lay["row_lo"], lay["row_hi"], REAL_SPEC["nbins"])
        if (min(stored), max(stored)) != (row["min"], row["max"]):
            raise SystemExit(f"{src['accession']}: index min/max differ from the stored uint32 values")
        if st["min"] < lay["row_lo"]:
            raise SystemExit(f"{src['accession']}: value below the chromosome's first bin")
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            raise SystemExit(f"{src['accession']}: duplicate sample content")
        hashes.add(digest)
        total_bytes += len(data)
        log(f"verify {src['ordinal']} {src['accession']} ok values={len(stored)} distinct={st['distinct']}")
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
    p.set_defaults(fn=cmd_check_portal)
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
