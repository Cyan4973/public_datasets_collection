#!/usr/bin/env python3
"""GDC TCGA miRNA-Seq quantification -> float64 reads_per_million_miRNA_mapped samples (stdlib only).

Subcommands:
  batch-ids       write the POST /data request body for one download batch
  validate-batch  check one downloaded tar.gz batch against sources.tsv
  build           emit one float64 RPM vector per pinned GDC file + index
  verify          independently re-derive every sample from the batches and check it
  selftest        exercise both parsers and the tar reader on synthetic input

Download layout: sources.tsv rows, in order, are cut into batches of
BATCH_SIZE; batch k (0-based) is
downloads/<id>/batches/batch_<k:04d>.tar.gz, the tar.gz returned by
POST https://api.gdc.cancer.gov/data {"ids": [...]}. Each batch must contain
MANIFEST.txt plus exactly one regular member '<file_id>/<file_name>' per file of
the batch (and nothing else). Members are read in memory only (never extracted
to disk), so member names cannot write outside the download directory.

File policy (shared by validate-batch, build and verify): exact size and GDC
md5; header 'miRNA_ID\\tread_count\\treads_per_million_miRNA_mapped\\tcross-mapped';
exactly 1,881 rows whose miRNA_ID sequence equals the pinned miRBase v21
hairpin order (scripts/mirbase21_hairpin_order.txt, sha256 pinned below);
read_count a non-negative integer; reads_per_million_miRNA_mapped a
non-negative decimal with exactly 6 fraction digits, zero iff read_count is
zero, within ~5.05e-7 (half a print step) of read_count * 1e6 / sum(read_count) (the pipeline's
definition; checked, never used to produce values); cross-mapped 'Y' or 'N';
the RPM sum within 0.01 of 1e6. Any violation is fatal: no missing values are
expected or tolerated. Only column 3 is emitted, float(token) -> '<d'.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import struct
import sys
import tarfile
import tomllib

DATASET_ID = "gdc_tcga_mirnaseq_mirna_reads_per_million_f64"
SERIES_ID = "gdc_tcga_mirna_rpm_f64"
HEADER = "miRNA_ID\tread_count\treads_per_million_miRNA_mapped\tcross-mapped"
N_MIRNA = 1881
# sha256 over the 1,881 miRNA_ID values each followed by "\n", from 48 probe
# files (all identical); the list itself is scripts/mirbase21_hairpin_order.txt.
ORDER_SHA256 = "286797685a97da4740dda85c4ba20f96fb8b813ef60c698eb15b19ceb932ea34"
FIRST_ID, LAST_ID = "hsa-let-7a-1", "hsa-mir-99b"
BATCH_SIZE = 100
MAX_MEMBER_BYTES = 1_000_000
RPM_SUM_TOL = 0.01
RPM_DEF_TOL = 5.06e-7  # half a 1e-6 print step plus float slack; verify uses exact 5.05e-7
MIN_DISTINCT_PER_SAMPLE = 20
MAX_ZERO_FRACTION = 0.97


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


def batches(sources: list[dict]) -> list[list[dict]]:
    return [sources[i:i + BATCH_SIZE] for i in range(0, len(sources), BATCH_SIZE)]


def batch_path(root: str, k: int) -> str:
    return os.path.join(root, "downloads", DATASET_ID, "batches", f"batch_{k:04d}.tar.gz")


def read_batch(path: str, rows: list[dict]) -> dict[str, bytes]:
    """Read one tar.gz batch in memory; return {file_id: payload} checked by size and md5."""
    want = {f"{r['file_id']}/{r['file_name']}": r for r in rows}
    got: dict[str, bytes] = {}
    manifest_seen = False
    with tarfile.open(path, mode="r:gz") as tf:
        for m in tf:
            if m.name == "MANIFEST.txt" and m.isfile() and not manifest_seen:
                manifest_seen = True
                continue
            row = want.get(m.name)
            if row is None or not m.isfile():
                raise SystemExit(f"{path}: unexpected member {m.name!r} (type {m.type!r})")
            if row["file_id"] in got:
                raise SystemExit(f"{path}: duplicate member {m.name!r}")
            if m.size != int(row["file_size"]) or m.size > MAX_MEMBER_BYTES:
                raise SystemExit(f"{path}: {m.name} size {m.size} != {row['file_size']}")
            fh = tf.extractfile(m)
            payload = fh.read() if fh is not None else b""
            if len(payload) != int(row["file_size"]):
                raise SystemExit(f"{path}: {m.name} short read")
            if hashlib.md5(payload).hexdigest() != row["md5sum"]:
                raise SystemExit(f"{path}: {m.name} md5 mismatch")
            got[row["file_id"]] = payload
    missing = [r["file_id"] for r in rows if r["file_id"] not in got]
    if missing:
        raise SystemExit(f"{path}: missing {len(missing)} files, e.g. {missing[0]}")
    if not manifest_seen:
        raise SystemExit(f"{path}: no MANIFEST.txt (not a GDC /data bundle?)")
    return got


# ---------------------------------------------------------------- build path

def parse_rpm(payload: bytes, file_id: str) -> list[float]:
    """Primary parser: csv module + float()."""
    text = payload.decode("ascii")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t")
    header = next(reader, None)
    if header is None or "\t".join(header) != HEADER:
        raise SystemExit(f"{file_id}: unexpected header {header}")
    order = hashlib.sha256()
    counts: list[int] = []
    values: list[float] = []
    for rec in reader:
        if len(rec) != 4:
            raise SystemExit(f"{file_id}: row with {len(rec)} fields")
        mid, cnt, tok, xmap = rec
        order.update((mid + "\n").encode("ascii"))
        if not (cnt.isascii() and cnt.isdigit()):
            raise SystemExit(f"{file_id}: read_count {cnt!r} not a non-negative integer")
        head, dot, frac = tok.partition(".")
        if not (dot and tok.isascii() and head.isdigit() and frac.isdigit() and len(frac) == 6):
            raise SystemExit(f"{file_id}: rpm token {tok!r} is not a non-negative 6-decimal number")
        if xmap not in ("Y", "N"):
            raise SystemExit(f"{file_id}: cross-mapped flag {xmap!r}")
        v = float(tok)
        if not math.isfinite(v) or v < 0:
            raise SystemExit(f"{file_id}: rpm {tok!r} not finite/non-negative")
        counts.append(int(cnt))
        values.append(v)
    if len(values) != N_MIRNA:
        raise SystemExit(f"{file_id}: {len(values)} miRNA rows != {N_MIRNA}")
    if order.hexdigest() != ORDER_SHA256:
        raise SystemExit(f"{file_id}: miRNA_ID order differs from the pinned miRBase v21 hairpin order")
    total = sum(counts)
    if total <= 0:
        raise SystemExit(f"{file_id}: zero total read_count")
    for mid_i, (c, v) in enumerate(zip(counts, values)):
        if (c == 0) != (v == 0.0) or abs(v - c * 1e6 / total) > RPM_DEF_TOL:
            raise SystemExit(f"{file_id}: row {mid_i + 1} rpm {v} inconsistent with read_count {c}/{total}")
    s = math.fsum(values)
    if abs(s - 1e6) > RPM_SUM_TOL:
        raise SystemExit(f"{file_id}: RPM sum {s} not within {RPM_SUM_TOL} of 1e6")
    return values


def cmd_batch_ids(args) -> int:
    groups = batches(load_sources(args.sources))
    if not 0 <= args.batch < len(groups):
        raise SystemExit(f"batch {args.batch} out of range (0..{len(groups) - 1})")
    print(json.dumps({"ids": [r["file_id"] for r in groups[args.batch]]}))
    return 0


def cmd_count_batches(args) -> int:
    print(len(batches(load_sources(args.sources))))
    return 0


def cmd_validate_batch(args) -> int:
    groups = batches(load_sources(args.sources))
    rows = groups[args.batch]
    got = read_batch(args.path, rows)
    for r in rows:
        parse_rpm(got[r["file_id"]], r["file_id"])
    print(f"ok batch {args.batch} files={len(rows)}")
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

    with open(os.path.join(args.recipe_dir, "scripts", "mirbase21_hairpin_order.txt"), "rb") as fh:
        order_bytes = fh.read()
    if hashlib.sha256(order_bytes).hexdigest() != ORDER_SHA256:
        raise SystemExit("scripts/mirbase21_hairpin_order.txt does not hash to ORDER_SHA256")

    index_rows = []
    hashes: dict[str, str] = {}
    zero_total = 0
    global_max = 0.0
    n_done = 0
    for k, rows in enumerate(batches(sources)):
        path = batch_path(root, k)
        if not os.path.isfile(path):
            raise SystemExit(f"missing {path}; run download.sh")
        got = read_batch(path, rows)
        for row in rows:
            fid = row["file_id"]
            values = parse_rpm(got[fid], fid)
            data = struct.pack(f"<{N_MIRNA}d", *values)
            stored = struct.unpack(f"<{N_MIRNA}d", data)  # min/max from stored float64
            digest = hashlib.sha256(data).hexdigest()
            if digest in hashes:
                raise SystemExit(f"{fid}: byte-identical to {hashes[digest]}")
            hashes[digest] = fid
            name = f"{row['project_id']}.{fid}.bin"
            with open(os.path.join(sample_dir, name), "wb") as fh:
                fh.write(data)
            zeros = stored.count(0.0)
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
                "value_count": N_MIRNA,
                "min": min(stored),
                "max": max(stored),
                "zero_count": zeros,
                "distinct_count": len(set(stored)),
                "gdc_file_id": fid,
                "gdc_file_name": row["file_name"],
                "gdc_file_md5": row["md5sum"],
                "project_id": row["project_id"],
                "case_submitter_id": row["case_submitter_id"],
                "aliquot_submitter_id": row["aliquot_submitter_id"],
                "sample_type": row["sample_type"],
                "sha256": digest,
            })
            n_done += 1
        if (k + 1) % 10 == 0:
            print(f"built batch {k + 1} ({n_done}/{len(sources)} files)", flush=True)

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filtered_dir, "mirbase21_hairpin_order.txt"), "wb") as fh:
        fh.write(order_bytes)
    total_values = N_MIRNA * len(index_rows)
    distincts = sorted(r["distinct_count"] for r in index_rows)
    zfrac = sorted(r["zero_count"] / N_MIRNA for r in index_rows)
    stats = {
        "samples": len(index_rows),
        "projects": len({r["project_id"] for r in index_rows}),
        "values": total_values,
        "total_bytes": 8 * total_values,
        "zero_fraction": round(zero_total / total_values, 6),
        "zero_fraction_min_median_max": [round(zfrac[0], 4), round(zfrac[len(zfrac) // 2], 4), round(zfrac[-1], 4)],
        "distinct_min_median_max": [distincts[0], distincts[len(distincts) // 2], distincts[-1]],
        "max_rpm": global_max,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps(stats, sort_keys=True))
    return 0


# ---------------------------------------------------------------- verify path

def rederive(payload: bytes, file_id: str) -> list[float]:
    """Independent parser: plain line splitting, integer fixed-point -> float division.

    int(digits) / 1e6 is the correctly rounded value of the exact 6-decimal
    number (both operands are exact doubles below 2**53), so it equals float(tok).
    The definition check is done in exact integer arithmetic:
    |rpm_micro * total - count * 1e12| <= 0.505 * total (i.e. within 5.05e-7).
    """
    lines = payload.decode("ascii").split("\n")
    if lines[-1] != "":
        raise SystemExit(f"verify {file_id}: missing final newline")
    lines.pop()
    if lines[0] != HEADER:
        raise SystemExit(f"verify {file_id}: header")
    body = lines[1:]
    if len(body) != N_MIRNA:
        raise SystemExit(f"verify {file_id}: {len(body)} rows")
    order = hashlib.sha256()
    micro: list[int] = []
    counts: list[int] = []
    for ln in body:
        f = ln.split("\t")
        if len(f) != 4 or f[3] not in ("Y", "N") or not f[1].isdigit():
            raise SystemExit(f"verify {file_id}: bad row {ln[:60]!r}")
        order.update((f[0] + "\n").encode("ascii"))
        tok = f[2]
        if len(tok) < 8 or tok[-7] != "." or not (tok[:-7] + tok[-6:]).isdigit():
            raise SystemExit(f"verify {file_id}: rpm token {tok!r}")
        micro.append(int(tok[:-7] + tok[-6:], 10))
        counts.append(int(f[1], 10))
    if order.hexdigest() != ORDER_SHA256:
        raise SystemExit(f"verify {file_id}: miRNA order")
    total = sum(counts)
    if total <= 0:
        raise SystemExit(f"verify {file_id}: zero total read_count")
    for m, c in zip(micro, counts):
        # 2 * |m*total - c*1e12| <= 1.01 * total  <=>  |rpm - c*1e6/total| <= 5.05e-7
        if (m == 0) != (c == 0) or 200 * abs(m * total - c * 10**12) > 101 * total:
            raise SystemExit(f"verify {file_id}: rpm {m} inconsistent with count {c}/{total}")
    if abs(sum(micro) - 10**12) > RPM_SUM_TOL * 10**6:
        raise SystemExit(f"verify {file_id}: RPM sum {sum(micro) / 1e6}")
    return [m / 1e6 for m in micro]


def cmd_verify(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    sources = load_sources(args.sources)
    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        raise SystemExit(f"manifest series {sorted(series)} != [{SERIES_ID}]")
    s = series[SERIES_ID]
    if len(sources) != s["sample_count"]:
        raise SystemExit(f"sources.tsv has {len(sources)} rows, manifest sample_count {s['sample_count']}")
    with open(os.path.join(args.recipe_dir, "scripts", "mirbase21_hairpin_order.txt"), "rb") as fh:
        order_bytes = fh.read()
    ids = order_bytes.decode("ascii").split("\n")
    if (hashlib.sha256(order_bytes).hexdigest() != ORDER_SHA256 or ids[-1] != ""
            or len(ids) - 1 != N_MIRNA or ids[0] != FIRST_ID or ids[-2] != LAST_ID):
        raise SystemExit("pinned hairpin order file inconsistent")

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if [r["gdc_file_id"] for r in index] != [r["file_id"] for r in sources]:
        raise SystemExit("index file set/order differs from sources.tsv")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {n for n in os.listdir(sample_dir) if n.endswith(".bin")}
    if on_disk != {os.path.basename(r["sample_path"]) for r in index}:
        raise SystemExit("sample directory contents differ from index")

    want_keys = (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                 ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                 ("element_size_bytes", 8), ("value_count", N_MIRNA),
                 ("sample_size_bytes", 8 * N_MIRNA))
    seen_hashes = set()
    total = 0
    pooled_distinct: set[float] = set()
    zero_total = 0
    pos = 0
    for k, rows in enumerate(batches(sources)):
        got = read_batch(batch_path(root, k), rows)
        for src in rows:
            row = index[pos]
            pos += 1
            fid = src["file_id"]
            for key, want in want_keys:
                if row.get(key) != want:
                    raise SystemExit(f"index {fid}: {key}={row.get(key)!r} != {want!r}")
            if row["sample_path"] != os.path.join("samples", DATASET_ID, SERIES_ID,
                                                  f"{src['project_id']}.{fid}.bin"):
                raise SystemExit(f"index {fid}: unexpected sample_path")
            vals = rederive(got[fid], fid)
            want = b"".join(struct.pack("<d", v) for v in vals)
            with open(os.path.join(root, row["sample_path"]), "rb") as fh:
                data = fh.read()
            if data != want:
                raise SystemExit(f"verify {fid}: sample bytes differ from re-derivation")
            digest = hashlib.sha256(data).hexdigest()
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
            if len(distinct) < MIN_DISTINCT_PER_SAMPLE or zeros > MAX_ZERO_FRACTION * N_MIRNA:
                raise SystemExit(f"verify {fid}: degenerate sample (distinct={len(distinct)} zeros={zeros})")
            zero_total += zeros
            if len(pooled_distinct) < 500000:
                pooled_distinct |= distinct
            total += len(data)
    if pos != len(index):
        raise SystemExit("index has extra rows")
    if s["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {s['total_size_bytes']} != realized {total}")
    print(f"verified samples={len(index)} bytes={total} "
          f"projects={len({r['project_id'] for r in index})} "
          f"zero_fraction={zero_total / (N_MIRNA * len(index)):.4f} pooled_distinct>={len(pooled_distinct)}")
    return 0


# ---------------------------------------------------------------- self-test

def cmd_selftest(args) -> int:
    global N_MIRNA, ORDER_SHA256
    saved = (N_MIRNA, ORDER_SHA256)
    ids = ["hsa-a", "hsa-b", "hsa-c", "hsa-d", "hsa-e"]
    counts = [700, 0, 299, 2, 0]
    total = sum(counts)
    rpm = ["%.6f" % (c * 1e6 / total) for c in counts]  # 699300.699301, 0.000000, ...
    flags = ["N", "N", "Y", "N", "N"]
    text = HEADER + "\n" + "".join(f"{i}\t{c}\t{r}\t{x}\n" for i, c, r, x in zip(ids, counts, rpm, flags))
    N_MIRNA = len(ids)
    ORDER_SHA256 = hashlib.sha256("".join(i + "\n" for i in ids).encode()).hexdigest()

    def must_fail(t: str, what: str) -> None:
        for fn in (parse_rpm, rederive):
            try:
                fn(t.encode(), "selftest")
            except SystemExit:
                pass
            else:
                raise AssertionError(f"{fn.__name__} accepted {what}")
    try:
        a = parse_rpm(text.encode(), "selftest")
        b = rederive(text.encode(), "selftest")
        assert a == [float(r) for r in rpm], a
        assert a[0] == 699300.699301 and a[1] == 0.0 and rpm[3] == "1998.001998"
        assert struct.pack(f"<{N_MIRNA}d", *a) == struct.pack(f"<{N_MIRNA}d", *b)
        assert struct.pack("<d", 0.5) == bytes.fromhex("000000000000e03f")
        must_fail(text.replace("\t2\t", "\t3\t"), "an rpm inconsistent with read_count")
        must_fail(text.replace(rpm[2], "-" + rpm[2]), "a negative rpm")
        must_fail(text.replace(rpm[2], "nan"), "nan")
        must_fail(text.replace(rpm[2], rpm[2][:-1]), "5 decimals")
        must_fail(text.replace(rpm[2], ""), "a blank rpm")
        must_fail(text.replace("hsa-b", "hsa-z"), "an order change")
        must_fail(text.replace("cross-mapped", "xmap"), "a renamed column")
        must_fail(text.replace("\tY\n", "\tM\n"), "a bad flag")
        must_fail(text.rsplit("hsa-e", 1)[0], "a missing row")
        must_fail(text.replace("\t0\t0.000000\tN\nhsa-c", "\t0\t0.000001\tN\nhsa-c"), "nonzero rpm with zero count")
        # tar reader: one good batch, then one with an unexpected member
        tmp = os.path.join(args.tmp_dir, "selftest_batch.tar.gz")
        payload = text.encode()
        rows = [{"file_id": "f1", "file_name": "x.mirbase21.mirnas.quantification.txt",
                 "file_size": str(len(payload)), "md5sum": hashlib.md5(payload).hexdigest()}]

        def write_tar(extra: str | None) -> None:
            with tarfile.open(tmp, "w:gz") as tf:
                for name, data in (("MANIFEST.txt", b"id\n"), ("f1/" + rows[0]["file_name"], payload)) + (
                        ((extra, b"z"),) if extra else ()):
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    tf.addfile(ti, io.BytesIO(data))
        write_tar(None)
        assert read_batch(tmp, rows) == {"f1": payload}
        write_tar("../evil.txt")
        try:
            read_batch(tmp, rows)
        except SystemExit:
            pass
        else:
            raise AssertionError("read_batch accepted an unexpected member")
        os.remove(tmp)
    finally:
        N_MIRNA, ORDER_SHA256 = saved
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("batch-ids")
    b.add_argument("--sources", required=True)
    b.add_argument("--batch", type=int, required=True)
    c = sub.add_parser("count-batches")
    c.add_argument("--sources", required=True)
    v = sub.add_parser("validate-batch")
    v.add_argument("--sources", required=True)
    v.add_argument("--batch", type=int, required=True)
    v.add_argument("--path", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.add_argument("--recipe-dir", required=True)
    t = sub.add_parser("selftest")
    t.add_argument("--tmp-dir", required=True)
    args = ap.parse_args()
    return {"batch-ids": cmd_batch_ids, "count-batches": cmd_count_batches,
            "validate-batch": cmd_validate_batch, "build": cmd_build,
            "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
