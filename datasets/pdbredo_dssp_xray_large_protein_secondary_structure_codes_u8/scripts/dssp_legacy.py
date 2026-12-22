#!/usr/bin/env python3
"""Legacy DSSP (NKI 4.x) secondary-structure code extraction.

Subcommands:
  validate <path> <pdb_id>   normalise one fetched payload to gzip and check it
  build                      emit one uint8 sample per selected PDB entry
  verify                     independently re-derive and check the output

Pure standard library. Run with `python3 -I` (payloads are untrusted data).
"""
import argparse
import collections
import gzip
import hashlib
import json
import os
import statistics
import sys

DATASET_ID = "pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8"
SERIES_ID = "dssp_secondary_structure_code_u8"
ALPHABET = frozenset(b"HGIPEBTS ")
RESIDUE_HEADER = b"  #  RESIDUE AA STRUCTURE"
VERSION_TAG = b"Secondary Structure Definition by the program DSSP, NKI version 4."
STRUCTURE_COL = 16  # 0-based byte column of the STRUCTURE (summary SS) letter
BREAK_COL = 13      # 0-based byte column holding '!' on chain-break lines
POPULATION_SHA256 = "42119043ef767a3c96f35758c56c8fc87a6ef90f96c882f1f7cda1e1854eb5ad"
POPULATION_COUNT = 34311
MIN_SAMPLE_VALUES_MEDIAN = 1000
MAX_SKIP_FRACTION = 0.10
MAX_INVALID_FRACTION = 0.01
ROW_STATUSES = ("ok", "skipped_404", "empty", "invalid")


class DsspError(Exception):
    pass


class EmptyEntry(DsspError):
    """Well-formed DSSP file that declares and contains zero residues
    (e.g. CA-only models such as 1c51, where DSSP assigns nothing)."""


def read_text_bytes(path):
    raw = open(path, "rb").read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw


def header_info(lines, pdb_id):
    if not lines or VERSION_TAG not in lines[0]:
        raise DsspError("first line is not a 'DSSP, NKI version 4.' header")
    first = lines[0].decode("latin-1")
    version = first.split("NKI version", 1)[1].split()[0]
    date = first.split("DATE=", 1)[1].split()[0] if "DATE=" in first else ""
    head = [l for l in lines[:8] if l.startswith(b"HEADER")]
    if not head or ("0000" + pdb_id).encode() not in head[0].lower():
        raise DsspError("HEADER line does not name pdb_0000%s" % pdb_id)
    totals = [l for l in lines[:12] if b"TOTAL NUMBER OF RESIDUES" in l]
    if not totals:
        raise DsspError("no TOTAL NUMBER OF RESIDUES line")
    # Fixed-width '%5d%3d%3d%3d%3d': with >= 10,000 residues and >= 100 chains
    # the fields run together (e.g. '11935112' = 11935 residues, 112 chains),
    # so read the fixed columns instead of splitting on whitespace.
    tl = totals[0]
    if not tl[0:5].strip().isdigit() or not tl[5:8].strip().isdigit():
        raise DsspError("unparseable TOTAL NUMBER OF RESIDUES line: %r" % tl[:20])
    declared = int(tl[0:5])
    return version, date, declared


def extract_codes(text, pdb_id):
    """Build-side extraction: fixed byte columns 13 ('!') and 16 (STRUCTURE)."""
    lines = text.split(b"\n")
    version, date, declared = header_info(lines, pdb_id)
    try:
        start = next(i for i, l in enumerate(lines) if l.startswith(RESIDUE_HEADER))
    except StopIteration:
        raise DsspError("no '  #  RESIDUE AA STRUCTURE' table header")
    out = bytearray()
    breaks = 0
    for l in lines[start + 1:]:
        if not l:
            continue
        if len(l) <= STRUCTURE_COL:
            raise DsspError("short residue line")
        if l[BREAK_COL] == 0x21:
            breaks += 1
            continue
        c = l[STRUCTURE_COL]
        if c not in ALPHABET:
            raise DsspError("unexpected STRUCTURE byte %r" % chr(c))
        out.append(c)
    if len(out) != declared:
        raise DsspError("residue lines %d != declared total %d (truncated?)" % (len(out), declared))
    if not out:
        raise EmptyEntry("declares and contains 0 residues")
    return bytes(out), version, date, breaks


def cmd_validate(args):
    """Normalise a freshly fetched payload to gzip in place and validate it."""
    path = args.path
    raw = open(path, "rb").read()
    text = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    empty = False
    try:
        codes, version, date, breaks = extract_codes(text, args.pdb_id)
    except EmptyEntry as e:
        empty = True
    except (DsspError, ValueError, IndexError, OSError, EOFError) as e:
        print("invalid %s: %s" % (args.pdb_id, e), file=sys.stderr)
        return 1
    if raw[:2] != b"\x1f\x8b":
        tmp = path + ".gztmp"
        with gzip.GzipFile(tmp, "wb", mtime=0) as fh:
            fh.write(text)
        os.replace(tmp, path)
    if empty:
        print("empty %s: well-formed DSSP 4.x file with 0 residues" % args.pdb_id)
        return 3
    print("valid %s residues=%d breaks=%d version=%s date=%s" % (args.pdb_id, len(codes), breaks, version, date))
    return 0


def paths(args):
    root = os.path.join(args.repo_root, args.data_dir)
    return {
        "root": root,
        "dl": os.path.join(root, "downloads", DATASET_ID),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def load_selection(args, p):
    """Read download.sh's selection.tsv and check it against the pinned population."""
    pop_raw = open(args.population, "rb").read()
    if hashlib.sha256(pop_raw).hexdigest() != POPULATION_SHA256:
        raise SystemExit("population_ids.txt sha256 mismatch")
    population = pop_raw.decode().split()
    if len(population) != POPULATION_COUNT or population != sorted(population):
        raise SystemExit("population list malformed")
    sel_path = os.path.join(p["dl"], "selection.tsv")
    stride = None
    rows = []
    for line in open(sel_path):
        line = line.rstrip("\n")
        if line.startswith("# stride="):
            stride = int(line.split("=", 1)[1].split()[0])
            continue
        if not line or line.startswith("#") or line.startswith("pdb_id\t"):
            continue
        pdb_id, status = line.split("\t")[:2]
        rows.append((pdb_id, status))
    if stride not in (4, 8):
        raise SystemExit("selection stride must be 4 (or the documented fallback 8), got %r" % stride)
    expected = population[0::stride]
    if [r[0] for r in rows] != expected:
        raise SystemExit("selection.tsv does not equal population[0::%d]" % stride)
    bad = [r for r in rows if r[1] not in ROW_STATUSES]
    if bad:
        raise SystemExit("selection.tsv has unfinished rows, e.g. %r; re-run download.sh" % (bad[0],))
    skipped = sum(1 for r in rows if r[1] == "skipped_404")
    if skipped > MAX_SKIP_FRACTION * len(rows):
        raise SystemExit("too many legacy 404 skips: %d of %d" % (skipped, len(rows)))
    invalid = sum(1 for r in rows if r[1] == "invalid")
    if invalid > MAX_INVALID_FRACTION * len(rows):
        raise SystemExit("too many persistently invalid payloads: %d of %d" % (invalid, len(rows)))
    return stride, rows


def is_degenerate(codes):
    """All-blank or single-symbol streams: no H-bond-derived assignment (e.g. CA-only traces)."""
    return len(set(codes)) < 2


def cmd_build(args):
    p = paths(args)
    stride, rows = load_selection(args, p)
    os.makedirs(p["samples"], exist_ok=True)
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    for name in os.listdir(p["samples"]):
        if name.endswith(".u8"):
            os.remove(os.path.join(p["samples"], name))
    index_rows = []
    counts = collections.Counter()
    versions = collections.Counter()
    excluded = []
    sizes = []
    breaks_total = 0
    for pdb_id, status in rows:
        if status != "ok":
            continue
        src = os.path.join(p["dl"], "legacy", pdb_id + ".dssp.gz")
        text = read_text_bytes(src)
        codes, version, date, breaks = extract_codes(text, pdb_id)
        versions["%s %s" % (version, date[:7])] += 1
        if is_degenerate(codes):
            excluded.append({"pdb_id": pdb_id, "residues": len(codes), "symbols": sorted(set(chr(c) for c in codes))})
            continue
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, pdb_id + ".u8")
        with open(os.path.join(p["root"], rel), "wb") as fh:
            fh.write(codes)
        counts.update(codes)
        sizes.append(len(codes))
        breaks_total += breaks
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(codes),
            "value_count": len(codes),
            "pdb_id": pdb_id,
            "dssp_version": version,
            "dssp_date": date,
            "min": min(codes),
            "max": max(codes),
            "sha256": hashlib.sha256(codes).hexdigest(),
        })
    if not index_rows:
        raise SystemExit("no samples built")
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes_sorted = sorted(sizes)
    stats = {
        "stride": stride,
        "selected": len(rows),
        "skipped_404": sum(1 for r in rows if r[1] == "skipped_404"),
        "empty_zero_residue": [r[0] for r in rows if r[1] == "empty"],
        "invalid_payload": [r[0] for r in rows if r[1] == "invalid"],
        "excluded_degenerate": excluded,
        "sample_count": len(index_rows),
        "total_values": sum(sizes),
        "median_values": statistics.median(sizes),
        "p10_values": sizes_sorted[len(sizes) // 10],
        "p90_values": sizes_sorted[(9 * len(sizes)) // 10],
        "min_values": sizes_sorted[0],
        "max_values": sizes_sorted[-1],
        "below_1000": sum(1 for s in sizes if s < 1000),
        "chain_break_lines_dropped": breaks_total,
        "symbol_counts": {chr(k): v for k, v in counts.most_common()},
        "dssp_versions": dict(versions),
    }
    with open(os.path.join(p["filtered"], "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    if stats["median_values"] < MIN_SAMPLE_VALUES_MEDIAN:
        raise SystemExit("median sample %s below floor" % stats["median_values"])
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_degenerate"}, sort_keys=True))
    print("excluded_degenerate=%d empty_zero_residue=%d invalid_payload=%d" % (
        len(excluded), len(stats["empty_zero_residue"]), len(stats["invalid_payload"])))
    return 0


def verify_extract(text, pdb_id):
    """Verify-side extraction: locate the STRUCTURE column from the table header
    instead of a fixed offset, and detect chain breaks by the '!' token."""
    lines = text.splitlines()
    hdr_idx = [i for i, l in enumerate(lines) if l.lstrip().startswith(b"#  RESIDUE")]
    if len(hdr_idx) != 1:
        raise SystemExit("%s: expected one residue table header" % pdb_id)
    hdr = lines[hdr_idx[0]]
    col = hdr.index(b"STRUCTURE")
    aa_col = hdr.index(b"AA")  # amino-acid letter ('!' on break lines) sits under the first 'A' of 'AA'
    out = []
    for l in lines[hdr_idx[0] + 1:]:
        if not l.strip():
            continue
        if l[aa_col:aa_col + 1] == b"!":
            continue
        out.append(l[col])
    first = lines[0].decode("latin-1")
    if "NKI version 4." not in first:
        raise SystemExit("%s: not a DSSP 4.x legacy file" % pdb_id)
    return bytes(out)


def cmd_verify(args):
    p = paths(args)
    stride, rows = load_selection(args, p)
    index_path = os.path.join(p["index"], "samples.jsonl")
    index = [json.loads(l) for l in open(index_path)]
    by_id = {r["pdb_id"]: r for r in index}
    if len(by_id) != len(index):
        raise SystemExit("duplicate pdb_id in index")
    on_disk = sorted(n for n in os.listdir(p["samples"]) if n.endswith(".u8"))
    if on_disk != sorted(r["pdb_id"] + ".u8" for r in index):
        raise SystemExit("sample directory does not match index")
    ok_ids = [r[0] for r in rows if r[1] == "ok"]
    for pdb_id in (r[0] for r in rows if r[1] in ("empty", "invalid", "skipped_404")):
        if pdb_id in by_id:
            raise SystemExit("%s: non-ok selection row was emitted" % pdb_id)
    empties = [r[0] for r in rows if r[1] == "empty"]
    for pdb_id in empties:
        text = read_text_bytes(os.path.join(p["dl"], "legacy", pdb_id + ".dssp.gz"))
        if verify_extract(text, pdb_id):
            raise SystemExit("%s: marked empty but has residue lines" % pdb_id)
    degenerate = 0
    sizes = []
    counts = collections.Counter()
    hashes = collections.Counter()
    for pdb_id in ok_ids:
        text = read_text_bytes(os.path.join(p["dl"], "legacy", pdb_id + ".dssp.gz"))
        expect = verify_extract(text, pdb_id)
        if len(set(expect)) < 2:
            degenerate += 1
            if pdb_id in by_id:
                raise SystemExit("%s: degenerate stream was emitted" % pdb_id)
            continue
        r = by_id.get(pdb_id)
        if r is None:
            raise SystemExit("%s: missing from index" % pdb_id)
        got = open(os.path.join(p["root"], r["sample_path"]), "rb").read()
        if got != expect:
            raise SystemExit("%s: sample differs from independent re-derivation" % pdb_id)
        if not set(got) <= ALPHABET:
            raise SystemExit("%s: byte outside alphabet" % pdb_id)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", len(got)), ("value_count", len(got)),
                     ("min", min(got)), ("max", max(got)),
                     ("sha256", hashlib.sha256(got).hexdigest())):
            if r.get(k) != v:
                raise SystemExit("%s: index field %s=%r expected %r" % (pdb_id, k, r.get(k), v))
        sizes.append(len(got))
        counts.update(got)
        hashes[r["sha256"]] += 1
    if len(sizes) != len(index):
        raise SystemExit("index has rows not backed by selection")
    total = sum(sizes)
    median = statistics.median(sizes)
    if total < 10000 or median < MIN_SAMPLE_VALUES_MEDIAN:
        raise SystemExit("floor not met: total=%d median=%s" % (total, median))
    if len(counts) < 8:
        raise SystemExit("pooled alphabet collapsed: %r" % counts)
    top_share = max(counts.values()) / total
    if top_share >= 0.8:
        raise SystemExit("one symbol dominates %.3f" % top_share)
    dup = sum(v - 1 for v in hashes.values() if v > 1)
    if dup > 0.05 * len(sizes):
        raise SystemExit("too many byte-identical samples: %d" % dup)
    manifest = open(args.manifest).read()
    for key, val in (("sample_count", len(sizes)), ("total_size_bytes", total)):
        if ("%s = %d" % (key, val)) not in manifest:
            raise SystemExit("manifest %s does not equal realized %d" % (key, val))
    print(json.dumps({"stride": stride, "samples": len(sizes), "total_values": total, "median": median,
                      "min": min(sizes), "max": max(sizes), "degenerate_excluded": degenerate,
                      "empty_zero_residue": len(empties),
                      "invalid_payload": sum(1 for r in rows if r[1] == "invalid"),
                      "duplicate_samples": dup, "top_symbol_share": round(top_share, 4),
                      "symbols": {chr(k): v for k, v in counts.most_common()}}, sort_keys=True))
    print("verify ok")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("pdb_id")
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--population", required=True)
        s.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
