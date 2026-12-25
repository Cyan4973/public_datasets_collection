#!/usr/bin/env python3
"""Independent verification of the Akatsuki RS residual-frequency samples.

Deliberately does not import akatsuki_rs.py. It re-reads every selected label
with flat regexes, re-decodes every selected table by whitespace tokenisation
(token 12 of 17 = column 12), cross-checks the token against the label's
START_BYTE/BYTES slice and against observed - predicted (tokens 9 and 10),
applies the same keep rule (drop rows whose observed frequency is the
INVALID_CONSTANT -999999999.999999), and byte-compares the result with every
sample. It also checks selection.tsv, samples.jsonl, download checksums,
degeneracy guards, acceptance floors and manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal
from pathlib import Path

DATASET_ID = "darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64"
SERIES_ID = "akatsuki_rs_udsc64_residual_xband_frequency_shift_f64"
NAME = "RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT"
INVALID_OBS = "-999999999.999999"

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}", flush=True)


def label_layout(text: str) -> dict:
    """Flat regex read of the label: FILE_RECORDS, ROWS, station, and the
    residual column block (located by NAME)."""
    flat = text.replace("\r", "")
    out = {}
    for key in ("FILE_RECORDS", "RECORD_BYTES", "ROWS", "ROW_BYTES", "COLUMNS"):
        vals = re.findall(rf"^\s*{key}\s*=\s*(\d+)\s*$", flat, re.M)
        out[key] = vals
    st = re.findall(r'^\s*VCO:GROUND_STATION\s*=\s*"([^"]+)"', flat, re.M)
    out["station"] = st
    blocks = re.findall(r"OBJECT\s*=\s*COLUMN\s*\n(.*?)END_OBJECT\s*=\s*COLUMN", flat, re.S)
    out["ncols"] = len(blocks)
    res = [b for b in blocks if re.search(rf'^\s*NAME\s*=\s*"{re.escape(NAME)}"\s*$', b, re.M)]
    out["residual_blocks"] = len(res)
    if len(res) == 1:
        b = res[0]
        g = lambda k: (re.search(rf"^\s*{k}\s*=\s*(.+?)\s*$", b, re.M) or [None, None])[1]
        out["start"] = int(g("START_BYTE"))
        out["bytes"] = int(g("BYTES"))
        out["format"] = g("FORMAT")
        out["unit"] = g("UNIT")
        out["colnum"] = g("COLUMN_NUMBER")
        out["fill"] = [k for k in ("MISSING_CONSTANT", "INVALID_CONSTANT", "NULL_CONSTANT") if g(k)]
    return out


def decode_table(data: bytes, lay: dict, rows: int, tag: str) -> list[float] | None:
    if len(data) != rows * 276:
        fail(f"{tag}: table bytes {len(data)} != {rows}*276")
        return None
    lines = data.split(b"\r\n")
    if lines[-1] != b"" or len(lines) != rows + 1:
        fail(f"{tag}: {len(lines) - 1} CRLF lines, expected {rows}")
        return None
    s0, s1 = lay["start"] - 1, lay["start"] - 1 + lay["bytes"]
    out = []
    for i, line in enumerate(lines[:-1]):
        tok = line.split()
        if len(tok) != 17:
            fail(f"{tag} row {i + 1}: {len(tok)} tokens")
            return None
        if int(tok[0]) != i + 1:
            fail(f"{tag} row {i + 1}: sample number {tok[0]!r}")
            return None
        if line[s0:s1].strip() != tok[11]:
            fail(f"{tag} row {i + 1}: slice {line[s0:s1]!r} != token 12 {tok[11]!r}")
            return None
        if tok[8].decode() == INVALID_OBS:
            continue
        r = Decimal(tok[11].decode())
        if abs(Decimal(tok[8].decode()) - Decimal(tok[9].decode()) - r) > Decimal("0.000002"):
            fail(f"{tag} row {i + 1}: residual {r} != obs {tok[8]!r} - pred {tok[9]!r}")
            return None
        v = float(tok[11])
        if not math.isfinite(v):
            fail(f"{tag} row {i + 1}: non-finite {tok[11]!r}")
            return None
        out.append(v)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--products", required=True)
    ap.add_argument("--volumes", required=True)
    ap.add_argument("--manifest", default="")
    args = ap.parse_args()
    dd = Path(args.data_dir)
    root = dd if dd.is_absolute() else Path(args.repo_root) / dd
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    sel_path = root / "filtered" / DATASET_ID / "selection.tsv"

    with open(args.products, encoding="utf-8", newline="") as fh:
        products = list(csv.DictReader(fh, delimiter="\t"))
    with open(args.volumes, encoding="utf-8", newline="") as fh:
        volumes = list(csv.DictReader(fh, delimiter="\t"))
    selected = [p for p in products if p["selected"] == "1"]
    if any(p["station"] != "UDSC64" for p in selected):
        fail("selected product not from UDSC64")

    # download checksums
    sums_path = dl / "SHA256SUMS"
    if not sums_path.is_file():
        fail("missing downloads SHA256SUMS")
    else:
        sums = {}
        for line in sums_path.read_text().splitlines():
            if line.strip():
                digest, name = line.split("  ", 1)
                sums[name] = digest
        for v in volumes:
            zp = dl / f"{v['volume']}.zip"
            if not zp.is_file():
                fail(f"missing {zp}")
                continue
            if zp.stat().st_size != int(v["size_bytes"]):
                fail(f"{zp.name}: size {zp.stat().st_size} != pinned {v['size_bytes']}")
            h = hashlib.sha256()
            with zp.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if sums.get(zp.name) != h.hexdigest():
                fail(f"{zp.name}: sha256 differs from SHA256SUMS")

    # index
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()] if idx_path.is_file() else []
    if not rows:
        fail("empty or missing samples.jsonl")
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    sel = {}
    if sel_path.is_file():
        with sel_path.open(encoding="utf-8", newline="") as fh:
            sel = {r["product"]: r for r in csv.DictReader(fh, delimiter="\t")}
    else:
        fail("missing selection.tsv")

    expected_files = set()
    digests = set()
    total_v = total_b = 0
    sizes = []
    global_distinct: set = set()
    zcache: dict = {}
    for p in selected:
        tag = p["product"]
        fname = tag.replace("_l2_v10", "") + ".f64"
        expected_files.add(fname)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fname}"
        r = by_path.get(rel)
        if r is None:
            fail(f"{tag}: no index row")
            continue
        zp = dl / f"{p['volume']}.zip"
        if p["volume"] not in zcache:
            zf = zipfile.ZipFile(zp)
            names = {}
            for info in zf.infolist():
                parts = info.filename.replace("\\", "/").split("/")
                if len(parts) >= 3 and parts[-3].lower() == "data" and parts[-2].lower() == "l2":
                    names[parts[-1]] = info.filename
            zcache[p["volume"]] = (zf, names)
        zf, names = zcache[p["volume"]]
        if tag + ".lbl" not in names or tag + ".tab" not in names:
            fail(f"{tag}: members missing in {zp.name}")
            continue
        lay = label_layout(zf.read(names[tag + ".lbl"]).decode("ascii"))
        n = int(p["file_records"])
        ok = (lay["FILE_RECORDS"] == [str(n)] and lay["ROWS"] == [str(n)] and lay["RECORD_BYTES"] == ["276"]
              and lay["ROW_BYTES"] == ["276"] and lay["COLUMNS"] == ["17"] and lay["station"] == ["UDSC64"]
              and lay["ncols"] == 17 and lay["residual_blocks"] == 1)
        if not ok:
            fail(f"{tag}: label structure {lay}")
            continue
        if (lay["colnum"], lay["start"], lay["bytes"], lay["format"], lay["unit"], lay["fill"]) != ("12", 192, 15, '"F15.6"', '"HERTZ"', []):
            fail(f"{tag}: residual column layout {lay}")
            continue
        vals = decode_table(zf.read(names[tag + ".tab"]), lay, n, tag)
        if vals is None:
            continue
        blob = struct.pack(f"<{len(vals)}d", *vals)
        sp = sdir / fname
        if not sp.is_file() or sp.read_bytes() != blob:
            fail(f"{tag}: sample bytes differ from independent decode")
            continue
        digest = hashlib.sha256(blob).hexdigest()
        if digest in digests:
            fail(f"{tag}: duplicate sample content")
        digests.add(digest)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(blob), "value_count": len(vals), "sha256": digest,
                "min": min(vals), "max": max(vals), "ground_station": "UDSC64",
                "source_volume": p["volume"], "source_member": names[tag + ".tab"],
                "start_time": p["start_time"], "stop_time": p["stop_time"]}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{tag}: index {k}={r.get(k)!r} expected {v!r}")
        # degeneracy guards
        distinct = len(set(vals))
        mode_share = collections.Counter(vals).most_common(1)[0][1] / len(vals)
        mean = sum(vals) / len(vals)
        sd = math.sqrt(sum((x - mean) ** 2 for x in vals) / len(vals))
        if len(vals) < 1000 or distinct < 1000 or sd <= 0 or mode_share > 0.5:
            fail(f"{tag}: degenerate (n={len(vals)} distinct={distinct} sd={sd} mode_share={mode_share})")
        if max(abs(vals[0]), abs(vals[-1])) > 1000 and max(map(abs, vals)) < 10:
            fail(f"{tag}: implausible profile")
        srow = sel.get(tag)
        if srow is None or int(srow["kept"]) != len(vals) or int(srow["distinct"]) != distinct or srow["sha256"] != digest:
            fail(f"{tag}: selection.tsv row mismatch {srow}")
        elif float(srow["lattice_2pow16_share"]) < 0.9:
            print(f"WARN: {tag}: only {srow['lattice_2pow16_share']} of residuals on the 2^-16 Hz lattice", flush=True)
        global_distinct.update(vals[:: max(1, len(vals) // 5000)])
        total_v += len(vals)
        total_b += len(blob)
        sizes.append(len(vals))
        print(f"ok {tag}: n={len(vals)} distinct={distinct} sd={sd:.3f} min={min(vals)} max={max(vals)}", flush=True)
    for zf, _ in zcache.values():
        zf.close()

    actual = {f.name for f in sdir.glob("*")} if sdir.is_dir() else set()
    if actual != expected_files:
        fail(f"sample dir mismatch: extra {sorted(actual - expected_files)[:5]} missing {sorted(expected_files - actual)[:5]}")
    if set(by_path) != {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in expected_files}:
        fail("index rows do not match selected products")
    if len(sel) != len(selected):
        fail(f"selection.tsv has {len(sel)} rows, expected {len(selected)}")

    sizes.sort()
    median = sizes[len(sizes) // 2] if sizes else 0
    if not ((total_v >= 10000 or total_b >= 100000) and median >= 1000):
        fail(f"floors: values={total_v} bytes={total_b} median={median}")
    if total_b > 1_000_000_000:
        fail(f"primary bytes {total_b} exceed 1 GB")
    if len(global_distinct) < 10000:
        fail(f"global distinct (subsampled) {len(global_distinct)} too low")

    if args.manifest:
        man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        ser = [s for s in man["series"] if s["id"] == SERIES_ID]
        if len(ser) != 1:
            fail("manifest series missing")
        else:
            s = ser[0]
            if s["sample_count"] != len(sizes) or s["total_size_bytes"] != total_b:
                fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(sizes)}/{total_b}")
            if s.get("role") != "primary" or s["bit_width"] != 64 or s["numeric_kind"] != "float":
                fail("manifest series type fields")
        msize = {r["id"]: r for r in man.get("resources", [])}
        for v in volumes:
            mr = msize.get(v["volume"])
            if mr is None or mr["size_bytes"] != int(v["size_bytes"]) or mr["url"] != v["url"]:
                fail(f"manifest resource {v['volume']} disagrees with volumes.tsv")

    print(f"samples={len(sizes)} values={total_v} bytes={total_b} median={median}")
    if failures:
        print(f"verify FAILED with {len(failures)} problem(s)")
        return 1
    print("verify OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
