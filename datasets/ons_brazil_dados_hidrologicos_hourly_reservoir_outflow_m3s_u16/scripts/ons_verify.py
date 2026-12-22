"""Independent verification of the reservoir-outflow uint16 samples.

* every sample is re-derived from its parquet file with a separately written
  value policy (float.is_integer + range test, struct packing) and compared
  byte for byte; index counters are recomputed
* the 2019_01, 2023_06 and 2026_10 samples are re-derived from the official
  CSV serializations (text parse, Decimal) without the parquet decoder
* local inputs must match downloads/<id>/observed_pins.tsv (sha256); inputs
  that differ from the discovery pins in sources.tsv are reported as revisions
* index fields, min/max from the stored uint16, degeneracy guards, duplicate
  samples and manifest totals are checked
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16"
SERIES_ID = "ons_reservoir_outflow_m3s_u16"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print("ERROR:", msg)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tsv(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def parquet_values(path: str):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - (4 << 20)))
        meta, _ = minipq.read_footer(fh.read(), size)
        info = minipq.describe(meta)
        leaf = [x for x in info["leaves"] if x["name"] == "val_vazaodefluente"]
        col = [c for c in info["row_groups"][0]["columns"] if c["path"] == "val_vazaodefluente"]
        if len(leaf) != 1 or len(col) != 1 or col[0]["type"] != 5:
            raise ValueError(f"{path}: val_vazaodefluente is not a single DOUBLE column")
        return list(minipq.iter_column(fh, col[0], leaf[0]["repetition"])), info["num_rows"]


def policy_from_floats(cells):
    keep, c = [], {"missing": 0, "nonint": 0, "negative": 0, "over": 0}
    for v in cells:
        if v is None:
            c["missing"] += 1
        elif not (isinstance(v, float) and v.is_integer()):
            c["nonint"] += 1
        elif v < 0.0:
            c["negative"] += 1
        elif v >= 65536.0:
            c["over"] += 1
        else:
            keep.append(int(v))
    return keep, c


def policy_from_csv(path: str):
    text = open(path, "rb").read().decode("utf-8-sig")
    rd = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip() for h in next(rd)]
    ci = header.index("val_vazaodefluente")
    keep, c, rows = [], {"missing": 0, "nonint": 0, "negative": 0, "over": 0}, 0
    for row in rd:
        rows += 1
        cell = row[ci].strip().replace(",", ".")
        if cell == "":
            c["missing"] += 1
            continue
        try:
            d = Decimal(cell)
        except InvalidOperation:
            raise ValueError(f"{path}: unparseable value {cell!r}")
        if d != d.to_integral_value():
            c["nonint"] += 1
        elif d < 0:
            c["negative"] += 1
        elif d > 65535:
            c["over"] += 1
        else:
            keep.append(int(d))
    return keep, c, rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)

    disc = {(r["kind"], r["month"]): r for r in tsv(a.sources)}
    obs = {(r["kind"], r["month"]): r for r in tsv(os.path.join(dl, "observed_pins.tsv"))}
    if set(disc) != set(obs):
        err("observed_pins.tsv resources differ from sources.tsv")
    revised = set()
    for key, o in obs.items():
        p = os.path.join(dl, o["file"])
        if not os.path.isfile(p) or sha256(p) != o["sha256"]:
            err(f"{o['file']}: missing or sha256 differs from observed_pins.tsv")
        d = disc.get(key)
        if d and (d["size"] != o["bytes"] or d["etag"] != o["etag"]):
            revised.add(key)
            warnings.append(f"{o['file']} revised upstream vs discovery pin ({d['size']}/{d['etag']} -> {o['bytes']}/{o['etag']})")

    index = [json.loads(line) for line in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    months = sorted(m for (k, m) in disc if k == "parquet")
    if [r["month"] for r in index] != months:
        err(f"index months {len(index)} != pinned parquet months {len(months)}")
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        err("sample directory content does not match the index")

    digests = {}
    by_month = {}
    for r in index:
        m = r["month"]
        for k in REQUIRED:
            if k not in r:
                err(f"{m}: index missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            err(f"{m}: index type fields wrong")
        sp = os.path.join(root, r["sample_path"])
        blob = open(sp, "rb").read()
        if len(blob) != r["sample_size_bytes"] or len(blob) != 2 * r["value_count"]:
            err(f"{m}: sample size mismatch")
        vals = struct.unpack(f"<{len(blob) // 2}H", blob)
        by_month[m] = blob
        digests.setdefault(hashlib.sha256(blob).hexdigest(), []).append(m)
        if min(vals) != r["min"] or max(vals) != r["max"]:
            err(f"{m}: index min/max differ from stored values")
        distinct = len(set(vals))
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        mode = max(hist.values()) / len(vals)
        if distinct != r["distinct_values"] or distinct < 1000 or mode > 0.5 or len(vals) < 50_000:
            err(f"{m}: degenerate or inconsistent ({len(vals)} values, {distinct} distinct, mode {mode:.3f})")
        # re-derive from parquet
        o = obs[("parquet", m)]
        cells, nrows = parquet_values(os.path.join(dl, o["file"]))
        keep, c = policy_from_floats(cells)
        if struct.pack(f"<{len(keep)}H", *keep) != blob:
            err(f"{m}: re-derived parquet values differ from the sample")
        if (nrows, c["missing"], c["nonint"], c["negative"], c["over"]) != \
                (r["rows"], r["missing_rows"], r["nonint_skipped"], r["negative_skipped"], r["over_u16_skipped"]):
            err(f"{m}: index counters differ from re-derivation {nrows} {c}")
        if r["source_sha256"] != o["sha256"]:
            err(f"{m}: index source_sha256 differs from observed pin")
        if r["revised_vs_discovery_pin"] != (("parquet", m) in revised):
            err(f"{m}: revised flag inconsistent")
    for dg, ms in digests.items():
        if len(ms) > 1:
            err(f"duplicate samples {ms}")

    # CSV cross-serialization check
    for (kind, m), o in sorted(obs.items()):
        if kind != "csv":
            continue
        keep, c, rows = policy_from_csv(os.path.join(dl, o["file"]))
        same = struct.pack(f"<{len(keep)}H", *keep) == by_month.get(m)
        row = next((r for r in index if r["month"] == m), None)
        if same and row and rows == row["rows"] and c["missing"] == row["missing_rows"]:
            print(f"csv cross-check {m}: identical ({len(keep)} values, {rows} rows)")
        elif ("csv", m) in revised or ("parquet", m) in revised:
            warnings.append(f"csv cross-check {m} differs, but an input was revised upstream")
        else:
            err(f"csv cross-check {m}: CSV re-derivation differs from the parquet sample")

    man = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        msg = f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {len(index)}/{total}"
        if revised and series["sample_count"] == len(index):
            warnings.append(msg + " (inputs revised upstream; update the manifest)")
        else:
            err(msg)

    for w in warnings:
        print("WARNING:", w)
    print(f"samples={len(index)} values={total // 2} bytes={total} revised_inputs={len(revised)} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
