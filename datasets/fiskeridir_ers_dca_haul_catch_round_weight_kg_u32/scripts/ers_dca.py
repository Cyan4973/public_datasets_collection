#!/usr/bin/env python3
"""Fiskeridirektoratet ERS DCA catch round weight (Rundvekt) -> uint32 samples.

Subcommands:
  validate-download  check every pinned annual zip and its DCA member
  build              emit one little-endian uint32 sample per annual DCA file

Pure standard library. The DCA member is streamed from the zip (never
extracted to disk). Rows keep the published row order.

Version rule (publisher documentation, Meldingsversjon: "Ny meldingsversjon vil
fullstendig erstatte forrige versjon"): a DCA message lineage is identified by
(Radiokallesignal (ERS), Meldingsår, Meldingsnummer). Within a lineage only the
rows of the Melding ID with the highest (Meldingsversjon, Melding ID) are kept;
rows of superseded Melding IDs are dropped and counted. The published files
already contain almost only the final version, so this removes a small residue
of duplicated hauls.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "fiskeridir_ers_dca_haul_catch_round_weight_kg_u32"
SERIES_ID = "ers_dca_catch_round_weight_kg_u32"
N_COLUMNS = 114
REQUIRED = [
    "Meldingsår",
    "Meldingstype (kode)",
    "Meldingsnummer",
    "Meldingsversjon",
    "Melding ID",
    "Radiokallesignal (ERS)",
    "Starttidspunkt",
    "Redskap FAO (kode)",
    "Art FAO (kode)",
    "Rundvekt",
    "Individnummer",
]
INT_RE = re.compile(r"[0-9]+")
U32_MAX = 0xFFFFFFFF


def read_years(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "years.tsv", encoding="utf-8", newline="") as fh:
        for rec in csv.DictReader(fh, delimiter="\t"):
            rows.append(rec)
    years = [int(r["year"]) for r in rows]
    if years != list(range(2011, 2026)):
        raise SystemExit(f"years.tsv must list 2011..2025 exactly, got {years}")
    return rows


def zip_path(download_dir: Path, year: int) -> Path:
    return download_dir / f"elektronisk-rapportering-ers-{year}.zip"


def open_member(download_dir: Path, rec: dict):
    year = int(rec["year"])
    zf = zipfile.ZipFile(zip_path(download_dir, year))
    info = zf.getinfo(rec["dca_member"])
    return zf, info


def csv_rows(zf: zipfile.ZipFile, info: zipfile.ZipInfo):
    raw = zf.open(info)
    text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
    reader = csv.reader(text, delimiter=";")
    header = next(reader)
    if len(header) != N_COLUMNS:
        raise SystemExit(f"{info.filename}: header has {len(header)} columns, expected {N_COLUMNS}")
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise SystemExit(f"{info.filename}: missing columns {missing}")
    ix = {c: header.index(c) for c in REQUIRED}
    return header, ix, reader


def cmd_validate_download(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    download_dir = Path(args.download_dir)
    for rec in read_years(recipe_dir):
        year = int(rec["year"])
        path = zip_path(download_dir, year)
        if path.stat().st_size != int(rec["zip_bytes"]):
            raise SystemExit(f"{path}: size {path.stat().st_size} != pinned {rec['zip_bytes']}")
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            dca = [n for n in names if n.endswith("-fangstmelding-dca.csv")]
            if dca != [rec["dca_member"]]:
                raise SystemExit(f"{path}: DCA members {dca} != pinned {rec['dca_member']}")
            info = zf.getinfo(rec["dca_member"])
            pinned = (int(rec["dca_compressed_bytes"]), int(rec["dca_uncompressed_bytes"]),
                      int(rec["dca_crc32"], 16), int(rec["dca_local_header_offset"]))
            got = (info.compress_size, info.file_size, info.CRC, info.header_offset)
            if got != pinned:
                raise SystemExit(f"{path}: DCA member metadata {got} != pinned {pinned}")
            # full inflate + CRC check of the DCA member
            crc = 0
            n = 0
            with zf.open(info) as fh:
                head = fh.read(1 << 16)
                crc = zlib.crc32(head, crc)
                n += len(head)
                while True:
                    chunk = fh.read(1 << 22)
                    if not chunk:
                        break
                    crc = zlib.crc32(chunk, crc)
                    n += len(chunk)
            if crc != pinned[2] or n != pinned[1]:
                raise SystemExit(f"{path}: inflated DCA CRC/size mismatch")
            if not head.startswith(b"\xef\xbb\xbf"):
                raise SystemExit(f"{path}: DCA member lacks UTF-8 BOM")
            first = head[3:].split(b"\r\n", 2)
            header = first[0].decode("utf-8").split(";")
            if len(header) != N_COLUMNS or any(c not in header for c in REQUIRED):
                raise SystemExit(f"{path}: unexpected DCA header")
            row1 = next(csv.reader([first[1].decode("utf-8")], delimiter=";"))
            if len(row1) != N_COLUMNS or row1[header.index("Meldingstype (kode)")] != "DCA":
                raise SystemExit(f"{path}: first data row is not a {N_COLUMNS}-column DCA row")
        print(f"validated year={year} zip_bytes={rec['zip_bytes']} dca_crc32={rec['dca_crc32']} "
              f"dca_inflated={n}")
    print("download_validation=ok years=15")


def lineage_key(row, ix):
    return (row[ix["Radiokallesignal (ERS)"]], row[ix["Meldingsår"]], row[ix["Meldingsnummer"]])


def extract_year(download_dir: Path, rec: dict) -> tuple[list[int], dict]:
    """Two passes over the DCA member: (1) pick the winning Melding ID per
    lineage, (2) emit Rundvekt of the winning rows in published order."""
    year = int(rec["year"])
    best: dict[tuple, tuple[int, int]] = {}
    zf, info = open_member(download_dir, rec)
    with zf:
        _, ix, reader = csv_rows(zf, info)
        n_rows = 0
        for row in reader:
            n_rows += 1
            if len(row) != N_COLUMNS:
                raise SystemExit(f"{year}: row {n_rows} has {len(row)} columns")
            if row[ix["Meldingstype (kode)"]] != "DCA":
                raise SystemExit(f"{year}: row {n_rows} is not DCA")
            ver_s, mid_s = row[ix["Meldingsversjon"]], row[ix["Melding ID"]]
            if not INT_RE.fullmatch(ver_s) or not INT_RE.fullmatch(mid_s):
                raise SystemExit(f"{year}: row {n_rows} bad version/id {ver_s!r} {mid_s!r}")
            cand = (int(ver_s), int(mid_s))
            key = lineage_key(row, ix)
            if key not in best or cand > best[key]:
                best[key] = cand
    winners = {key: mid for key, (_, mid) in best.items()}

    values: list[int] = []
    stats = {
        "year": year,
        "source_member": rec["dca_member"],
        "rows_total": 0,
        "rows_superseded_dropped": 0,
        "rows_superseded_with_rundvekt": 0,
        "rows_empty_rundvekt_skipped": 0,
        "rows_emitted": 0,
        "lineages": len(best),
        "lineages_with_superseded_ids": 0,
        "harpoon_rows_emitted": 0,
        "zero_values": 0,
        "meldingsar_other_than_file_year": 0,
    }
    mids_per_key: dict[tuple, set] = {}
    zf, info = open_member(download_dir, rec)
    with zf:
        _, ix, reader = csv_rows(zf, info)
        for row in reader:
            stats["rows_total"] += 1
            key = lineage_key(row, ix)
            mid = int(row[ix["Melding ID"]])
            mids_per_key.setdefault(key, set()).add(mid)
            w = row[ix["Rundvekt"]]
            if mid != winners[key]:
                stats["rows_superseded_dropped"] += 1
                if w != "":
                    stats["rows_superseded_with_rundvekt"] += 1
                continue
            if w == "":
                stats["rows_empty_rundvekt_skipped"] += 1
                continue
            if not INT_RE.fullmatch(w):
                raise SystemExit(f"{year}: non-integer Rundvekt {w!r} (Melding ID {mid})")
            v = int(w)
            if v > U32_MAX:
                raise SystemExit(f"{year}: Rundvekt {v} exceeds uint32")
            if row[ix["Meldingsår"]] != str(year):
                stats["meldingsar_other_than_file_year"] += 1
            if row[ix["Redskap FAO (kode)"]] == "HAR":
                stats["harpoon_rows_emitted"] += 1
            if v == 0:
                stats["zero_values"] += 1
            values.append(v)
    stats["rows_emitted"] = len(values)
    stats["lineages_with_superseded_ids"] = sum(1 for s in mids_per_key.values() if len(s) > 1)
    return values, stats


def cmd_build(args) -> None:
    recipe_dir = Path(args.recipe_dir)
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()

    index_rows = []
    all_stats = []
    for rec in read_years(recipe_dir):
        year = int(rec["year"])
        values, stats = extract_year(download_dir, rec)
        if len(values) < 1000:
            raise SystemExit(f"{year}: only {len(values)} values")
        payload = struct.pack(f"<{len(values)}I", *values)
        out = samples_dir / f"ers_dca_{year}_rundvekt_kg_u32.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        digest = hashlib.sha256(payload).hexdigest()
        stats["sha256"] = digest
        stats["min"] = min(values)
        stats["max"] = max(values)
        all_stats.append(stats)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "min": stats["min"],
            "max": stats["max"],
            "sha256": digest,
            "year": year,
            "source_member": rec["dca_member"],
            "role": "primary",
        })
        print(f"year={year} rows={stats['rows_total']} emitted={len(values)} "
              f"superseded_dropped={stats['rows_superseded_dropped']} "
              f"empty_skipped={stats['rows_empty_rundvekt_skipped']} min={stats['min']} "
              f"max={stats['max']} zeros={stats['zero_values']} sha256={digest[:16]}")
        sys.stdout.flush()

    tmp = index_path.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "rows_superseded_dropped": sum(s["rows_superseded_dropped"] for s in all_stats),
        "rows_empty_rundvekt_skipped": sum(s["rows_empty_rundvekt_skipped"] for s in all_stats),
        "years": all_stats,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(index_rows)} values={total_values} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-download")
    v.add_argument("--recipe-dir", required=True)
    v.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if args.cmd == "validate-download":
        cmd_validate_download(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    main()
