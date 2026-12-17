#!/usr/bin/env python3
"""Helper for exomol_trans_einstein_a_f32 (pure standard library, no network).

Subcommands
  select    apply the transition-count rule to the candidate .def.json files
  sources   combine selection, dataset-page links and HEAD results into sources.tsv
  validate  semantic validation of the downloaded .trans.bz2 / .def.json files
  build     classify every dataset and emit one float32 Einstein-A sample per kept one

All network I/O happens in the shell scripts with curl; this file only parses
local files.
"""
from __future__ import annotations

import argparse
import array
import bz2
import csv
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

DATASET_ID = "exomol_trans_einstein_a_f32"
SERIES_ID = "exomol_einstein_a_s1_f32"

# Selection rule applied on top of the 77 datasets selected by the accepted
# exomol_state_energy_levels_f64 recipe (one dataset per molecule, master order).
TRANS_MIN = 10_000
TRANS_MAX = 5_000_000

# Einstein-A token as written by the ExoMol Fortran format ES10.4 / C %10.4e:
# one non-zero leading digit, a point, exactly four decimals, an exponent with
# a sign and exactly two digits (lower- or upper-case 'e').
TOKEN_RE = re.compile(rb"[1-9]\.[0-9]{4}[eE][+-][0-9]{2}")
ID_RE = re.compile(rb"[0-9]+")

F32_MIN_NORMAL = 1.1754943508222875e-38
F32_MAX = 3.4028234663852886e38

# Effective-lattice rule (same mixture model as the states recipe). On a
# uniform 5-significant-digit lattice the share of tokens whose four-digit
# fraction ends in at least k zeros is p_k = 10**-k. With c_k such tokens out
# of n the implied coarse-token share is q_k = (c_k/n - p_k) / (1 - p_k). A
# dataset is on the 5-digit lattice when, for k = 1, 2, 3,
#     q_k <= LATTICE_Q_MAX + LATTICE_Z * sqrt(p_k (1 - p_k) / n) / (1 - p_k).
LATTICE_P = {1: 0.1, 2: 0.01, 3: 0.001}
LATTICE_Q_MAX = 0.02
LATTICE_Z = 5.0

REASON_ORDER = ["trans_file_count", "trans_count", "row_format", "zero_value",
                "token_format", "f32_range", "lattice"]

SOURCES_FIELDS = [
    "sample_order", "formula", "iso_slug", "dataset", "dataset_version",
    "n_transitions", "n_transition_files", "page_trans_links", "doi", "citation_note",
    "trans_url", "trans_bytes", "trans_last_modified", "trans_sha256",
    "defjson_url", "defjson_bytes", "defjson_sha256", "expected_status",
]


def log(msg: str) -> None:
    print(f"[{_dt.datetime.now().isoformat(timespec='seconds')}] {msg}", flush=True)


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(path: Path, fields: list[str], rows: list[dict]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_line_batches(path: Path, chunk_size: int = 1 << 22):
    """Stream-decompress a (possibly multi-stream) .bz2 file; yield lists of lines.

    Lines are split on b'\\n'; a trailing b'\\r' is left for split() to drop.
    The final unterminated line, if any, is yielded too.
    """
    dec = bz2.BZ2Decompressor()
    in_stream = False
    leftover = b""
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            while chunk:
                out = dec.decompress(chunk)
                in_stream = True
                if dec.eof:
                    chunk = dec.unused_data
                    dec = bz2.BZ2Decompressor()
                    in_stream = False
                else:
                    chunk = b""
                if out:
                    data = leftover + out
                    lines = data.split(b"\n")
                    leftover = lines.pop()
                    if lines:
                        yield lines
    if in_stream:
        die(f"{path.name}: truncated bz2 stream")
    if leftover.strip():
        yield [leftover]


def defjson_info(path: Path) -> dict:
    d = json.loads(path.read_text())
    ds = d["dataset"]
    tr = ds["transitions"]
    return {
        "dataset_version": str(ds["version"]),
        "n_transitions": int(tr["number_of_transitions"]),
        "n_transition_files": int(tr["number_of_transition_files"]),
        "doi": (ds.get("doi") or ""),
        "iso_slug": d["isotopologue"]["iso_slug"],
        "name": ds["name"],
    }


# ------------------------------------------------------------------ discover

def cmd_select(args: argparse.Namespace) -> None:
    cands = read_tsv(Path(args.candidates))
    out = []
    for r in cands:
        fn = r["defjson_url"].rsplit("/", 1)[1]
        info = defjson_info(Path(args.defjson) / fn)
        if info["iso_slug"] != r["iso_slug"] or info["name"] != r["dataset"]:
            die(f"{fn}: .def.json identity mismatch")
        if info["n_transition_files"] == 1 and TRANS_MIN <= info["n_transitions"] <= TRANS_MAX:
            mol_dir = r["defjson_url"].split("/db/", 1)[1].split("/", 1)[0]
            out.append({**r, "mol_dir": mol_dir, **{k: info[k] for k in ("dataset_version", "n_transitions", "n_transition_files", "doi")}})
    write_tsv(Path(args.out), ["sample_order", "formula", "iso_slug", "dataset", "mol_dir", "dataset_version",
                               "n_transitions", "n_transition_files", "doi", "citation_note", "defjson_url"], out)
    log(f"select: {len(out)} of {len(cands)} datasets have 1 declared transition file and {TRANS_MIN}..{TRANS_MAX} transitions; total {sum(int(o['n_transitions']) for o in out)}")


def parse_head(path: Path) -> tuple[int, str, str]:
    status, size, lm = "", -1, ""
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("HTTP/"):
            status = line.split(" ", 2)[1] if " " in line else ""
            if status != "200":
                continue
        low = line.lower()
        if low.startswith("content-length:"):
            size = int(line.split(":", 1)[1].strip())
        elif low.startswith("last-modified:"):
            lm = line.split(":", 1)[1].strip()
    return size, lm, status


def cmd_sources(args: argparse.Namespace) -> None:
    sel = read_tsv(Path(args.selected))
    rows = []
    for r in sel:
        key = f"{r['iso_slug']}__{r['dataset']}"
        page = (Path(args.pages) / f"{key}.html").read_text(errors="replace")
        links = sorted(set(re.findall(r'href="(/db/[^"]+\.trans\.bz2)"', page)))
        fn = r["defjson_url"].rsplit("/", 1)[1]
        djp = Path(args.defjson) / fn
        row = {k: r[k] for k in ("sample_order", "formula", "iso_slug", "dataset", "dataset_version",
                                 "n_transitions", "n_transition_files", "doi", "citation_note", "defjson_url")}
        row.update(defjson_bytes=djp.stat().st_size, defjson_sha256=sha256_file(djp),
                   page_trans_links=len(links), trans_sha256="")
        if len(links) == 1:
            row["trans_url"] = "https://www.exomol.com" + links[0]
            size, lm, status = parse_head(Path(args.heads) / f"{key}.head")
            if size <= 0:
                die(f"{key}: HEAD gave no Content-Length (status {status})")
            row.update(trans_bytes=size, trans_last_modified=lm, expected_status="pending")
        else:
            row.update(trans_url="", trans_bytes=0, trans_last_modified="",
                       expected_status="exclude:trans_file_count")
        rows.append(row)
    write_tsv(Path(args.out), SOURCES_FIELDS, rows)
    dl = [r for r in rows if r["trans_url"]]
    log(f"sources: {len(rows)} rows, {len(dl)} single-file datasets to download, trans bytes {sum(int(r['trans_bytes']) for r in dl)}")


# ------------------------------------------------------------------ scanning

def scan_trans(path: Path, want_values: bool):
    """Scan one .trans.bz2. Returns (stats, float32 array or None)."""
    n = 0
    bad_rows = 0
    bad_tokens = 0
    zeros = 0
    out_of_range = 0
    tz = {1: 0, 2: 0, 3: 0}
    lower_e = 0
    nfields = {}
    first_bad = ""
    vals = array.array("f") if want_values else None
    append = vals.append if want_values else None
    match = TOKEN_RE.fullmatch
    idmatch = ID_RE.fullmatch
    vmin, vmax = math.inf, -math.inf
    for lines in iter_line_batches(path):
        for line in lines:
            p = line.split()
            if not p:
                continue  # blank lines are not records
            n += 1
            k = len(p)
            nfields[k] = nfields.get(k, 0) + 1
            if (k != 3 and k != 4) or not idmatch(p[0]) or not idmatch(p[1]):
                bad_rows += 1
                if not first_bad:
                    first_bad = line[:80].decode(errors="replace")
                continue
            t = p[2]
            if not match(t):
                try:
                    v = float(t)
                except ValueError:
                    v = math.nan
                if v == 0.0:
                    zeros += 1
                else:
                    bad_tokens += 1
                if not first_bad:
                    first_bad = t.decode(errors="replace")
                continue
            if t[6] == 101:  # b'e'
                lower_e += 1
            frac = t[2:6]
            if frac[3] == 48:
                tz[1] += 1
                if frac[2] == 48:
                    tz[2] += 1
                    if frac[1] == 48:
                        tz[3] += 1
            v = float(t)
            if v < F32_MIN_NORMAL or v > F32_MAX:
                out_of_range += 1
                continue
            if v < vmin:
                vmin = v
            if v > vmax:
                vmax = v
            if want_values:
                append(v)
    stats = {"n": n, "bad_rows": bad_rows, "bad_tokens": bad_tokens, "zeros": zeros,
             "out_of_range": out_of_range, "c1": tz[1], "c2": tz[2], "c3": tz[3],
             "lower_e": lower_e, "nfields": nfields, "first_bad": first_bad,
             "min": vmin, "max": vmax}
    return stats, vals


def lattice_check(n: int, counts: dict[int, int]) -> tuple[bool, dict]:
    detail = {}
    ok = True
    for k, p in LATTICE_P.items():
        q_hat = (counts[k] / n - p) / (1.0 - p) if n else 1.0
        limit = LATTICE_Q_MAX + LATTICE_Z * math.sqrt(p * (1.0 - p) / max(n, 1)) / (1.0 - p)
        detail[f"q{k}"] = round(q_hat, 6)
        detail[f"q{k}_limit"] = round(limit, 6)
        if q_hat > limit:
            ok = False
    return ok, detail


def classify(stats: dict, n_def: int) -> tuple[str, dict]:
    reasons = []
    if stats["n"] != n_def:
        reasons.append("trans_count")
    if stats["bad_rows"]:
        reasons.append("row_format")
    if stats["zeros"]:
        reasons.append("zero_value")
    if stats["bad_tokens"]:
        reasons.append("token_format")
    if stats["out_of_range"]:
        reasons.append("f32_range")
    n_tok = stats["n"] - stats["bad_rows"] - stats["zeros"] - stats["bad_tokens"]
    ok, detail = lattice_check(n_tok, {1: stats["c1"], 2: stats["c2"], 3: stats["c3"]})
    if not ok:
        reasons.append("lattice")
    ordered = [r for r in REASON_ORDER if r in reasons]
    return ("keep" if not ordered else "exclude:" + "+".join(ordered)), detail


# ------------------------------------------------------------------ plan

def cmd_plan(args: argparse.Namespace) -> None:
    """Print a download plan with no empty fields (bash `read` collapses tabs).

    kind<TAB>url<TAB>filename<TAB>bytes<TAB>sha256  (sha256 '-' when not pinned)
    """
    for r in read_tsv(Path(args.recipe) / "sources.tsv"):
        print("\t".join(["defjson", r["defjson_url"], r["defjson_url"].rsplit("/", 1)[1],
                         r["defjson_bytes"], r["defjson_sha256"]]))
        if r["trans_url"]:
            print("\t".join(["trans", r["trans_url"], r["trans_url"].rsplit("/", 1)[1],
                             r["trans_bytes"], r["trans_sha256"] or "-"]))
        else:
            print("\t".join(["skip", r["defjson_url"], f"{r['iso_slug']}__{r['dataset']}", "0", r["expected_status"]]))


# ------------------------------------------------------------------ validate

def cmd_validate(args: argparse.Namespace) -> None:
    recipe = Path(args.recipe)
    dl = Path(args.downloads)
    rows = read_tsv(recipe / "sources.tsv")
    realized = []
    total = 0
    for r in rows:
        key = f"{r['iso_slug']}__{r['dataset']}"
        djp = dl / "defjson" / r["defjson_url"].rsplit("/", 1)[1]
        if djp.stat().st_size != int(r["defjson_bytes"]) or sha256_file(djp) != r["defjson_sha256"]:
            die(f"{djp.name}: size/SHA-256 differs from sources.tsv pin")
        info = defjson_info(djp)
        if (info["iso_slug"], info["name"], info["dataset_version"], info["n_transitions"]) != \
                (r["iso_slug"], r["dataset"], r["dataset_version"], int(r["n_transitions"])):
            die(f"{djp.name}: identity/version/transition count differs from sources.tsv")
        if not r["trans_url"]:
            continue
        tp = dl / "trans" / r["trans_url"].rsplit("/", 1)[1]
        size = tp.stat().st_size
        if size != int(r["trans_bytes"]):
            die(f"{tp.name}: size {size} != pinned {r['trans_bytes']}")
        with open(tp, "rb") as fh:
            if fh.read(3) != b"BZh":
                die(f"{tp.name}: not a bzip2 file")
        digest = sha256_file(tp)
        if r["trans_sha256"] and digest != r["trans_sha256"]:
            die(f"{tp.name}: SHA-256 {digest} != pinned {r['trans_sha256']}")
        # Full decode: the stream must be complete bz2 and its first record
        # must look like an ExoMol transition record (two integer IDs, A, [nu]).
        lines = 0
        first = None
        for batch in iter_line_batches(tp):
            for line in batch:
                if not line.strip():
                    continue
                if first is None:
                    first = line.split()
                lines += 1
        if first is None or len(first) not in (3, 4) or not ID_RE.fullmatch(first[0]) \
                or not ID_RE.fullmatch(first[1]):
            die(f"{tp.name}: first record is not an ExoMol transition record: {first!r}")
        float(first[2])
        log(f"valid {tp.name} bytes={size} records={lines} def_transitions={r['n_transitions']} sha256={digest}")
        realized.append({"key": key, "file": tp.name, "bytes": size, "sha256": digest,
                         "records": lines, "def_transitions": r["n_transitions"]})
        total += size
    write_tsv(Path(args.out), ["key", "file", "bytes", "sha256", "records", "def_transitions"], realized)
    log(f"validate: {len(realized)} .trans.bz2 files valid; total_bytes={total}")


# ------------------------------------------------------------------ build

def fmt_float(x: float) -> str:
    return repr(float(x))


def cmd_build(args: argparse.Namespace) -> None:
    recipe = Path(args.recipe)
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.f32"):
        old.unlink()
    if sys.byteorder != "little":
        die("build expects a little-endian host (array('f') is written natively)")
    rows = read_tsv(recipe / "sources.tsv")
    class_rows = []
    index_rows = []
    mismatches = []
    for r in rows:
        key = f"{r['iso_slug']}__{r['dataset']}"
        n_def = int(r["n_transitions"])
        crow = {"sample_order": r["sample_order"], "formula": r["formula"], "iso_slug": r["iso_slug"],
                "dataset": r["dataset"], "n_def": n_def, "expected_status": r["expected_status"]}
        if not r["trans_url"]:
            status = "exclude:trans_file_count"
            crow.update(status=status, note=f"dataset page lists {r['page_trans_links']} .trans.bz2 files; .def.json declares {r['n_transition_files']}")
        else:
            tp = dl / "trans" / r["trans_url"].rsplit("/", 1)[1]
            if not tp.is_file() or tp.stat().st_size != int(r["trans_bytes"]):
                die(f"missing or wrong-size local file {tp}; run download.sh")
            stats, vals = scan_trans(tp, want_values=True)
            status, detail = classify(stats, n_def)
            crow.update(status=status, n=stats["n"], bad_rows=stats["bad_rows"], zeros=stats["zeros"],
                        bad_tokens=stats["bad_tokens"], out_of_range=stats["out_of_range"],
                        lower_e=stats["lower_e"], **detail,
                        nfields=",".join(f"{k}:{v}" for k, v in sorted(stats["nfields"].items())),
                        first_bad=stats["first_bad"],
                        min=fmt_float(stats["min"]) if stats["min"] != math.inf else "",
                        max=fmt_float(stats["max"]) if stats["max"] != -math.inf else "")
            log(f"{key}: n={stats['n']} def={n_def} status={status} zeros={stats['zeros']} bad_tokens={stats['bad_tokens']} "
                f"bad_rows={stats['bad_rows']} out_of_range={stats['out_of_range']} q1={detail['q1']} q2={detail['q2']} q3={detail['q3']}")
            if status == "keep":
                if len(vals) != n_def:
                    die(f"{key}: kept dataset has {len(vals)} values, expected {n_def}")
                raw = vals.tobytes()
                name = f"{int(r['sample_order']):03d}_{key}.f32"
                out = sample_dir / name
                tmp = out.with_suffix(".f32.tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, out)
                # min/max from the stored float32 values
                smin, smax = min(vals), max(vals)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(out.relative_to(root)),
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "float_format": "ieee754",
                    "sample_size_bytes": len(raw),
                    "value_count": len(vals),
                    "min": smin,
                    "max": smax,
                    "unit": "s^-1",
                    "formula": r["formula"],
                    "iso_slug": r["iso_slug"],
                    "exomol_dataset": r["dataset"],
                    "dataset_version": r["dataset_version"],
                    "doi": r["doi"],
                    "citation_note": r["citation_note"],
                    "source_url": r["trans_url"],
                    "source_bytes": int(r["trans_bytes"]),
                    "source_sha256": sha256_file(tp),
                    "license": "CC-BY-SA-4.0",
                })
        exp = r["expected_status"]
        if exp != "pending" and exp != status:
            mismatches.append(f"{key}: realized {status} != pinned {exp}")
        class_rows.append(crow)
    fields = ["sample_order", "formula", "iso_slug", "dataset", "n_def", "n", "status", "expected_status",
              "bad_rows", "zeros", "bad_tokens", "out_of_range", "lower_e", "q1", "q1_limit", "q2", "q2_limit",
              "q3", "q3_limit", "nfields", "min", "max", "first_bad", "note"]
    write_tsv(filt_dir / "dataset_classification.tsv", fields, class_rows)
    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    pending = sum(1 for r in rows if r["expected_status"] == "pending")
    total_vals = sum(r["value_count"] for r in index_rows)
    log(f"build: kept={len(index_rows)} of {len(rows)} values={total_vals} bytes={4 * total_vals} pending_pins={pending}")
    if not index_rows:
        die("no dataset kept")
    if mismatches:
        for m in mismatches:
            print("MISMATCH " + m, file=sys.stderr)
        die(f"{len(mismatches)} realized statuses differ from sources.tsv expected_status")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--candidates", required=True)
    p.add_argument("--defjson", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("sources")
    p.add_argument("--selected", required=True)
    p.add_argument("--pages", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--defjson", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--recipe", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--recipe", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("build")
    p.add_argument("--recipe", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"select": cmd_select, "sources": cmd_sources, "plan": cmd_plan, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
