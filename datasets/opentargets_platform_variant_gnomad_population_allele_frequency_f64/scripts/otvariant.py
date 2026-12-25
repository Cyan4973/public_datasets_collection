"""Open Targets Platform 26.12 variant index: gnomAD per-population allele frequency.

Subcommands
  footer-row   (discovery) parse a fetched footer + populationName chunk and print
               one parts.tsv row
  check-footer validate a fetched footer against parts.tsv (sha256, schema, ranges)
  check-span   fully decode a fetched populationName+alleleFrequency byte span and
               validate it against the footer (levels, labels, counts, range, stats)
  build        decode the local spans and write one float64 sample per
               (part file, population) for every primary series in manifest.toml
  verify       independently re-decode and check samples, index and manifest

Pure standard library (Python >= 3.14 for compression.zstd). Values are copied
bit-exactly from the parquet DOUBLE bytes (little-endian IEEE-754 binary64).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import otpq  # noqa: E402

DATASET_ID = "opentargets_platform_variant_gnomad_population_allele_frequency_f64"
LIST = "alleleFrequencies.list.element."
POP_PATH = LIST + "populationName"
AF_PATH = LIST + "alleleFrequency"
# The ten gnomAD v4 genotype-QC'd ("_adj") genetic-ancestry groups carried by
# the Open Targets variant index. Any other label is a fatal schema change.
POPULATIONS = (
    "afr_adj", "ami_adj", "amr_adj", "asj_adj", "eas_adj",
    "fin_adj", "mid_adj", "nfe_adj", "remaining_adj", "sas_adj",
)
# Definition levels of both leaves (optional list > repeated list > optional
# struct > optional leaf): 0 null list, 1 empty list, 2 null struct, 3 null
# leaf, 4 present. Allowed (populationName def, alleleFrequency def) pairs:
ALLOWED_DEF_PAIRS = {(0, 0), (1, 1), (2, 2), (4, 3), (4, 4)}
ALLOWED_PAGES = {"dictionary", "v1_plain", "v1_dict"}
TSV_FIELDS = [
    "part", "size", "etag", "footer_len", "footer_sha256", "rows", "chromosome",
    "pop_start", "pop_len", "af_start", "af_len", "af_num_values", "list_entries", "pop_chunk_sha256",
]


class RecipeError(RuntimeError):
    pass


# ------------------------------------------------------------------ parts ---


def load_parts(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "parts.tsv"), encoding="utf-8") as fh:
        header = None
        for line in fh:
            if not line.strip():
                continue
            if line.startswith("#"):
                header = line[1:].strip().split("\t")
                continue
            f = line.rstrip("\n").split("\t")
            if header != TSV_FIELDS or len(f) != len(TSV_FIELDS):
                raise RecipeError("parts.tsv header/row layout mismatch")
            r = dict(zip(TSV_FIELDS, f))
            for k in ("size", "footer_len", "rows", "pop_start", "pop_len", "af_start", "af_len",
                      "af_num_values", "list_entries"):
                r[k] = int(r[k])
            rows.append(r)
    if not rows:
        raise RecipeError("parts.tsv lists no parts")
    names = [r["part"] for r in rows]
    if len(set(names)) != len(names):
        raise RecipeError("duplicate part in parts.tsv")
    return rows


def get_part(recipe_dir, name):
    for r in load_parts(recipe_dir):
        if r["part"] == name:
            return r
    raise RecipeError(f"{name} not in parts.tsv")


def part_stem(part):
    return part["part"].rsplit(".", 1)[0]


def span_range(part):
    start = part["pop_start"]
    end = part["af_start"] + part["af_len"]
    if not start < part["pop_start"] + part["pop_len"] <= part["af_start"]:
        raise RecipeError(f"{part['part']}: populationName chunk does not precede alleleFrequency chunk")
    return start, end - start


# ----------------------------------------------------------------- footer ---


def parse_footer(tail, size):
    meta, _ = otpq.read_footer(tail, size)
    if len(tail) != struct.unpack_from("<I", tail, len(tail) - 8)[0] + 8:
        raise RecipeError("footer buffer must hold exactly the FileMetaData + 8-byte trailer")
    leaves = otpq.schema_leaves(meta)
    for path, ptype in ((POP_PATH, 6), (AF_PATH, 5)):
        lf = leaves.get(path)
        if lf is None:
            raise RecipeError(f"schema lost leaf {path}")
        if lf["type"] != ptype or lf["max_def"] != 4 or lf["max_rep"] != 1 or lf["reps"] != [1, 2, 1, 1]:
            raise RecipeError(f"schema of {path} changed: {lf}")
    rgs = otpq.row_groups(meta)
    if len(rgs) != 1:
        raise RecipeError(f"expected one row group, found {len(rgs)}")
    cols = rgs[0]["columns"]
    pop, af = cols[POP_PATH], cols[AF_PATH]
    for c in (pop, af):
        if c["codec"] not in (0, 6):
            raise RecipeError(f"{c['path']}: unexpected codec {c['codec']}")
    if pop["num_values"] != af["num_values"]:
        raise RecipeError("populationName and alleleFrequency level counts differ")
    chrom = cols["chromosome"]["statistics"]
    cmin, cmax = chrom.get(6), chrom.get(5)
    if cmin is None or cmin != cmax:
        raise RecipeError(f"part spans several chromosomes ({cmin!r}..{cmax!r})")
    return {"meta": meta, "leaves": leaves, "rows": rgs[0]["num_rows"], "pop": pop, "af": af,
            "chromosome": cmin.decode()}


def check_footer(tail, part):
    if len(tail) != part["footer_len"] + 8:
        raise RecipeError(f"{part['part']}: footer has {len(tail)} bytes, pinned {part['footer_len'] + 8}")
    sha = hashlib.sha256(tail).hexdigest()
    if sha != part["footer_sha256"]:
        raise RecipeError(f"{part['part']}: footer sha256 {sha} != pinned {part['footer_sha256']}")
    info = parse_footer(tail, part["size"])
    pop_s, pop_l = otpq.chunk_range(info["pop"])
    af_s, af_l = otpq.chunk_range(info["af"])
    got = {"rows": info["rows"], "chromosome": info["chromosome"], "pop_start": pop_s, "pop_len": pop_l,
           "af_start": af_s, "af_len": af_l, "af_num_values": info["af"]["num_values"]}
    for k, v in got.items():
        if part[k] != v:
            raise RecipeError(f"{part['part']}: footer {k}={v!r}, pinned {part[k]!r}")
    return info


# ----------------------------------------------------------------- decode ---


def decode_span(span, part, info):
    """Decode both leaves from the stored byte span; return per-population bytes."""
    start, length = span_range(part)
    if len(span) != length:
        raise RecipeError(f"{part['part']}: span has {len(span)} bytes, expected {length}")
    fh = otpq.RangeFile(span, start)
    pages = {}
    otpq.walk_pages(fh, info["pop"])
    otpq.walk_pages(fh, info["af"])
    pr, pd, labels = otpq.read_column(fh, info["pop"], info["leaves"][POP_PATH], pages)
    ar, ad, raw = otpq.read_column(fh, info["af"], info["leaves"][AF_PATH], pages)
    if set(pages) - ALLOWED_PAGES:
        raise RecipeError(f"{part['part']}: unexpected page kinds {pages}")
    if pr != ar:
        raise RecipeError(f"{part['part']}: repetition levels of populationName and alleleFrequency differ")
    pairs = collections.Counter(zip(pd, ad))
    bad = set(pairs) - ALLOWED_DEF_PAIRS
    if bad:
        raise RecipeError(f"{part['part']}: unexpected definition-level pairs {sorted(bad)}")
    n_vals = len(raw) // 8
    if n_vals != pairs[(4, 4)] or len(labels) != pairs[(4, 4)] + pairs[(4, 3)]:
        raise RecipeError(f"{part['part']}: value/label counts disagree with definition levels")
    if len(labels) != part["list_entries"]:
        raise RecipeError(f"{part['part']}: {len(labels)} population entries, pinned {part['list_entries']}")
    rows = sum(1 for r in pr if r == 0)
    if rows != part["rows"]:
        raise RecipeError(f"{part['part']}: {rows} level-0 records, footer has {part['rows']} rows")
    known = {p.encode(): p for p in POPULATIONS}
    per = {p: bytearray() for p in POPULATIONS}
    seen_in_row = set()
    li = vi = 0
    for k in range(len(pd)):
        if pr[k] == 0:
            seen_in_row = set()
        if pd[k] != 4:
            continue
        lab = known.get(labels[li])
        if lab is None:
            raise RecipeError(f"{part['part']}: unexpected population label {labels[li]!r}")
        if lab in seen_in_row:
            raise RecipeError(f"{part['part']}: population {lab} repeated within one variant")
        seen_in_row.add(lab)
        li += 1
        if ad[k] == 4:
            per[lab] += raw[vi * 8 : vi * 8 + 8]
            vi += 1
    vals = struct.unpack(f"<{n_vals}d", raw)
    for v in vals:
        if not (0.0 <= v <= 1.0):  # also rejects NaN
            raise RecipeError(f"{part['part']}: allele frequency {v!r} outside [0, 1]")
    st = info["af"]["statistics"]
    if 5 in st and 6 in st:
        smax = struct.unpack("<d", st[5])[0]
        smin = struct.unpack("<d", st[6])[0]
        if max(vals) != smax or min(vals) != smin:
            raise RecipeError(f"{part['part']}: decoded range [{min(vals)}, {max(vals)}] != footer [{smin}, {smax}]")
    return {"per": per, "pages": pages, "n_values": n_vals, "null_leaf": pairs[(4, 3)],
            "empty_lists": pairs[(1, 1)], "null_lists": pairs[(0, 0)], "null_structs": pairs[(2, 2)],
            "min": min(vals), "max": max(vals)}


def value_stats(payload):
    n = len(payload) // 8
    vals = struct.unpack(f"<{n}d", payload)
    counts = collections.Counter(payload[i : i + 8] for i in range(0, len(payload), 8))
    top = counts.most_common(1)[0][1] if counts else 0
    return {
        "value_count": n,
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
        "distinct": len(counts),
        "zero_fraction": round(sum(1 for v in vals if v == 0.0) / n, 6) if n else None,
        "mode_share": round(top / n, 6) if n else None,
    }


def part_dir(downloads, part):
    return os.path.join(downloads, "parts", part_stem(part))


def load_part(downloads, part):
    d = part_dir(downloads, part)
    tail = open(os.path.join(d, "footer.bin"), "rb").read()
    span = open(os.path.join(d, "span.bin"), "rb").read()
    info = check_footer(tail, part)
    return decode_span(span, part, info)


# --------------------------------------------------------------- manifest ---


def manifest_series(manifest_path):
    man = tomllib.loads(open(manifest_path, encoding="utf-8").read())
    out = []
    for s in man.get("series", []):
        if s.get("role") != "primary":
            continue
        pop = s.get("source_population")
        if pop not in POPULATIONS:
            raise RecipeError(f"series {s.get('id')}: source_population {pop!r} not a known _adj group")
        out.append(s)
    if not out:
        raise RecipeError("manifest declares no primary series")
    if len({s["source_population"] for s in out}) != len(out):
        raise RecipeError("two primary series use the same population")
    return out


def sample_rel(series_id, part):
    return f"samples/{DATASET_ID}/{series_id}/{part_stem(part)}.bin"


def check_sample(payload, label):
    st = value_stats(payload)
    if st["value_count"] < 1000:
        raise RecipeError(f"{label}: only {st['value_count']} values (< 1000)")
    if st["distinct"] < 2:
        raise RecipeError(f"{label}: constant sample")
    return st


# --------------------------------------------------------------- commands ---


def cmd_footer_row(args):
    tail = open(args.tail, "rb").read()
    info = parse_footer(tail, args.size)
    pop_s, pop_l = otpq.chunk_range(info["pop"])
    af_s, af_l = otpq.chunk_range(info["af"])
    chunk = open(args.pop_chunk, "rb").read()
    if len(chunk) != pop_l:
        raise RecipeError("populationName chunk length mismatch")
    fh = otpq.RangeFile(chunk, pop_s)
    pr, pd, labels = otpq.read_column(fh, info["pop"], info["leaves"][POP_PATH])
    unknown = sorted({l for l in labels} - {p.encode() for p in POPULATIONS})
    if unknown:
        raise RecipeError(f"{args.part}: unexpected population labels {unknown}")
    row = {"part": args.part, "size": args.size, "etag": args.etag, "footer_len": len(tail) - 8,
           "footer_sha256": hashlib.sha256(tail).hexdigest(), "rows": info["rows"],
           "chromosome": info["chromosome"], "pop_start": pop_s, "pop_len": pop_l, "af_start": af_s,
           "af_len": af_l, "af_num_values": info["af"]["num_values"], "list_entries": len(labels),
           "pop_chunk_sha256": hashlib.sha256(chunk).hexdigest()}
    print("\t".join(str(row[k]) for k in TSV_FIELDS))


def cmd_footer_meta(args):
    """Print footer_len for a discovery tail (any length >= footer)."""
    tail = open(args.tail, "rb").read()
    if tail[-4:] != otpq.MAGIC:
        raise RecipeError("missing trailing PAR1 magic")
    print(struct.unpack_from("<I", tail, len(tail) - 8)[0])


def cmd_check_footer(args):
    part = get_part(args.recipe_dir, args.part)
    check_footer(open(args.tail, "rb").read(), part)
    start, length = span_range(part)
    print(f"{start}\t{length}")


def cmd_check_span(args):
    part = get_part(args.recipe_dir, args.part)
    info = check_footer(open(args.tail, "rb").read(), part)
    span = open(args.span, "rb").read()
    pop_sha = hashlib.sha256(span[: part["pop_len"]]).hexdigest()  # the span starts with this chunk
    if pop_sha != part["pop_chunk_sha256"]:
        raise RecipeError(f"{part['part']}: populationName chunk sha256 {pop_sha} != pinned {part['pop_chunk_sha256']}")
    dec = decode_span(span, part, info)
    af_rel = part["af_start"] - part["pop_start"]
    af_sha = hashlib.sha256(span[af_rel : af_rel + part["af_len"]]).hexdigest()
    counts = {p: len(b) // 8 for p, b in dec["per"].items()}
    print(f"span_validation=ok part={part['part']} chromosome={part['chromosome']} values={dec['n_values']} "
          f"null_leaf={dec['null_leaf']} empty_lists={dec['empty_lists']} range=[{dec['min']}, {dec['max']}] "
          f"pages={dec['pages']} af_chunk_sha256={af_sha} per_population={counts}")


def cmd_build(args):
    parts = load_parts(args.recipe_dir)
    series = manifest_series(args.manifest)
    for s in series:
        out_dir = os.path.join(args.data_root, "samples", DATASET_ID, s["id"])
        os.makedirs(out_dir, exist_ok=True)
        for name in os.listdir(out_dir):
            if name.endswith(".bin"):
                os.remove(os.path.join(out_dir, name))
    rows = []
    report = {"parts": [], "series": {}}
    dropped = collections.Counter()
    for part in parts:
        dec = load_part(args.downloads, part)
        for s in series:
            pop = s["source_population"]
            payload = bytes(dec["per"][pop])
            rel = sample_rel(s["id"], part)
            st = check_sample(payload, rel)
            with open(os.path.join(args.data_root, rel), "wb") as fh:
                fh.write(payload)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": s["id"], "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": st["value_count"],
                "source_part": part["part"], "chromosome": part["chromosome"], "population": pop,
                "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                "zero_fraction": st["zero_fraction"], "sha256": hashlib.sha256(payload).hexdigest(),
            })
        kept = {s["source_population"] for s in series}
        for p in POPULATIONS:
            if p not in kept:
                dropped[p] += len(dec["per"][p]) // 8
        report["parts"].append({"part": part["part"], "chromosome": part["chromosome"], "values": dec["n_values"],
                                "null_leaf": dec["null_leaf"], "empty_lists": dec["empty_lists"],
                                "pages": dec["pages"]})
        print(f"part {part['part']} chr{part['chromosome']}: values={dec['n_values']} null_leaf={dec['null_leaf']} "
              f"empty_lists={dec['empty_lists']} pages={dec['pages']}")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    for s in series:
        rs = [r for r in rows if r["series_id"] == s["id"]]
        counts = sorted(r["value_count"] for r in rs)
        report["series"][s["id"]] = {"samples": len(rs), "values": sum(counts), "bytes": 8 * sum(counts),
                                     "median_values": counts[len(counts) // 2]}
        print(f"series {s['id']}: samples={len(rs)} values={sum(counts)} bytes={8 * sum(counts)} "
              f"median_values={counts[len(counts) // 2]}")
    report["dropped_population_values"] = dict(dropped)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"build summary: samples={len(rows)} bytes={total} dropped_populations={dict(dropped)}")


def cmd_verify(args):
    parts = load_parts(args.recipe_dir)
    series = manifest_series(args.manifest)
    index = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise RecipeError("duplicate sample_path in index")
    expected = set()
    totals = {s["id"]: {"samples": 0, "bytes": 0, "values": 0, "counts": [], "hist": collections.Counter(),
                        "zeros": 0} for s in series}
    for part in parts:
        dec = load_part(args.downloads, part)
        # conservation: every present value lands in exactly one population stream
        if sum(len(b) for b in dec["per"].values()) != 8 * dec["n_values"]:
            raise RecipeError(f"{part['part']}: population streams do not add up to the decoded values")
        if dec["n_values"] + dec["null_leaf"] + dec["empty_lists"] + dec["null_lists"] + dec["null_structs"] \
                != part["af_num_values"]:
            raise RecipeError(f"{part['part']}: level slots do not add up to footer num_values")
        for s in series:
            rel = sample_rel(s["id"], part)
            expected.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise RecipeError(f"{rel}: missing from index")
            data = open(os.path.join(args.data_root, rel), "rb").read()
            if data != bytes(dec["per"][s["source_population"]]):
                raise RecipeError(f"{rel}: sample bytes differ from the re-decoded parquet values")
            st = check_sample(data, rel)
            want = {"dataset_id": DATASET_ID, "series_id": s["id"], "numeric_kind": "float", "bit_width": 64,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(data), "value_count": st["value_count"], "source_part": part["part"],
                    "chromosome": part["chromosome"], "population": s["source_population"], "min": st["min"],
                    "max": st["max"], "distinct_values": st["distinct"], "zero_fraction": st["zero_fraction"],
                    "sha256": hashlib.sha256(data).hexdigest()}
            for k, v in want.items():
                if row.get(k) != v:
                    raise RecipeError(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
            if not (0.0 <= st["min"] and st["max"] <= 1.0):
                raise RecipeError(f"{rel}: values outside [0, 1]")
            t = totals[s["id"]]
            t["samples"] += 1
            t["bytes"] += len(data)
            t["values"] += st["value_count"]
            t["counts"].append(st["value_count"])
            t["zeros"] += round(st["zero_fraction"] * st["value_count"])
            for i in range(0, len(data), 8):
                t["hist"][data[i : i + 8]] += 1
        print(f"verified part {part['part']} chr{part['chromosome']}: values={dec['n_values']}")
    if set(by_path) != expected:
        raise RecipeError(f"index rows without a source sample: {sorted(set(by_path) ^ expected)[:5]}")
    for s in series:
        out_dir = os.path.join(args.data_root, "samples", DATASET_ID, s["id"])
        on_disk = {f"samples/{DATASET_ID}/{s['id']}/{n}" for n in os.listdir(out_dir)}
        want_paths = {p for p in expected if p.startswith(f"samples/{DATASET_ID}/{s['id']}/")}
        if on_disk != want_paths:
            raise RecipeError(f"unexpected files in {out_dir}: {sorted(on_disk ^ want_paths)[:5]}")
        t = totals[s["id"]]
        counts = sorted(t["counts"])
        median = counts[len(counts) // 2]
        top_share = t["hist"].most_common(1)[0][1] / t["values"]
        if t["values"] < 10000 or median < 1000:
            raise RecipeError(f"{s['id']}: acceptance floor not met")
        if len(t["hist"]) < 1000:
            raise RecipeError(f"{s['id']}: degenerate series ({len(t['hist'])} distinct values)")
        if top_share >= 0.8:
            raise RecipeError(f"{s['id']}: one value fills {top_share:.1%} of the series")
        if s["sample_count"] != t["samples"] or s["total_size_bytes"] != t["bytes"]:
            raise RecipeError(f"{s['id']}: manifest sample_count/total_size_bytes {s['sample_count']}/"
                              f"{s['total_size_bytes']} != realized {t['samples']}/{t['bytes']}")
        print(f"verify series {s['id']}: samples={t['samples']} values={t['values']} bytes={t['bytes']} "
              f"median_values={median} distinct={len(t['hist'])} top_value_share={top_share:.4f} "
              f"zero_fraction={t['zeros'] / t['values']:.4f}")
    print(f"verify summary: series={len(series)} samples={len(index)} bytes={sum(t['bytes'] for t in totals.values())}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-meta")
    p.add_argument("--tail", required=True)
    p = sub.add_parser("footer-row")
    p.add_argument("--part", required=True)
    p.add_argument("--size", required=True, type=int)
    p.add_argument("--etag", required=True)
    p.add_argument("--tail", required=True)
    p.add_argument("--pop-chunk", required=True)
    p = sub.add_parser("check-footer")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--part", required=True)
    p.add_argument("--tail", required=True)
    p = sub.add_parser("check-span")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--part", required=True)
    p.add_argument("--tail", required=True)
    p.add_argument("--span", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--recipe-dir", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    cmds = {"footer-meta": cmd_footer_meta, "footer-row": cmd_footer_row, "check-footer": cmd_check_footer,
            "check-span": cmd_check_span, "build": cmd_build, "verify": cmd_verify}
    try:
        cmds[args.cmd](args)
    except (RecipeError, otpq.ParquetError, otpq.ThriftError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
