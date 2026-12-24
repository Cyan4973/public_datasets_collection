#!/usr/bin/env python3
"""Plan, validate, build and verify per-day Xatu mempool gas_price samples (Amsterdam sentry).

Subcommands
  footer-len TAIL8                 print the FileMetaData length from the last 8 bytes
  footer-info FOOTER SIZE          validate a daily footer; print
                                   num_rows<TAB>row_groups<TAB>planned_chunk_bytes<TAB>footer_sha256
  plan FOOTER SIZE                 print `row_group<TAB>column<TAB>start<TAB>length` for the
                                   gas_price and meta_client_name chunks of EVERY row group
  dict-names HEAD                  decode the dictionary page at the head of a fetched
                                   meta_client_name chunk prefix (discover.sh only)
  check DATE_DIR SIZE SHA256 NAME  decode one day's fetched chunks (download-time validation)
  build / verify                   see README.md

Pure standard library (Python >= 3.14 for compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_mempool_tx_gas_price_wei_u64"
SERIES_ID = "gas_price_wei_u64"
GP, CN = "gas_price", "meta_client_name"
COLUMNS = [(GP, pq.FLBA, 16), (CN, pq.BYTE_ARRAY, None)]
SENTRY_TAG = b"ams3"
MIN_ROWS = 100_000  # a pinned day with fewer Amsterdam-sentry rows is treated as a sentry outage (fatal)
U64 = 1 << 64
MAX_OVER_FRACTION = 0.001  # values >= 2^64 are dropped and counted; more than 0.1% means a broken chunk


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def read_dates(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "dates.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 11:
            die(f"dates.tsv: malformed line {line!r}")
        out.append({"date": f[0], "path": f[1], "size": int(f[2]), "etag": f[3], "last_modified": f[4],
                    "footer_bytes": int(f[5]), "footer_sha256": f[6], "num_rows": int(f[7]),
                    "row_groups": int(f[8]), "planned_chunk_bytes": int(f[9]), "sentry": f[10]})
    return out


# -------------------------------------------------------------------- plan --


def plan(footer: bytes, size: int):
    """Validate the footer; return (meta, schema, row_groups)."""
    meta = pq.parse_footer(footer)
    meta_start = size - len(footer)
    sch = pq.top_level_schema(meta)
    for name, ptype, width in COLUMNS:
        el = sch.get(name)
        if el is None:
            die(f"column {name} missing from schema")
        # REQUIRED (repetition 0), expected physical type and FLBA width
        if el.get(1) != ptype or el.get(3, 0) != 0 or (width and el.get(2) != width):
            die(f"column {name} has unexpected schema element {el}")
    rgs = pq.row_groups(meta)
    if not rgs or meta[3] <= 0 or sum(r["num_rows"] for r in rgs) != meta[3]:
        die(f"unexpected row-group layout: {len(rgs)} groups, {meta[3]} rows")
    for i, rg in enumerate(rgs):
        for name, _, _ in COLUMNS:
            c = rg["columns"].get(name)
            if c is None:
                die(f"rg{i}: column chunk {name} missing")
            if c["codec"] not in (0, 6):
                die(f"rg{i} {name}: unsupported codec {c['codec']}")
            if c["num_values"] != rg["num_rows"]:
                die(f"rg{i} {name}: num_values {c['num_values']} != rows {rg['num_rows']}")
            if c["start"] < 4 or c["start"] + c["compressed"] > meta_start:
                die(f"rg{i} {name}: chunk range outside the data region")
            if c["null_count"] not in (None, 0):
                die(f"rg{i} {name}: null_count {c['null_count']}")
    return meta, sch, rgs


def cmd_footer_len(a) -> int:
    print(pq.footer_length(Path(a.tail8).read_bytes()))
    return 0


def cmd_footer_info(a) -> int:
    footer = Path(a.footer).read_bytes()
    meta, _, rgs = plan(footer, a.size)
    planned = sum(rg["columns"][n]["compressed"] for rg in rgs for n, _, _ in COLUMNS)
    print(f"{meta[3]}\t{len(rgs)}\t{planned}\t{hashlib.sha256(footer).hexdigest()}")
    return 0


def cmd_plan(a) -> int:
    footer = Path(a.footer).read_bytes()
    _, _, rgs = plan(footer, a.size)
    for i, rg in enumerate(rgs):
        for name, _, _ in COLUMNS:
            c = rg["columns"][name]
            print(f"{i}\t{name}\t{c['start']}\t{c['compressed']}")
    return 0


def cmd_dict_names(a) -> int:
    """Decode the leading dictionary page of a BYTE_ARRAY chunk prefix; print one name per line."""
    buf = Path(a.head).read_bytes()
    reader = pq.CompactReader(buf, 0)
    ph = reader.struct()
    if ph.get(1) != 2:
        die("first page of the meta_client_name chunk is not a dictionary page")
    comp = ph[3]
    payload = buf[reader.pos : reader.pos + comp]
    if len(payload) != comp:
        die(f"dictionary page needs {reader.pos + comp} bytes, prefix holds {len(buf)}")
    data = pq._decompress(6, payload, ph[2])
    names, end = pq._plain_values(pq.BYTE_ARRAY, None, data, 0, ph[7][1])
    if end != len(data):
        die("dictionary page has trailing bytes")
    for n in names:
        print(n.decode())
    return 0


# ------------------------------------------------------------------ decode --


def load_day(date_dir: Path, size: int, footer_sha: str | None = None, stats: dict | None = None):
    """Decode every row group of one day; return (rgs, [(gas_price list, client list), ...])."""
    footer = (date_dir / "footer.bin").read_bytes()
    if footer_sha and hashlib.sha256(footer).hexdigest() != footer_sha:
        die(f"{date_dir.name}: footer sha256 differs from the pinned value")
    _, sch, rgs = plan(footer, size)
    out = []
    for i, rg in enumerate(rgs):
        pair = []
        for name, _, _ in COLUMNS:
            c = rg["columns"][name]
            p = date_dir / f"rg{i}.{name}.bin"
            buf = p.read_bytes()
            if len(buf) != c["compressed"]:
                die(f"{p}: {len(buf)} B, footer says {c['compressed']}")
            vals = pq.read_chunk(buf, c, sch[name], stats)
            if len(vals) != rg["num_rows"]:
                die(f"{p}: decoded {len(vals)} values, expected {rg['num_rows']}")
            pair.append(vals)
        if any(len(v) != 16 for v in pair[0]):
            die(f"{date_dir.name} rg{i}: gas_price entries are not 16 bytes")
        out.append(tuple(pair))
    return rgs, out


def sentry_name(groups, date: str) -> bytes:
    names = set()
    for _, cn in groups:
        names.update(set(cn))
    ams = sorted(n for n in names if SENTRY_TAG in n)
    if len(ams) != 1:
        die(f"{date}: expected exactly one client name containing {SENTRY_TAG!r}, found {ams}")
    return ams[0]


def derive_build(groups, sentry: bytes):
    """Stored row order across row groups; keep rows of the one Amsterdam sentry."""
    vals = []
    over = rows = 0
    for gp, cn in groups:
        rows += len(gp)
        for g, c in zip(gp, cn):
            if c == sentry:
                v = int.from_bytes(g, "little")
                if v >= U64:
                    over += 1
                    continue
                vals.append(v)
    return vals, over, rows


def cmd_check(a) -> int:
    d = Path(a.date_dir)
    st: dict = {}
    rgs, groups = load_day(d, a.size, a.footer_sha256, st)
    name = sentry_name(groups, d.name)
    if name.decode() != a.sentry:
        die(f"{d.name}: Amsterdam sentry is {name!r}, pinned {a.sentry!r}")
    vals, over, rows = derive_build(groups, name)
    clients = collections.Counter()
    for _, cn in groups:
        clients.update(cn)
    if len(vals) < MIN_ROWS:
        die(f"{d.name}: only {len(vals)} rows from {name!r}")
    if over > MAX_OVER_FRACTION * (len(vals) + over):
        die(f"{d.name}: {over} gas_price values >= 2^64")
    top = collections.Counter(vals).most_common(1)[0]
    print(f"chunk_validation=ok {d.name} row_groups={len(rgs)} rows={rows} sentries={len(clients)} "
          f"kept={len(vals)} ge_2^64={over} top_value={top[0]} top_share={top[1] / len(vals):.4f} pages={st}")
    return 0


# ------------------------------------------------------------------- build --


def describe(vals):
    c = collections.Counter(vals)
    top_v, top_n = c.most_common(1)[0]
    return {"min": min(vals), "max": max(vals), "distinct_values": len(c), "top_value": top_v,
            "top_value_count": top_n, "zero_values": c.get(0, 0),
            "ge_2_32": sum(1 for v in vals if v >= 1 << 32),
            "gwei_multiples": sum(1 for v in vals if v % 1_000_000_000 == 0)}


def cmd_build(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path = Path(a.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(a.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    day_stats = []
    tot = collections.Counter()
    for day in read_dates(recipe):
        pages: dict = {}
        rgs, groups = load_day(dl / day["date"], day["size"], day["footer_sha256"], pages)
        sentry = sentry_name(groups, day["date"])
        if sentry.decode() != day["sentry"]:
            die(f"{day['date']}: sentry {sentry!r} differs from pinned {day['sentry']!r}")
        vals, over, rows = derive_build(groups, sentry)
        if len(vals) < MIN_ROWS:
            die(f"{day['date']}: only {len(vals)} Amsterdam-sentry rows")
        blob = struct.pack(f"<{len(vals)}Q", *vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day['date']}.bin"
        (data_root / rel).write_bytes(blob)
        desc = describe(vals)
        rec = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(vals),
            "source_date": day["date"], "sentry": day["sentry"], "row_groups": len(rgs),
            "file_rows": rows, "dropped_ge_2_64": over, "sha256": hashlib.sha256(blob).hexdigest(), **desc,
        }
        rows_out.append(rec)
        ds = {"date": day["date"], "row_groups": len(rgs), "file_rows": rows, "kept": len(vals),
              "dropped_ge_2_64": over, "top_share": round(desc["top_value_count"] / len(vals), 6),
              "pages": pages, **desc}
        day_stats.append(ds)
        tot.update({"file_rows": rows, "kept": len(vals), "dropped_ge_2_64": over, "ge_2_32": desc["ge_2_32"],
                    "gwei_multiples": desc["gwei_multiples"], "zero_values": desc["zero_values"]})
        print(f"{day['date']} rgs={len(rgs)} rows={rows} kept={len(vals)} ge2^64={over} "
              f"distinct={desc['distinct_values']} top={desc['top_value']} share={ds['top_share']:.4f} "
              f"ge2^32={desc['ge_2_32'] / len(vals):.3f} pages={pages}", flush=True)
    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    summary = {"dataset_id": DATASET_ID, "days": day_stats, "totals": dict(tot), "sample_count": len(rows_out),
               "total_size_bytes": total_bytes}
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build_summary samples={len(rows_out)} bytes={total_bytes} kept={tot['kept']} file_rows={tot['file_rows']} "
          f"ge2^64={tot['dropped_ge_2_64']} ge2^32_share={tot['ge_2_32'] / max(1, tot['kept']):.4f} "
          f"gwei_multiple_share={tot['gwei_multiples'] / max(1, tot['kept']):.4f} zeros={tot['zero_values']}")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows_out) or ser["total_size_bytes"] != total_bytes:
        print(f"WARNING: manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
              f"realized {len(rows_out)} / {total_bytes}", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ verify --


def derive_verify(groups):
    """Independent path: per row group, find the Amsterdam rows by index, split each 16-byte value
    into two little-endian u64 halves, and keep it only when the upper half is zero."""
    names = set()
    for _, cn in groups:
        names.update(cn)
    ams = [n for n in names if n.find(SENTRY_TAG) >= 0]
    if len(ams) != 1:
        die(f"verify: Amsterdam sentry names {ams}")
    target = ams[0]
    out = []
    over = 0
    for gp, cn in groups:
        idx = [i for i, c in enumerate(cn) if c == target]
        for i in idx:
            lo, hi = struct.unpack("<QQ", gp[i])
            if hi:
                over += 1
            else:
                out.append(lo)
    return target, out, over


def cmd_verify(a) -> int:
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    rows = [json.loads(line) for line in Path(a.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        die(f"sample files and index differ: {len(on_disk ^ set(by_path))} paths")
    days = read_dates(recipe)
    if len(days) != len(rows):
        die(f"{len(days)} pinned days but {len(rows)} index rows")
    st = json.loads(Path(a.stats).read_text())
    st_days = {d["date"]: d for d in st["days"]}
    total_vals = 0
    total_over = 0
    global_top = collections.Counter()
    worst_share = 0.0
    for day in days:
        if not day["date"] < "2024-03-13":
            die(f"{day['date']}: outside the pre-Dencun window")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day['date']}.bin"
        if rel not in by_path:
            die(f"{rel}: missing from index")
        rgs, groups = load_day(dl / day["date"], day["size"], day["footer_sha256"])
        if len(rgs) != day["row_groups"] or sum(r["num_rows"] for r in rgs) != day["num_rows"]:
            die(f"{day['date']}: row-group layout differs from dates.tsv")
        target, vals, over = derive_verify(groups)
        if target.decode() != day["sentry"]:
            die(f"{day['date']}: sentry {target!r} differs from pinned {day['sentry']!r}")
        blob = (data_root / rel).read_bytes()
        if blob != struct.pack(f"<{len(vals)}Q", *vals):
            die(f"{rel}: bytes differ from the independent re-derivation")
        r = by_path[rel]
        c = collections.Counter(vals)
        top_v, top_n = c.most_common(1)[0]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(blob),
                "value_count": len(vals), "source_date": day["date"], "sentry": day["sentry"],
                "row_groups": day["row_groups"], "file_rows": day["num_rows"], "dropped_ge_2_64": over,
                "min": min(vals), "max": max(vals), "distinct_values": len(c), "top_value": top_v,
                "top_value_count": top_n, "zero_values": c.get(0, 0),
                "sha256": hashlib.sha256(blob).hexdigest()}
        for key, v in want.items():
            if r.get(key) != v:
                die(f"{rel}: index field {key}={r.get(key)!r}, expected {v!r}")
        if st_days.get(day["date"], {}).get("kept") != len(vals):
            die(f"{day['date']}: ingest_stats kept count differs")
        if len(vals) < MIN_ROWS:
            die(f"{rel}: below the per-day floor ({len(vals)} values)")
        if len(c) < 1000:
            die(f"{rel}: degenerate sample, only {len(c)} distinct values")
        share = top_n / len(vals)
        if share >= 0.8:
            die(f"{rel}: value {top_v} fills {share:.3f} of the sample")
        worst_share = max(worst_share, share)
        global_top.update(dict(c.most_common(50)))
        total_vals += len(vals)
        total_over += over
    total_bytes = 8 * total_vals
    if total_bytes > 1_000_000_000:
        die(f"primary output {total_bytes} B exceeds the 1 GB cap")
    if total_over > MAX_OVER_FRACTION * total_vals:
        die(f"{total_over} values >= 2^64 dropped")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest declares {ser['sample_count']} samples / {ser['total_size_bytes']} B; "
            f"realized {len(rows)} / {total_bytes}")
    if st["sample_count"] != len(rows) or st["total_size_bytes"] != total_bytes:
        die("ingest_stats totals differ from the re-derivation")
    print(f"verify_summary=ok samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"dropped_ge_2^64={total_over} worst_day_top_share={worst_share:.4f} "
          f"common_values={global_top.most_common(5)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    for name, fn in (("footer-info", cmd_footer_info), ("plan", cmd_plan)):
        p = sub.add_parser(name)
        p.add_argument("footer")
        p.add_argument("size", type=int)
        p.set_defaults(fn=fn)
    p = sub.add_parser("dict-names")
    p.add_argument("head")
    p.set_defaults(fn=cmd_dict_names)
    p = sub.add_parser("check")
    p.add_argument("date_dir")
    p.add_argument("size", type=int)
    p.add_argument("footer_sha256")
    p.add_argument("sentry")
    p.set_defaults(fn=cmd_check)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        for opt in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
        p.set_defaults(fn=fn)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
