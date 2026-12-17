#!/usr/bin/env python3
"""Plan, validate, build and verify per-day eth2 Status RPC latency samples (uint32 microseconds)
from the ethPandaOps Xatu mainnet libp2p_handle_status daily parquet exports.

Subcommands
  footer-len TAIL8                       print the FileMetaData length from the last 8 bytes
  plan FOOTER SIZE ROWS ERRS VARIANT     validate a daily footer against the pinned row count,
                                         error count and schema variant; print
                                         `column<TAB>start<TAB>length` lines for the three
                                         column chunks to fetch (nothing for an empty day)
  check DAY_DIR SIZE ROWS ERRS VARIANT   decode the fetched chunks of one day (download-time
                                         semantic validation)
  build / verify                         see README.md

The parquet primitives (Thrift compact footer, ZSTD pages, dictionary / RLE pages, REQUIRED
column chunks) come from the accepted recipe
datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/xatu_pq.py, imported in place (not
copied). This file adds a decoder for the OPTIONAL (nullable) `error` column: definition levels
of DATA_PAGE v1 / v2, then dictionary or PLAIN values for the non-null slots.

Pure standard library (Python >= 3.14 for compression.zstd).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
XATU_PQ_DIR = REPO_ROOT / "datasets" / "xatu_mev_relay_builder_bid_value_wei_u64" / "scripts"
if not (XATU_PQ_DIR / "xatu_pq.py").is_file():
    raise SystemExit(f"ERROR: shared parquet reader not found: {XATU_PQ_DIR / 'xatu_pq.py'}")
sys.path.insert(0, str(XATU_PQ_DIR))
import xatu_pq as pq  # noqa: E402

DATASET_ID = "xatu_libp2p_handle_status_latency_us_u32"
SERIES_ID = "latency_us_u32"
PROTOCOL = b"/eth2/beacon_chain/req/status/1/ssz_snappy"
U32 = 1 << 32
FETCH = ("latency_milliseconds", "error", "meta_client_name")

# Top-level column lists of the two export layouts seen in the window. Variant A is the
# original export (2025-06-20 backfill and the daily files after it). Variant B is the newer
# layout of the two days re-exported on 2026-01-28 (2024-08-13, 2025-07-25 upstream); its three
# extra columns are entirely null on those days (checked from the footer statistics).
_BASE = [
    "updated_date_time", "event_date_time", "peer_id_unique_key", "error", "protocol",
    "request_finalized_epoch", "request_finalized_root", "request_fork_digest",
    "request_head_root", "request_head_slot", "response_finalized_epoch",
    "response_finalized_root", "response_fork_digest", "response_head_root",
    "response_head_slot", "latency_milliseconds", "meta_client_name", "meta_client_id",
    "meta_client_version", "meta_client_implementation", "meta_client_os", "meta_client_ip",
    "meta_client_geo_city", "meta_client_geo_country", "meta_client_geo_country_code",
    "meta_client_geo_continent_code", "meta_client_geo_longitude", "meta_client_geo_latitude",
    "meta_client_geo_autonomous_system_number",
    "meta_client_geo_autonomous_system_organization", "meta_network_id", "meta_network_name",
]
_B = list(_BASE)
_B.insert(_B.index("protocol") + 1, "direction")
_B.insert(_B.index("request_head_slot") + 1, "request_earliest_available_slot")
_B.insert(_B.index("response_head_slot") + 1, "response_earliest_available_slot")
VARIANTS = {"A": tuple(_BASE), "B": tuple(_B)}
VARIANT_B_NULL_COLUMNS = ("direction", "request_earliest_available_slot", "response_earliest_available_slot")

# The sentry fleet of the window: exactly these four Xatu cl-mimicry instances on every
# non-empty day 2024-04-24 .. 2025-04-07 (on 2025-04-08 ten ams3/blr1 instances join; that
# step change is why the window ends on 2025-04-07). The name prefix "ethpandaops/mainnet/"
# appears part-way through the window and is a naming change only.
SENTRY_RE = re.compile(rb"^(?:ethpandaops/mainnet/)?xatu-cl-mimicry-((?:sfo3|syd1)-mainnet-00[12])$")
FLEET = frozenset({"sfo3-mainnet-001", "sfo3-mainnet-002", "syd1-mainnet-001", "syd1-mainnet-002"})


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def read_dates(recipe_dir: Path):
    out = []
    for line in (recipe_dir / "dates.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        date, rpath, size, etag, lastmod, rows, errs, variant = line.split("\t")
        out.append({"date": date, "path": rpath, "size": int(size), "etag": etag,
                    "last_modified": lastmod, "rows": int(rows), "errs": int(errs),
                    "variant": variant})
    return out


def be_signed(b: bytes) -> int:
    """DECIMAL FLBA unscaled value: big-endian two's complement."""
    return int.from_bytes(b, "big", signed=True)


# ------------------------------------------------------ OPTIONAL column reader --


def read_optional_chunk(buf: bytes, col: dict, schema_el: dict, stats: dict | None = None):
    """Decode one OPTIONAL, non-repeated column chunk (max definition level 1).

    Returns a list with None for null slots and the decoded value (bytes / int) otherwise.
    """
    ptype = col["type"]
    if schema_el.get(1) != ptype:
        raise pq.ParquetError(f"{col['path']}: chunk type {ptype} differs from schema {schema_el.get(1)}")
    if schema_el.get(3) != 1:
        raise pq.ParquetError(f"{col['path']}: expected an OPTIONAL column")
    width = schema_el.get(2) if ptype == pq.FLBA else None
    if len(buf) != col["compressed"]:
        raise pq.ParquetError(f"{col['path']}: chunk buffer {len(buf)} B != total_compressed_size {col['compressed']}")
    codec = col["codec"]
    dictionary = None
    out: list = []
    pos, end = 0, len(buf)
    while len(out) < col["num_values"]:
        if pos >= end:
            raise pq.ParquetError(f"{col['path']}: chunk ended before num_values")
        reader = pq.CompactReader(buf, pos)
        ph = reader.struct()
        hlen = reader.pos - pos
        pt, unc, comp = ph[1], ph[2], ph[3]
        payload = buf[pos + hlen: pos + hlen + comp]
        if len(payload) != comp:
            raise pq.ParquetError(f"{col['path']}: page payload truncated")
        pos += hlen + comp
        if pt == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2) or dictionary is not None:
                raise pq.ParquetError("unsupported or repeated dictionary page")
            data = pq._decompress(codec, payload, unc)
            dictionary, dend = pq._plain_values(ptype, width, data, 0, dh[1])
            if dend != len(data):
                raise pq.ParquetError("dictionary page has trailing bytes")
            if stats is not None:
                stats["dictionary"] = stats.get("dictionary", 0) + 1
            continue
        if pt == 0:
            dh = ph[5]
            nvals, enc, dl_enc = dh[1], dh[2], dh[3]
            if dl_enc != 3:
                raise pq.ParquetError(f"unsupported definition level encoding {dl_enc}")
            body = pq._decompress(codec, payload, unc)
            if len(body) < 4:
                raise pq.ParquetError("v1 page too short for definition levels")
            dlen = struct.unpack_from("<I", body, 0)[0]
            if 4 + dlen > len(body):
                raise pq.ParquetError("v1 definition levels overrun the page")
            levels = pq.rle_hybrid_ints(body, 4, 4 + dlen, 1, nvals)
            vbody, vpos = body, 4 + dlen
            kind = "v1"
        elif pt == 3:
            dh = ph[8]
            nvals, nnull, nrows, enc, dlen, rlen = dh[1], dh.get(2, 0), dh[3], dh[4], dh[5], dh[6]
            if rlen != 0 or nrows != nvals:
                raise pq.ParquetError("repetition levels in a non-repeated column")
            if dlen + rlen > len(payload):
                raise pq.ParquetError("v2 level sections overrun the page")
            levels = pq.rle_hybrid_ints(payload, 0, dlen, 1, nvals)
            if nvals - sum(levels) != nnull:
                raise pq.ParquetError("v2 num_nulls disagrees with definition levels")
            rest = payload[dlen:]
            vbody = pq._decompress(codec, rest, unc - dlen) if dh.get(7, True) else bytes(rest)
            vpos = 0
            kind = "v2"
        else:
            raise pq.ParquetError(f"unsupported page type {pt}")
        if any(lv not in (0, 1) for lv in levels):
            raise pq.ParquetError("definition level out of range")
        npresent = sum(levels)
        if enc == 0:
            vals, vend = pq._plain_values(ptype, width, vbody, vpos, npresent)
            if vend != len(vbody):
                raise pq.ParquetError("PLAIN page has trailing bytes")
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise pq.ParquetError("dictionary-encoded page without dictionary")
            if npresent:
                if vpos >= len(vbody):
                    raise pq.ParquetError("dictionary page body missing index bit width")
                bw = vbody[vpos]
                if bw > 32:
                    raise pq.ParquetError("dictionary index bit width too large")
                idx = pq.rle_hybrid_ints(vbody, vpos + 1, len(vbody), bw, npresent)
                try:
                    vals = [dictionary[i] for i in idx]
                except IndexError:
                    raise pq.ParquetError("dictionary index out of range") from None
            else:
                vals = []
            ename = "dict"
        else:
            raise pq.ParquetError(f"unsupported value encoding {enc}")
        it = iter(vals)
        out.extend(next(it) if lv else None for lv in levels)
        if stats is not None:
            key = f"{kind}_{ename}"
            stats[key] = stats.get(key, 0) + 1
    if len(out) != col["num_values"]:
        raise pq.ParquetError(f"{col['path']}: value count mismatch")
    if pos != end:
        raise pq.ParquetError(f"{col['path']}: chunk has trailing bytes after the last page")
    return out


# -------------------------------------------------------------------- plan --


def validate_footer(footer: bytes, size: int, rows: int, errs: int, variant: str):
    """Validate one daily footer against the pinned values. Returns (schema, columns) or
    (schema, None) for an empty day."""
    meta = pq.parse_footer(footer)
    sch = pq.top_level_schema(meta)
    if variant not in VARIANTS:
        die(f"unknown schema variant {variant}")
    if tuple(sch) != VARIANTS[variant]:
        die(f"schema drift: columns {list(sch)} differ from pinned variant {variant}")
    lat = sch["latency_milliseconds"]
    # FLBA(5), REQUIRED, converted DECIMAL(5) scale 3 precision 10, logical DECIMAL(3, 10)
    if (lat.get(1) != pq.FLBA or lat.get(2) != 5 or lat.get(3) != 0 or lat.get(6) != 5
            or lat.get(7) != 3 or lat.get(8) != 10 or lat.get(10, {}).get(5) != {1: 3, 2: 10}):
        die(f"latency_milliseconds schema drift: {lat}")
    if sch["error"].get(1) != pq.BYTE_ARRAY or sch["error"].get(3) != 1:
        die(f"error column schema drift: {sch['error']}")
    if sch["meta_client_name"].get(1) != pq.BYTE_ARRAY or sch["meta_client_name"].get(3) != 0:
        die(f"meta_client_name schema drift: {sch['meta_client_name']}")
    if sch["protocol"].get(1) != pq.BYTE_ARRAY or sch["protocol"].get(3) != 0:
        die(f"protocol schema drift: {sch['protocol']}")
    rgs = pq.row_groups(meta)
    if len(rgs) != 1:
        die(f"expected exactly one row group, found {len(rgs)}")
    if meta[3] != rows or rgs[0]["num_rows"] != rows:
        die(f"row count {meta[3]} differs from pinned {rows}")
    if rows == 0:
        return sch, None
    cols = rgs[0]["columns"]
    data_end = size - len(footer)
    for name in FETCH + ("protocol",):
        c = cols[name]
        if c["codec"] != 6:
            die(f"{name}: codec {c['codec']} is not ZSTD")
        if c["num_values"] != rows:
            die(f"{name}: num_values {c['num_values']} != rows {rows}")
        if c["start"] < 4 or c["start"] + c["compressed"] > data_end or c["compressed"] <= 0:
            die(f"{name}: chunk range outside the data section")
    p = cols["protocol"]
    if p["stat_min"] != PROTOCOL or p["stat_max"] != PROTOCOL or p["null_count"] != 0:
        die(f"protocol is not {PROTOCOL!r} throughout: min={p['stat_min']!r} max={p['stat_max']!r}")
    if cols["error"]["null_count"] is None or rows - cols["error"]["null_count"] != errs:
        die(f"error non-null count {rows - (cols['error']['null_count'] or 0)} != pinned {errs}")
    if variant == "B":
        for name in VARIANT_B_NULL_COLUMNS:
            if cols[name]["null_count"] != rows:
                die(f"variant B column {name} is not entirely null")
    lc = cols["latency_milliseconds"]
    if lc["null_count"] not in (0, None) or lc["stat_min"] is None or lc["stat_max"] is None:
        die("latency_milliseconds statistics missing or non-zero null count")
    lo, hi = be_signed(lc["stat_min"]), be_signed(lc["stat_max"])
    if lo < 0 or hi >= U32:
        die(f"latency statistics [{lo}, {hi}] outside [0, 2^32) microseconds")
    return sch, cols


def cmd_footer_len(args):
    print(pq.footer_length(Path(args.tail8).read_bytes()))


def cmd_plan(args):
    _, cols = validate_footer(Path(args.footer).read_bytes(), args.size, args.rows, args.errs, args.variant)
    if cols is None:
        return
    for name in FETCH:
        c = cols[name]
        print(f"{name}\t{c['start']}\t{c['compressed']}")


# ------------------------------------------------------------ day decoding --


def load_day(day_dir: Path, size: int, rows: int, errs: int, variant: str):
    """Decode the fetched chunks of one day. Returns a dict with latency (list of int µs),
    error (list of None/bytes), sentry (list of str) and footer stats."""
    footer = (day_dir / "footer.bin").read_bytes()
    sch, cols = validate_footer(footer, size, rows, errs, variant)
    if cols is None:
        return None
    pages: dict = {}
    raw = {}
    for name in FETCH:
        buf = (day_dir / f"{name}.bin").read_bytes()
        if name == "error":
            raw[name] = read_optional_chunk(buf, cols[name], sch[name], pages)
        else:
            raw[name] = pq.read_chunk(buf, cols[name], sch[name], pages)
    lat = [be_signed(b) for b in raw["latency_milliseconds"]]
    lc = cols["latency_milliseconds"]
    if min(lat) != be_signed(lc["stat_min"]) or max(lat) != be_signed(lc["stat_max"]):
        die(f"{day_dir.name}: decoded latency range differs from footer statistics")
    if min(lat) < 0 or max(lat) >= U32:
        die(f"{day_dir.name}: latency outside uint32 range")
    nerr = sum(1 for e in raw["error"] if e is not None)
    if nerr != errs:
        die(f"{day_dir.name}: decoded {nerr} non-null errors, pinned {errs}")
    sentries = []
    for n in raw["meta_client_name"]:
        m = SENTRY_RE.match(n)
        if not m:
            die(f"{day_dir.name}: unexpected sentry name {n!r}")
        sentries.append(m.group(1).decode())
    fleet = set(sentries)
    if fleet != FLEET:
        die(f"{day_dir.name}: sentry fleet {sorted(fleet)} differs from the pinned four-sentry fleet")
    return {"latency": lat, "error": raw["error"], "sentry": sentries, "pages": pages}


def cmd_check(args):
    day = load_day(Path(args.day_dir), args.size, args.rows, args.errs, args.variant)
    if day is None:
        print(f"check {Path(args.day_dir).name}: empty day (0 rows)")
        return
    kept = sum(1 for e in day["error"] if e is None)
    print(f"check {Path(args.day_dir).name}: rows={len(day['latency'])} kept={kept} "
          f"errors={len(day['latency']) - kept} max_us={max(day['latency'])} pages={day['pages']}")


# ------------------------------------------------------------------ build --


def build_day(day: dict):
    """Build path: keep rows whose error is null, file order, pack '<I' via struct."""
    kept = [v for v, e in zip(day["latency"], day["error"]) if e is None]
    return kept, struct.pack(f"<{len(kept)}I", *kept)


def cmd_build(args):
    recipe_dir = Path(args.recipe_dir)
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_rows = []
    per_day = {}
    err_hist = collections.Counter()
    sentry_tot = collections.Counter()
    empty_days = []
    tot_rows = tot_err = tot_kept = below2 = 0
    for d in read_dates(recipe_dir):
        day = load_day(downloads / d["date"], d["size"], d["rows"], d["errs"], d["variant"])
        if day is None:
            empty_days.append(d["date"])
            per_day[d["date"]] = {"rows": 0, "error_rows": 0, "kept": 0}
            continue
        kept, blob = build_day(day)
        if not kept:
            die(f"{d['date']}: no rows left after dropping error rows")
        path = out_dir / f"{d['date']}.bin"
        path.write_bytes(blob)
        rel = path.relative_to(data_root).as_posix()
        nerr = len(day["latency"]) - len(kept)
        for e in day["error"]:
            if e is not None:
                err_hist[e.decode("utf-8", "replace")] += 1
        sc = collections.Counter(s for s, e in zip(day["sentry"], day["error"]) if e is None)
        sentry_tot.update(sc)
        b2 = sum(1 for v in kept if v < 2000)
        below2 += b2
        tot_rows += len(day["latency"])
        tot_err += nerr
        tot_kept += len(kept)
        per_day[d["date"]] = {"rows": len(day["latency"]), "error_rows": nerr, "kept": len(kept),
                              "below_2ms": b2, "kept_by_sentry": dict(sorted(sc.items())),
                              "pages": day["pages"]}
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(kept),
            "date": d["date"], "source_rows": len(day["latency"]), "error_rows_dropped": nerr,
            "min": min(kept), "max": max(kept), "sha256": hashlib.sha256(blob).hexdigest(),
        })
        print(f"{d['date']} rows={len(day['latency'])} errors={nerr} kept={len(kept)}")
    idx_path = Path(args.index)
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    with idx_path.open("w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "pinned_days": len(per_day), "samples": len(index_rows),
        "empty_days": empty_days, "source_rows": tot_rows, "error_rows_dropped": tot_err,
        "values": tot_kept, "bytes": 4 * tot_kept,
        "kept_below_2ms": below2, "kept_below_2ms_fraction": round(below2 / tot_kept, 6) if tot_kept else 0,
        "kept_by_sentry": dict(sorted(sentry_tot.items())),
        "error_messages": dict(err_hist.most_common()), "per_day": per_day,
    }
    st_path = Path(args.stats)
    st_path.parent.mkdir(parents=True, exist_ok=True)
    st_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"build samples={len(index_rows)} values={tot_kept} bytes={4 * tot_kept} "
          f"source_rows={tot_rows} error_rows_dropped={tot_err} empty_days={len(empty_days)} "
          f"below_2ms_fraction={stats['kept_below_2ms_fraction']}")


# ----------------------------------------------------------------- verify --


def verify_day(day: dict):
    """Independent path: filter on the decoded error strings, convert FLBA via sign-extended
    '>q' unpacking, pack with array-free bytes join."""
    out = bytearray()
    vals = []
    for raw_b, e in zip(day["raw_latency"], day["error"]):
        if e is not None:
            continue
        v = struct.unpack(">q", (b"\xff\xff\xff" if raw_b[0] & 0x80 else b"\x00\x00\x00") + raw_b)[0]
        if not 0 <= v < U32:
            die("latency outside uint32 range in verify path")
        vals.append(v)
        out += v.to_bytes(4, "little")
    return vals, bytes(out)


def cmd_verify(args):
    recipe_dir = Path(args.recipe_dir)
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        die("manifest must declare exactly one primary series latency_us_u32")
    ser = series[0]
    for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little")):
        if ser.get(k) != v:
            die(f"manifest series {k}={ser.get(k)!r}, expected {v!r}")
    index = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        die("duplicate sample_path in index")
    stats = json.loads(Path(args.stats).read_text())
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.relative_to(data_root).as_posix() for p in out_dir.glob("*.bin"))
    if on_disk != sorted(by_path):
        die("sample files on disk differ from the index")
    dates = read_dates(recipe_dir)
    expect_days = [d for d in dates if d["rows"] > 0]
    if len(index) != len(expect_days):
        die(f"index has {len(index)} samples, expected one per non-empty pinned day ({len(expect_days)})")
    all_distinct = set()
    counts = []
    tot_vals = tot_err = tot_rows = over16 = 0
    for d in expect_days:
        day_dir = downloads / d["date"]
        footer = (day_dir / "footer.bin").read_bytes()
        sch, cols = validate_footer(footer, d["size"], d["rows"], d["errs"], d["variant"])
        lat_raw = pq.read_chunk((day_dir / "latency_milliseconds.bin").read_bytes(),
                                cols["latency_milliseconds"], sch["latency_milliseconds"])
        err = read_optional_chunk((day_dir / "error.bin").read_bytes(), cols["error"], sch["error"])
        if any(len(b) != 5 for b in lat_raw):
            die(f"{d['date']}: latency FLBA width is not 5")
        vals, blob = verify_day({"raw_latency": lat_raw, "error": err})
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{d['date']}.bin"
        r = by_path.get(rel)
        if r is None:
            die(f"{d['date']}: sample missing from index")
        disk = (data_root / rel).read_bytes()
        if disk != blob:
            die(f"{d['date']}: sample bytes differ from the independent re-derivation")
        nerr = d["rows"] - len(vals)
        if nerr != d["errs"]:
            die(f"{d['date']}: dropped {nerr} error rows, pinned {d['errs']}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(blob), "value_count": len(vals), "date": d["date"],
                "source_rows": d["rows"], "error_rows_dropped": nerr, "min": min(vals),
                "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                die(f"{d['date']}: index field {k}={r.get(k)!r}, expected {v!r}")
        # degeneracy checks per sample
        c = collections.Counter(vals)
        top = c.most_common(1)[0][1]
        if len(c) < 2:
            die(f"{d['date']}: constant sample")
        if top / len(vals) >= 0.5:
            die(f"{d['date']}: one value fills {top / len(vals):.1%} of the sample")
        if len(c) < 0.2 * len(vals):
            die(f"{d['date']}: only {len(c)} distinct values in {len(vals)}")
        all_distinct.update(c)
        counts.append(len(vals))
        tot_vals += len(vals)
        tot_err += nerr
        tot_rows += d["rows"]
        over16 += sum(1 for v in vals if v > 0xFFFF)
    if stats.get("values") != tot_vals or stats.get("error_rows_dropped") != tot_err \
            or stats.get("source_rows") != tot_rows or stats.get("samples") != len(index):
        die("ingest_stats.json totals differ from the re-derivation")
    empty = [d["date"] for d in dates if d["rows"] == 0]
    if stats.get("empty_days") != empty:
        die("ingest_stats.json empty_days differ from dates.tsv")
    total_bytes = 4 * tot_vals
    if ser.get("sample_count") != len(index) or ser.get("total_size_bytes") != total_bytes:
        die(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
            f"!= realized {len(index)}/{total_bytes}")
    med = statistics.median(counts)
    if tot_vals < 10_000 and total_bytes < 100_000:
        die("below the aggregate floor")
    if med < 1000:
        die(f"median sample {med} values is below 1000")
    if total_bytes > 1_000_000_000:
        die("primary output exceeds 1 GB")
    if len(all_distinct) < 100_000:
        die(f"only {len(all_distinct)} distinct values overall")
    if over16 / tot_vals < 0.10:
        die(f"only {over16 / tot_vals:.1%} of values use the upper 16 bits (hollow 32-bit)")
    print(f"verify ok samples={len(index)} values={tot_vals} bytes={total_bytes} median={med} "
          f"distinct={len(all_distinct)} over_u16={over16 / tot_vals:.3f} error_rows_dropped={tot_err} "
          f"empty_days={len(empty)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-len")
    p.add_argument("tail8")
    p.set_defaults(fn=cmd_footer_len)
    for name, fn, first in (("plan", cmd_plan, "footer"), ("check", cmd_check, "day_dir")):
        p = sub.add_parser(name)
        p.add_argument(first)
        p.add_argument("size", type=int)
        p.add_argument("rows", type=int)
        p.add_argument("errs", type=int)
        p.add_argument("variant")
        p.set_defaults(fn=fn)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        for a in ("--recipe-dir", "--downloads", "--data-root", "--index", "--stats"):
            p.add_argument(a, required=True)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    try:
        args.fn(args)
    except pq.ParquetError as e:
        die(str(e))


if __name__ == "__main__":
    main()
