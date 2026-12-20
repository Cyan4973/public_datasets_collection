#!/usr/bin/env python3
"""Independent verification for ons_cpi_local_price_quotes_consumables_pence_u16.

Re-reads every pinned local file with its own code path (csv.DictReader,
integer string arithmetic for PRICE instead of Decimal), re-derives each
monthly sample under the same missing-value policy as the build, and checks:
byte equality of every sample, index fields (sizes, counts, min/max from the
stored uint16, sha256, months), no constant / low-diversity / duplicate
samples, uint16 range, realized months == declared months, and manifest
sample_count / total_size_bytes.

Usage: verify_ons_quotes.py REPO_ROOT DATA_ROOT RECIPE_DIR
"""
from __future__ import annotations

import array
import csv
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "ons_cpi_local_price_quotes_consumables_pence_u16"
SERIES_ID = "price_quote_pence_u16"
KEEP = {"21", "22", "31", "32"}
PRICE_RE = re.compile(r"^(\d*)(?:\.(\d*))?$")
csv.field_size_limit(1 << 24)

errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)
    print("ERROR: " + msg, flush=True)


def months_between(first: str, last: str) -> list[str]:
    out, y, m = [], int(first[:4]), int(first[4:])
    while y * 100 + m <= int(last):
        out.append(f"{y:04d}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def csv_streams(path: Path, kind: str):
    if kind == "csv":
        yield path.name, path.read_bytes()
        return
    # depth-first in sorted member order, matching the documented source order
    def rec(prefix, zf):
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            name = info.filename
            data = zf.read(info)
            if name.lower().endswith(".zip"):
                yield from rec(prefix + name + "!", zipfile.ZipFile(io.BytesIO(data)))
            elif name.lower().endswith(".csv"):
                yield prefix + name, data
            else:
                fail(f"{path.name}: unexpected member {name}")
    with zipfile.ZipFile(path) as zf:
        yield from rec(path.name + "!", zf)


def pence_of(price: str):
    """('ok', int) | ('zero'|'missing'|'off'|'bad', None) via string arithmetic."""
    if price == "":
        return "missing", None
    m = PRICE_RE.match(price)
    if not m or not (m.group(1) or m.group(2)):
        return "bad", None
    whole, frac = m.group(1) or "0", m.group(2) or ""
    if frac[2:].strip("0"):
        return "off", None
    value = int(whole) * 100 + int((frac + "00")[:2])
    if value == 0:
        return "zero", None
    return "ok", value


def main() -> int:
    repo_root, data_root, recipe_dir = (Path(a) for a in sys.argv[1:4])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    files_dir = data_root / "downloads" / DATASET_ID / "files"
    sources = list(csv.DictReader(open(recipe_dir / "sources.tsv", encoding="utf-8"), delimiter="\t"))

    derived: dict[str, list[int]] = {}
    dropped = {"zero": 0, "missing": 0, "off": 0, "bad": 0}
    off_by_month: dict[str, int] = {}
    for src in sources:
        path = files_dir / src["path"].rsplit("/", 1)[1]
        if hashlib.sha1(path.read_bytes()).hexdigest() != src["sha1"]:
            fail(f"{path.name}: sha1 mismatch")
            continue
        declared = months_between(src["first_month"], src["last_month"])
        got: dict[str, list[int]] = {}
        owner: dict[str, str] = {}
        for label, data in csv_streams(path, src["kind"]):
            text = data.decode("latin-1")
            if text.startswith("\xef\xbb\xbf"):
                text = text[3:]
            reader = csv.DictReader(io.StringIO(text, newline=""))
            reader.fieldnames = [f.strip().upper() for f in reader.fieldnames]
            id_field = "ITEM_ID" if "ITEM_ID" in reader.fieldnames else "CS_ID"
            for row in reader:
                qd = (row.get("QUOTE_DATE") or "").strip()
                if not qd:
                    continue
                if qd not in declared:
                    if re.fullmatch(r"\d{6}", qd):
                        fail(f"{label}: month {qd} outside declared range")
                    continue
                if qd not in got:
                    got[qd] = []
                    owner[qd] = label
                elif owner[qd] != label:
                    fail(f"month {qd} split across {owner[qd]} and {label}")
                iid = (row.get(id_field) or "").strip()
                if iid[:2] not in KEEP or not iid.isdigit():
                    continue
                status, value = pence_of((row.get("PRICE") or "").strip())
                if status == "ok":
                    got[qd].append(value)
                else:
                    dropped[status] += 1
                    if status == "off":
                        off_by_month[qd] = off_by_month.get(qd, 0) + 1
        if sorted(got) != declared:
            fail(f"{src['path']}: months {sorted(got)} != declared {declared}")
        derived.update(got)
        print(f"re-derived {path.name}: {len(got)} months", flush=True)

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected_months = [m for s in sources for m in months_between(s["first_month"], s["last_month"])]
    if sorted(r["quote_month"] for r in rows) != sorted(expected_months):
        fail("index months differ from declared months")
    hashes = set()
    total_bytes = 0
    for r in rows:
        qd = r["quote_month"]
        path = data_root / r["sample_path"]
        raw = path.read_bytes()
        stored = array.array("H")
        stored.frombytes(raw)
        if sys.byteorder != "little":
            stored.byteswap()
        values = derived.get(qd, [])
        if list(stored) != values:
            fail(f"{qd}: sample bytes differ from re-derived values ({len(stored)} vs {len(values)})")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(raw),
            "value_count": len(stored), "sha256": hashlib.sha256(raw).hexdigest(),
            "min": min(stored) if stored else None, "max": max(stored) if stored else None,
            "distinct_values": len(set(stored)),
        }
        for key, want in checks.items():
            if r.get(key) != want:
                fail(f"{qd}: index {key}={r.get(key)!r} expected {want!r}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{qd}.bin":
            fail(f"{qd}: unexpected sample_path {r['sample_path']}")
        off = off_by_month.get(qd, 0)
        if r.get("dropped_off_lattice") != off:
            fail(f"{qd}: index dropped_off_lattice={r.get('dropped_off_lattice')!r} expected {off}")
        cap = 0.05 if "202008" <= qd <= "202109" else 0.001
        if off > cap * max(1, off + len(stored)):
            fail(f"{qd}: {off} off-lattice prices exceed {cap:.1%} of {off + len(stored)}")
        if len(stored) < 1000:
            fail(f"{qd}: only {len(stored)} values")
        if len(set(stored)) < 10:
            fail(f"{qd}: degenerate sample ({len(set(stored))} distinct values)")
        if 0 in stored:
            fail(f"{qd}: zero price stored")
        digest = checks["sha256"]
        if digest in hashes:
            fail(f"{qd}: duplicate sample bytes")
        hashes.add(digest)
        total_bytes += len(raw)
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(f"{r['quote_month']}.bin" for r in rows):
        fail("sample directory contents differ from the index")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    print(json.dumps({"samples": len(rows), "total_bytes": total_bytes,
                      "total_values": total_bytes // 2, "dropped": dropped}))
    if errors:
        print(f"verify FAILED with {len(errors)} errors", file=sys.stderr)
        return 1
    print("verify OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
