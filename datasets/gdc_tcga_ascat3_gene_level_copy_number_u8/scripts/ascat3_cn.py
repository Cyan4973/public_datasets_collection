#!/usr/bin/env python3
"""GDC TCGA ASCAT3 gene-level copy number -> uint8 samples (stdlib only).

Subcommands:
  validate-batch  check one downloaded POST /data tar.gz bundle against sources.tsv
  build           emit one uint8 copy_number vector per pinned GDC file + index
  verify          independently re-derive every sample from the bundles and check it

Row policy (shared by build and verify): all 60,623 rows are validated, but only
the first N_EMIT = 60,058 rows (chr1..chr22, chrX) are emitted. The trailing
565 chrY rows are never called by ASCAT3 on SNP6; a non-blank chrY copy_number
is fatal. A blank `copy_number` cell in the emitted rows (gene in an uncovered
centromeric/acrocentric gap) becomes the declared sentinel 255. Any other
non-decimal token, negative value, or value >= 255 is fatal.

Dedup policy (shared by build and verify): files are processed in sources.tsv
order; a file whose emitted vector has the same sha256 as an already emitted
vector is not written and is listed in filtered/<id>/dropped_duplicates.tsv.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import sys
import tarfile
import tomllib

DATASET_ID = "gdc_tcga_ascat3_gene_level_copy_number_u8"
SERIES_ID = "gdc_tcga_ascat3_gene_copy_number_u8"
HEADER = ["gene_id", "gene_name", "chromosome", "start", "end",
          "copy_number", "min_copy_number", "max_copy_number"]
N_GENES = 60623
# rows [N_EMIT, N_GENES) are the contiguous trailing chrY rows (never called)
N_EMIT = 60058
# sha256 over "gene_id\tgene_name\tchromosome\tstart\tend\n" for all 60,623 rows
# (GENCODE v36 order), taken from the probe file 0007e9c7-d8f2-4d26-a5bb-bd5f80fa75d2.
COORDS_SHA256 = "ebf821a7b6c19e73016143ee407072066d2197d3908ca861c5153d007aa033e4"
MISSING = 255
MAX_BLANK_FRACTION = 0.20
MAX_FLAT_FRACTION = 0.05
EXPECTED_FILES = 1995
EXPECTED_SAMPLES = 1886
EXPECTED_DROPPED = 109
DROPPED_HEADER = ["file_id", "project_id", "duplicate_of_file_id"]
EXPECTED_BATCHES = 80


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
    if len({r["tumor_sample_submitter_id"] for r in rows}) != len(rows):
        raise SystemExit("sources.tsv: more than one file per tumor sample")
    return rows


def batch_tar(root: str, batch: str) -> str:
    return os.path.join(root, "downloads", DATASET_ID, "batches", f"batch_{batch}.tar.gz")


def iter_bundle(tar_path: str, expected: dict):
    """Yield (source_row, payload_bytes) for every expected member of one bundle."""
    seen = set()
    with tarfile.open(tar_path, mode="r|gz") as tf:
        for member in tf:
            if not member.isfile():
                continue
            if member.name == "MANIFEST.txt":
                continue
            parts = member.name.split("/")
            if len(parts) != 2 or parts[0] not in expected:
                raise SystemExit(f"{tar_path}: unexpected member {member.name!r}")
            row = expected[parts[0]]
            if parts[1] != row["file_name"]:
                raise SystemExit(f"{tar_path}: member name {parts[1]!r} != {row['file_name']!r}")
            if parts[0] in seen:
                raise SystemExit(f"{tar_path}: duplicate member {member.name!r}")
            payload = tf.extractfile(member).read()
            if len(payload) != int(row["file_size"]):
                raise SystemExit(f"{tar_path}: {parts[0]} size {len(payload)} != {row['file_size']}")
            if hashlib.md5(payload).hexdigest() != row["md5sum"]:
                raise SystemExit(f"{tar_path}: {parts[0]} md5 mismatch")
            seen.add(parts[0])
            yield row, payload
    missing = set(expected) - seen
    if missing:
        raise SystemExit(f"{tar_path}: missing members {sorted(missing)[:3]} (+{max(0, len(missing) - 3)})")


def cmd_validate_batch(args) -> int:
    rows = [r for r in load_sources(args.sources) if r["batch"] == args.batch]
    if not rows:
        raise SystemExit(f"no sources for batch {args.batch}")
    expected = {r["file_id"]: r for r in rows}
    n = 0
    for row, payload in iter_bundle(args.tar, expected):
        first = payload.split(b"\n", 1)[0].decode("ascii")
        if first.split("\t") != HEADER:
            raise SystemExit(f"{row['file_id']}: unexpected header {first!r}")
        n += 1
    print(f"batch {args.batch}: {n} members validated (size + md5 + header)")
    return 0


# ---------------------------------------------------------------- build path

def build_vector(payload: bytes, file_id: str) -> tuple[bytes, dict]:
    reader = csv.reader(io.StringIO(payload.decode("ascii")), delimiter="\t")
    header = next(reader)
    if header != HEADER:
        raise SystemExit(f"{file_id}: unexpected header {header}")
    coords = hashlib.sha256()
    out = bytearray()
    blanks = 0
    for rec in reader:
        if len(rec) != 8:
            raise SystemExit(f"{file_id}: row with {len(rec)} fields")
        coords.update(("\t".join(rec[:5]) + "\n").encode("ascii"))
        is_y = len(out) >= N_EMIT
        if is_y != (rec[2] == "chrY"):
            raise SystemExit(f"{file_id}: row {len(out)} chromosome {rec[2]!r} breaks the chrY-trailing layout")
        tok = rec[5]
        if tok == "":
            out.append(MISSING)
            blanks += 1
            continue
        if is_y:
            raise SystemExit(f"{file_id}: called chrY copy_number {tok!r} (chrY rows are excluded as never called)")
        if not tok.isdigit() or not tok.isascii():
            raise SystemExit(f"{file_id}: non-integer copy_number {tok!r}")
        value = int(tok)
        if value >= MISSING:
            raise SystemExit(f"{file_id}: copy_number {value} >= {MISSING} (sentinel collision)")
        out.append(value)
    if len(out) != N_GENES:
        raise SystemExit(f"{file_id}: {len(out)} gene rows != {N_GENES}")
    if coords.hexdigest() != COORDS_SHA256:
        raise SystemExit(f"{file_id}: gene order/coordinates differ from the pinned GENCODE v36 reference")
    if blanks > MAX_BLANK_FRACTION * N_GENES:
        raise SystemExit(f"{file_id}: {blanks} blank copy_number cells (> {MAX_BLANK_FRACTION:.0%})")
    emitted = bytes(out[:N_EMIT])
    called = [v for v in emitted if v != MISSING]
    if not called:
        raise SystemExit(f"{file_id}: no called genes")
    stats = {
        "missing_count": emitted.count(MISSING),
        "called_min": min(called),
        "called_max": max(called),
        "distinct_called": len(set(called)),
    }
    return emitted, stats


def write_gene_order(payload: bytes, path: str) -> None:
    text = payload.decode("ascii").splitlines()
    with open(path, "w", encoding="utf-8") as fh:
        for line in text:
            fh.write("\t".join(line.split("\t")[:5]) + "\n")


def cmd_build(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    sources = load_sources(args.sources)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", DATASET_ID)
    os.makedirs(sample_dir, exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))

    batches: dict[str, dict] = {}
    for r in sources:
        batches.setdefault(r["batch"], {})[r["file_id"]] = r
    # Parse every bundle (tar member order), then apply the keep-first dedup
    # rule in sources.tsv order so the result does not depend on tar order.
    vectors: dict[str, tuple[bytes, dict]] = {}
    gene_order_written = False
    for batch in sorted(batches):
        tar_path = batch_tar(root, batch)
        if not os.path.isfile(tar_path):
            raise SystemExit(f"missing bundle {tar_path}; run download.sh")
        for row, payload in iter_bundle(tar_path, batches[batch]):
            vectors[row["file_id"]] = build_vector(payload, row["file_id"])
            if not gene_order_written:
                write_gene_order(payload, os.path.join(filtered_dir, "gene_order_gencode_v36.tsv"))
                gene_order_written = True
        print(f"batch {batch}: {len(batches[batch])} files parsed", flush=True)
    if len(vectors) != len(sources):
        raise SystemExit(f"parsed {len(vectors)} files != {len(sources)} sources")

    results: dict[str, dict] = {}
    first_by_sha: dict[str, str] = {}
    dropped: list[tuple[str, str, str]] = []
    hist = [0] * 256
    for row in sources:
        vec, stats = vectors.pop(row["file_id"])
        digest = hashlib.sha256(vec).hexdigest()
        if digest in first_by_sha:
            dropped.append((row["file_id"], row["project_id"], first_by_sha[digest]))
            continue
        first_by_sha[digest] = row["file_id"]
        name = f"{row['project_id']}.{row['file_id']}.bin"
        with open(os.path.join(sample_dir, name), "wb") as fh:
            fh.write(vec)
        for v in vec:
            hist[v] += 1
        results[row["file_id"]] = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.join("samples", DATASET_ID, SERIES_ID, name),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(vec),
            "value_count": len(vec),
            "missing_sentinel": MISSING,
            "gdc_file_id": row["file_id"],
            "gdc_file_md5": row["md5sum"],
            "project_id": row["project_id"],
            "case_submitter_id": row["case_submitter_id"],
            "tumor_sample_submitter_id": row["tumor_sample_submitter_id"],
            "tumor_sample_type": row["tumor_sample_type"],
            "sha256": digest,
            **stats,
        }

    if len(results) + len(dropped) != len(sources):
        raise SystemExit("kept + dropped != sources")
    with open(os.path.join(filtered_dir, "dropped_duplicates.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\t".join(DROPPED_HEADER) + "\n")
        for d in dropped:
            fh.write("\t".join(d) + "\n")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in sources:
            if r["file_id"] in results:
                fh.write(json.dumps(results[r["file_id"]], sort_keys=True) + "\n")
    total_values = sum(hist)
    value2 = hist[2] / total_values
    flat = sum(1 for r in results.values() if r["distinct_called"] == 1)
    stats = {
        "samples": len(results),
        "source_files": len(sources),
        "dropped_duplicates": len(dropped),
        "dropped_duplicates_by_project": {p: sum(1 for d in dropped if d[1] == p)
                                          for p in sorted({d[1] for d in dropped})},
        "total_bytes": total_values,
        "value_histogram": {str(v): c for v, c in enumerate(hist) if c},
        "fraction_value_2": round(value2, 6),
        "fraction_missing": round(hist[MISSING] / total_values, 6),
        "flat_samples": flat,
        "emitted_genes_per_sample": N_EMIT,
        "max_called_value": max(r["called_max"] for r in results.values()),
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "value_histogram"}, sort_keys=True))
    return 0


# ---------------------------------------------------------------- verify path

def rederive(payload: bytes, file_id: str) -> bytes:
    """Independent re-derivation using plain line splitting (not the csv module)."""
    lines = payload.decode("ascii").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if lines[0].split("\t") != HEADER:
        raise SystemExit(f"verify {file_id}: header")
    body = lines[1:]
    if len(body) != N_GENES:
        raise SystemExit(f"verify {file_id}: {len(body)} rows")
    coords = hashlib.sha256()
    vals = bytearray(N_GENES)
    for i, line in enumerate(body):
        f = line.split("\t")
        if len(f) != 8:
            raise SystemExit(f"verify {file_id}: row {i} has {len(f)} fields")
        coords.update(("\t".join(f[:5]) + "\n").encode("ascii"))
        if (i >= N_EMIT) != (f[2] == "chrY"):
            raise SystemExit(f"verify {file_id}: row {i} chromosome {f[2]!r} breaks chrY-trailing layout")
        tok = f[5].strip()
        if tok != f[5]:
            raise SystemExit(f"verify {file_id}: whitespace in copy_number")
        if tok == "":
            vals[i] = MISSING
            continue
        if i >= N_EMIT:
            raise SystemExit(f"verify {file_id}: called chrY row {i} ({tok!r})")
        try:
            v = int(tok, 10)
        except ValueError:
            raise SystemExit(f"verify {file_id}: non-integer {tok!r}")
        if str(v) != tok.lstrip("0") and not (v == 0 and set(tok) == {"0"}):
            raise SystemExit(f"verify {file_id}: non-canonical integer {tok!r}")
        if v < 0 or v >= MISSING:
            raise SystemExit(f"verify {file_id}: value {v} outside 0..254")
        vals[i] = v
    if coords.hexdigest() != COORDS_SHA256:
        raise SystemExit(f"verify {file_id}: gene order differs from reference")
    if vals.count(MISSING) > MAX_BLANK_FRACTION * N_GENES:
        raise SystemExit(f"verify {file_id}: too many blank genes in the full file")
    return bytes(vals[:N_EMIT])


def cmd_verify(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    sources = load_sources(args.sources)
    if len(sources) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(sources)} rows, expected {EXPECTED_FILES}")
    if len({r["batch"] for r in sources}) != EXPECTED_BATCHES:
        raise SystemExit("unexpected batch count in sources.tsv")
    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        raise SystemExit(f"manifest series {sorted(series)} != [{SERIES_ID}]")
    batches: dict[str, dict] = {}
    for r in sources:
        batches.setdefault(r["batch"], {})[r["file_id"]] = r

    # 1. independent re-derivation of every source file
    derived: dict[str, bytes] = {}
    for batch in sorted(batches):
        for src, payload in iter_bundle(batch_tar(root, batch), batches[batch]):
            derived[src["file_id"]] = rederive(payload, src["file_id"])
    if len(derived) != len(sources):
        raise SystemExit(f"re-derived {len(derived)} != {len(sources)}")

    # 2. independent keep-first-by-sha256 dedup in sources.tsv order
    seen: dict[bytes, str] = {}
    kept: list[dict] = []
    want_dropped: list[list[str]] = []
    for src in sources:
        h = hashlib.sha256(derived[src["file_id"]]).digest()
        if h in seen:
            want_dropped.append([src["file_id"], src["project_id"], seen[h]])
        else:
            seen[h] = src["file_id"]
            kept.append(src)
    if len(kept) != EXPECTED_SAMPLES or len(want_dropped) != EXPECTED_DROPPED:
        raise SystemExit(f"dedup gives kept={len(kept)} dropped={len(want_dropped)}, "
                         f"expected {EXPECTED_SAMPLES}/{EXPECTED_DROPPED}")
    dropped_path = os.path.join(root, "filtered", DATASET_ID, "dropped_duplicates.tsv")
    with open(dropped_path, encoding="utf-8") as fh:
        got_dropped = [line.rstrip("\n").split("\t") for line in fh if line.strip()]
    if not got_dropped or got_dropped[0] != DROPPED_HEADER or got_dropped[1:] != want_dropped:
        raise SystemExit("dropped_duplicates.tsv differs from the independent dedup")

    # 3. index rows = kept files in sources.tsv order
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if [r["gdc_file_id"] for r in index] != [k["file_id"] for k in kept]:
        raise SystemExit("index file_id set/order differs from the kept set in sources.tsv order")
    for row in index:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID),
                          ("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                          ("element_size_bytes", 1), ("value_count", N_EMIT),
                          ("sample_size_bytes", N_EMIT)):
            if row.get(key) != want:
                raise SystemExit(f"index {row['gdc_file_id']}: {key}={row.get(key)!r} != {want!r}")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {n for n in os.listdir(sample_dir) if n.endswith(".bin")}
    if on_disk != {os.path.basename(r["sample_path"]) for r in index}:
        raise SystemExit("sample directory contents differ from index")

    # 4. byte comparison, uniqueness, degeneracy over emitted samples
    flat = 0
    global_values = set()
    total = 0
    emitted_hashes = set()
    for row in index:
        fid = row["gdc_file_id"]
        want = derived[fid]
        with open(os.path.join(root, row["sample_path"]), "rb") as fh:
            got = fh.read()
        if got != want:
            raise SystemExit(f"verify {fid}: sample bytes differ from re-derivation")
        digest = hashlib.sha256(got).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"verify {fid}: sha256 differs from index")
        if digest in emitted_hashes:
            raise SystemExit(f"verify {fid}: byte-identical to another emitted sample")
        emitted_hashes.add(digest)
        called = set(got) - {MISSING}
        if not called:
            raise SystemExit(f"verify {fid}: no called genes")
        if got.count(MISSING) != row["missing_count"]:
            raise SystemExit(f"verify {fid}: missing_count mismatch")
        if len(called) == 1:
            flat += 1
        global_values |= called
        total += len(got)
    checked = len(index)
    if flat > MAX_FLAT_FRACTION * checked:
        raise SystemExit(f"{flat}/{checked} samples have a single called value (degenerate)")
    if len(global_values) < 10:
        raise SystemExit(f"series uses only {len(global_values)} distinct called values (degenerate)")
    s = series[SERIES_ID]
    if s["sample_count"] != checked or s["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {checked}/{total}")
    print(f"verified source_files={len(sources)} samples={checked} dropped_duplicates={len(want_dropped)} "
          f"bytes={total} flat={flat} distinct_called={len(global_values)}")
    return 0


# ---------------------------------------------------------------- self-test

def cmd_selftest(args) -> int:
    rows = [("ENSG1.1", "A", "chr1", "10", "20"), ("ENSG2.1", "B", "chr1", "30", "40"),
            ("ENSG3.1", "C", "chrX", "50", "60"), ("ENSG4.1", "D", "chrY", "70", "80")]
    cn = ["2", "", "17", ""]
    text = "\t".join(HEADER) + "\n" + "".join(
        "\t".join(r) + f"\t{c}\t{c}\t{c}\n" for r, c in zip(rows, cn))
    global N_GENES, N_EMIT, COORDS_SHA256, MAX_BLANK_FRACTION
    saved = (N_GENES, N_EMIT, COORDS_SHA256, MAX_BLANK_FRACTION)
    N_GENES, N_EMIT = 4, 3
    MAX_BLANK_FRACTION = 0.5
    h = hashlib.sha256()
    for r in rows:
        h.update(("\t".join(r) + "\n").encode())
    COORDS_SHA256 = h.hexdigest()

    def must_fail(t: str, what: str) -> None:
        for fn in (build_vector, rederive):
            try:
                fn(t.encode(), "selftest")
            except SystemExit:
                pass
            else:
                raise AssertionError(f"{fn.__name__} accepted {what}")
    try:
        vec, stats = build_vector(text.encode(), "selftest")
        assert vec == bytes([2, 255, 17]), vec
        assert stats["missing_count"] == 1 and stats["distinct_called"] == 2
        assert rederive(text.encode(), "selftest") == vec
        for bad in ("255", "2.5", "-1", "x"):
            must_fail(text.replace("\t17\t17\t17", f"\t{bad}\t17\t17"), repr(bad))
        must_fail(text.replace("\t80\t\t\t", "\t80\t1\t1\t1"), "a called chrY row")
        must_fail(text.replace("ENSG2.1", "ENSG9.1"), "a gene order change")
        must_fail(text.replace("\tchrX\t", "\tchrY\t"), "chrY before the emit boundary")
        must_fail(text.replace("\t2\t2\t2", "\t\t\t"), "too many blanks in the full file")
    finally:
        N_GENES, N_EMIT, COORDS_SHA256, MAX_BLANK_FRACTION = saved
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-batch")
    v.add_argument("--sources", required=True)
    v.add_argument("--batch", required=True)
    v.add_argument("--tar", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.add_argument("--recipe-dir", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"validate-batch": cmd_validate_batch, "build": cmd_build,
            "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
