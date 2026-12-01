#!/usr/bin/env python3
"""Independent verifier for dataverse_mst_phri_robot_handle_force_torque_f64.

Re-parses every pinned trial workbook with a regex tokenizer over the raw
worksheet XML (no ElementTree, no code shared with phri_xlsx.py), rebuilds the
expected bytes of every sample, and checks: byte identity of every sample,
every index field (sizes, counts, min/max from the stored float64, sha256,
provenance), the trial drop policy (identical rule: a trial is dropped from all
series when any lane of any series has fewer than 50 distinct values), manifest
sample_count / total_size_bytes, no duplicate samples, no non-finite values, and
a float32-exactness share (width honesty) of at most 0.5 per series.

Usage: verify_phri.py <data_root> <sources.tsv> <manifest.toml>
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "dataverse_mst_phri_robot_handle_force_torque_f64"
HEADER = ["Time (mSec)", "Fx (N)", "Fy (N)", "Fz (N)", "Tx (Nm)", "Ty (Nm)", "Tz (Nm)",
          "Th1 (rad)", "Th2 (rad)", "Beta (rad)", "Cases"]
SERIES = {"force_xyz_f64": (1, 2, 3), "torque_xyz_f64": (4, 5, 6), "joint_angles_f64": (7, 8, 9)}
MIN_DISTINCT = 50
MAX_DROP_SHARE = 0.05
MAX_F32_EXACT_SHARE = 0.5

ROW_RE = re.compile(rb"<row\b([^>]*?)(?:/>|>(.*?)</row>)", re.S)
CELL_RE = re.compile(rb"<c\b([^>]*?)(?:/>|>(.*?)</c>)", re.S)
ATTR_RE = re.compile(rb'(\w+)="([^"]*)"')
V_RE = re.compile(rb"<v>([^<]*)</v>")
SI_RE = re.compile(rb"<si>(.*?)</si>", re.S)
T_RE = re.compile(rb"<t(?:\s[^>]*)?>([^<]*)</t>")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def letters_to_col(s: str) -> int:
    n = 0
    for ch in s:
        n = n * 26 + ord(ch) - 64
    return n - 1


def parse_workbook(path: Path) -> list[list[float]]:
    zf = zipfile.ZipFile(path)
    wb = zf.read("xl/workbook.xml")
    sheets = re.findall(rb"<sheet\b[^>]*>", wb)
    if len(sheets) != 1:
        fail(f"{path}: {len(sheets)} sheets")
    rid = re.search(rb'r:id="([^"]+)"', sheets[0]).group(1)
    rels = zf.read("xl/_rels/workbook.xml.rels")
    target = None
    for rel in re.findall(rb"<Relationship\b[^>]*>", rels):
        attrs = dict(ATTR_RE.findall(rel))
        if attrs.get(b"Id") == rid:
            target = attrs[b"Target"].decode()
    if target is None:
        fail(f"{path}: sheet relationship missing")
    sheet_name = target.lstrip("/") if target.startswith("/") else "xl/" + target
    sst = [html.unescape(b"".join(T_RE.findall(si)).decode("utf-8")) for si in SI_RE.findall(zf.read("xl/sharedStrings.xml"))]
    xml = zf.read(sheet_name)
    cols: list[list[float]] = [[] for _ in HEADER]
    expected_row = 1
    for rm in ROW_RE.finditer(xml):
        rattrs = dict(ATTR_RE.findall(rm.group(1)))
        rnum = int(rattrs.get(b"r", str(expected_row).encode()))
        if rnum != expected_row:
            fail(f"{path}: row {rnum} where {expected_row} expected")
        cells = {}
        nxt = 0
        for cm in CELL_RE.finditer(rm.group(2) or b""):
            cattrs = dict(ATTR_RE.findall(cm.group(1)))
            ref = cattrs.get(b"r")
            if ref is not None:
                m = re.fullmatch(rb"([A-Z]+)(\d+)", ref)
                if not m or int(m.group(2)) != rnum:
                    fail(f"{path}: bad cell ref {ref!r} in row {rnum}")
                col = letters_to_col(m.group(1).decode())
            else:
                col = nxt
            nxt = col + 1
            vm = V_RE.search(cm.group(2) or b"")
            cells[col] = (cattrs.get(b"t", b"n"), vm.group(1) if vm else None)
        if sorted(cells) != list(range(len(HEADER))):
            fail(f"{path}: row {rnum} columns {sorted(cells)}")
        if rnum == 1:
            names = []
            for c in range(len(HEADER)):
                t, v = cells[c]
                if t != b"s":
                    fail(f"{path}: header cell {c} type {t!r}")
                names.append(sst[int(v)])
            if names != HEADER:
                fail(f"{path}: header {names}")
        else:
            for c in range(len(HEADER)):
                t, v = cells[c]
                if t != b"n" or not v:
                    fail(f"{path}: row {rnum} col {c} type={t!r} value={v!r}")
                x = float(v)
                if not math.isfinite(x):
                    fail(f"{path}: row {rnum} col {c} non-finite")
                cols[c].append(x)
        expected_row += 1
    if len(cols[0]) < 1000:
        fail(f"{path}: only {len(cols[0])} data rows")
    t = cols[0]
    if any(b <= a for a, b in zip(t, t[1:])):
        fail(f"{path}: time column not strictly increasing")
    return cols


def main() -> int:
    data_root, sources_path, manifest_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    lines = sources_path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sources = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    index = [json.loads(ln) for ln in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {}
    for row in index:
        key = (row["series_id"], row["sample_path"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row
    if any(row["series_id"] not in SERIES for row in index):
        fail("index has an undeclared series")
    seen_hash = {sid: set() for sid in SERIES}
    totals = {sid: [0, 0] for sid in SERIES}
    f32_exact = {sid: [0, 0] for sid in SERIES}
    rows_total = 0
    dropped = []
    checked_rows = 0
    for s in sources:
        trial_id = f"{s['subject']}_{s['block']}_{s['case']}"
        cols = parse_workbook(data_root / "downloads" / DATASET_ID / s["subject"] / s["original_name"])
        n = len(cols[0])
        degenerate = any(len(set(cols[i])) < MIN_DISTINCT for lanes in SERIES.values() for i in lanes)
        paths = {sid: f"samples/{DATASET_ID}/{sid}/{trial_id}.f64" for sid in SERIES}
        if degenerate:
            dropped.append(trial_id)
            for sid, rel in paths.items():
                if (sid, rel) in by_key or (data_root / rel).exists():
                    fail(f"degenerate trial {trial_id} present in {sid}")
            continue
        rows_total += n
        for sid, lanes in SERIES.items():
            rel = paths[sid]
            row = by_key.get((sid, rel))
            if row is None:
                fail(f"missing index row for {sid} {trial_id}")
            values = [cols[i][r] for r in range(n) for i in lanes]
            expected = struct.pack(f"<{len(values)}d", *values)
            actual = (data_root / rel).read_bytes()
            if actual != expected:
                fail(f"sample bytes differ: {rel}")
            digest = hashlib.sha256(actual).hexdigest()
            if digest in seen_hash[sid]:
                fail(f"duplicate sample content {rel}")
            seen_hash[sid].add(digest)
            stored = struct.unpack(f"<{len(values)}d", actual)
            want = {
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(actual), "value_count": len(values), "rows": n, "channels": 3,
                "channel_names": [HEADER[i] for i in lanes], "subject": s["subject"], "block": s["block"],
                "case": s["case"], "source_file_id": int(s["file_id"]),
                "source_file": f"{s['subject']}/{s['original_name']}",
                "min": min(stored), "max": max(stored), "sha256": digest,
            }
            for k, v in want.items():
                if row.get(k) != v:
                    fail(f"index field {k} for {rel}: {row.get(k)!r} != {v!r}")
            if set(row) != set(want):
                fail(f"index row keys for {rel}: unexpected {sorted(set(row) - set(want))}")
            exact = sum(1 for x in stored if struct.unpack("<f", struct.pack("<f", x))[0] == x)
            f32_exact[sid][0] += exact
            f32_exact[sid][1] += len(stored)
            totals[sid][0] += 1
            totals[sid][1] += len(actual)
            checked_rows += 1
    if len(index) != checked_rows:
        fail(f"index has {len(index)} rows, verified {checked_rows}")
    if len(dropped) > MAX_DROP_SHARE * len(sources):
        fail(f"{len(dropped)} of {len(sources)} trials dropped as degenerate")
    declared = {sr["id"]: sr for sr in manifest["series"]}
    for sid, (count, size) in totals.items():
        sr = declared.get(sid)
        if sr is None:
            fail(f"manifest lacks series {sid}")
        if sr["sample_count"] != count or sr["total_size_bytes"] != size:
            fail(f"manifest {sid}: sample_count={sr['sample_count']} total_size_bytes={sr['total_size_bytes']} realized {count}/{size}")
        share = f32_exact[sid][0] / f32_exact[sid][1]
        if share > MAX_F32_EXACT_SHARE:
            fail(f"{sid}: float32-exact share {share:.3f} > {MAX_F32_EXACT_SHARE}")
        print(f"series {sid} samples={count} bytes={size} f32_exact_share={share:.4f}")
    print(f"verify ok trials={len(sources)} kept={len(sources) - len(dropped)} dropped={dropped} rows={rows_total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
