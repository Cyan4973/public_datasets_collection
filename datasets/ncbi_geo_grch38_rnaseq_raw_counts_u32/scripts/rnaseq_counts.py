#!/usr/bin/env python3
"""NCBI GEO GRCh38.p13 RNA-seq raw count matrices -> per-GSM uint32 samples.

Subcommands:
  selftest                      parser and selection self-test on synthetic matrices
  check-file --row R --file F   validate one downloaded .tsv.gz against its sources.tsv row
  check-annot --file F          validate the pinned GeneID annotation table
  build  --data-dir D --recipe-dir R
  verify --data-dir D --recipe-dir R

Pure standard library. Network I/O is done by download.sh (curl), never here.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from array import array

DATASET_ID = "ncbi_geo_grch38_rnaseq_raw_counts_u32"
SERIES_ID = "rnaseq_gene_read_counts_u32"
N_GENES = 39376
# sha256 of the 39,376 GeneIDs of the matrices (= first column of
# Human.GRCh38.p13.annot.tsv.gz), joined by "\n" with a trailing "\n".
GENEID_SHA256 = "454511bd3fda79fc846d197e654ff94946ab45d2bdce6bf6ea07d550558e2299"
ANNOT_SIZE = 4417321
ANNOT_SHA256 = "a0b6ff49b0851334c709edbd52ae9c80ae998d66d9a30185de364ffb4a59efea"
U32_MAX = 4294967295
GSM_CAP = 50              # at most this many GSM columns per matrix (header order)
MIN_NONZERO_GENES = 1000  # drop failed / near-empty GSM columns ...
MIN_TOTAL_READS = 100000  # ... below either threshold
INT_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
GSM_RE = re.compile(r"GSM[0-9]+\Z")
SOURCES_COLS = ["gse", "directory", "filename", "size_bytes", "last_modified",
                "header_gsm_count", "first_gsm", "last_gsm", "sha256", "url"]


class Bad(Exception):
    pass


def geneid_hash(ids):
    return hashlib.sha256(("\n".join(ids) + "\n").encode("ascii")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != SOURCES_COLS:
            raise Bad(f"sources.tsv header mismatch: {head}")
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) != len(SOURCES_COLS):
                raise Bad(f"bad sources.tsv row: {line!r}")
            r = dict(zip(SOURCES_COLS, f))
            r["size_bytes"] = int(r["size_bytes"])
            r["header_gsm_count"] = int(r["header_gsm_count"])
            rows.append(r)
    return rows


# --------------------------------------------------------------------------
# Primary parser (build): text mode, csv-free split, column lists.
def parse_matrix(path, n_genes=N_GENES, gene_hash=GENEID_SHA256):
    """Return (gsms, geneids, columns) with columns[j] = list of ints for GSM j."""
    with gzip.open(path, "rt", encoding="ascii", newline="") as fh:
        text = fh.read()
    if not text.endswith("\n"):
        raise Bad("matrix does not end with a newline")
    lines = text[:-1].split("\n")
    head = lines[0].split("\t")
    if head[0] != "GeneID":
        raise Bad(f"header does not start with GeneID: {head[:3]}")
    gsms = head[1:]
    if not gsms or not all(GSM_RE.match(g) for g in gsms):
        raise Bad("header GSM ids malformed")
    if len(set(gsms)) != len(gsms):
        raise Bad("duplicate GSM id in header")
    if len(lines) - 1 != n_genes:
        raise Bad(f"expected {n_genes} data rows, found {len(lines) - 1}")
    width = len(head)
    geneids = []
    cols = [[] for _ in gsms]
    for ln, line in enumerate(lines[1:], start=2):
        f = line.split("\t")
        if len(f) != width:
            raise Bad(f"line {ln}: {len(f)} fields, expected {width}")
        geneids.append(f[0])
        for j, tok in enumerate(f[1:]):
            if not INT_RE.match(tok):
                raise Bad(f"line {ln}: non-integer or negative token {tok!r}")
            v = int(tok)
            if v > U32_MAX:
                raise Bad(f"line {ln}: value {v} exceeds uint32")
            cols[j].append(v)
    if geneid_hash(geneids) != gene_hash:
        raise Bad("GeneID row order differs from the pinned GRCh38.p13 annotation order")
    return gsms, geneids, cols


# --------------------------------------------------------------------------
# Independent parser (verify): binary streaming, row-major uint32 table.
def parse_matrix_stream(path, n_genes=N_GENES, gene_hash=GENEID_SHA256):
    h = hashlib.sha256()
    with gzip.open(path, "rb") as fh:
        head = fh.readline()
        if not head.endswith(b"\n"):
            raise Bad("truncated header")
        names = head[:-1].split(b"\t")
        if names[0] != b"GeneID":
            raise Bad("header does not start with GeneID")
        gsms = [n.decode("ascii") for n in names[1:]]
        k = len(gsms)
        table = array("I")
        nrows = 0
        for raw in fh:
            if not raw.endswith(b"\n"):
                raise Bad("last row lacks newline")
            parts = raw[:-1].split(b"\t")
            if len(parts) != k + 1:
                raise Bad("ragged row")
            gid = parts[0]
            if not gid.isdigit():
                raise Bad("non-numeric GeneID")
            h.update(gid + b"\n")
            for p in parts[1:]:
                if not p.isdigit() or (len(p) > 1 and p[:1] == b"0"):
                    raise Bad(f"bad count token {p!r}")
                v = int(p)
                if v > U32_MAX:
                    raise Bad("value exceeds uint32")
                table.append(v)
            nrows += 1
    if nrows != n_genes:
        raise Bad(f"row count {nrows} != {n_genes}")
    if h.hexdigest() != gene_hash:
        raise Bad("GeneID order hash mismatch")
    return gsms, table, nrows


def le_bytes(values):
    a = array("I", values)
    if a.itemsize != 4:
        raise Bad("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def keep_reason(col):
    nz = sum(1 for v in col if v)
    tot = sum(col)
    if nz < MIN_NONZERO_GENES or tot < MIN_TOTAL_READS:
        return f"near_empty(nonzero_genes={nz},total_reads={tot})"
    return None


def select_columns(file_iter):
    """Shared selection rule, applied to (gse, gsms, columns) in sources.tsv order.

    Yields (gse, gsm, column, None) for kept columns and (gse, gsm, None, reason)
    for skipped ones. Rules, in order: first GSM_CAP columns of each matrix in
    header order; skip a GSM id already kept from an earlier matrix; drop a
    near-empty column; drop a column byte-identical to an earlier kept column.
    """
    seen_gsm = set()
    seen_hash = {}
    for gse, gsms, cols in file_iter:
        for j, (gsm, col) in enumerate(zip(gsms, cols)):
            if j >= GSM_CAP:
                yield gse, gsm, None, "over_gsm_cap"
                continue
            if gsm in seen_gsm:
                yield gse, gsm, None, "duplicate_gsm_id"
                continue
            why = keep_reason(col)
            if why:
                yield gse, gsm, None, why
                continue
            dig = hashlib.sha256(le_bytes(col)).hexdigest()
            if dig in seen_hash:
                yield gse, gsm, None, f"identical_to_{seen_hash[dig]}"
                continue
            seen_gsm.add(gsm)
            seen_hash[dig] = gsm
            yield gse, gsm, col, None


def col_stats(col):
    return {
        "min": min(col), "max": max(col), "sum": sum(col),
        "zero_fraction": round(sum(1 for v in col if v == 0) / len(col), 6),
        "count_above_65535": sum(1 for v in col if v > 65535),
        "count_above_16777215": sum(1 for v in col if v > 16777215),
        "distinct_values": len(set(col)),
    }


# --------------------------------------------------------------------------
def check_file(row, path, n_genes=N_GENES, gene_hash=GENEID_SHA256):
    size = os.path.getsize(path)
    if size != row["size_bytes"]:
        raise Bad(f"size {size} != pinned {row['size_bytes']}")
    if row["sha256"] != "-":
        if sha256_file(path) != row["sha256"]:
            raise Bad("sha256 mismatch")
    gsms, _, cols = parse_matrix(path, n_genes, gene_hash)
    if len(gsms) != row["header_gsm_count"] or gsms[0] != row["first_gsm"] or gsms[-1] != row["last_gsm"]:
        raise Bad(f"header GSMs differ from pin ({len(gsms)} {gsms[0]}..{gsms[-1]})")
    return gsms, cols


def check_annot(path):
    if os.path.getsize(path) != ANNOT_SIZE:
        raise Bad("annotation size mismatch")
    if sha256_file(path) != ANNOT_SHA256:
        raise Bad("annotation sha256 mismatch")
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        head = fh.readline().split("\t")
        if head[0] != "GeneID" or head[1] != "Symbol":
            raise Bad("annotation header unexpected")
        ids = [line.split("\t", 1)[0] for line in fh]
    if len(ids) != N_GENES or geneid_hash(ids) != GENEID_SHA256:
        raise Bad("annotation GeneID order does not match the pinned hash")


def paths(data_dir):
    return {
        "dl": os.path.join(data_dir, "downloads", DATASET_ID),
        "samples": os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(data_dir, "index", DATASET_ID),
        "filtered": os.path.join(data_dir, "filtered", DATASET_ID),
    }


def manifest_series_totals(recipe_dir):
    txt = open(os.path.join(recipe_dir, "manifest.toml")).read()
    sc = re.search(r"^sample_count\s*=\s*(\d+)", txt, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", txt, re.M)
    return int(sc.group(1)), int(tb.group(1))


def cmd_build(data_dir, recipe_dir):
    p = paths(data_dir)
    rows = read_sources(recipe_dir)
    check_annot(os.path.join(p["dl"], "meta", "Human.GRCh38.p13.annot.tsv.gz"))
    if os.path.isdir(p["samples"]):
        for f in os.listdir(p["samples"]):
            os.remove(os.path.join(p["samples"], f))
    os.makedirs(p["samples"], exist_ok=True)
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    digests = {}

    def files():
        for r in rows:
            path = os.path.join(p["dl"], "matrices", r["filename"])
            gsms, cols = check_file(r, path)
            digests[r["gse"]] = sha256_file(path)
            yield r["gse"], gsms, cols

    entries, skipped = [], []
    n_vals = n_above16 = n_above24 = n_zero = 0
    for gse, gsm, col, why in select_columns(files()):
        if why:
            skipped.append({"gse": gse, "gsm": gsm, "reason": why})
            print(f"skip {gse} {gsm}: {why}")
            continue
        data = le_bytes(col)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{gsm}.bin")
        with open(os.path.join(data_dir, rel), "wb") as fh:
            fh.write(data)
        st = col_stats(col)
        n_vals += len(col)
        n_above16 += st["count_above_65535"]
        n_above24 += st["count_above_16777215"]
        n_zero += sum(1 for v in col if v == 0)
        entries.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(col),
            "gsm": gsm, "gse": gse, "source_file": f"{gse}_raw_counts_GRCh38.p13_NCBI.tsv.gz",
            "source_sha256": digests[gse], "row_order": "GRCh38.p13 NCBI GeneID annotation order",
            **st,
        })
    if len(entries) < 1000:
        raise Bad(f"only {len(entries)} samples kept; expected about 1,900")
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for e in entries:
            fh.write(json.dumps(e, sort_keys=True) + "\n")
    maxes = sorted(e["max"] for e in entries)
    stats = {
        "matrices": len(rows), "samples": len(entries), "values": n_vals,
        "bytes": 4 * n_vals, "skipped": skipped,
        "zero_fraction": n_zero / n_vals,
        "share_values_above_65535": n_above16 / n_vals,
        "share_values_above_16777215": n_above24 / n_vals,
        "samples_with_max_above_65535": sum(1 for m in maxes if m > 65535),
        "per_sample_max_min": maxes[0], "per_sample_max_median": maxes[len(maxes) // 2],
        "per_sample_max_max": maxes[-1],
        "source_sha256": digests,
    }
    with open(os.path.join(p["filtered"], "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("skipped", "source_sha256")}, indent=1))
    sc, tb = manifest_series_totals(recipe_dir)
    if (sc, tb) != (len(entries), 4 * n_vals):
        print(f"WARNING manifest declares sample_count={sc} total_size_bytes={tb}; "
              f"realized {len(entries)} / {4 * n_vals}")


def cmd_verify(data_dir, recipe_dir):
    p = paths(data_dir)
    rows = read_sources(recipe_dir)
    check_annot(os.path.join(p["dl"], "meta", "Human.GRCh38.p13.annot.tsv.gz"))
    idx = [json.loads(l) for l in open(os.path.join(p["index"], "samples.jsonl"))]
    by_gsm = {e["gsm"]: e for e in idx}
    if len(by_gsm) != len(idx):
        raise Bad("duplicate GSM in index")

    def files():
        for r in rows:
            path = os.path.join(p["dl"], "matrices", r["filename"])
            if os.path.getsize(path) != r["size_bytes"]:
                raise Bad(f"{r['filename']}: size drift")
            if r["sha256"] != "-" and sha256_file(path) != r["sha256"]:
                raise Bad(f"{r['filename']}: sha256 drift")
            gsms, table, n = parse_matrix_stream(path)
            k = len(gsms)
            if (k, gsms[0], gsms[-1]) != (r["header_gsm_count"], r["first_gsm"], r["last_gsm"]):
                raise Bad(f"{r['filename']}: header differs from pin")
            cols = [table[j::k].tolist() for j in range(k)]  # de-interleave
            yield r["gse"], gsms, cols

    kept = 0
    total = 0
    order = []
    for gse, gsm, col, why in select_columns(files()):
        if why:
            if gsm in by_gsm and by_gsm[gsm]["gse"] == gse:
                raise Bad(f"{gsm} from {gse} should have been skipped ({why})")
            continue
        e = by_gsm.get(gsm)
        if e is None or e["gse"] != gse:
            raise Bad(f"{gsm} ({gse}) missing from index")
        want = le_bytes(col)
        got = open(os.path.join(data_dir, e["sample_path"]), "rb").read()
        if got != want:
            raise Bad(f"{gsm}: sample bytes differ from re-derivation")
        st = col_stats(col)
        for key, val in st.items():
            if e[key] != val:
                raise Bad(f"{gsm}: index {key}={e[key]} != {val}")
        if st["distinct_values"] < 50 or st["max"] == st["min"]:
            raise Bad(f"{gsm}: degenerate sample")
        if (e["value_count"], e["sample_size_bytes"], e["element_size_bytes"], e["bit_width"],
                e["numeric_kind"], e["endianness"], e["series_id"], e["dataset_id"]) != (
                N_GENES, 4 * N_GENES, 4, 32, "uint", "little", SERIES_ID, DATASET_ID):
            raise Bad(f"{gsm}: index metadata wrong")
        kept += 1
        total += len(got)
        order.append(gsm)
    if kept != len(idx) or order != [e["gsm"] for e in idx]:
        raise Bad(f"index has {len(idx)} entries, re-derivation kept {kept} (or order differs)")
    on_disk = sorted(os.listdir(p["samples"]))
    if on_disk != sorted(f"{g}.bin" for g in order):
        raise Bad("stray or missing files in the samples directory")
    sc, tb = manifest_series_totals(recipe_dir)
    if (sc, tb) != (kept, total):
        raise Bad(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {kept}/{total}")
    print(f"verify ok: matrices={len(rows)} samples={kept} bytes={total}")


# --------------------------------------------------------------------------
def selftest():
    tmp = tempfile.mkdtemp(prefix="rnaseq_selftest_")
    gids = [str(100 + 7 * i) for i in range(1200)]
    ghash = geneid_hash(gids)
    n = len(gids)

    def write(name, header, rows):
        path = os.path.join(tmp, name)
        with gzip.open(path, "wt", encoding="ascii", newline="") as fh:
            fh.write("\t".join(header) + "\n")
            for r in rows:
                fh.write("\t".join(r) + "\n")
        return path

    import random
    rng = random.Random(7)
    c1 = [rng.choice([0, 0, 1, 3, 17, 250, 70000, U32_MAX]) for _ in range(n)]
    c2 = [rng.randrange(0, 5000) for _ in range(n)]
    c3 = [0] * n
    c3[5] = 9
    good = write("good.tsv.gz", ["GeneID", "GSM1", "GSM2", "GSM3"],
                 [[g, str(a), str(b), str(c)] for g, a, b, c in zip(gids, c1, c2, c3)])
    gsms, _, cols = parse_matrix(good, n, ghash)
    assert gsms == ["GSM1", "GSM2", "GSM3"] and cols[0] == c1 and cols[1] == c2
    g2, table, rows = parse_matrix_stream(good, n, ghash)
    assert g2 == gsms and rows == n
    assert [table[j::3].tolist() for j in range(3)] == cols
    b = le_bytes([1, 256, U32_MAX, 65536])
    assert b == bytes([1, 0, 0, 0, 0, 1, 0, 0, 255, 255, 255, 255, 0, 0, 1, 0])

    bad_cases = {
        "negative": ("-1", None), "float": ("1.0", None), "sci": ("1e3", None),
        "overflow": (str(U32_MAX + 1), None), "leading_zero": ("07", None), "empty": ("", None),
        "NA": ("NA", None),
    }
    for name, (tok, _) in bad_cases.items():
        rr = [[g, str(a), str(b)] for g, a, b in zip(gids, c1, c2)]
        rr[3][2] = tok
        path = write(f"bad_{name}.tsv.gz", ["GeneID", "GSM1", "GSM2"], rr)
        for parser in (parse_matrix, parse_matrix_stream):
            try:
                parser(path, n, ghash)
            except Bad:
                continue
            raise AssertionError(f"{parser.__name__} accepted bad token case {name}")
    structural = {
        "header": (["Gene", "GSM1"], [[g, "1"] for g in gids]),
        "rows": (["GeneID", "GSM1"], [[g, "1"] for g in gids[:-1]]),
        "order": (["GeneID", "GSM1"], [[g, "1"] for g in gids[1:2] + gids[:1] + gids[2:]]),
        "ragged": (["GeneID", "GSM1"], [[g, "1"] for g in gids[:-1]] + [[gids[-1], "1", "2"]]),
    }
    for name, (hdr, rr) in structural.items():
        path = write(f"bad_{name}.tsv.gz", hdr, rr)
        for parser in (parse_matrix, parse_matrix_stream):
            try:
                parser(path, n, ghash)
            except Bad:
                continue
            raise AssertionError(f"{parser.__name__} accepted structural case {name}")

    # selection rule
    big = [rng.randrange(0, 200) for _ in range(2000)]
    out = list(select_columns([
        ("GSEa", ["GSM1", "GSM2", "GSM3"], [big, [0] * 2000, big]),
        ("GSEb", ["GSM1", "GSM4"], [big[::-1], [v + 1 for v in big]]),
    ]))
    reasons = [(g, s, w) for g, s, _, w in out]
    assert reasons[0] == ("GSEa", "GSM1", None)
    assert reasons[1][2].startswith("near_empty")
    assert reasons[2][2] == "identical_to_GSM1"
    assert reasons[3][2] == "duplicate_gsm_id"
    assert reasons[4] == ("GSEb", "GSM4", None)
    many = list(select_columns([("GSEc", [f"GSM{100 + i}" for i in range(GSM_CAP + 2)],
                                 [[v + i for v in big] for i in range(GSM_CAP + 2)])]))
    assert sum(1 for x in many if x[3] is None) == GSM_CAP
    assert [x[3] for x in many[-2:]] == ["over_gsm_cap", "over_gsm_cap"]
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-file")
    c.add_argument("--recipe-dir", required=True)
    c.add_argument("--filename", required=True)
    c.add_argument("--file", required=True)
    a2 = sub.add_parser("check-annot")
    a2.add_argument("--file", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "check-file":
            row = [r for r in read_sources(a.recipe_dir) if r["filename"] == a.filename]
            if len(row) != 1:
                raise Bad(f"{a.filename} not pinned in sources.tsv")
            gsms, _ = check_file(row[0], a.file)
            print(f"ok {a.filename} gsm={len(gsms)}")
        elif a.cmd == "check-annot":
            check_annot(a.file)
            print("annot ok")
        elif a.cmd == "build":
            cmd_build(a.data_dir, a.recipe_dir)
        else:
            cmd_verify(a.data_dir, a.recipe_dir)
    except Bad as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
