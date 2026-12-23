"""Validate, build and verify the OPM EHRI annualized_adjusted_basic_pay samples.

Pure standard library plus the zstd CLI (through opmpq). No network I/O:
download.sh fetches with curl, this script only parses local files.

Commands:
  check-evidence <data-downloads.html> <api-access.html> <dictionary.xlsx>
  check-listing  <resources.tsv> <listing.json>
  plan           <resources.tsv> <download_dir> <filename>
  check-file     <resources.tsv> <download_dir> <filename>
  build          <resources.tsv> <download_dir> <data_root> <dataset_id>
  verify         <resources.tsv> <download_dir> <data_root> <dataset_id> <manifest.toml>

Missing-value policy (build and verify): a row is dropped when the column is
null (definition level 0) or holds the literal token 'REDACTED'. Every other
token must be a canonical non-negative decimal integer string ('0' or no
leading zero) <= 4294967295, otherwise the run fails. Kept values are written
as uint32 little-endian in the published row order, one sample per snapshot.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import tomllib
import zipfile
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import opmpq as pq  # noqa: E402

COLUMN = "annualized_adjusted_basic_pay"
SERIES_ID = "annualized_adjusted_basic_pay_usd_u32"
REDACTED = b"REDACTED"
CANON = re.compile(rb"0|[1-9][0-9]{0,9}")
U32_MAX = 4294967295
LITTLE = sys.byteorder == "little"


# ------------------------------------------------------------------ pins ----


def load_resources(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) != 12:
            raise SystemExit(f"bad resources.tsv line: {line!r}")
        rows.append({
            "year": f[0], "month": f[1], "version": int(f[2]), "filename": f[3],
            "publish_date": f[4], "size": int(f[5]), "footer_len": int(f[6]),
            "footer_sha256": f[7], "num_rows": int(f[8]), "num_row_groups": int(f[9]),
            "chunks": [tuple(int(x) for x in c.split(":")) for c in f[10].split(";")],
            "null_count": int(f[11]),
        })
    return rows


def resource(rows, filename):
    for r in rows:
        if r["filename"] == filename:
            return r
    raise SystemExit(f"{filename} not pinned in resources.tsv")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------- evidence ----


def _text(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    t = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", t)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", t)).split())


def cmd_check_evidence(dd, api, xlsx):
    t = _text(dd)
    need = [
        "This page provides access to individual record-level data from the EHRI Status and Dynamics datasets.",
        "The data does not include personally-identifiable information (PII)",
        "These datasets are designed to provide open access for analysts, researchers, and data practitioners",
    ]
    for n in need:
        if n not in t:
            raise SystemExit(f"data-downloads page no longer contains {n!r}")
    if "No authentication required." not in _text(api):
        raise SystemExit("api-access page no longer states 'No authentication required.'")
    z = zipfile.ZipFile(xlsx)
    ss = z.read("xl/sharedStrings.xml").decode("utf-8")
    strs = [html.unescape(re.sub(r"<[^>]+>", "", s)) for s in re.findall(r"(?s)<si>(.*?)</si>", ss)]
    if COLUMN not in strs:
        raise SystemExit("data dictionary lacks annualized_adjusted_basic_pay")
    defn = "The sum of an employee's rate of basic pay and any basic pay supplement"
    if not any(s.startswith(defn) for s in strs):
        raise SystemExit("data dictionary definition of annualized_adjusted_basic_pay changed")
    print("evidence_validation=ok")


def cmd_check_listing(tsv, listing_path):
    rows = load_resources(tsv)
    listing = json.load(open(listing_path, encoding="utf-8"))
    if not isinstance(listing, list) or len(listing) < 200:
        raise SystemExit("employment file listing is not the expected JSON array")
    for r in rows:
        cur = [e for e in listing if e.get("year") == r["year"] and e.get("month") == r["month"] and e.get("current")]
        if len(cur) != 1:
            raise SystemExit(f"{r['year']}-{r['month']}: {len(cur)} current listing entries")
        e = cur[0]
        if (e["filename"], int(e["version"]), e["publishDate"]) != (r["filename"], r["version"], r["publish_date"]):
            raise SystemExit(
                f"{r['year']}-{r['month']}: current file is now {e['filename']} v{e['version']} "
                f"published {e['publishDate']}, pinned {r['filename']} v{r['version']} {r['publish_date']}; "
                "re-run scripts/discover.py and update resources.tsv"
            )
    print(f"listing_validation=ok pinned_current={len(rows)}")


# ---------------------------------------------------------------- decode ----


def file_dir(dl, filename):
    return os.path.join(dl, filename)


def load_footer(r, dl):
    path = os.path.join(file_dir(dl, r["filename"]), "footer.bin")
    tail = open(path, "rb").read()
    if len(tail) != r["footer_len"] + 8 or hashlib.sha256(tail).hexdigest() != r["footer_sha256"]:
        raise SystemExit(f"{r['filename']}: footer differs from the pinned SHA-256")
    meta = pq.read_footer(tail)
    if meta[3] != r["num_rows"] or len(meta[4]) != r["num_row_groups"]:
        raise SystemExit(f"{r['filename']}: footer row counts differ from pins")
    leaves = pq.schema_leaves(meta)
    if leaves.get(COLUMN) != (pq.BYTE_ARRAY, 1):
        raise SystemExit(f"{r['filename']}: {COLUMN} is not an optional BYTE_ARRAY column")
    infos = []
    for nrows, cols in pq.column_chunks(meta, [COLUMN]):  # located by name in every row group
        info = cols[COLUMN]
        if info["codec"] not in (pq.CODEC_UNCOMPRESSED, pq.CODEC_ZSTD):
            raise SystemExit(f"{r['filename']}: unsupported codec {info['codec']}")
        if info["num_values"] != nrows:
            raise SystemExit(f"{r['filename']}: column num_values != row group rows")
        infos.append(info)
    if [(i["start"], i["length"]) for i in infos] != r["chunks"]:
        raise SystemExit(f"{r['filename']}: pay column chunk ranges differ from pins")
    return infos


def chunk_name(k):
    return f"pay_rg{k}.bin"


def plan(r):
    for k, (start, length) in enumerate(r["chunks"]):
        yield chunk_name(k), start, start + length - 1, length


def decode_values(r, dl, stats=None):
    """Decode every pay chunk of one snapshot: (defs bytearray, list of bytes values)."""
    infos = load_footer(r, dl)
    defs = bytearray()
    values = []
    for k, info in enumerate(infos):
        buf = open(os.path.join(file_dir(dl, r["filename"]), chunk_name(k)), "rb").read()
        d, v = pq.decode_chunk(buf, info, 1, stats)
        defs += d
        values.extend(v)
    if len(defs) != r["num_rows"]:
        raise SystemExit(f"{r['filename']}: decoded {len(defs)} rows != num_rows {r['num_rows']}")
    nulls = len(defs) - sum(defs)
    if nulls != r["null_count"]:
        raise SystemExit(f"{r['filename']}: {nulls} nulls != footer statistics null_count {r['null_count']}")
    return defs, values


def apply_policy(values):
    """Drop 'REDACTED'; every other token must be a canonical uint32 decimal."""
    out = array("I")
    if out.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    redacted = 0
    for tok in values:
        if tok == REDACTED:
            redacted += 1
            continue
        if not CANON.fullmatch(tok):
            raise SystemExit(f"unexpected pay token {tok[:40]!r}")
        v = int(tok)
        if v > U32_MAX:
            raise SystemExit(f"pay value {v} exceeds uint32")
        out.append(v)
    return out, redacted


def to_le_bytes(a):
    if not LITTLE:
        a = array("I", a)
        a.byteswap()
    return a.tobytes()


def cmd_plan(tsv, dl, filename):
    for name, start, end, length in plan(resource(load_resources(tsv), filename)):
        print(f"{name}\t{start}\t{end}\t{length}")


def cmd_check_file(tsv, dl, filename):
    r = resource(load_resources(tsv), filename)
    stats = {}
    defs, values = decode_values(r, dl, stats)
    kept, redacted = apply_policy(values)
    if len(kept) < 100000 or len(set(kept)) < 1000:
        raise SystemExit(f"{filename}: degenerate pay column ({len(kept)} values, {len(set(kept))} distinct)")
    rec = {
        "filename": filename,
        "num_rows": r["num_rows"],
        "null_dropped": r["num_rows"] - len(values),
        "redacted_dropped": redacted,
        "kept": len(kept),
        "kept_sha256": hashlib.sha256(to_le_bytes(kept)).hexdigest(),
        "chunk_sha256": {name: sha256_file(os.path.join(file_dir(dl, filename), name)) for name, *_ in plan(r)},
        "page_stats": stats,
    }
    with open(os.path.join(file_dir(dl, filename), "check.json"), "w") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
    print(f"check_file=ok {filename} rows={r['num_rows']} kept={len(kept)} redacted={redacted} "
          f"nulls={rec['null_dropped']} min={min(kept)} max={max(kept)} pages={stats}")


def load_check(r, dl):
    path = os.path.join(file_dir(dl, r["filename"]), "check.json")
    rec = json.load(open(path))
    for name, *_ in plan(r):
        if sha256_file(os.path.join(file_dir(dl, r["filename"]), name)) != rec["chunk_sha256"][name]:
            raise SystemExit(f"{r['filename']}/{name}: SHA-256 differs from the download-time record")
    return rec


# ----------------------------------------------------------------- build ----


def sample_rel(dataset_id, filename):
    return f"samples/{dataset_id}/{SERIES_ID}/{filename}.bin"


def cmd_build(tsv, dl, data_root, dataset_id):
    rows = load_resources(tsv)
    out_dir = os.path.join(data_root, "samples", dataset_id, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", dataset_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    index = []
    total_vals = total_bytes = 0
    for r in rows:
        rec = load_check(r, dl)
        defs, values = decode_values(r, dl)
        kept, redacted = apply_policy(values)
        data = to_le_bytes(kept)
        if hashlib.sha256(data).hexdigest() != rec["kept_sha256"] or redacted != rec["redacted_dropped"]:
            raise SystemExit(f"{r['filename']}: build result differs from download-time validation")
        rel = sample_rel(dataset_id, r["filename"])
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, os.path.join(data_root, rel))
        index.append({
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(kept),
            "source_file": r["filename"] + ".parquet",
            "snapshot": f"{r['year']}-{r['month']}",
            "source_rows": r["num_rows"],
            "null_dropped": r["num_rows"] - len(values),
            "redacted_dropped": redacted,
            "min": min(kept),
            "max": max(kept),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        total_vals += len(kept)
        total_bytes += len(data)
        print(f"sample {r['filename']} values={len(kept)} redacted={redacted} "
              f"nulls={r['num_rows'] - len(values)} min={min(kept)} max={max(kept)}")
    expected = {sample_rel(dataset_id, r["filename"]).rsplit("/", 1)[1] for r in rows}
    for name in os.listdir(out_dir):
        if name not in expected:
            os.remove(os.path.join(out_dir, name))
            print(f"removed stale {name}")
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    print(f"build_done samples={len(index)} values={total_vals} bytes={total_bytes}")


# ---------------------------------------------------------------- verify ----


def reference_values(values):
    """Independent re-statement of the missing-value policy (no regex, no shared helper)."""
    kept = []
    redacted = 0
    for tok in values:
        s = tok.decode("ascii")
        if s == "REDACTED":
            redacted += 1
            continue
        if not s.isdigit() or not s.isascii() or (len(s) > 1 and s[0] == "0"):
            raise SystemExit(f"verify: unexpected pay token {s[:40]!r}")
        v = int(s)
        if not 0 <= v <= U32_MAX:
            raise SystemExit(f"verify: pay value {v} out of uint32 range")
        kept.append(v)
    return kept, redacted


def cmd_verify(tsv, dl, data_root, dataset_id, manifest_path):
    rows = load_resources(tsv)
    idx_path = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path, encoding="utf-8") if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, expected {len(rows)}")
    out_dir = os.path.join(data_root, "samples", dataset_id, SERIES_ID)
    if sorted(os.listdir(out_dir)) != sorted(f"{r['filename']}.bin" for r in rows):
        raise SystemExit("sample directory content differs from the pinned snapshot list")
    total_vals = total_bytes = 0
    hashes = set()
    for r, row in zip(rows, index):
        rel = sample_rel(dataset_id, r["filename"])
        fixed = {"dataset_id": dataset_id, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
                 "bit_width": 32, "endianness": "little", "element_size_bytes": 4}
        for k, v in fixed.items():
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
        data = open(os.path.join(data_root, rel), "rb").read()
        if len(data) != row["sample_size_bytes"] or len(data) != 4 * row["value_count"]:
            raise SystemExit(f"{rel}: size disagrees with index")
        stored = array("I")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        _, values = decode_values(r, dl)
        kept, redacted = reference_values(values)
        if list(stored) != kept:
            raise SystemExit(f"{rel}: stored values differ from an independent re-decode")
        if redacted != row["redacted_dropped"] or r["num_rows"] - len(values) != row["null_dropped"]:
            raise SystemExit(f"{rel}: dropped counts differ from index")
        lo, hi = min(kept), max(kept)
        if (lo, hi) != (row["min"], row["max"]):
            raise SystemExit(f"{rel}: min/max differ from index")
        distinct = len(set(kept))
        upper = sum(1 for v in kept if v > 65535) / len(kept)
        mode_share = max(_counts(kept).values()) / len(kept)
        if len(kept) < 100000 or distinct < 1000 or hi == lo or mode_share > 0.2:
            raise SystemExit(f"{rel}: degenerate sample (n={len(kept)} distinct={distinct} mode_share={mode_share:.3f})")
        if not 0.15 <= upper <= 0.99 or hi > 10_000_000:
            raise SystemExit(f"{rel}: implausible pay range (share>65535={upper:.3f}, max={hi})")
        h = hashlib.sha256(data).hexdigest()
        if h != row["sha256"] or h in hashes:
            raise SystemExit(f"{rel}: hash mismatch or duplicate sample")
        hashes.add(h)
        total_vals += len(kept)
        total_bytes += len(data)
        print(f"verify {r['filename']} n={len(kept)} distinct={distinct} min={lo} max={hi} "
              f"share>65535={upper:.3f} mode_share={mode_share:.4f} redacted={redacted} nulls={row['null_dropped']}")
    doc = tomllib.loads(open(manifest_path, encoding="utf-8").read())
    prim = [s for s in doc["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = prim[0]
    if (s["sample_count"], s["total_size_bytes"]) != (len(rows), total_bytes):
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total_bytes}")
    if total_vals < 10000 or sorted(r["value_count"] for r in index)[len(index) // 2] < 1000:
        raise SystemExit("below acceptance floor")
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={total_bytes}")


def _counts(values):
    c = {}
    for v in values:
        c[v] = c.get(v, 0) + 1
    return c


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    {
        "check-evidence": cmd_check_evidence,
        "check-listing": cmd_check_listing,
        "plan": cmd_plan,
        "check-file": cmd_check_file,
        "build": cmd_build,
        "verify": cmd_verify,
    }[cmd](*args)


if __name__ == "__main__":
    main()
