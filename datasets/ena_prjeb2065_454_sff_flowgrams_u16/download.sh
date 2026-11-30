#!/usr/bin/env bash
# Fetch the 15 pinned Roche/454 SFF region files of ENA study PRJEB2065
# (MPI-EVA Neandertal draft genome) plus the ENA filereport used to pin them.
# Every file is checked against the ENA submitted_bytes / submitted_md5 and
# its SFF common header (magic, version 1, 400 flows, flowgram format 1,
# key TCAG, pinned read count, index block at end of file).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ena_prjeb2065_454_sff_flowgrams_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

FILEREPORT_URL="https://www.ebi.ac.uk/ena/portal/api/filereport?accession=PRJEB2065&result=read_run&fields=run_accession,library_name,sample_accession,instrument_model,submitted_ftp,submitted_bytes,submitted_md5&format=tsv"
FILEREPORT="$DOWNLOAD_DIR/filereport_PRJEB2065.tsv"
if [[ ! -s "$FILEREPORT" ]]; then
  echo "fetch filereport"
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -o "$FILEREPORT.part" "$FILEREPORT_URL"
  mv "$FILEREPORT.part" "$FILEREPORT"
else
  echo "filereport cache hit bytes=$(stat -c %s "$FILEREPORT")"
fi

export DOWNLOAD_DIR FILEREPORT
python3 -I - "$RECIPE_DIR/sources.tsv" <<'PY'
import csv
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

sources_path = Path(sys.argv[1])
download_dir = Path(os.environ["DOWNLOAD_DIR"])
filereport = Path(os.environ["FILEREPORT"])
EXPECTED_FILES = 15
EXPECTED_BYTES = 1_247_965_011
MAX_ATTEMPTS = 8

with sources_path.open(newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
if len(sources) != EXPECTED_FILES or sum(int(r["submitted_bytes"]) for r in sources) != EXPECTED_BYTES:
    raise SystemExit("sources.tsv does not match the pinned file count / byte total")

# Cross-check the pins against the live ENA filereport (provenance + drift guard).
with filereport.open(newline="") as handle:
    report = list(csv.DictReader(handle, delimiter="\t"))
if not report or "submitted_ftp" not in report[0]:
    raise SystemExit("filereport is not the expected ENA TSV")
listed = {}
for row in report:
    paths = row["submitted_ftp"].split(";")
    sizes = row["submitted_bytes"].split(";")
    md5s = row["submitted_md5"].split(";")
    for path, size, md5 in zip(paths, sizes, md5s):
        listed[path] = (row["run_accession"], int(size), md5.lower(), row["instrument_model"])
for src in sources:
    got = listed.get(src["submitted_path"])
    want = (src["run_accession"], int(src["submitted_bytes"]), src["submitted_md5"].lower(), "454 GS FLX Titanium")
    if got != want:
        raise SystemExit(f"filereport drift for {src['sff_file']}: {got} != {want}")
print(f"filereport ok: {len(sources)} pinned files listed with matching size/md5")


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_header(path: Path, src: dict) -> None:
    with path.open("rb") as handle:
        head = handle.read(440)
    if len(head) < 440 or head[:4] != b".sff":
        raise ValueError("missing SFF magic")
    magic, version, index_offset, index_length, nreads, header_len, key_len, nflows, fmt = struct.unpack_from(
        ">I4sQIIHHHB", head, 0
    )
    flow_chars = head[31:31 + nflows]
    key = head[31 + nflows:31 + nflows + key_len]
    problems = []
    if version != b"\x00\x00\x00\x01":
        problems.append(f"version={version.hex()}")
    if nflows != 400 or fmt != 1 or key_len != 4 or header_len != 440:
        problems.append(f"nflows={nflows} fmt={fmt} key_len={key_len} header_len={header_len}")
    if flow_chars != b"TACG" * 100 or key != b"TCAG":
        problems.append("flow chars / key mismatch")
    if nreads != int(src["number_of_reads"]):
        problems.append(f"reads={nreads}")
    if index_offset != int(src["index_offset"]) or index_length != int(src["index_length"]):
        problems.append("index block moved")
    if index_offset + index_length != path.stat().st_size:
        problems.append("index block is not at end of file")
    if problems:
        raise ValueError("; ".join(problems))


def payload_ok(path: Path, src: dict) -> bool:
    if not path.is_file() or path.stat().st_size != int(src["submitted_bytes"]):
        return False
    if md5_file(path) != src["submitted_md5"].lower():
        return False
    check_header(path, src)
    return True


def fetch(src: dict, target: Path) -> None:
    size = int(src["submitted_bytes"])
    part = target.with_name(target.name + ".part")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        # ftp.sra.ebi.ac.uk intermittently answers https range requests with a
        # 403 HTML page; alternate https/http (integrity is enforced by MD5).
        scheme = "https" if attempt % 2 == 1 else "http"
        url = f"{scheme}://{src['submitted_path']}"
        if part.exists():
            with part.open("rb") as handle:
                lead = handle.read(4)
            if part.stat().st_size > size or (len(lead) == 4 and lead != b".sff"):
                print(f"  discard invalid partial {part.name} bytes={part.stat().st_size}")
                part.unlink()
        have = part.stat().st_size if part.exists() else 0
        if have < size:
            print(f"  attempt {attempt} {url} resume_from={have}")
            rc = subprocess.run(
                ["curl", "-fL", "-sS", "-C", "-", "--retry", "10", "--retry-delay", "5",
                 "--speed-limit", "1024", "--speed-time", "120", "-o", str(part), url],
                check=False,
            ).returncode
            if rc != 0:
                print(f"  curl rc={rc}; retrying")
                time.sleep(min(60, 5 * attempt))
                continue
        if not part.exists() or part.stat().st_size != size:
            print(f"  size mismatch {part.stat().st_size if part.exists() else 0} != {size}; retrying")
            continue
        got_md5 = md5_file(part)
        if got_md5 != src["submitted_md5"].lower():
            print(f"  md5 mismatch {got_md5}; discarding")
            part.unlink()
            continue
        check_header(part, src)
        part.replace(target)
        return
    raise SystemExit(f"failed to fetch {src['sff_file']} after {MAX_ATTEMPTS} attempts")


inventory = []
for index, src in enumerate(sources, 1):
    target = download_dir / src["sff_file"]
    if payload_ok(target, src):
        print(f"[{index}/{len(sources)}] cache hit {src['sff_file']} bytes={src['submitted_bytes']}")
    else:
        print(f"[{index}/{len(sources)}] fetch {src['sff_file']} bytes={src['submitted_bytes']}")
        if target.exists():
            target.unlink()
        fetch(src, target)
        print(f"  ok {src['sff_file']} md5={src['submitted_md5']}")
    inventory.append({k: src[k] for k in ("sff_file", "run_accession", "submitted_bytes", "submitted_md5", "number_of_reads")})

total = sum(int(r["submitted_bytes"]) for r in inventory)
if len(inventory) != EXPECTED_FILES or total != EXPECTED_BYTES:
    raise SystemExit("aggregate inventory mismatch")
(download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
print(f"download complete files={len(inventory)} bytes={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
