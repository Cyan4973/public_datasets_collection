#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip prefix with the gzip
# module and a separate FITS card reader (it does not import the build
# modules), recomputes the LIVETIME byte offset from the TFORMs, and checks
# samples, index, stats and manifest against it under the same
# missing-value policy as build.sh (negatives fatal, nothing imputed).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="heasarc_ixpe_gpd_l1_event_livetime_pha_i32"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

from array import array
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import statistics
import struct
import sys
import tomllib

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "heasarc_ixpe_gpd_l1_event_livetime_pha_i32"
PRIMARY = "ixpe_gpd_du1_l1_event_livetime_us_i32"
prefix_dir = data / "downloads" / DATASET_ID / "prefix"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16, "P": 8, "Q": 16}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def header_at(raw: bytes, pos: int):
    cards = {}
    while True:
        block = raw[pos:pos + 2880]
        if len(block) < 2880:
            fail("truncated FITS header")
        pos += 2880
        for k in range(36):
            c = block[80 * k:80 * k + 80].decode("ascii")
            if c.startswith("END") and not c[3:].strip():
                return cards, pos
            if c[8:10] == "= ":
                v = c[10:].strip()
                v = v[1:].split("'")[0].rstrip() if v.startswith("'") else v.split("/")[0].strip()
                cards.setdefault(c[:8].strip(), v)


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {PRIMARY} or declared[PRIMARY]["role"] != "primary":
    fail(f"manifest series {sorted(declared)} unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as handle:
    sources = list(csv.DictReader(handle, delimiter="\t"))
names = [s["file_name"] for s in sources]
if not sources or len(set(names)) != len(names):
    fail("sources.tsv must pin distinct files")
if len({s["obs_dir"] for s in sources}) != len(sources):
    fail("sources.tsv must pin one file per observation directory")
objects = [re.sub(r"[^A-Z0-9+\-.]", "", s["object"].upper()) for s in sources]
if len(set(objects)) != len(objects):
    fail("sources.tsv must pin one file per target")
for s in sources:
    if not re.fullmatch(r"ixpe\d{8}_det1_evt1_v\d{2}\.fits\.gz", s["file_name"]):
        fail(f"{s['file_name']}: not a public DU1 L1 event file name")
    if not s["url"].startswith("https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/") or not s["url"].endswith(s["file_name"]):
        fail(f"{s['file_name']}: unexpected URL {s['url']}")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != PRIMARY:
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 32, "little", 4):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
expected_paths, digests, counts = set(), set(), []
total_bytes = 0
for src in sources:
    name = src["file_name"]
    prefix = prefix_dir / f"{name}.prefix"
    if prefix.stat().st_size > int(src["size_bytes"]):
        fail(f"{name}: prefix longer than the pinned file")
    with gzip.open(prefix, "rb") as gz:
        head = gz.read(65536)
        prim, pos = header_at(head, 0)
        if prim.get("SIMPLE") != "T" or prim.get("NAXIS") != "0":
            fail(f"{name}: unexpected primary HDU")
        if head[pos:pos + 8] != b"XTENSION":
            fail(f"{name}: EVENTS is not the first extension")
        ev, table_off = header_at(head, pos)
        for key, want in (("XTENSION", "BINTABLE"), ("EXTNAME", "EVENTS"), ("DETNAM", "DU1"),
                          ("INSTRUME", "GPD"), ("TELESCOP", "IXPE"), ("OBS_ID", src["obs_id"])):
            if ev.get(key) != want:
                fail(f"{name}: EVENTS {key}={ev.get(key)!r}, want {want!r}")
        for key, want in (("DETNAM", "DU1"), ("FILE_LVL", "1"), ("OBS_MODE", "OBSERVATION")):
            if prim.get(key) != want:
                fail(f"{name}: primary {key}={prim.get(key)!r}, want {want!r}")
        width, lt_off, t_off, lt_col = 0, None, None, None
        for i in range(1, int(ev["TFIELDS"]) + 1):
            # scalar/array forms ('1J', '16X') and heap descriptors ('QI(3952)', '1PB(12)')
            m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])([LXBIJKAEDCM]?\(\d+\))?", ev[f"TFORM{i}"].strip())
            if m is None or (m.group(3) and m.group(2) not in "PQ"):
                fail(f"{name}: unsupported TFORM{i}={ev[f'TFORM{i}']!r}")
            rep = int(m.group(1) or 1)
            nb = -(-rep // 8) if m.group(2) == "X" else rep * WIDTH[m.group(2)]
            ttype = ev.get(f"TTYPE{i}", "").strip()
            if ttype == "LIVETIME":
                lt_off, lt_col = width, i
            elif ttype == "TIME":
                t_off = width
                if ev[f"TFORM{i}"].strip() != "1D":
                    fail(f"{name}: TIME is not 1D")
            width += nb
        naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
        if lt_off is None or t_off is None or width != naxis1:
            fail(f"{name}: LIVETIME/TIME missing or TFORMs do not add up to NAXIS1")
        if ev[f"TFORM{lt_col}"].strip() != "1J" or ev.get(f"TUNIT{lt_col}") != "us":
            fail(f"{name}: LIVETIME is not 1J us")
        if any(f"{k}{lt_col}" in ev for k in ("TZERO", "TSCAL", "TNULL")):
            fail(f"{name}: LIVETIME has scaling/null keywords")
        if (naxis1, naxis2, table_off, lt_off) != (int(src["naxis1"]), int(src["naxis2"]), int(src["table_offset"]),
                                                  int(src["livetime_offset"])):
            fail(f"{name}: table geometry differs from pin")
        if ev.get("CHECKSUM") != src["events_checksum"] or ev.get("DATASUM") != src["events_datasum"]:
            fail(f"{name}: EVENTS CHECKSUM/DATASUM keywords differ from pin")
        rest = gz.read(table_off + naxis1 * naxis2 - len(head))
    raw = head + rest
    del head, rest
    if len(raw) < table_off + naxis1 * naxis2:
        fail(f"{name}: prefix does not cover the EVENTS table")
    body = memoryview(raw)[table_off:table_off + naxis1 * naxis2]
    tdig = hashlib.sha256(body).hexdigest()
    if src["table_sha256"] not in ("", "-") and src["table_sha256"] != tdig:
        fail(f"{name}: table sha256 differs from pin")
    lt = array("i")
    tm = array("d")
    for i in range(naxis2):
        base = i * naxis1
        lt.append(struct.unpack_from(">i", body, base + lt_off)[0])
        tm.append(struct.unpack_from(">d", body, base + t_off)[0])
    del body, raw
    n = len(lt)
    lo, hi = min(lt), max(lt)
    if lo < 0:
        fail(f"{name}: negative LIVETIME (policy: fatal)")
    cnt = Counter(lt)
    if lo == hi or len(cnt) < 100:
        fail(f"{name}: degenerate LIVETIME")
    if cnt.most_common(1)[0][1] / n >= 0.80:
        fail(f"{name}: fill value >= 80%")
    consistent = sum(1 for i in range(1, n) if lt[i] <= (tm[i] - tm[i - 1]) * 1e6 + 2.0) / (n - 1)
    if consistent < 0.99:
        fail(f"{name}: LIVETIME exceeds TIME interval for {1 - consistent:.4f} of rows")
    stem = name.removesuffix(".fits.gz")
    rel = f"samples/{DATASET_ID}/{PRIMARY}/{stem}.bin"
    expected_paths.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    expect = array("i", lt)
    if sys.byteorder != "little":
        expect.byteswap()
    if stored != expect.tobytes():
        fail(f"{rel}: stored bytes differ from independent decode")
    back = array("i")
    back.frombytes(stored)
    if sys.byteorder != "little":
        back.byteswap()
    if row["value_count"] != n or row["sample_size_bytes"] != len(stored) or row.get("shape") != [n]:
        fail(f"{rel}: index counts/shape wrong")
    if row.get("min") != min(back) or row.get("max") != max(back):
        fail(f"{rel}: index min/max differ from stored int32 values")
    if row.get("role") != "primary":
        fail(f"{rel}: index role differs from manifest")
    st = stats.get(name)
    if st is None or st["rows"] != n or st["min"] != lo or st["max"] != hi or st["distinct"] != len(cnt):
        fail(f"{name}: file_stats.json disagrees")
    d = hashlib.sha256(stored).hexdigest()
    if d in digests:
        fail(f"{rel}: duplicate primary sample")
    digests.add(d)
    counts.append(n)
    total_bytes += len(stored)
    s = sorted(lt)
    print(f"ok {name} [{src['object']}]: rows={n} range={lo}..{hi} median={s[n // 2]} "
          f"distinct={len(cnt)} >65535={sum(1 for v in lt if v > 65535) / n:.3f} consistency={consistent:.5f}")

if set(by_path) != expected_paths:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"unexpected files under samples/: {sorted(on_disk ^ expected_paths)[:5]}")
total_values = sum(counts)
median = statistics.median(counts)
if total_values < 10_000 and total_bytes < 100_000:
    fail("below aggregate floor")
if median < 1000:
    fail(f"median sample {median} values below floor")
if total_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
ser = declared[PRIMARY]
if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
    fail(f"manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) "
         f"!= realized ({len(rows)}, {total_bytes})")
print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")
PY
echo "[$(date -u -Is)] verify complete"
