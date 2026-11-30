#!/usr/bin/env python3
"""Semantic payload checks used by download.sh (pure stdlib).

Modes:
  evidence <aareadme.txt>
  index <index.tab> <index.lbl>
  list-labels <index.tab>                      -> volume-relative label paths
  label <file.LBL> <CORSS_8001_md5.txt> <rel>  -> MD5 vs md5 list + layout checks
  select <index.tab> <md5.txt> <label_dir> <sources.tsv>
  tab <file.TAB> <file.LBL>                    -> structural check of one table
"""

import hashlib
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corss  # noqa: E402


def fail(msg: str) -> None:
    print(f"FATAL {msg}", file=sys.stderr)
    raise SystemExit(1)


def mode_evidence(path: Path) -> None:
    text = path.read_text(encoding="ascii")
    for needle in ('DATA_SET_ID                     = "CO-SR-RSS-4/5-OCC-V2.0"', "CASSINI RSS RING OCCULTATION ARCHIVE", "TAU = calibrated optical depth and phase shift"):
        if needle not in text:
            fail(f"{path}: missing {needle!r}")
    print("evidence_ok")


def mode_index(tab: Path, lbl: Path) -> None:
    ltext = lbl.read_text(encoding="ascii")
    rows = int(re.search(r"^\s*ROWS\s*=\s*(\d+)", ltext, re.M).group(1))
    row_bytes = int(re.search(r"^\s*ROW_BYTES\s*=\s*(\d+)", ltext, re.M).group(1))
    if 'VOLUME_ID                       = "CORSS_8001_v2"' not in ltext:
        fail("index.lbl: VOLUME_ID is not CORSS_8001_v2")
    if tab.stat().st_size != rows * row_bytes:
        fail(f"index.tab size {tab.stat().st_size} != {rows} x {row_bytes}")
    labels = corss.xband_tau01_labels(tab)
    if len(labels) != 100:
        fail(f"index.tab lists {len(labels)} X-band TAU_01KM labels, expected 100")
    print(f"index_ok rows={rows} xband_tau01={len(labels)}")


def mode_list_labels(tab: Path) -> None:
    for rel in corss.xband_tau01_labels(tab):
        print(rel)


def mode_label(path: Path, md5_txt: Path, rel: str) -> None:
    md5s = corss.read_md5_list(md5_txt)
    want = md5s.get(f"CORSS_8001/{rel}")
    got = hashlib.md5(path.read_bytes()).hexdigest()
    if want != got:
        fail(f"{rel}: MD5 {got} != md5 list {want}")
    lab = corss.parse_label(path)
    try:
        corss.check_label(lab)
    except ValueError as exc:
        fail(str(exc))
    if Path(rel).name != lab["file"] or lab["product_id"] != Path(rel).name.replace(".LBL", ".TAB"):
        fail(f"{rel}: PRODUCT_ID {lab['product_id']} does not match file name")


def mode_select(tab: Path, md5_txt: Path, label_dir: Path, sources: Path) -> None:
    derived = corss.select(tab, md5_txt, label_dir)
    pinned = corss.read_sources(sources)
    if derived != pinned:
        for i, (a, b) in enumerate(zip(derived, pinned)):
            if a != b:
                fail(f"selection differs from sources.tsv at row {i + 1}: derived={a} pinned={b}")
        fail(f"selection count differs: derived={len(derived)} pinned={len(pinned)}")
    print(f"selection_ok events={len(derived)}")


def parse_record(rec: bytes, where: str) -> list[float]:
    if len(rec) != corss.RECORD_BYTES or rec[-2:] != b"\r\n":
        fail(f"{where}: record is not 180 bytes ending in CRLF")
    fields = rec[:-2].decode("ascii").split(",")
    if len(fields) != 13:
        fail(f"{where}: {len(fields)} fields, expected 13")
    vals = [float(f) for f in fields]
    if not all(math.isfinite(v) for v in vals):
        fail(f"{where}: non-finite value")
    return vals


def mode_tab(tab: Path, lbl: Path) -> None:
    lab = corss.parse_label(lbl)
    corss.check_label(lab)
    size = tab.stat().st_size
    if size != lab["rows"] * corss.RECORD_BYTES:
        fail(f"{tab.name}: size {size} != ROWS {lab['rows']} x 180")
    n = lab["rows"]
    with tab.open("rb") as fh:
        probes = sorted({0, 1, n // 3, n // 2, (2 * n) // 3, n - 1})
        for i in probes:
            fh.seek(i * corss.RECORD_BYTES)
            vals = parse_record(fh.read(corss.RECORD_BYTES), f"{tab.name} row {i}")
            want_r = lab["radius_min"] + 0.25 * i
            if abs(vals[0] - want_r) > 1e-4:
                fail(f"{tab.name} row {i}: radius {vals[0]} != {want_r}")
            if not -180.0 <= vals[7] <= 180.0:
                fail(f"{tab.name} row {i}: phase {vals[7]} outside [-180, 180]")
    print(f"tab_ok {tab.name} rows={n}")


def main() -> None:
    mode, args = sys.argv[1], sys.argv[2:]
    if mode == "evidence":
        mode_evidence(Path(args[0]))
    elif mode == "index":
        mode_index(Path(args[0]), Path(args[1]))
    elif mode == "list-labels":
        mode_list_labels(Path(args[0]))
    elif mode == "label":
        mode_label(Path(args[0]), Path(args[1]), args[2])
    elif mode == "select":
        mode_select(Path(args[0]), Path(args[1]), Path(args[2]), Path(args[3]))
    elif mode == "tab":
        mode_tab(Path(args[0]), Path(args[1]))
    else:
        fail(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
