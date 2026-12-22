#!/usr/bin/env python3
"""UCSC rmsk.txt.gz -> per-main-chromosome uint16 milliDiv samples (stdlib only).

Subcommands
  selftest        synthetic round trip + negative cases (no files needed)
  check-download  validate the fetched files (schema, rights text, sizes, pins,
                  sha256) and write validation.json
  build           emit one little-endian uint16 sample per main chromosome and
                  the samples.jsonl index
"""
import argparse
import array
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tempfile

SERIES_ID = "rmsk_milli_div_u16"
# Same main-chromosome rule as the accepted ucsc_goldenpath_2bit_softmask_block_start_u32.
MAIN_CHROM_RE = re.compile(r"^chr([0-9]+[A-Z]?|[0-9]+[LR]|X|Y|Z|W)$")
MIN_ROWS = 1000
MAX_MILLI = 1000
FILL_LIMIT = 0.80
MAX_BACKSTEP_BP = 1000
REQUIRED_COLS = ("milliDiv", "genoName", "genoStart", "repClass")
FORBIDDEN_RIGHTS = ("toronto", "reserve the right")


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


class RmskError(Exception):
    pass


def read_assemblies(path):
    rows = []
    header = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            parts += [""] * (len(header) - len(parts))
            rec = dict(zip(header, parts))
            rec["file_size"] = int(rec["file_size"])
            rec["expected_main_chroms"] = int(rec["expected_main_chroms"])
            rows.append(rec)
    if not rows:
        die(f"no assemblies in {path}")
    return rows


def sql_columns(sql_text):
    """Column names of the CREATE TABLE `rmsk` statement, in order."""
    m = re.search(r"CREATE TABLE `rmsk` \((.*?)\n\)", sql_text, re.S)
    if not m:
        raise RmskError("no CREATE TABLE `rmsk` block in rmsk.sql")
    cols = []
    for line in m.group(1).split("\n"):
        cm = re.match(r"\s+`(\w+)`\s+\w", line)
        if cm:
            cols.append(cm.group(1))
    for c in REQUIRED_COLS:
        if c not in cols:
            raise RmskError(f"rmsk.sql lacks column {c}: {cols}")
    return cols


def chrom_sort_key(name):
    body = name[3:]
    m = re.match(r"^([0-9]+)(.*)$", body)
    if m:
        return (0, int(m.group(1)), m.group(2))
    return (1, {"X": 0, "Y": 1, "Z": 2, "W": 3}.get(body, 9), body)


def parse_rmsk(stream, cols, min_rows=MIN_ROWS):
    """Stream rmsk rows; return (samples dict chrom->array('H'), stats dict).

    Rows are grouped by genoName keeping file order within a chromosome;
    genoStart must be non-decreasing within each chromosome (equal allowed),
    except for local backsteps of at most MAX_BACKSTEP_BP below the running
    maximum (overlapping annotations; 5 rows in monDom5, max 5 bp), which are
    counted and kept in file order. A larger backstep is fatal.
    """
    ncol = len(cols)
    i_div = cols.index("milliDiv")
    i_name = cols.index("genoName")
    i_start = cols.index("genoStart")
    i_class = cols.index("repClass")
    data = {}
    last = {}
    runs = {}
    backsteps = {}
    max_backstep = 0
    prev_name = None
    classes = {}
    rows_total = 0
    rows_nonmain = 0
    nonmain_names = set()
    for lineno, line in enumerate(stream, 1):
        if line.endswith(b"\n"):
            line = line[:-1]
        if not line:
            raise RmskError(f"empty line {lineno}")
        parts = line.split(b"\t")
        if len(parts) != ncol:
            raise RmskError(f"line {lineno}: {len(parts)} columns, schema has {ncol}")
        rows_total += 1
        name = parts[i_name].decode("ascii")
        if not MAIN_CHROM_RE.match(name):
            rows_nonmain += 1
            nonmain_names.add(name)
            prev_name = name
            continue
        sdiv = parts[i_div]
        sstart = parts[i_start]
        if not sdiv.isdigit() or not sstart.isdigit():
            raise RmskError(f"line {lineno}: non-integer milliDiv/genoStart {sdiv!r} {sstart!r}")
        v = int(sdiv)
        if v > MAX_MILLI:
            raise RmskError(f"line {lineno}: milliDiv {v} > {MAX_MILLI}")
        s = int(sstart)
        arr = data.get(name)
        if arr is None:
            arr = data[name] = array.array("H")
            last[name] = -1
            runs[name] = 0
        if s < last[name]:
            if last[name] - s > MAX_BACKSTEP_BP:
                raise RmskError(f"line {lineno}: {name} genoStart {s} < previous {last[name]} by more than {MAX_BACKSTEP_BP} bp (not genomic order)")
            backsteps[name] = backsteps.get(name, 0) + 1
            max_backstep = max(max_backstep, last[name] - s)
        else:
            last[name] = s
        if name != prev_name:
            runs[name] += 1
        prev_name = name
        arr.append(v)
        c = parts[i_class].decode("ascii")
        classes[c] = classes.get(c, 0) + 1
    if rows_total == 0:
        raise RmskError("no rows")
    kept = {}
    dropped_small = {}
    for name, arr in data.items():
        if len(arr) < min_rows:
            dropped_small[name] = len(arr)
        else:
            kept[name] = arr
    stats = {
        "rows_total": rows_total,
        "rows_nonmain_contigs": rows_nonmain,
        "nonmain_contig_count": len(nonmain_names),
        "dropped_small_main_chroms": dropped_small,
        "local_genostart_backsteps": dict(sorted(backsteps.items(), key=lambda kv: chrom_sort_key(kv[0]))),
        "max_local_backstep_bp": max_backstep,
        "contiguous_runs_per_chrom": {k: runs[k] for k in sorted(runs, key=chrom_sort_key)},
        "rep_class_counts_main": dict(sorted(classes.items(), key=lambda kv: -kv[1])),
    }
    return kept, stats


def sample_checks(name, arr):
    n = len(arr)
    counts = {}
    for v in arr:
        counts[v] = counts.get(v, 0) + 1
    top_v, top_c = max(counts.items(), key=lambda kv: kv[1])
    if len(counts) < 2:
        raise RmskError(f"{name}: constant sample")
    if top_c / n >= FILL_LIMIT:
        raise RmskError(f"{name}: value {top_v} fills {top_c / n:.3f} of the sample")
    return {"distinct": len(counts), "top_value": top_v, "top_fraction": round(top_c / n, 6),
            "min": min(counts), "max": max(counts)}


def open_rows(path):
    return io.BufferedReader(gzip.open(path, "rb"), buffer_size=1 << 20)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 22), b""):
            h.update(blk)
    return h.hexdigest()


def norm(text):
    return " ".join(text.split()).lower()


# ---------------------------------------------------------------- check-download
def cmd_check_download(args):
    asms = read_assemblies(args.assemblies)
    out = {"assemblies": {}}
    for a in asms:
        db = a["assembly"]
        d = os.path.join(args.download_dir, db)
        gz = os.path.join(d, "rmsk.txt.gz")
        sql = os.path.join(d, "rmsk.sql")
        readme = os.path.join(d, "bigZips_README.txt")
        for p in (gz, sql, readme):
            if not os.path.isfile(p) or os.path.getsize(p) == 0:
                die(f"{db}: missing {p}")
        size = os.path.getsize(gz)
        if size != a["file_size"]:
            die(f"{db}: rmsk.txt.gz size {size} != pinned {a['file_size']}")
        with open(gz, "rb") as fh:
            if fh.read(2) != b"\x1f\x8b":
                die(f"{db}: rmsk.txt.gz is not gzip")
        try:
            cols = sql_columns(open(sql, encoding="latin-1").read())
        except RmskError as exc:
            die(f"{db}: {exc}")
        # first rows must match the schema and carry integer milliDiv in range
        with open_rows(gz) as fh:
            for i in range(2000):
                line = fh.readline()
                if not line:
                    break
                parts = line.rstrip(b"\n").split(b"\t")
                if len(parts) != len(cols):
                    die(f"{db}: row {i + 1} has {len(parts)} columns, rmsk.sql has {len(cols)}")
                v = parts[cols.index("milliDiv")]
                if not v.isdigit() or int(v) > MAX_MILLI:
                    die(f"{db}: row {i + 1} milliDiv {v!r} invalid")
        rtext = norm(open(readme, encoding="latin-1").read())
        if norm(a["rights_phrase"]) not in rtext:
            die(f"{db}: bigZips README lacks pinned rights phrase {a['rights_phrase']!r}")
        for bad in FORBIDDEN_RIGHTS:
            if bad in rtext:
                die(f"{db}: bigZips README contains reservation wording {bad!r}")
        digest = sha256_file(gz)
        if a["sha256"] and digest != a["sha256"]:
            die(f"{db}: rmsk.txt.gz sha256 {digest} != pinned {a['sha256']}")
        pinned = bool(a["sha256"])
        print(f"{db}: ok size={size} sha256={digest} pinned={pinned} cols={len(cols)}")
        out["assemblies"][db] = {"size": size, "sha256": digest, "sha256_pinned": pinned,
                                 "columns": cols, "rmsk_sql_sha256": sha256_file(sql),
                                 "readme_sha256": sha256_file(readme)}
    with open(args.out, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
        fh.write("\n")


# ---------------------------------------------------------------- build
def cmd_build(args):
    asms = read_assemblies(args.assemblies)
    series_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(series_dir, exist_ok=True)
    stats = {"assemblies": {}, "min_rows": MIN_ROWS}
    n_samples = 0
    n_bytes = 0
    n_values = 0
    with open(args.index, "w") as idx:
        for a in asms:
            db = a["assembly"]
            d = os.path.join(args.download_dir, db)
            gz = os.path.join(d, "rmsk.txt.gz")
            if not args.skip_pins:
                if os.path.getsize(gz) != a["file_size"]:
                    die(f"{db}: size mismatch")
                if a["sha256"] and sha256_file(gz) != a["sha256"]:
                    die(f"{db}: sha256 mismatch")
            cols = sql_columns(open(os.path.join(d, "rmsk.sql"), encoding="latin-1").read())
            try:
                with open_rows(gz) as fh:
                    kept, st = parse_rmsk(fh, cols, args.min_rows)
            except RmskError as exc:
                die(f"{db}: {exc}")
            if len(kept) != a["expected_main_chroms"]:
                die(f"{db}: {len(kept)} main chromosomes kept, pinned {a['expected_main_chroms']}: {sorted(kept)}")
            st["samples"] = {}
            for name in sorted(kept, key=chrom_sort_key):
                arr = kept[name]
                try:
                    chk = sample_checks(f"{db}/{name}", arr)
                except RmskError as exc:
                    die(str(exc))
                if sys.byteorder != "little":
                    arr = array.array("H", arr)
                    arr.byteswap()
                payload = arr.tobytes()
                rel = os.path.join("samples", args.dataset_id, SERIES_ID, f"{db}_{name}.bin")
                with open(os.path.join(args.data_root, rel), "wb") as out:
                    out.write(payload)
                row = {
                    "dataset_id": args.dataset_id, "series_id": SERIES_ID, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(payload),
                    "value_count": len(arr), "assembly": db, "clade": a["clade"], "chrom": name,
                    "min": chk["min"], "max": chk["max"], "distinct_values": chk["distinct"],
                    "top_value_fraction": chk["top_fraction"],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                idx.write(json.dumps(row, sort_keys=True) + "\n")
                st["samples"][name] = len(arr)
                n_samples += 1
                n_bytes += len(payload)
                n_values += len(arr)
            st["kept_values"] = sum(st["samples"].values())
            stats["assemblies"][db] = st
            print(f"{db}: rows={st['rows_total']} kept_chroms={len(kept)} kept_values={st['kept_values']} "
                  f"nonmain_rows={st['rows_nonmain_contigs']} dropped_small={st['dropped_small_main_chroms']}")
    stats.update({"sample_count": n_samples, "total_size_bytes": n_bytes, "value_count": n_values})
    with open(args.stats, "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"build: samples={n_samples} values={n_values} bytes={n_bytes}")


# ---------------------------------------------------------------- selftest
SYN_SQL = """CREATE TABLE `rmsk` (
  `bin` smallint(5) unsigned NOT NULL,
  `swScore` int(10) unsigned NOT NULL,
  `milliDiv` int(10) unsigned NOT NULL,
  `milliDel` int(10) unsigned NOT NULL,
  `milliIns` int(10) unsigned NOT NULL,
  `genoName` varchar(255) NOT NULL,
  `genoStart` int(10) unsigned NOT NULL,
  `genoEnd` int(10) unsigned NOT NULL,
  `genoLeft` int(11) NOT NULL,
  `strand` char(1) NOT NULL,
  `repName` varchar(255) NOT NULL,
  `repClass` varchar(255) NOT NULL,
  `repFamily` varchar(255) NOT NULL,
  `repStart` int(11) NOT NULL,
  `repEnd` int(11) NOT NULL,
  `repLeft` int(11) NOT NULL,
  `id` char(1) NOT NULL,
  KEY `genoName` (`genoName`(14),`bin`)
) ENGINE=MyISAM DEFAULT CHARSET=latin1;
"""


def syn_row(name, start, div, cls="SINE"):
    return (f"585\t999\t{div}\t7\t3\t{name}\t{start}\t{start + 300}\t-1\t+\tAluY\t{cls}\tAlu\t1\t300\t0\t1\n").encode()


def cmd_selftest(_args):
    import random
    rnd = random.Random(11)
    cols = sql_columns(SYN_SQL)
    assert cols[2] == "milliDiv" and cols[5] == "genoName" and len(cols) == 17, cols
    # reordered schema (no bin column) must be located by name, not index
    alt = sql_columns(SYN_SQL.replace("  `bin` smallint(5) unsigned NOT NULL,\n", ""))
    assert alt.index("milliDiv") == 1 and len(alt) == 16
    expect = {"chr1": [], "chr2": [], "chrX": []}
    rows = []
    pos = {"chr1": 0, "chr2": 0, "chrX": 0}
    # interleave chromosomes (non-contiguous grouping) with equal starts and junk contigs
    for i in range(3000):
        name = rnd.choice(["chr1", "chr1", "chr2", "chrX", "chrUn_KI1", "chr1_GL_random", "chrM"])
        div = rnd.choice([0, 100, 250, rnd.randint(0, 1000)])
        if name in pos:
            pos[name] += rnd.choice([0, 1, 50])
            expect[name].append(div)
            rows.append(syn_row(name, pos[name], div))
        else:
            rows.append(syn_row(name, rnd.randint(0, 10 ** 6), div))
    for i in range(20):
        rows.append(syn_row("chrY", i * 10, i))  # too small -> dropped
    blob = gzip.compress(b"".join(rows))
    kept, st = parse_rmsk(io.BufferedReader(gzip.GzipFile(fileobj=io.BytesIO(blob))), cols, min_rows=100)
    assert sorted(kept) == ["chr1", "chr2", "chrX"], sorted(kept)
    for k, v in expect.items():
        assert list(kept[k]) == v, k
        b = kept[k].tobytes()
        assert array.array("H", b).tolist() == v
    assert st["dropped_small_main_chroms"] == {"chrY": 20}
    assert st["contiguous_runs_per_chrom"]["chr1"] > 1
    assert sorted(["chrX", "chr10", "chr2", "chrY", "chr2A", "chr1"], key=chrom_sort_key) == \
        ["chr1", "chr2", "chr2A", "chr10", "chrX", "chrY"]
    for nm in ["chrM", "chrUn_NW_1", "chr1_KI270706v1_random", "chr1_alt", "chr19_fix", "chrUn", "chrLGE64"]:
        assert not MAIN_CHROM_RE.match(nm), nm
    # small local backstep (<= MAX_BACKSTEP_BP) is kept in file order and counted
    kb, sb = parse_rmsk(io.BytesIO(b"".join([syn_row("chr1", 100, 5), syn_row("chr1", 95, 6),
                                              syn_row("chr1", 98, 7), syn_row("chr1", 101, 8)])), cols, min_rows=1)
    assert list(kb["chr1"]) == [5, 6, 7, 8] and sb["local_genostart_backsteps"] == {"chr1": 2}, sb
    assert sb["max_local_backstep_bp"] == 5
    # negative cases
    bad_cases = {
        "inversion": [syn_row("chr1", 5000, 5), syn_row("chr1", 3999, 5)],
        "over1000": [syn_row("chr1", 1, 1001)],
        "columns": [syn_row("chr1", 1, 5).replace(b"\t1\n", b"\n")],
        "nonint": [syn_row("chr1", 1, 5).replace(b"\t5\t7\t", b"\t5.5\t7\t")],
    }
    for label, rr in bad_cases.items():
        try:
            parse_rmsk(io.BytesIO(b"".join(rr)), cols, min_rows=1)
        except RmskError:
            continue
        raise AssertionError(f"negative case {label} not rejected")
    try:
        sample_checks("x", array.array("H", [7] * 90 + list(range(10))))
        raise AssertionError("fill check not triggered")
    except RmskError:
        pass
    # end-to-end on temp files through the real build path
    with tempfile.TemporaryDirectory() as tmp:
        dl = os.path.join(tmp, "dl", "synA")
        os.makedirs(dl)
        open(os.path.join(dl, "rmsk.txt.gz"), "wb").write(blob)
        open(os.path.join(dl, "rmsk.sql"), "w").write(SYN_SQL)
        tsv = os.path.join(tmp, "a.tsv")
        open(tsv, "w").write("assembly\tclade\tfile_size\tlast_modified\texpected_main_chroms\trights_phrase\tsha256\n"
                             f"synA\ttest\t{len(blob)}\tx\t3\tx\t{hashlib.sha256(blob).hexdigest()}\n")
        os.makedirs(os.path.join(tmp, "samples", "t"))
        ns = argparse.Namespace(assemblies=tsv, download_dir=os.path.join(tmp, "dl"),
                                samples_dir=os.path.join(tmp, "samples", "t"),
                                index=os.path.join(tmp, "idx.jsonl"), stats=os.path.join(tmp, "st.json"),
                                data_root=tmp, dataset_id="t", min_rows=100, skip_pins=False)
        cmd_build(ns)
        rows_out = [json.loads(l) for l in open(ns.index)]
        assert [r["chrom"] for r in rows_out] == ["chr1", "chr2", "chrX"]
        for r in rows_out:
            got = array.array("H", open(os.path.join(tmp, r["sample_path"]), "rb").read()).tolist()
            assert got == expect[r["chrom"]]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-download")
    c.add_argument("--assemblies", required=True)
    c.add_argument("--download-dir", required=True)
    c.add_argument("--out", required=True)
    b = sub.add_parser("build")
    for k in ("--assemblies", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root", "--dataset-id"):
        b.add_argument(k, required=True)
    b.add_argument("--min-rows", type=int, default=MIN_ROWS)
    b.add_argument("--skip-pins", action="store_true")
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-download": cmd_check_download, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
