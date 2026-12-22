#!/usr/bin/env python3
"""PubChem BioAssay NCGC qHTS per-concentration percent activity -> float64.

Pure standard library. No network I/O: download.sh fetches every byte with
curl, this helper only parses what curl fetched.

Subcommands
  check-license   --readme F
  check-metadata  --summary F --descr F [--descr F ...] --aids-tsv F
  zip-locate      --tail F --total N --zip-name Z --aids-tsv F --out F
  local-offset    --hdr F --name NAME            print data offset of a local header
  inflate         --zipdata F --method M --crc HEX --size N --out F
  validate        --gz F --aid A --out F         full semantic check of one member
  build           ...                            emit samples + index
  verify          ...                            independent re-derivation and checks

Member format (PubChem BioAssay CSV/Data, <range>/<AID>.csv.gz):
  row 0      header: PUBCHEM_RESULT_TAG, PUBCHEM_SID, ..., result names
  RESULT_*   optional descriptor rows (RESULT_TYPE, RESULT_DESCR, RESULT_UNIT,
             RESULT_IS_ACTIVE_CONCENTRATION, RESULT_ATTR_CONC_MICROMOL, ...)
  data rows  PUBCHEM_RESULT_TAG is a positive integer
Kept columns: every header cell that matches exactly 'Activity at <conc> uM'.
Kept cells: every non-empty kept cell of every data row, in published row
order then column (increasing concentration) order. Blank cells are skipped
(the compound was not tested at that concentration of the union ladder).
"""
from __future__ import annotations

import argparse
import array
import csv
import gzip
import hashlib
import io
import json
import math
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "pubchem_ncgc_qhts_concentration_response_activity_f64"
SERIES_ID = "qhts_percent_activity_f64"

ACT_RE = re.compile(r"^Activity at (\d+(?:\.\d+)?) uM$")
TOKEN_RE = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
RESULT_TAGS = {
    "RESULT_TYPE", "RESULT_DESCR", "RESULT_UNIT", "RESULT_IS_ACTIVE_CONCENTRATION",
    "RESULT_IS_ACTIVE_CONCENTRATION_QUALIFIER", "RESULT_ATTR_CONC_MICROMOL",
}

# Semantic thresholds (identical in download validation, build and verify).
MIN_ACTIVITY_COLUMNS = 6
MIN_DATA_ROWS = 300_000
MIN_VALUES_PER_ROW = 3.0
MIN_FRAC_4DEC_1_10 = 0.80      # share of tokens with 1<=|x|<10 written with 4 decimals
MAX_OFF_LATTICE_FRAC = 0.005   # tokens in e-notation or with >4 decimals
MIN_DISTINCT = 10_000
MAX_EXACT_ZERO_FRAC = 0.05      # exact 0.0 share; above it = depositor one-sided zero censoring
MIN_SID_COUNT = 300_000
REQUIRED_SOURCE = "NCGC"
REQUIRED_PROJECT_CATEGORY = 2  # PubChem project category 'mlpcn' (MLSMR library screens)

csv.field_size_limit(1 << 30)


# --------------------------------------------------------------------------
# pinned AID table
# --------------------------------------------------------------------------
def load_aids(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            rec["aid"] = int(rec["aid"])
            rec["member_crc32"] = int(rec["member_crc32"], 16)
            rec["member_size_bytes"] = int(rec["member_size_bytes"])
            rec["activity_columns"] = int(rec["activity_columns"])
            rec["sid_count_all"] = int(rec["sid_count_all"])
            rows.append(rec)
    aids = [r["aid"] for r in rows]
    if len(set(aids)) != len(aids) or aids != sorted(aids):
        raise SystemExit("aids.tsv: AIDs must be unique and ascending")
    for r in rows:
        lo = ((r["aid"] - 1) // 1000) * 1000 + 1
        if r["range_zip"] != "%07d_%07d.zip" % (lo, lo + 999):
            raise SystemExit(f"aids.tsv: AID {r['aid']} has wrong range zip {r['range_zip']}")
    return rows


def member_name(rec):
    return rec["range_zip"][:-4] + "/" + str(rec["aid"]) + ".csv.gz"


# --------------------------------------------------------------------------
# license / metadata
# --------------------------------------------------------------------------
def cmd_check_license(args):
    text = " ".join(Path(args.readme).read_text(encoding="utf-8", errors="replace").split())
    needle = "NCBI itself places no restrictions on the use or distribution of the data contained therein"
    if needle not in text:
        raise SystemExit("license: PubChem README no longer carries the Fair Use Disclaimer sentence")
    print("license_text_ok=1")


def cmd_check_metadata(args):
    aids = load_aids(args.aids_tsv)
    want = {r["aid"]: r for r in aids}
    summ = json.loads(Path(args.summary).read_text(encoding="utf-8"))
    seen = set()
    for s in summ["AssaySummaries"]["AssaySummary"]:
        aid = int(s["AID"])
        if aid not in want:
            continue
        seen.add(aid)
        if s.get("SourceName") != REQUIRED_SOURCE:
            raise SystemExit(f"metadata: AID {aid} SourceName {s.get('SourceName')!r} != NCGC")
        n = int(s.get("SIDCountAll", 0))
        if n < MIN_SID_COUNT:
            raise SystemExit(f"metadata: AID {aid} SIDCountAll {n} < {MIN_SID_COUNT}")
        if n != want[aid]["sid_count_all"]:
            raise SystemExit(f"metadata: AID {aid} SIDCountAll {n} != pinned {want[aid]['sid_count_all']}")
    if seen != set(want):
        raise SystemExit(f"metadata: summaries missing for {sorted(set(want) - seen)}")
    seen = set()
    for path in args.descr:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        for c in d["PC_AssayContainer"]:
            a = c["assay"]["descr"]
            aid = int(a["aid"]["id"])
            if aid not in want:
                continue
            seen.add(aid)
            if a.get("project_category") != REQUIRED_PROJECT_CATEGORY:
                raise SystemExit(f"metadata: AID {aid} project_category {a.get('project_category')} != 2 (mlpcn)")
            acts = [r for r in a["results"] if "activity at" in r["name"].lower()]
            exact = [r for r in acts if ACT_RE.match(r["name"])]
            if len(exact) != len(acts):
                raise SystemExit(f"metadata: AID {aid} has prefixed/irregular 'Activity at' result names")
            if len(exact) < MIN_ACTIVITY_COLUMNS or len(exact) != want[aid]["activity_columns"]:
                raise SystemExit(f"metadata: AID {aid} has {len(exact)} 'Activity at' results "
                                 f"(pinned {want[aid]['activity_columns']})")
            for r in exact:
                # unit 15 = percent, type 1 = float, tc.dr_id = concentration-response series
                if r.get("unit") != 15 or r.get("type") != 1 or not (r.get("tc") or {}).get("dr_id"):
                    raise SystemExit(f"metadata: AID {aid} column {r['name']!r} is not a float percent "
                                     "concentration-response result")
    if seen != set(want):
        raise SystemExit(f"metadata: descriptions missing for {sorted(set(want) - seen)}")
    print(f"metadata_ok aids={len(want)}")


# --------------------------------------------------------------------------
# zip central directory / members
# --------------------------------------------------------------------------
def parse_central_directory(tail: bytes, total: int):
    i = tail.rfind(b"PK\x05\x06")
    if i < 0 or len(tail) - i < 22:
        raise SystemExit("zip: end-of-central-directory record not found in tail")
    (_sig, disk, cddisk, n_disk, n, cdsize, cdoff, _clen) = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    if disk != 0 or cddisk != 0 or n_disk != n:
        raise SystemExit("zip: multi-disk archives are not supported")
    if n == 0xFFFF or cdoff == 0xFFFFFFFF or cdsize == 0xFFFFFFFF:
        raise SystemExit("zip: zip64 archive; extend the parser")
    base = total - len(tail)
    if cdoff < base:
        # Tell the caller how much tail is needed.
        print(f"NEED_TAIL {total - cdoff + 1024}")
        raise SystemExit(4)
    if cdoff + cdsize != base + i:
        raise SystemExit("zip: central directory does not end at the EOCD record")
    p = cdoff - base
    ents = {}
    for _ in range(n):
        f = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if f[0] != 0x02014B50:
            raise SystemExit("zip: bad central directory entry signature")
        nl, el, cl = f[10], f[11], f[12]
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        ents[name] = dict(flags=f[3], method=f[4], crc=f[7], csize=f[8], usize=f[9], lho=f[16])
        p += 46 + nl + el + cl
    return ents


def cmd_zip_locate(args):
    tail = Path(args.tail).read_bytes()
    ents = parse_central_directory(tail, int(args.total))
    out = []
    for rec in load_aids(args.aids_tsv):
        if rec["range_zip"] != args.zip_name:
            continue
        name = member_name(rec)
        e = ents.get(name)
        if e is None:
            raise SystemExit(f"zip: member {name} not found in {args.zip_name}")
        if e["crc"] != rec["member_crc32"] or e["usize"] != rec["member_size_bytes"]:
            raise SystemExit(
                f"zip: member {name} identity changed: crc32 {e['crc']:08x} size {e['usize']} "
                f"!= pinned {rec['member_crc32']:08x} {rec['member_size_bytes']} "
                "(PubChem re-deposited or regenerated this AID; re-pin aids.tsv)")
        if e["method"] not in (0, 8) or e["flags"] & 0x1:
            raise SystemExit(f"zip: member {name} uses method {e['method']} flags {e['flags']:#x}")
        if e["method"] == 0 and e["csize"] != e["usize"]:
            raise SystemExit(f"zip: stored member {name} has csize != usize")
        out.append(dict(aid=rec["aid"], name=name, lho=e["lho"], csize=e["csize"],
                        usize=e["usize"], crc=e["crc"], method=e["method"]))
    if not out:
        raise SystemExit(f"zip: no pinned AIDs belong to {args.zip_name}")
    with open(args.out, "w", encoding="utf-8") as fh:
        for o in out:
            fh.write(f"{o['aid']}\t{o['name']}\t{o['lho']}\t{o['csize']}\t{o['usize']}\t{o['crc']:08x}\t{o['method']}\n")
    print(f"zip_located zip={args.zip_name} members={len(out)} cd_entries={len(ents)}")


def cmd_local_offset(args):
    h = Path(args.hdr).read_bytes()
    if len(h) < 30:
        raise SystemExit("zip: short local header read")
    f = struct.unpack("<IHHHHHIIIHH", h[:30])
    if f[0] != 0x04034B50:
        raise SystemExit("zip: bad local file header signature (stale offsets?)")
    nl, el = f[9], f[10]
    if len(h) < 30 + nl:
        raise SystemExit("zip: local header read too short for the file name")
    name = h[30:30 + nl].decode("utf-8", errors="replace")
    if name != args.name:
        raise SystemExit(f"zip: local header names {name!r}, expected {args.name!r}")
    print(30 + nl + el)


def cmd_inflate(args):
    method = int(args.method)
    want_crc = int(args.crc, 16)
    want_size = int(args.size)
    out = Path(args.out)
    tmp = out.with_suffix(out.suffix + ".tmp")
    crc = 0
    size = 0
    with open(args.zipdata, "rb") as src, open(tmp, "wb") as dst:
        d = zlib.decompressobj(-15) if method == 8 else None
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            data = d.decompress(chunk) if d else chunk
            crc = zlib.crc32(data, crc)
            size += len(data)
            dst.write(data)
        if d:
            data = d.flush()
            crc = zlib.crc32(data, crc)
            size += len(data)
            dst.write(data)
            if not d.eof:
                raise SystemExit("inflate: deflate stream truncated")
            if d.unused_data.strip(b"\x00"):
                raise SystemExit("inflate: trailing bytes after the deflate stream")
    if crc != want_crc or size != want_size:
        tmp.unlink()
        raise SystemExit(f"inflate: crc32 {crc:08x} size {size} != expected {want_crc:08x} {want_size}")
    tmp.replace(out)
    print(f"inflated crc32={crc:08x} bytes={size}")


# --------------------------------------------------------------------------
# member parsing (build path)
# --------------------------------------------------------------------------
def decimals(tok: str):
    """Fraction digits of a plain decimal token, or None for e-notation."""
    if "e" in tok or "E" in tok:
        return None
    k = tok.find(".")
    return 0 if k < 0 else len(tok) - k - 1


def parse_member(path: Path, keep_values=True):
    """Stream-parse one <AID>.csv.gz; return (array('d'), stats)."""
    vals = array.array("d")
    st = dict(data_rows=0, rows_with_values=0, values=0, blank_cells=0, short_rows=0,
              off_lattice=0, n_1_10=0, n_1_10_4dec=0, max_decimals=0, exact_zero=0)
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        if not header or header[0] != "PUBCHEM_RESULT_TAG" or header[1] != "PUBCHEM_SID":
            raise SystemExit(f"{path.name}: unexpected header start {header[:2]}")
        acts = [i for i, h in enumerate(header) if "activity at" in h.lower()]
        cols = [i for i in acts if ACT_RE.match(header[i])]
        if len(cols) != len(acts):
            raise SystemExit(f"{path.name}: prefixed or irregular 'Activity at' columns present")
        if len(cols) < MIN_ACTIVITY_COLUMNS:
            raise SystemExit(f"{path.name}: only {len(cols)} 'Activity at' columns")
        if cols != list(range(cols[0], cols[0] + len(cols))):
            raise SystemExit(f"{path.name}: 'Activity at' columns are not contiguous")
        concs = [float(ACT_RE.match(header[i]).group(1)) for i in cols]
        if any(b <= a for a, b in zip(concs, concs[1:])):
            raise SystemExit(f"{path.name}: concentration columns are not strictly increasing")
        st["activity_columns"] = len(cols)
        st["conc_min_um"] = concs[0]
        st["conc_max_um"] = concs[-1]
        width = len(header)
        descr = {}
        last_tag = 0
        for row in rd:
            if not row:
                continue
            tag = row[0]
            if tag in RESULT_TAGS or tag.startswith("RESULT_"):
                if st["data_rows"]:
                    raise SystemExit(f"{path.name}: descriptor row {tag} after data rows")
                descr[tag] = row
                continue
            if not tag.isdigit():
                raise SystemExit(f"{path.name}: unexpected row tag {tag[:40]!r}")
            t = int(tag)
            if t <= last_tag:
                raise SystemExit(f"{path.name}: PUBCHEM_RESULT_TAG not increasing at {t}")
            last_tag = t
            if len(row) > width:
                raise SystemExit(f"{path.name}: row {t} has {len(row)} fields > header {width}")
            if len(row) < width:
                st["short_rows"] += 1
            st["data_rows"] += 1
            nrow = 0
            for i in cols:
                s = row[i] if i < len(row) else ""
                if s == "":
                    st["blank_cells"] += 1
                    continue
                if not TOKEN_RE.match(s):
                    raise SystemExit(f"{path.name}: row {t} non-numeric activity token {s!r}")
                x = float(s)
                if not math.isfinite(x):
                    raise SystemExit(f"{path.name}: row {t} non-finite activity {s!r}")
                dcount = decimals(s)
                if dcount is None or dcount > 4:
                    st["off_lattice"] += 1
                if dcount is not None:
                    st["max_decimals"] = max(st["max_decimals"], dcount)
                if x == 0.0:
                    st["exact_zero"] += 1
                ax = abs(x)
                if 1.0 <= ax < 10.0:
                    st["n_1_10"] += 1
                    if dcount == 4:
                        st["n_1_10_4dec"] += 1
                if keep_values:
                    vals.append(x)
                st["values"] += 1
                nrow += 1
            if nrow:
                st["rows_with_values"] += 1
    unit = descr.get("RESULT_UNIT")
    rtype = descr.get("RESULT_TYPE")
    if unit is None or rtype is None:
        raise SystemExit(f"{path.name}: RESULT_UNIT/RESULT_TYPE descriptor rows missing")
    for i in cols:
        if (unit[i] if i < len(unit) else "") != "PERCENT":
            raise SystemExit(f"{path.name}: column {header[i]!r} unit is not PERCENT")
        if (rtype[i] if i < len(rtype) else "") != "FLOAT":
            raise SystemExit(f"{path.name}: column {header[i]!r} type is not FLOAT")
    return vals, st


def semantic_checks(name, st, distinct):
    errs = []
    if st["data_rows"] < MIN_DATA_ROWS:
        errs.append(f"data_rows {st['data_rows']} < {MIN_DATA_ROWS}")
    vpr = st["values"] / max(st["data_rows"], 1)
    if vpr < MIN_VALUES_PER_ROW:
        errs.append(f"values per row {vpr:.2f} < {MIN_VALUES_PER_ROW}")
    f4 = st["n_1_10_4dec"] / max(st["n_1_10"], 1)
    if f4 < MIN_FRAC_4DEC_1_10:
        errs.append(f"4-decimal share in [1,10) {f4:.3f} < {MIN_FRAC_4DEC_1_10} (significant-digit table?)")
    off = st["off_lattice"] / max(st["values"], 1)
    if off > MAX_OFF_LATTICE_FRAC:
        errs.append(f"off-lattice token share {off:.4f} > {MAX_OFF_LATTICE_FRAC}")
    if distinct < MIN_DISTINCT:
        errs.append(f"distinct values {distinct} < {MIN_DISTINCT}")
    zf = st["exact_zero"] / max(st["values"], 1)
    if zf > MAX_EXACT_ZERO_FRAC:
        errs.append(f"exact-zero share {zf:.4f} > {MAX_EXACT_ZERO_FRAC} "
                    "(one-sided zero censoring by the depositor; different generation regime)")
    if errs:
        raise SystemExit(f"{name}: semantic check failed: " + "; ".join(errs))
    return vpr, f4, off


def cmd_validate(args):
    path = Path(args.gz)
    vals, st = parse_member(path)
    distinct = len(set(vals))
    vpr, f4, off = semantic_checks(path.name, st, distinct)
    st.update(aid=int(args.aid), distinct=distinct, values_per_row=round(vpr, 4),
              frac_4dec_1_10=round(f4, 4), off_lattice_frac=round(off, 6),
              min=min(vals), max=max(vals))
    Path(args.out).write_text(json.dumps(st, sort_keys=True) + "\n", encoding="utf-8")
    print(f"validated aid={args.aid} rows={st['data_rows']} values={st['values']} "
          f"vpr={vpr:.2f} f4={f4:.3f} off={off:.5f} distinct={distinct}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def le_bytes(arr: array.array) -> bytes:
    a = array.array("d", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def cmd_build(args):
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    out_dir = Path(args.samples_dir) / SERIES_ID
    index = Path(args.index)
    stats_path = Path(args.stats)
    aids = load_aids(args.aids_tsv)
    if out_dir.parent.exists():
        for p in out_dir.parent.rglob("*.bin"):
            p.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    index.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    total = 0
    per = {}
    for rec in aids:
        gz = dl / f"{rec['aid']}.csv.gz"
        if not gz.is_file():
            raise SystemExit(f"build: missing {gz}; run download.sh first")
        if gz.stat().st_size != rec["member_size_bytes"]:
            raise SystemExit(f"build: {gz.name} size differs from pinned member size")
        vals, st = parse_member(gz)
        distinct = len(set(vals))
        vpr, f4, off = semantic_checks(gz.name, st, distinct)
        blob = le_bytes(vals)
        stored = array.array("d")
        stored.frombytes(blob)
        if sys.byteorder != "little":
            stored.byteswap()
        sp = out_dir / f"AID{rec['aid']}.bin"
        sp.write_bytes(blob)
        total += len(blob)
        row = dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID,
            sample_path=str(sp.relative_to(data_root)),
            numeric_kind="float", bit_width=64, float_format="ieee754", endianness="little",
            element_size_bytes=8, sample_size_bytes=len(blob), value_count=len(vals),
            aid=rec["aid"], range_zip=rec["range_zip"], member_crc32=f"{rec['member_crc32']:08x}",
            data_rows=st["data_rows"], rows_with_values=st["rows_with_values"],
            blank_cells_skipped=st["blank_cells"], activity_columns=st["activity_columns"],
            conc_min_um=st["conc_min_um"], conc_max_um=st["conc_max_um"],
            off_lattice_tokens=st["off_lattice"], distinct_count=distinct,
            exact_zero_count=st["exact_zero"],
            min=min(stored), max=max(stored), sha256=hashlib.sha256(blob).hexdigest(),
        )
        rows.append(row)
        per[str(rec["aid"])] = dict(st, distinct=distinct, values_per_row=round(vpr, 4),
                                    frac_4dec_1_10=round(f4, 4), off_lattice_frac=round(off, 6))
        print(f"sample aid={rec['aid']} values={len(vals)} rows={st['data_rows']} "
              f"min={row['min']} max={row['max']} distinct={distinct}", flush=True)
    if total > int(args.max_primary_bytes):
        raise SystemExit(f"build: primary bytes {total} exceed cap {args.max_primary_bytes}")
    with index.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(dict(samples=len(rows), total_size_bytes=total,
                                          total_values=total // 8, per_aid=per),
                                     indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_done samples={len(rows)} total_size_bytes={total} values={total // 8}")


# --------------------------------------------------------------------------
# verify (independent re-derivation: whole-member decode, DictReader by name)
# --------------------------------------------------------------------------
def reparse_member(path: Path):
    raw = gzip.decompress(path.read_bytes()).decode("utf-8")
    rd = csv.DictReader(io.StringIO(raw, newline=""))
    names = [n for n in rd.fieldnames if n.startswith("Activity at ")]
    if not names or any(not ACT_RE.match(n) for n in names):
        raise SystemExit(f"verify: {path.name}: activity column names irregular")
    names.sort(key=lambda n: float(n[len("Activity at "):-len(" uM")]))
    order = [rd.fieldnames.index(n) for n in names]
    if order != sorted(order):
        raise SystemExit(f"verify: {path.name}: published column order is not increasing concentration")
    out = array.array("d")
    nrows = 0
    unit = None
    for rec in rd:
        tag = rec["PUBCHEM_RESULT_TAG"]
        if tag == "RESULT_UNIT":
            unit = rec
        if not tag.isdigit():
            continue
        nrows += 1
        for n in names:
            v = rec.get(n) or ""
            if v.strip() == "":
                continue
            out.append(float(v))
    if unit is None or any(unit[n] != "PERCENT" for n in names):
        raise SystemExit(f"verify: {path.name}: activity unit is not PERCENT")
    return out, nrows, len(names)


def cmd_verify(args):
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    aids = load_aids(args.aids_tsv)
    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(aids):
        raise SystemExit(f"verify: index has {len(rows)} rows, aids.tsv pins {len(aids)}")
    by_aid = {r["aid"]: r for r in rows}
    if sorted(by_aid) != [a["aid"] for a in aids]:
        raise SystemExit("verify: index AIDs differ from aids.tsv")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in Path(args.samples_dir).rglob("*.bin"))
    if on_disk != sorted(f"AID{a['aid']}.bin" for a in aids):
        raise SystemExit("verify: sample files on disk differ from the pinned AID set")
    total = 0
    counts = []
    multiset_hashes = {}
    for rec in aids:
        r = by_aid[rec["aid"]]
        for k, v in dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="float",
                         bit_width=64, float_format="ieee754", endianness="little",
                         element_size_bytes=8).items():
            if r.get(k) != v:
                raise SystemExit(f"verify: AID {rec['aid']} index field {k}={r.get(k)!r} != {v!r}")
        sp = data_root / r["sample_path"]
        if sp.parent != out_dir or sp.name != f"AID{rec['aid']}.bin":
            raise SystemExit(f"verify: AID {rec['aid']} unexpected sample path {r['sample_path']}")
        blob = sp.read_bytes()
        if len(blob) != r["sample_size_bytes"] or len(blob) != 8 * r["value_count"]:
            raise SystemExit(f"verify: AID {rec['aid']} size mismatch")
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            raise SystemExit(f"verify: AID {rec['aid']} sha256 mismatch")
        stored = array.array("d")
        stored.frombytes(blob)
        if sys.byteorder != "little":
            stored.byteswap()
        gz = dl / f"{rec['aid']}.csv.gz"
        if zlib.crc32(gz.read_bytes()) != rec["member_crc32"]:
            raise SystemExit(f"verify: {gz.name} CRC32 differs from the pinned member")
        ref, nrows, ncols = reparse_member(gz)
        if ref.tobytes() != stored.tobytes():
            raise SystemExit(f"verify: AID {rec['aid']} re-derived values differ from the sample")
        if nrows != r["data_rows"] or ncols != r["activity_columns"]:
            raise SystemExit(f"verify: AID {rec['aid']} row/column counts differ from the index")
        if nrows < MIN_DATA_ROWS or len(stored) / nrows < MIN_VALUES_PER_ROW:
            raise SystemExit(f"verify: AID {rec['aid']} below structural minimums")
        if any(not math.isfinite(x) for x in stored):
            raise SystemExit(f"verify: AID {rec['aid']} non-finite value")
        lo, hi = min(stored), max(stored)
        if lo != r["min"] or hi != r["max"]:
            raise SystemExit(f"verify: AID {rec['aid']} min/max differ from the index")
        zeros = sum(1 for x in stored if x == 0.0)
        if zeros != r.get("exact_zero_count"):
            raise SystemExit(f"verify: AID {rec['aid']} exact-zero count {zeros} != index "
                             f"{r.get('exact_zero_count')}")
        if zeros / len(stored) > MAX_EXACT_ZERO_FRAC:
            raise SystemExit(f"verify: AID {rec['aid']} exact-zero share {zeros / len(stored):.4f} > "
                             f"{MAX_EXACT_ZERO_FRAC} (one-sided zero censoring)")
        distinct = len(set(stored))
        if distinct < MIN_DISTINCT or distinct != r["distinct_count"] or lo == hi:
            raise SystemExit(f"verify: AID {rec['aid']} degenerate or distinct count mismatch ({distinct})")
        mh = hashlib.sha256(array.array("d", sorted(stored)).tobytes()).hexdigest()
        if mh in multiset_hashes:
            raise SystemExit(f"verify: AID {rec['aid']} has the same value multiset as AID "
                             f"{multiset_hashes[mh]} (duplicate deposition)")
        multiset_hashes[mh] = rec["aid"]
        total += len(blob)
        counts.append(len(stored))
        print(f"ok aid={rec['aid']} values={len(stored)} rows={nrows} distinct={distinct} zeros={zeros}", flush=True)
    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if sum(counts) < 10_000 and total < 100_000:
        raise SystemExit("verify: below the aggregate floor")
    if median < 1000:
        raise SystemExit("verify: median sample below 1,000 values")
    if total > int(args.max_primary_bytes):
        raise SystemExit("verify: primary bytes exceed the cap")
    if n != int(args.expect_samples) or total != int(args.expect_bytes):
        raise SystemExit(f"verify: realized samples={n} bytes={total} != manifest "
                         f"{args.expect_samples} {args.expect_bytes}")
    print(f"verify_ok samples={n} total_size_bytes={total} values={sum(counts)} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("--readme", required=True)
    p = sub.add_parser("check-metadata"); p.add_argument("--summary", required=True)
    p.add_argument("--descr", action="append", required=True); p.add_argument("--aids-tsv", required=True)
    p = sub.add_parser("zip-locate")
    for k in ("--tail", "--total", "--zip-name", "--aids-tsv", "--out"):
        p.add_argument(k, required=True)
    p = sub.add_parser("local-offset"); p.add_argument("--hdr", required=True); p.add_argument("--name", required=True)
    p = sub.add_parser("inflate")
    for k in ("--zipdata", "--method", "--crc", "--size", "--out"):
        p.add_argument(k, required=True)
    p = sub.add_parser("validate")
    for k in ("--gz", "--aid", "--out"):
        p.add_argument(k, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for k in ("--aids-tsv", "--downloads", "--samples-dir", "--index", "--data-root"):
            p.add_argument(k, required=True)
        p.add_argument("--max-primary-bytes", default="1000000000")
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--expect-samples", required=True)
            p.add_argument("--expect-bytes", required=True)
    args = ap.parse_args()
    {
        "check-license": cmd_check_license, "check-metadata": cmd_check_metadata,
        "zip-locate": cmd_zip_locate, "local-offset": cmd_local_offset, "inflate": cmd_inflate,
        "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
