#!/usr/bin/env python3
"""MaxQuant proteinGroups.txt 'Intensity <experiment>' extraction (stdlib only).

Subcommands
  selftest                          synthetic-input parser self-test
  search-candidates OUT PAGES...    filter PRIDE v3 search pages to candidates
  meta-check ACC PROJECT FILES...   license/instrument/file gate for one project
  head-check FILE                   header + first-rows gate on a range-probed prefix
  validate FILE...                  full semantic validation of downloaded tables
  build --data-root D --projects T  emit one int64 sample per project + index

Column policy (shared with verify.py, which re-implements it independently):
  * labeled designs are rejected: any 'Reporter intensity*', 'Ratio X/Y*',
    or 'Intensity L|M|H' (optionally followed by ' <exp>') column;
  * primary columns are every '^Intensity .+' column in header order; the lone
    'Intensity' column (sum over experiments) is used only when no
    per-experiment column exists;
  * rows with '+' in 'Reverse', 'Potential contaminant' (or legacy
    'Contaminant') or 'Only identified by site' are dropped;
  * every kept cell must be exact integer text ^[0-9]+$ that fits int64;
    a table with any other kept cell (e.g. MaxQuant 2.x double round-trip
    text '1618199999.9999998') is excluded as a whole, never rounded;
  * output is column-major: run 1's protein-group vector, then run 2's, ...
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "pride_maxquant_proteingroups_run_intensity_i64"
SERIES_ID = "proteingroup_run_intensity_i64"
CC0 = "Creative Commons Public Domain (CC0)"
MAX_FILE_BYTES = 15_000_000
MIN_PROJECTS = 50
PUB_FROM, PUB_TO = "2025-01-01", "2026-12-20"
# Modern quadrupole/ion-routing Orbitrap generations only (no LTQ hybrids,
# no Exactive without quadrupole, no Astral analyzer).
ORBITRAP = {
    "Q Exactive", "Q Exactive Plus", "Q Exactive HF", "Q Exactive HF-X",
    "Orbitrap Exploris 120", "Orbitrap Exploris 240", "Orbitrap Exploris 480",
    "Orbitrap Fusion", "Orbitrap Fusion Lumos", "Orbitrap Fusion ETD",
    "Orbitrap Eclipse", "Orbitrap Ascend",
}
LABELED_QUANT = re.compile(r"tmt|itraq|silac|dimethyl|icpl|isotope label|aqua|reporter", re.I)
LABELED_COL = re.compile(r"^(Reporter intensity|Ratio [A-Za-z]/[A-Za-z]|Intensity [LMH]( |$))")
INT_RE = re.compile(rb"[0-9]+")
INT64_MAX = (1 << 63) - 1


class Reject(Exception):
    pass


class NonInteger(Reject):
    """A kept Intensity cell is not exact integer text: the whole project is
    excluded (never rounded, never partially kept)."""


# ---------------------------------------------------------------- header ---
def analyze_header(cols: list[str]) -> dict:
    cols = [c.strip() for c in cols]
    for need in ("Protein IDs", "Majority protein IDs", "Reverse"):
        if need not in cols:
            raise Reject(f"missing column {need!r} (not a MaxQuant proteinGroups table)")
    lab = [c for c in cols if LABELED_COL.match(c)]
    if lab:
        raise Reject(f"labeled design column {lab[0]!r}")
    if "Potential contaminant" in cols:
        cont = cols.index("Potential contaminant")
    elif "Contaminant" in cols:
        cont = cols.index("Contaminant")
    else:
        raise Reject("missing contaminant column")
    per_exp = [i for i, c in enumerate(cols) if c.startswith("Intensity ") and len(c) > len("Intensity ")]
    if per_exp:
        inten = per_exp
    elif "Intensity" in cols:
        inten = [cols.index("Intensity")]
    else:
        raise Reject("no Intensity column")
    if len(set(cols[i] for i in inten)) != len(inten):
        raise Reject("duplicate Intensity column names")
    flags = [cols.index("Reverse"), cont]
    if "Only identified by site" in cols:
        flags.append(cols.index("Only identified by site"))
    return {"ncols": len(cols), "intensity": inten, "flags": flags,
            "intensity_names": [cols[i] for i in inten]}


def parse_table(data: bytes, truncated: bool = False) -> dict:
    """Parse a proteinGroups.txt byte string; return the column-major int list."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    lines = data.split(b"\n")
    if truncated:
        lines = lines[:-1]  # last line may be cut by the range request
    elif lines and lines[-1] == b"":
        lines = lines[:-1]
    if not lines:
        raise Reject("empty file")
    header = lines[0].rstrip(b"\r").decode("utf-8", "replace").split("\t")
    h = analyze_header(header)
    cols = [[] for _ in h["intensity"]]
    rows = dropped = 0
    for ln, raw in enumerate(lines[1:], start=2):
        f = raw.rstrip(b"\r").split(b"\t")
        if ln == 2 and f[0].startswith(b"#!{"):
            raise Reject("Perseus-annotated table (#! type row)")
        if len(f) != h["ncols"]:
            raise Reject(f"line {ln}: {len(f)} fields, header has {h['ncols']}")
        rows += 1
        if any(f[i].strip() == b"+" for i in h["flags"]):
            dropped += 1
            continue
        for k, i in enumerate(h["intensity"]):
            cell = f[i].strip()
            if not INT_RE.fullmatch(cell):
                raise NonInteger(f"line {ln}: non-integer cell {cell[:30]!r} in {h['intensity_names'][k]!r}")
            v = int(cell)
            if v > INT64_MAX:
                raise NonInteger(f"line {ln}: value exceeds int64")
            cols[k].append(v)
    kept = rows - dropped
    if kept == 0:
        raise Reject("no protein groups left after filtering")
    values = [v for c in cols for v in c]
    return {"header": h, "rows": rows, "dropped": dropped, "kept": kept,
            "runs": len(cols), "values": values}


def check_values(values: list[int]) -> None:
    if len(set(values)) < 2:
        raise Reject("constant intensity block")
    if all(v == 0 for v in values):
        raise Reject("all-zero intensity block")


# ----------------------------------------------------------- discovery ---
def cmd_search_candidates(out: str, pages: list[str]) -> None:
    recs = {}
    for p in pages:
        for r in json.load(open(p, encoding="utf-8")):
            recs[r["accession"]] = r
    n = 0
    with open(out, "w") as fh:
        for acc in sorted(recs):
            r = recs[acc]
            if "proteinGroups.txt" not in (r.get("projectFileNames") or []):
                continue
            pub = str(r.get("publicationDate", ""))[:10]
            if not (PUB_FROM <= pub <= PUB_TO):
                continue
            inst = set(r.get("instruments") or [])
            if not inst or not inst <= ORBITRAP:
                continue
            qm = " ".join(r.get("quantificationMethods") or [])
            if LABELED_QUANT.search(qm):
                continue
            fh.write(f"{acc}\t{pub}\t{';'.join(sorted(inst))}\n")
            n += 1
    print(f"search records={len(recs)} candidates={n}", file=sys.stderr)


def project_gate(acc: str, project: dict, files: list[dict]) -> dict:
    if project.get("accession") != acc:
        raise Reject(f"accession mismatch {project.get('accession')!r}")
    if project.get("license") != CC0:
        raise Reject(f"license {project.get('license')!r}")
    inst = sorted({str(i.get("name", "")) for i in project.get("instruments") or []})
    if not inst or not set(inst) <= ORBITRAP:
        raise Reject(f"instrument {inst}")
    qm = " ".join(str(q.get("name", "")) for q in project.get("quantificationMethods") or [])
    if LABELED_QUANT.search(qm):
        raise Reject(f"labeled quantification {qm!r}")
    hits = [f for f in files if f.get("fileName") == "proteinGroups.txt"]
    if len(hits) != 1:
        raise Reject(f"{len(hits)} files named proteinGroups.txt")
    f = hits[0]
    if f.get("compress"):
        raise Reject("compressed upload")
    size = int(f.get("fileSizeBytes") or 0)
    if not 0 < size <= MAX_FILE_BYTES:
        raise Reject(f"size {size}")
    loc = [l["value"] for l in f.get("publicFileLocations") or [] if str(l.get("value", "")).startswith("ftp://")]
    if len(loc) != 1:
        raise Reject("no ftp location")
    path = loc[0][len("ftp://ftp.pride.ebi.ac.uk/"):]
    if not loc[0].startswith("ftp://ftp.pride.ebi.ac.uk/pride/data/archive/") or not path.endswith(f"/{acc}/proteinGroups.txt"):
        raise Reject(f"unexpected location {loc[0]}")
    return {"size": size, "path": path, "instruments": ";".join(inst)}


def load_files(paths: list[str]) -> list[dict]:
    out = []
    for p in paths:
        out.extend(json.load(open(p, encoding="utf-8")))
    return out


def cmd_meta_check(acc: str, project: str, files: list[str]) -> None:
    try:
        g = project_gate(acc, json.load(open(project, encoding="utf-8")), load_files(files))
    except Reject as e:
        print(f"SKIP\t{acc}\t{e}")
        return
    print(f"OK\t{acc}\t{g['size']}\t{g['path']}\t{g['instruments']}")


def cmd_head_check(path: str) -> None:
    data = Path(path).read_bytes()
    try:
        t = parse_table(data, truncated=True)
        if t["kept"] < 5:
            raise Reject(f"only {t['kept']} probe rows")
        check_values(t["values"])
    except Reject as e:
        print(f"SKIP\t{e}")
        return
    print(f"OK\t{t['runs']}\t{t['rows']}")


# ---------------------------------------------------------- projects.tsv ---
def read_projects(path: str) -> list[dict]:
    out = []
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        acc, size, rel, runs, inst, pub = line.rstrip("\n").split("\t")
        out.append({"acc": acc, "size": int(size), "path": rel, "runs": int(runs),
                    "instruments": inst, "pub": pub})
    accs = [p["acc"] for p in out]
    if accs != sorted(set(accs)):
        raise SystemExit("FATAL: projects.tsv must be unique and sorted by accession")
    return out


def cmd_validate(path: str) -> None:
    """Exit 0 = valid; exit 3 = valid MaxQuant table excluded by the
    exact-integer rule (build skips it); exit 1 = semantically invalid."""
    try:
        t = parse_table(Path(path).read_bytes())
        check_values(t["values"])
    except NonInteger as e:
        print(f"EXCLUDED {path}: {e}")
        raise SystemExit(3)
    except Reject as e:
        print(f"INVALID {path}: {e}")
        raise SystemExit(1)
    print(f"valid {path}: runs={t['runs']} rows={t['rows']} kept={t['kept']} values={len(t['values'])}")


# ---------------------------------------------------------------- build ---
def cmd_build(data_root: str, projects_tsv: str) -> None:
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    projects = read_projects(projects_tsv)
    seen: dict[str, str] = {}
    rows, stats = [], []
    tot_vals = tot_bytes = 0
    for p in projects:
        src = dl / p["acc"] / "proteinGroups.txt"
        data = src.read_bytes()
        if len(data) != p["size"]:
            raise SystemExit(f"FATAL: {src} size {len(data)} != pinned {p['size']}")
        try:
            t = parse_table(data)
            check_values(t["values"])
        except NonInteger as e:
            stats.append({"accession": p["acc"], "status": "excluded_non_integer", "reason": str(e)})
            print(f"exclude {p['acc']}: {e}")
            continue
        except Reject as e:
            raise SystemExit(f"FATAL: {p['acc']}: {e}")
        if t["runs"] != p["runs"]:
            raise SystemExit(f"FATAL: {p['acc']}: {t['runs']} Intensity columns, pinned {p['runs']}")
        vals = t["values"]
        blob = struct.pack(f"<{len(vals)}q", *vals)
        md5 = hashlib.md5(blob).hexdigest()
        if md5 in seen:
            stats.append({"accession": p["acc"], "status": "duplicate_of", "of": seen[md5]})
            print(f"skip {p['acc']}: intensity block identical to {seen[md5]}")
            continue
        seen[md5] = p["acc"]
        out = sdir / f"{p['acc']}.bin"
        out.write_bytes(blob)
        nz = sum(1 for v in vals if v == 0)
        big = sum(1 for v in vals if v >= 1 << 32)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(vals),
            "accession": p["acc"], "instruments": p["instruments"], "publication_date": p["pub"],
            "runs": t["runs"], "protein_groups_kept": t["kept"], "protein_groups_total": t["rows"],
            "min": min(vals), "max": max(vals), "zero_count": nz, "count_ge_2p32": big,
            "sha256": hashlib.sha256(blob).hexdigest(),
            "source_sha256": hashlib.sha256(data).hexdigest(),
        }
        rows.append(row)
        stats.append({"accession": p["acc"], "status": "emitted", "runs": t["runs"],
                      "kept": t["kept"], "dropped": t["dropped"]})
        tot_vals += len(vals)
        tot_bytes += len(blob)
        print(f"{p['acc']}: runs={t['runs']} kept={t['kept']}/{t['rows']} values={len(vals)} "
              f"zeros={nz / len(vals):.3f} max={max(vals)} ge2^32={big}")
    with open(idir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    json.dump(stats, open(fdir / "project_stats.json", "w"), indent=1)
    allz = sum(r["zero_count"] for r in rows)
    allbig = sum(r["count_ge_2p32"] for r in rows)
    if len(rows) < MIN_PROJECTS:
        raise SystemExit(f"FATAL: only {len(rows)} projects emitted (< {MIN_PROJECTS})")
    print(f"excluded_non_integer={sum(s['status'] == 'excluded_non_integer' for s in stats)} "
          f"duplicates={sum(s['status'] == 'duplicate_of' for s in stats)}")
    print(f"samples={len(rows)} values={tot_vals} bytes={tot_bytes} "
          f"zero_frac={allz / tot_vals:.4f} ge2^32={allbig} max={max(r['max'] for r in rows)}")


# ------------------------------------------------------------- selftest ---
def cmd_selftest() -> None:
    hdr = ["Protein IDs", "Majority protein IDs", "Intensity", "Intensity A_1", "Intensity B_2",
           "LFQ intensity A_1", "iBAQ A_1", "Only identified by site", "Reverse", "Potential contaminant"]
    body = [
        ["P1", "P1", "300", "100", "200", "5", "1", "", "", ""],
        ["P2", "P2", "4294967296000", "4294967296000", "0", "1", "1", "", "", ""],
        ["REV_P3", "REV_P3", "9", "4", "5", "1", "1", "", "+", ""],
        ["CON_P4", "CON_P4", "9", "4", "5", "1", "1", "", "", "+"],
        ["P5", "P5", "9", "4", "5", "1", "1", "+", "", ""],
        ["P6", "P6", "7", "0", "7", "1", "1", "", "", ""],
    ]
    data = ("\t".join(hdr) + "\r\n" + "".join("\t".join(r) + "\r\n" for r in body)).encode()
    t = parse_table(data)
    assert t["header"]["intensity_names"] == ["Intensity A_1", "Intensity B_2"], t["header"]
    assert t["values"] == [100, 4294967296000, 0, 200, 0, 7], t["values"]
    assert (t["rows"], t["kept"], t["dropped"]) == (6, 3, 3)
    blob = struct.pack("<6q", *t["values"])
    assert blob[8:16] == (4294967296000).to_bytes(8, "little")
    # lone 'Intensity' column fallback
    h2 = ["Protein IDs", "Majority protein IDs", "Intensity", "Reverse", "Potential contaminant"]
    t2 = parse_table(("\t".join(h2) + "\nA\tA\t12\t\t\nB\tB\t0\t\t\n").encode())
    assert t2["values"] == [12, 0] and t2["runs"] == 1
    # rejections
    for bad_hdr in (h2 + ["Intensity L"], h2 + ["Reporter intensity 1"], h2 + ["Ratio H/L"],
                    h2 + ["Intensity H exp1"]):
        try:
            analyze_header(bad_hdr)
        except Reject:
            continue
        raise AssertionError(f"labeled header not rejected: {bad_hdr[-1]}")
    analyze_header(h2 + ["Intensity L1"])  # experiment named L1 is not SILAC
    for cell in ("1618199999.9999998", "1.5", "1E+10", "", "NaN", "-3", "3.", "99999999999999999999"):
        try:
            parse_table(("\t".join(h2) + f"\nA\tA\t{cell}\t\t\nB\tB\t1\t\t\n").encode())
        except NonInteger:
            continue
        raise AssertionError(f"bad cell accepted: {cell!r}")
    # truncated probe drops the partial last line
    t3 = parse_table(("\t".join(h2) + "\nA\tA\t12\t\t\nB\tB\t5\t\t\nC\tC\t1.").encode(), truncated=True)
    assert t3["values"] == [12, 5]
    print("selftest ok")


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "search-candidates":
        cmd_search_candidates(args[0], args[1:])
    elif cmd == "meta-check":
        cmd_meta_check(args[0], args[1], args[2:])
    elif cmd == "head-check":
        cmd_head_check(args[0])
    elif cmd == "validate":
        cmd_validate(args[0])
    elif cmd == "build":
        kv = dict(zip(args[0::2], args[1::2]))
        cmd_build(kv["--data-root"], kv["--projects"])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
