#!/usr/bin/env python3
"""Semantic validation of the NSO drive-torque downloads (called by download.sh).

  download_check.py license <datagov.html>
  download_check.py listing <s3_listing.xml> <recipe_dir>
  download_check.py day <data_root> <recipe_dir> <date>     # writes <date>.ok.json
  download_check.py quick <data_root> <recipe_dir> <date>   # exit 0 if an earlier day check still holds
  download_check.py summary <data_root> <recipe_dir>
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nso_common as C  # noqa: E402
import nso_pq as P  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def cmd_license(path):
    text = html.unescape(Path(path).read_text(encoding="utf-8", errors="replace"))
    for needle in ("https://creativecommons.org/licenses/by/4.0/", "10.25984/2001061", "Parabolic Trough"):
        if needle not in text:
            raise SystemExit(f"FATAL: data.gov catalog page lacks {needle!r}")
    print("license ok: data.gov lists CC BY 4.0 for DOI 10.25984/2001061")


def cmd_listing(path, recipe_dir):
    x = Path(path).read_text(encoding="utf-8")
    if "<IsTruncated>false</IsTruncated>" not in x:
        raise SystemExit("FATAL: S3 listing truncated or malformed")
    objs = {}
    for key, etag, size in re.findall(
        r"<Contents><Key>(.*?)</Key><LastModified>.*?</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>", x
    ):
        objs[key] = (html.unescape(etag).strip('"'), int(size))
    days = C.load_days(recipe_dir)
    for r in days:
        got = objs.get(r["key"])
        if got is None:
            raise SystemExit(f"FATAL: pinned key missing from listing: {r['key']}")
        if got != (r["etag"], r["size"]):
            raise SystemExit(f"FATAL: {r['key']} changed upstream: listing {got}, pinned {(r['etag'], r['size'])}")
    print(f"listing ok: {len(objs)} loads_20Hz keys; all {len(days)} pinned keys match size and ETag")


def day_row(recipe_dir, date):
    for r in C.load_days(recipe_dir):
        if r["date"] == date:
            return r
    raise SystemExit(f"FATAL: date {date} not pinned")


def cmd_day(data_root, recipe_dir, date):
    r = day_row(recipe_dir, date)
    p = C.paths(data_root, date)
    tail = p["tail"].read_bytes()
    if len(tail) != r["footer_len"] + 8:
        raise SystemExit(f"FATAL: {date}: footer tail is {len(tail)} bytes, expected {r['footer_len'] + 8}")
    meta = P.parse_footer(tail, r["size"])
    info = P.column_info(meta, C.COLUMN)
    C.check_info(info, r)
    chunk = p["chunk"].read_bytes()
    values, stats = P.decode_double_chunk(chunk, info)
    kept, n_null, n_nan = P.kept_values(values)
    if n_null != r["null_count"]:
        raise SystemExit(f"FATAL: {date}: decoded {n_null} nulls, footer says {r['null_count']}")
    if len(kept) == 0:
        raise SystemExit(f"FATAL: {date}: column is all null/NaN")
    if min(kept) != r["stat_min"] or max(kept) != r["stat_max"]:
        raise SystemExit(f"FATAL: {date}: decoded min/max {min(kept)}/{max(kept)} != footer statistics")
    distinct = len({struct.pack("<d", v) for v in kept})
    if distinct < C.MIN_DISTINCT:
        raise SystemExit(f"FATAL: {date}: only {distinct} distinct values (degenerate day)")
    ok = {
        "date": date,
        "key": r["key"],
        "tail_sha256": sha256(p["tail"]),
        "chunk_sha256": sha256(p["chunk"]),
        "chunk_bytes": len(chunk),
        "rows": len(values),
        "nulls": n_null,
        "nans": n_nan,
        "kept": len(kept),
        "distinct_bit_patterns": distinct,
        "pages": {str(k): v for k, v in stats["pages"].items()},
        "encodings": {str(k): v for k, v in stats["encodings"].items()},
        "dictionary_size": stats["dictionary_size"],
    }
    tmp = p["ok"].with_suffix(".tmp")
    tmp.write_text(json.dumps(ok, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p["ok"])
    print(f"day ok: {date} rows={len(values)} nulls={n_null} nans={n_nan} kept={len(kept)} distinct={distinct}")


def cmd_quick(data_root, recipe_dir, date):
    r = day_row(recipe_dir, date)
    p = C.paths(data_root, date)
    try:
        ok = json.loads(p["ok"].read_text(encoding="utf-8"))
        good = (
            ok.get("key") == r["key"]
            and p["tail"].stat().st_size == r["footer_len"] + 8
            and p["chunk"].stat().st_size == r["chunk_len"]
            and sha256(p["tail"]) == ok["tail_sha256"]
            and sha256(p["chunk"]) == ok["chunk_sha256"]
        )
    except (OSError, ValueError, KeyError):
        good = False
    raise SystemExit(0 if good else 1)


def cmd_summary(data_root, recipe_dir):
    days = C.load_days(recipe_dir)
    out = []
    for r in days:
        p = C.paths(data_root, r["date"])
        out.append(json.loads(p["ok"].read_text(encoding="utf-8")))
    dl = Path(data_root) / "downloads" / C.DATASET_ID
    (dl / "meta" / "download_summary.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    kept = sum(o["kept"] for o in out)
    print(f"summary: {len(out)} days, {sum(o['chunk_bytes'] for o in out)} chunk bytes, {kept} kept values ({kept * 8} output bytes)")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        raise SystemExit(__doc__)
    {"license": cmd_license, "listing": cmd_listing, "day": cmd_day, "quick": cmd_quick, "summary": cmd_summary}[a[0]](*a[1:])
