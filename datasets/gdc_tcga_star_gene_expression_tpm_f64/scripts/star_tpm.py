#!/usr/bin/env python3
"""GDC TCGA STAR - Counts gene expression -> float64 tpm_unstranded samples (stdlib only).

Subcommands:
  validate-file  check one downloaded augmented_star_gene_counts.tsv against sources.tsv
  build          emit one float64 tpm_unstranded vector per pinned GDC file + index
  verify         independently re-derive every sample from the downloads and check it
  selftest       exercise both parsers on a synthetic file

File policy (shared by build, verify and validate-file): line 1 must be
'# gene-model: GENCODE v36', line 2 the exact 9-column header; the 4 N_*
summary rows (N_unmapped, N_multimapping, N_noFeature, N_ambiguous) must come
first and are dropped; exactly 60,660 ENSG rows must follow whose
gene_id/gene_name/gene_type sequence hashes to the pinned GENCODE v36 order.
Every tpm_unstranded token must be a non-negative decimal with exactly 4
fraction digits (the pipeline's %.4f print), and the per-file TPM sum must be
within 0.5% of 1e6. Any violation is fatal (no missing values are expected or
tolerated). Only tpm_unstranded is emitted, as little-endian IEEE float64.
"""
import argparse
import csv
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "gdc_tcga_star_gene_expression_tpm_f64"
SERIES_ID = "gdc_tcga_star_tpm_unstranded_f64"
GENE_MODEL_LINE = "# gene-model: GENCODE v36"
HEADER = ["gene_id", "gene_name", "gene_type", "unstranded", "stranded_first",
          "stranded_second", "tpm_unstranded", "fpkm_unstranded", "fpkm_uq_unstranded"]
TPM_COL = HEADER.index("tpm_unstranded")
N_ROWS = ["N_unmapped", "N_multimapping", "N_noFeature", "N_ambiguous"]
N_GENES = 60660
# sha256 over "gene_id\tgene_name\tgene_type\n" for the 60,660 ENSG rows, from
# five probe files of the pinned selection (all identical).
ORDER_SHA256 = "d6836be069d72d7fdcc26823542b077c460bb27f655b1ac65d906c6f7a7593ac"
SUM_TARGET = 1_000_000.0
SUM_REL_TOL = 0.005
EXPECTED_FILES = 396
EXPECTED_PROJECTS = 33
MIN_DISTINCT_PER_SAMPLE = 1000
MAX_ZERO_FRACTION = 0.90


def data_root(repo_root: str, data_dir: str) -> str:
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def load_sources(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    ids = [r["file_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("sources.tsv: duplicate file_id")
    if len({r["case_id"] for r in rows}) != len(rows):
        raise SystemExit("sources.tsv: more than one file per case")
    return rows


def file_path(root: str, file_id: str) -> str:
    return os.path.join(root, "downloads", DATASET_ID, "files", f"{file_id}.tsv")


def read_checked(path: str, row: dict) -> bytes:
    with open(path, "rb") as fh:
        payload = fh.read()
    if len(payload) != int(row["file_size"]):
        raise SystemExit(f"{row['file_id']}: size {len(payload)} != {row['file_size']}")
    if hashlib.md5(payload).hexdigest() != row["md5sum"]:
        raise SystemExit(f"{row['file_id']}: md5 mismatch")
    return payload


# ---------------------------------------------------------------- build path

def parse_tpm(payload: bytes, file_id: str) -> list[float]:
    """Primary parser: csv module + float()."""
    text = payload.decode("ascii")
    lines = text.splitlines()
    if not lines or lines[0] != GENE_MODEL_LINE:
        raise SystemExit(f"{file_id}: first line {lines[0] if lines else ''!r} != {GENE_MODEL_LINE!r}")
    reader = csv.reader(lines[1:], delimiter="\t")
    header = next(reader)
    if header != HEADER:
        raise SystemExit(f"{file_id}: unexpected header {header}")
    order = hashlib.sha256()
    values: list[float] = []
    n_seen = 0
    for rec in reader:
        if len(rec) != len(HEADER):
            raise SystemExit(f"{file_id}: row with {len(rec)} fields")
        if rec[0].startswith("N_"):
            if values or n_seen >= len(N_ROWS) or rec[0] != N_ROWS[n_seen]:
                raise SystemExit(f"{file_id}: unexpected summary row {rec[0]!r}")
            n_seen += 1
            continue
        if n_seen != len(N_ROWS):
            raise SystemExit(f"{file_id}: gene row before the 4 N_* rows")
        if not rec[0].startswith("ENSG"):
            raise SystemExit(f"{file_id}: non-ENSG gene id {rec[0]!r}")
        order.update(("\t".join(rec[:3]) + "\n").encode("ascii"))
        tok = rec[TPM_COL]
        head, dot, frac = tok.partition(".")
        if not (dot and head.isdigit() and frac.isdigit() and len(frac) == 4 and tok.isascii()):
            raise SystemExit(f"{file_id}: tpm token {tok!r} is not a non-negative 4-decimal number")
        v = float(tok)
        if not math.isfinite(v) or v < 0:
            raise SystemExit(f"{file_id}: tpm {tok!r} not finite/non-negative")
        values.append(v)
    if len(values) != N_GENES:
        raise SystemExit(f"{file_id}: {len(values)} ENSG rows != {N_GENES}")
    if order.hexdigest() != ORDER_SHA256:
        raise SystemExit(f"{file_id}: gene order differs from the pinned GENCODE v36 order")
    s = math.fsum(values)
    if abs(s - SUM_TARGET) > SUM_REL_TOL * SUM_TARGET:
        raise SystemExit(f"{file_id}: TPM sum {s} not within {SUM_REL_TOL:.1%} of 1e6")
    return values


def cmd_validate_file(args) -> int:
    rows = {r["file_id"]: r for r in load_sources(args.sources)}
    row = rows.get(args.file_id)
    if row is None:
        raise SystemExit(f"{args.file_id} not in sources.tsv")
    values = parse_tpm(read_checked(args.path, row), args.file_id)
    print(f"ok {args.file_id} genes={len(values)} sum={math.fsum(values):.4f}")
    return 0


def cmd_build(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    sources = load_sources(args.sources)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))

    index_rows = []
    hashes: dict[str, str] = {}
    zero_total = 0
    global_max = 0.0
    for i, row in enumerate(sources):
        fid = row["file_id"]
        path = file_path(root, fid)
        if not os.path.isfile(path):
            raise SystemExit(f"missing {path}; run download.sh")
        payload = read_checked(path, row)
        values = parse_tpm(payload, fid)
        if i == 0:
            with open(os.path.join(filtered_dir, "gene_order_gencode_v36.tsv"), "w", encoding="utf-8") as fh:
                for line in payload.decode("ascii").splitlines()[6:]:
                    fh.write("\t".join(line.split("\t")[:3]) + "\n")
        data = struct.pack(f"<{N_GENES}d", *values)
        # min/max from the stored float64 values (round trip)
        stored = struct.unpack(f"<{N_GENES}d", data)
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            raise SystemExit(f"{fid}: byte-identical to {hashes[digest]}")
        hashes[digest] = fid
        name = f"{row['project_id']}.{fid}.bin"
        with open(os.path.join(sample_dir, name), "wb") as fh:
            fh.write(data)
        zeros = sum(1 for v in stored if v == 0.0)
        zero_total += zeros
        global_max = max(global_max, max(stored))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.join("samples", DATASET_ID, SERIES_ID, name),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": N_GENES,
            "min": min(stored),
            "max": max(stored),
            "zero_count": zeros,
            "distinct_count": len(set(stored)),
            "tpm_sum": round(math.fsum(stored), 4),
            "gdc_file_id": fid,
            "gdc_file_md5": row["md5sum"],
            "project_id": row["project_id"],
            "case_submitter_id": row["case_submitter_id"],
            "aliquot_submitter_id": row["aliquot_submitter_id"],
            "sample_type": row["sample_type"],
            "sha256": digest,
        })
        if (i + 1) % 50 == 0:
            print(f"built {i + 1}/{len(sources)}", flush=True)

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = N_GENES * len(index_rows)
    stats = {
        "samples": len(index_rows),
        "projects": len({r["project_id"] for r in index_rows}),
        "values": total_values,
        "total_bytes": 8 * total_values,
        "zero_fraction": round(zero_total / total_values, 6),
        "max_tpm": global_max,
        "median_distinct_per_sample": sorted(r["distinct_count"] for r in index_rows)[len(index_rows) // 2],
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps(stats, sort_keys=True))
    return 0


# ---------------------------------------------------------------- verify path

def rederive(payload: bytes, file_id: str) -> list[float]:
    """Independent parser: plain line splitting, integer fixed-point -> float division.

    int(digits) / 10000.0 is the correctly rounded value of the exact decimal
    (both operands are exact doubles below 2**53), so it must equal float(tok).
    """
    lines = payload.decode("ascii").split("\n")
    if lines[-1] == "":
        lines.pop()
    if lines[0] != GENE_MODEL_LINE or lines[1].split("\t") != HEADER:
        raise SystemExit(f"verify {file_id}: preamble/header")
    if [ln.split("\t", 1)[0] for ln in lines[2:6]] != N_ROWS:
        raise SystemExit(f"verify {file_id}: N_* rows")
    body = lines[6:]
    if len(body) != N_GENES:
        raise SystemExit(f"verify {file_id}: {len(body)} gene rows")
    order = hashlib.sha256()
    out = []
    fixed_sum = 0
    for ln in body:
        f = ln.split("\t")
        if len(f) != 9 or not f[0].startswith("ENSG"):
            raise SystemExit(f"verify {file_id}: bad gene row {ln[:60]!r}")
        order.update((f"{f[0]}\t{f[1]}\t{f[2]}\n").encode("ascii"))
        tok = f[TPM_COL]
        if len(tok) < 6 or tok[-5] != "." or not (tok[:-5] + tok[-4:]).isdigit():
            raise SystemExit(f"verify {file_id}: tpm token {tok!r}")
        fixed = int(tok[:-5] + tok[-4:], 10)
        fixed_sum += fixed
        out.append(fixed / 10000.0)
    if order.hexdigest() != ORDER_SHA256:
        raise SystemExit(f"verify {file_id}: gene order")
    if abs(fixed_sum - 10_000_000_000) > SUM_REL_TOL * 10_000_000_000:
        raise SystemExit(f"verify {file_id}: TPM sum {fixed_sum / 1e4}")
    return out


def cmd_verify(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    sources = load_sources(args.sources)
    if len(sources) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(sources)} rows, expected {EXPECTED_FILES}")
    if len({r["project_id"] for r in sources}) != EXPECTED_PROJECTS:
        raise SystemExit("unexpected project count in sources.tsv")
    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        raise SystemExit(f"manifest series {sorted(series)} != [{SERIES_ID}]")

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if [r["gdc_file_id"] for r in index] != [s["file_id"] for s in sources]:
        raise SystemExit("index file set/order differs from sources.tsv")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {n for n in os.listdir(sample_dir) if n.endswith(".bin")}
    if on_disk != {os.path.basename(r["sample_path"]) for r in index}:
        raise SystemExit("sample directory contents differ from index")

    want_keys = (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                 ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                 ("element_size_bytes", 8), ("value_count", N_GENES),
                 ("sample_size_bytes", 8 * N_GENES))
    seen_hashes = set()
    total = 0
    pooled_distinct = set()
    for src, row in zip(sources, index):
        fid = src["file_id"]
        for key, want in want_keys:
            if row.get(key) != want:
                raise SystemExit(f"index {fid}: {key}={row.get(key)!r} != {want!r}")
        if row["sample_path"] != os.path.join("samples", DATASET_ID, SERIES_ID, f"{src['project_id']}.{fid}.bin"):
            raise SystemExit(f"index {fid}: unexpected sample_path")
        vals = rederive(read_checked(file_path(root, fid), src), fid)
        want = b"".join(struct.pack("<d", v) for v in vals)
        with open(os.path.join(root, row["sample_path"]), "rb") as fh:
            got = fh.read()
        if got != want:
            raise SystemExit(f"verify {fid}: sample bytes differ from re-derivation")
        digest = hashlib.sha256(got).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"verify {fid}: sha256 differs from index")
        if digest in seen_hashes:
            raise SystemExit(f"verify {fid}: byte-identical to another sample")
        seen_hashes.add(digest)
        if row["min"] != min(vals) or row["max"] != max(vals):
            raise SystemExit(f"verify {fid}: index min/max differ from stored values")
        distinct = set(vals)
        zeros = vals.count(0.0)
        if zeros != row["zero_count"] or len(distinct) != row["distinct_count"]:
            raise SystemExit(f"verify {fid}: zero/distinct counts differ from index")
        if len(distinct) < MIN_DISTINCT_PER_SAMPLE or zeros > MAX_ZERO_FRACTION * N_GENES:
            raise SystemExit(f"verify {fid}: degenerate sample (distinct={len(distinct)} zeros={zeros})")
        if len(pooled_distinct) < 200000:
            pooled_distinct |= distinct
        total += len(got)
    s = series[SERIES_ID]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(index)}/{total}")
    print(f"verified samples={len(index)} bytes={total} projects={len({r['project_id'] for r in index})} "
          f"pooled_distinct>={len(pooled_distinct)}")
    return 0


# ---------------------------------------------------------------- self-test

def cmd_selftest(args) -> int:
    global N_GENES, ORDER_SHA256
    saved = (N_GENES, ORDER_SHA256)
    genes = [("ENSG1.1", "A", "protein_coding"), ("ENSG2.1", "B", "lncRNA"),
             ("ENSG3.1", "C", "protein_coding"), ("ENSG4.1_PAR_Y", "D", "misc_RNA")]
    tpm = ["999990.1234", "0.0000", "9.8765", "0.0001"]
    lines = [GENE_MODEL_LINE, "\t".join(HEADER)]
    lines += [f"{n}\t\t\t5\t5\t5\t\t\t" for n in N_ROWS]
    lines += ["\t".join(g) + f"\t7\t3\t4\t{t}\t1.0\t2.0" for g, t in zip(genes, tpm)]
    text = "\n".join(lines) + "\n"
    N_GENES = 4
    h = hashlib.sha256()
    for g in genes:
        h.update(("\t".join(g) + "\n").encode())
    ORDER_SHA256 = h.hexdigest()

    def must_fail(t: str, what: str) -> None:
        for fn in (parse_tpm, rederive):
            try:
                fn(t.encode(), "selftest")
            except SystemExit:
                pass
            else:
                raise AssertionError(f"{fn.__name__} accepted {what}")
    try:
        a = parse_tpm(text.encode(), "selftest")
        b = rederive(text.encode(), "selftest")
        assert a == [999990.1234, 0.0, 9.8765, 0.0001], a
        assert struct.pack("<4d", *a) == struct.pack("<4d", *b)
        assert struct.pack("<d", 9.8765) == bytes.fromhex("54e3a59bc4c02340")  # 0x4023C0C49BA5E354, struct.pack("<d", 9.8765).hex()
        must_fail(text.replace("\t9.8765\t", "\t-9.8765\t"), "a negative tpm")
        must_fail(text.replace("\t9.8765\t", "\tnan\t"), "nan")
        must_fail(text.replace("\t9.8765\t", "\t9.876\t"), "3 decimals")
        must_fail(text.replace("\t9.8765\t", "\t\t"), "a blank tpm")
        must_fail(text.replace("999990.1234", "899990.1234"), "a TPM sum far from 1e6")
        must_fail(text.replace("ENSG2.1", "ENSG9.1"), "a gene order change")
        must_fail(text.replace("GENCODE v36", "GENCODE v22"), "another gene model")
        must_fail(text.replace("N_noFeature", "N_other"), "a renamed summary row")
        must_fail(text.replace("tpm_unstranded", "tpm"), "a renamed column")
        lines2 = lines[:-1]
        must_fail("\n".join(lines2) + "\n", "a missing gene row")
    finally:
        N_GENES, ORDER_SHA256 = saved
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-file")
    v.add_argument("--sources", required=True)
    v.add_argument("--file-id", required=True)
    v.add_argument("--path", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.add_argument("--recipe-dir", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"validate-file": cmd_validate_file, "build": cmd_build,
            "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
