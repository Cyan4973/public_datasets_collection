#!/usr/bin/env python3
"""FHWA HPMS 2023 full-submission section AADT -> uint32 LE samples.

Subcommands
  page    validate one downloaded ArcGIS query page (used by download.sh)
  meta    validate the services listing / layer JSON / NTAD metadata
  build   decode all local pages, sort each state by (routeid, beginpoint,
          objectid), drop aadt==0, write one uint32 LE sample per state
  verify  independently re-derive every sample and check index + manifest

Pure standard library. No network I/O.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import sys
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "fhwa_hpms2023_road_section_aadt_u32"
SERIES_ID = "hpms_section_aadt_u32"
DATA_YEAR = 2023
PAGE_SIZE = 10000
OUT_FIELDS = ("objectid", "routeid", "beginpoint", "endpoint", "aadt", "datayear", "stateid")
U32_MAX = 2**32 - 1
DIGITS = re.compile(r"[0-9]{1,10}")


class PageError(Exception):
    pass


class ServerError(PageError):
    pass


def read_states(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        for key in ("state_fips", "total_features", "expected_nonnull_rows", "expected_zero_rows",
                    "expected_dup_rows"):
            row[key] = int(row[key])
        if row["aadt_field_type"] not in ("int", "string"):
            raise SystemExit(f"bad aadt_field_type in states.tsv: {row}")
        rows.append(row)
    if len(rows) != 52 or len({r["state"] for r in rows}) != 52:
        raise SystemExit(f"states.tsv must list 52 distinct layers, got {len(rows)}")
    return rows


def load_json_maybe_gzip(path: Path):
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def parse_page(path: Path, prev_oid: int, aadt_type: str, fips: int) -> tuple[list[tuple], bool]:
    """Strictly validate a page. Returns (records, exceeded_transfer_limit).

    record = (objectid, routeid, beginpoint, endpoint, aadt_raw)
    """
    try:
        doc = load_json_maybe_gzip(path)
    except Exception as exc:  # truncated gzip, HTML error page, bad JSON
        raise PageError(f"{path.name}: not a JSON page ({exc.__class__.__name__}: {exc})")
    if not isinstance(doc, dict):
        raise PageError(f"{path.name}: top level is not an object")
    if "error" in doc:
        raise ServerError(f"{path.name}: server error {doc['error']}")
    feats = doc.get("features")
    if not isinstance(feats, list):
        raise PageError(f"{path.name}: no features list")
    if doc.get("objectIdFieldName") != "objectid":
        raise PageError(f"{path.name}: unexpected objectIdFieldName {doc.get('objectIdFieldName')!r}")
    if len(feats) > PAGE_SIZE:
        raise PageError(f"{path.name}: {len(feats)} features exceeds page size")
    exceeded = bool(doc.get("exceededTransferLimit", False))
    out = []
    last = prev_oid
    for feat in feats:
        attrs = feat.get("attributes") if isinstance(feat, dict) else None
        if not isinstance(attrs, dict) or set(attrs) != set(OUT_FIELDS):
            raise PageError(f"{path.name}: unexpected attribute set {sorted(attrs) if isinstance(attrs, dict) else attrs!r}")
        oid = attrs["objectid"]
        if type(oid) is not int or oid <= last:
            raise PageError(f"{path.name}: objectid {oid!r} not strictly increasing after {last}")
        last = oid
        if attrs["datayear"] != DATA_YEAR:
            raise PageError(f"{path.name}: oid {oid} datayear {attrs['datayear']!r}")
        if attrs["stateid"] != fips:
            raise PageError(f"{path.name}: oid {oid} stateid {attrs['stateid']!r} != {fips}")
        rid = attrs["routeid"]
        if not isinstance(rid, str) or not rid:
            raise PageError(f"{path.name}: oid {oid} bad routeid {rid!r}")
        bp, ep = attrs["beginpoint"], attrs["endpoint"]
        for v in (bp, ep):
            if v is not None and (type(v) not in (int, float) or not math.isfinite(v)):
                raise PageError(f"{path.name}: oid {oid} bad milepoint {v!r}")
        a = attrs["aadt"]
        if aadt_type == "int":
            if type(a) is not int:
                raise PageError(f"{path.name}: oid {oid} aadt {a!r} is not an integer")
        else:
            if not isinstance(a, str) or not DIGITS.fullmatch(a):
                raise PageError(f"{path.name}: oid {oid} aadt string {a!r} is not a plain decimal integer")
        out.append((oid, rid, bp, ep, a))
    return out, exceeded


def cmd_page(args) -> int:
    try:
        recs, exceeded = parse_page(Path(args.file), args.prev_oid, args.aadt_type, args.fips)
    except ServerError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except PageError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    last = recs[-1][0] if recs else args.prev_oid
    print(len(recs), last, 1 if exceeded else 0)
    return 0


def cmd_meta(args) -> int:
    states = read_states(Path(args.states))
    meta = Path(args.meta_dir)
    services = load_json_maybe_gzip(meta / "hosted_services.json")
    names = {(s.get("name"), s.get("type")) for s in services.get("services", [])}
    missing = [r["service"] for r in states if (f"Hosted/{r['service']}", "FeatureServer") not in names]
    if missing:
        print(f"services missing from Hosted listing: {missing}", file=sys.stderr)
        return 1
    xml = (meta / "USDOT_BTS_NTAD_HPMS_2023.xml").read_text(encoding="utf-8", errors="replace")
    if "Highway Performance Monitoring System 2023" not in xml or "unrestricted public use" not in xml:
        print("NTAD metadata XML lacks the expected title / useLimitation text", file=sys.stderr)
        return 1
    for r in states:
        layer = load_json_maybe_gzip(meta / f"{r['service']}_layer.json")
        # The layer name normally equals the service name; Georgia's service
        # HPMS_FULL_GA3_2023 exposes a layer named HPMS_FULL_GA_2023. The
        # pinned serviceItemId is the authoritative identity check.
        ok_names = {r["service"], f"HPMS_FULL_{r['state']}_2023"}
        if layer.get("name") not in ok_names or layer.get("serviceItemId") != r["service_item_id"]:
            print(f"{r['state']}: layer name/item mismatch {layer.get('name')} {layer.get('serviceItemId')}", file=sys.stderr)
            return 1
        types = {f["name"]: f["type"] for f in layer.get("fields", [])}
        want_aadt = "esriFieldTypeInteger" if r["aadt_field_type"] == "int" else "esriFieldTypeString"
        expect = {"objectid": "esriFieldTypeOID", "routeid": "esriFieldTypeString",
                  "beginpoint": "esriFieldTypeDouble", "endpoint": "esriFieldTypeDouble", "aadt": want_aadt}
        bad = {k: types.get(k) for k, v in expect.items() if types.get(k) != v}
        if bad or "datayear" not in types or "stateid" not in types:
            print(f"{r['state']}: unexpected field types {bad}", file=sys.stderr)
            return 1
        if not layer.get("advancedQueryCapabilities", {}).get("supportsPagination"):
            print(f"{r['state']}: layer does not advertise pagination", file=sys.stderr)
            return 1
    print(f"meta ok: {len(states)} layers")
    return 0


def page_files(state_dir: Path) -> list[Path]:
    files = sorted(state_dir.glob("page_*.json.gz"))
    for i, f in enumerate(files):
        if f.name != f"page_{i:05d}.json.gz":
            raise SystemExit(f"non-contiguous page files in {state_dir}: {f.name}")
    return files


def decode_state(dl_dir: Path, row: dict) -> tuple[list[int], dict]:
    """Build-side decode of one state. Returns (values in output order, stats)."""
    sdir = dl_dir / row["state"]
    if not (sdir / "complete.json").is_file():
        raise SystemExit(f"{row['state']}: download incomplete (no complete.json)")
    recs = []
    prev = 0
    for f in page_files(sdir):
        page, _ = parse_page(f, prev, row["aadt_field_type"], row["state_fips"])
        if page:
            prev = page[-1][0]
        recs.extend(page)
    if len(recs) != row["expected_nonnull_rows"]:
        raise SystemExit(f"{row['state']}: {len(recs)} rows != pinned {row['expected_nonnull_rows']}")
    if len({r[0] for r in recs}) != len(recs):
        raise SystemExit(f"{row['state']}: duplicate objectids")
    null_mp = sum(1 for r in recs if r[2] is None)
    recs.sort(key=lambda r: (r[1], -math.inf if r[2] is None else r[2], r[0]))
    values = []
    zeros = 0
    dups = 0
    seen_sections = set()
    leading_zero_strings = 0
    for r in recs:
        a = r[4]
        if isinstance(a, str):
            if len(a) > 1 and a[0] == "0":
                leading_zero_strings += 1
            a = int(a, 10)
        if a < 0 or a > U32_MAX:
            raise SystemExit(f"{row['state']}: oid {r[0]} aadt {a} outside uint32")
        if a == 0:
            zeros += 1
            continue
        # Exact duplicate section records (same routeid, beginpoint, endpoint
        # and AADT): keep the first in sort order (lowest objectid), drop the rest.
        sec = (r[1], r[2], r[3], a)
        if sec in seen_sections:
            dups += 1
            continue
        seen_sections.add(sec)
        values.append(a)
    if zeros != row["expected_zero_rows"]:
        raise SystemExit(f"{row['state']}: {zeros} aadt==0 rows != pinned {row['expected_zero_rows']}")
    if dups != row["expected_dup_rows"]:
        raise SystemExit(f"{row['state']}: {dups} exact duplicate rows != pinned {row['expected_dup_rows']}")
    # Section-structure diagnostics on the downloaded rows (before dedupe).
    keys = {}
    for r in recs:
        k = (r[1], r[2], r[3])
        keys[k] = keys.get(k, 0) + 1
    dup_keys = sum(c - 1 for c in keys.values() if c > 1)
    overlaps = 0
    reach = None
    cur = None
    for r in recs:
        if r[2] is None or r[3] is None:
            continue
        if r[1] != cur:
            cur, reach = r[1], r[3]
            continue
        if r[2] < reach - 1e-9:
            overlaps += 1
        reach = max(reach, r[3])
    runs = 1 + sum(1 for i in range(1, len(values)) if values[i] != values[i - 1]) if values else 0
    stats = {
        "state": row["state"],
        "service": row["service"],
        "total_features": row["total_features"],
        "null_or_NULL_string_rows_excluded_server_side": row["total_features"] - row["expected_nonnull_rows"],
        "downloaded_rows": len(recs),
        "aadt_zero_rows_dropped": zeros,
        "exact_duplicate_section_rows_dropped": dups,
        "values_written": len(values),
        "routes": len({r[1] for r in recs}),
        "rows_with_null_beginpoint": null_mp,
        "exact_duplicate_route_interval_rows": dup_keys,
        "overlapping_interval_rows": overlaps,
        "leading_zero_aadt_strings": leading_zero_strings,
        "min": min(values), "max": max(values),
        "values_above_65535": sum(1 for v in values if v > 65535),
        "distinct_values": len(set(values)),
        "mean_run_length": round(len(values) / runs, 3) if runs else 0,
    }
    return values, stats


def pack_u32le(values: list[int]) -> bytes:
    arr = array("I", values)
    if arr.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def cmd_build(args) -> int:
    root = Path(args.repo_root) / args.data_dir
    states = read_states(Path(args.states))
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows, all_stats = [], []
    total_vals = 0
    for row in states:
        values, stats = decode_state(dl, row)
        data = pack_u32le(values)
        path = out_dir / f"{row['state']}.bin"
        path.write_bytes(data)
        rel = path.relative_to(root).as_posix()
        stats["sha256"] = hashlib.sha256(data).hexdigest()
        all_stats.append(stats)
        total_vals += len(values)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(values),
            "state": row["state"], "source_service": row["service"],
            "min": stats["min"], "max": stats["max"], "sha256": stats["sha256"],
        })
        print(f"{row['state']}: rows={stats['downloaded_rows']} zeros_dropped={stats['aadt_zero_rows_dropped']} "
              f"dups_dropped={stats['exact_duplicate_section_rows_dropped']} values={len(values)} max={stats['max']} >65535={stats['values_above_65535']} "
              f"dup_keys={stats['exact_duplicate_route_interval_rows']} overlaps={stats['overlapping_interval_rows']} "
              f"mean_run={stats['mean_run_length']}")
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (flt_dir / "build_stats.json").write_text(json.dumps({
        "samples": len(index_rows), "values": total_vals, "bytes": 4 * total_vals,
        "aadt_zero_rows_dropped": sum(s["aadt_zero_rows_dropped"] for s in all_stats),
        "exact_duplicate_section_rows_dropped": sum(s["exact_duplicate_section_rows_dropped"] for s in all_stats),
        "null_rows_excluded": sum(s["null_or_NULL_string_rows_excluded_server_side"] for s in all_stats),
        "exact_duplicate_route_interval_rows": sum(s["exact_duplicate_route_interval_rows"] for s in all_stats),
        "overlapping_interval_rows": sum(s["overlapping_interval_rows"] for s in all_stats),
        "values_above_65535": sum(s["values_above_65535"] for s in all_stats),
        "per_state": all_stats,
    }, indent=1) + "\n", encoding="utf-8")
    print(f"build total samples={len(index_rows)} values={total_vals} bytes={4 * total_vals}")
    return 0


def verify_rederive(dl: Path, row: dict) -> bytes:
    """Independent re-derivation: plain json walk, own filtering and sort."""
    sdir = dl / row["state"]
    rows = []
    seen = set()
    for f in sorted(sdir.glob("page_*.json.gz")):
        raw = f.read_bytes()
        doc = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        for feat in doc["features"]:
            a = feat["attributes"]
            oid = a["objectid"]
            assert oid not in seen, f"{row['state']}: duplicate objectid {oid}"
            seen.add(oid)
            v = a["aadt"]
            if row["aadt_field_type"] == "string":
                assert re.fullmatch(r"\d+", v), f"{row['state']}: bad aadt string {v!r}"
                v = int(v)
            assert isinstance(v, int) and 0 <= v <= U32_MAX, f"{row['state']}: bad aadt {v!r}"
            bp = a["beginpoint"]
            ep = a["endpoint"]
            rows.append((a["routeid"], float("-inf") if bp is None else float(bp), oid, v,
                         None if ep is None else float(ep)))
    assert len(rows) == row["expected_nonnull_rows"], f"{row['state']}: {len(rows)} rows != pinned"
    rows.sort()
    nonzero = [r for r in rows if r[3] != 0]
    assert len(rows) - len(nonzero) == row["expected_zero_rows"], f"{row['state']}: zero-row count mismatch"
    kept, first = [], {}
    for r in nonzero:
        key = (r[0], r[1], r[4], r[3])
        if key not in first:
            first[key] = r[2]
            kept.append(r[3])
        else:
            assert first[key] < r[2], f"{row['state']}: duplicate kept out of objectid order"
    assert len(nonzero) - len(kept) == row["expected_dup_rows"], f"{row['state']}: duplicate-row count mismatch"
    return b"".join(v.to_bytes(4, "little") for v in kept)


def cmd_verify(args) -> int:
    import tomllib

    root = Path(args.repo_root) / args.data_dir
    states = read_states(Path(args.states))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    dl = root / "downloads" / DATASET_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(index) == len(states), f"index has {len(index)} rows, expected {len(states)}"
    by_state = {r["state"]: r for r in index}
    assert set(by_state) == {s["state"] for s in states}, "index states differ from states.tsv"
    total_vals = total_bytes = 0
    hashes = set()
    sizes = []
    above16 = 0
    for row in states:
        ir = by_state[row["state"]]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            assert ir[k] == v, f"{row['state']}: index {k}={ir[k]!r}"
        path = root / ir["sample_path"]
        assert ir["sample_path"] == f"samples/{DATASET_ID}/{SERIES_ID}/{row['state']}.bin"
        data = path.read_bytes()
        assert len(data) == ir["sample_size_bytes"] == 4 * ir["value_count"], f"{row['state']}: size mismatch"
        expect = verify_rederive(dl, row)
        assert data == expect, f"{row['state']}: sample bytes differ from independent re-derivation"
        vals = array("I")
        vals.frombytes(data)
        if sys.byteorder != "little":
            vals.byteswap()
        n = len(vals)
        assert n >= 1000, f"{row['state']}: only {n} values"
        lo, hi = min(vals), max(vals)
        assert lo >= 1, f"{row['state']}: zero survived the missing-value policy"
        assert hi > lo, f"{row['state']}: constant sample"
        assert ir["min"] == lo and ir["max"] == hi, f"{row['state']}: index min/max mismatch"
        counts = Counter(vals)
        distinct = len(counts)
        assert distinct >= 100, f"{row['state']}: only {distinct} distinct values (degenerate)"
        top = counts.most_common(1)[0][1]
        assert top / n < 0.8, f"{row['state']}: one value fills >=80% of the sample"
        h = hashlib.sha256(data).hexdigest()
        assert h == ir["sha256"] and h not in hashes, f"{row['state']}: hash mismatch or duplicate sample"
        hashes.add(h)
        above16 += sum(1 for v in vals if v > 65535)
        total_vals += n
        total_bytes += len(data)
        sizes.append(n)
        print(f"verify {row['state']}: values={n} min={lo} max={hi} distinct={distinct} ok")
    assert above16 > 0, "no value exceeds 16 bits; width would be hollow"
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    assert len(prim) == 1 and prim[0]["id"] == SERIES_ID
    assert prim[0]["sample_count"] == len(index), f"manifest sample_count {prim[0]['sample_count']} != {len(index)}"
    assert prim[0]["total_size_bytes"] == total_bytes, f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {total_bytes}"
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    assert total_vals >= 10000 and median >= 1000
    print(f"verify total samples={len(index)} values={total_vals} bytes={total_bytes} "
          f"median_values={median} values_above_65535={above16} ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("page")
    p.add_argument("file")
    p.add_argument("prev_oid", type=int)
    p.add_argument("aadt_type", choices=["int", "string"])
    p.add_argument("fips", type=int)
    m = sub.add_parser("meta")
    m.add_argument("--states", required=True)
    m.add_argument("--meta-dir", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--states", required=True)
        s.add_argument("--manifest", default="")
    args = ap.parse_args()
    return {"page": cmd_page, "meta": cmd_meta, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
