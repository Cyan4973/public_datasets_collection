#!/usr/bin/env python3
"""Metadata-only selection of TESS sector-40 2-min SPOC target pixel files.

Resolution procedure (documented, deterministic):
1. Parse the official MAST bulk script tesscurl_sector_40_tp.sh (2-min "-s_tp"
   products only; 20-s "fast-tp" products live in a different script).
2. Sort the products by 16-digit TIC id and take a stride sample of 40.
3. For each sampled product, issue a HEAD request (size, single-part S3 ETag
   = MD5) and a byte-range request for the first 40,960 bytes, which hold the
   primary header and the BINTABLE header.
4. Keep only products whose RAW_CNTS column is TFORM 121J with TDIM (11,11)
   and TNULL -1 (the standard faint-star stamp); larger stamps of bright
   stars are excluded so every sample has one stamp geometry.
5. From the qualifying list (TIC order) keep entries (i * n) // 24 for
   i = 0..23 and write selection.tsv.

Network I/O goes through curl; this script only parses what curl returned.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_URL = "https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_40_tp.sh"
DOWNLOAD_API = "https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product/"
STRIDE_SAMPLE = 40
KEEP = 24
UA = "openzl-public-datasets/1.0"


def curl(args: list[str]) -> bytes:
    result = subprocess.run(
        ["curl", "--globoff", "--fail", "--silent", "--show-error", "--location",
         "--retry", "5", "--retry-all-errors", "--retry-delay", "3",
         "--connect-timeout", "30", "--max-time", "180", "--user-agent", UA, *args],
        check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        raise SystemExit(f"curl failed {args[-1]}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def card_value(card: str) -> str:
    field = card[10:80].lstrip()
    if field.startswith("'"):
        end = field.find("'", 1)
        return field[1:end].rstrip()
    return field.split("/", 1)[0].strip()


def read_header(data: bytes, offset: int) -> tuple[dict[str, str], int]:
    start = offset
    cards: dict[str, str] = {}
    while offset + 80 <= len(data):
        card = data[offset:offset + 80].decode("ascii")
        offset += 80
        key = card[:8].strip()
        if key == "END":
            return cards, start + -(-(offset - start) // 2880) * 2880
        if card[8:10] == "= ":
            cards[key] = card_value(card)
    raise SystemExit("FITS END card not found in header range")


def main() -> None:
    out_dir = Path(sys.argv[1])
    selection_path = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    script = curl([SCRIPT_URL])
    (out_dir / "tesscurl_sector_40_tp.sh").write_bytes(script)
    names = sorted(set(re.findall(rb"(tess\d{13}-s0040-(\d{16})-0211-s_tp\.fits)", script)), key=lambda x: x[1])
    print(f"sector40_2min_tpf_products={len(names)}")
    if len(names) < 10_000:
        raise SystemExit("unexpectedly short sector-40 TPF list")
    picks = [names[(i * len(names)) // STRIDE_SAMPLE] for i in range(STRIDE_SAMPLE)]
    probed = []
    for raw_name, raw_tic in picks:
        name = raw_name.decode()
        url = DOWNLOAD_API + name
        head = curl(["--head", url]).decode(errors="replace")
        block = head.strip().split("\r\n\r\n")[-1]
        size = int(re.search(r"(?im)^content-length:\s*(\d+)", block).group(1))
        etag = re.search(r'(?im)^etag:\s*"([0-9a-f]{32})"', block).group(1)
        data = curl(["--range", "0-40959", url])
        (out_dir / f"{name}.head").write_bytes(data)
        primary, table_start = read_header(data, 0)
        table, data_start = read_header(data, table_start)
        cols = {}
        for i in range(1, int(table["TFIELDS"]) + 1):
            cols[table[f"TTYPE{i}"]] = {
                "tform": table.get(f"TFORM{i}"), "tdim": table.get(f"TDIM{i}"), "tnull": table.get(f"TNULL{i}"),
            }
        raw = cols.get("RAW_CNTS", {})
        row = {
            "tic_id": int(raw_tic), "filename": name, "size_bytes": size, "md5": etag,
            "camera": int(primary["CAMERA"]), "ccd": int(primary["CCD"]), "tessmag": primary.get("TESSMAG", ""),
            "naxis1": int(table["NAXIS1"]), "naxis2": int(table["NAXIS2"]), "data_start": data_start,
            "raw_tform": raw.get("tform"), "raw_tdim": raw.get("tdim"), "raw_tnull": raw.get("tnull"),
        }
        row["qualifies"] = (
            primary.get("TELESCOP") == "TESS" and primary.get("SECTOR") == "40"
            and int(primary["TICID"]) == int(raw_tic)
            and row["raw_tform"] == "121J" and row["raw_tdim"] == "(11,11)" and row["raw_tnull"] == "-1"
        )
        probed.append(row)
        print(json.dumps(row, sort_keys=True))
    qualified = [row for row in probed if row["qualifies"]]
    print(f"probed={len(probed)} qualified_11x11={len(qualified)}")
    if len(qualified) < KEEP:
        raise SystemExit("too few 11x11 stamps qualified")
    chosen = [qualified[(i * len(qualified)) // KEEP] for i in range(KEEP)]
    fields = ["tic_id", "filename", "size_bytes", "md5", "camera", "ccd", "tessmag", "naxis1", "naxis2", "data_start"]
    with selection_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(chosen)
    (out_dir / "probe.json").write_text(json.dumps(probed, indent=2, sort_keys=True) + "\n")
    print(f"selected={len(chosen)} bytes={sum(r['size_bytes'] for r in chosen)}")


if __name__ == "__main__":
    main()
