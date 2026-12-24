#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip prefix with the gzip
# module and a separate FITS card reader (it does not import the build
# modules), recomputes the PIX_PHAS descriptor offset and heap start from the
# TFORMs/THEAP, re-reads the PIX_PHAS arrays of the first 3,000 rows per
# descriptor, and checks samples, index, stats and manifest against it under
# the same policy as build.sh (negatives kept and counted, nothing clipped,
# imputed or dropped).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16"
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
DATASET_ID = "heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16"
PRIMARY = "ixpe_gpd_du2_l1_pix_phas_roi_adc_i16"
N_EVENTS = 3000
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
    if not re.fullmatch(r"ixpe\d{8}_det2_evt1_v\d{2}\.fits\.gz", s["file_name"]):
        fail(f"{s['file_name']}: not a public DU2 L1 event file name")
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
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 16, "little", 2):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
expected_paths, digests, counts = set(), set(), []
total_bytes = 0
summary = []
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
        for key, want in (("XTENSION", "BINTABLE"), ("EXTNAME", "EVENTS"), ("DETNAM", "DU2"),
                          ("INSTRUME", "GPD"), ("TELESCOP", "IXPE"), ("OBS_ID", src["obs_id"])):
            if ev.get(key) != want:
                fail(f"{name}: EVENTS {key}={ev.get(key)!r}, want {want!r}")
        for key, want in (("DETNAM", "DU2"), ("FILE_LVL", "1"), ("OBS_MODE", "OBSERVATION")):
            if prim.get(key) != want:
                fail(f"{name}: primary {key}={prim.get(key)!r}, want {want!r}")
        # native unscaled ADC regime only (no pedestal-map subtraction, no PHASCALE rescaling)
        # unscaled ADC regime only: PHASCALE absent or exactly 1.0, zero-suppression threshold 18
        if ("PHASCALE" in ev and float(ev["PHASCALE"]) != 1.0) or ev.get("ZSUPTHR") != "18":
            fail(f"{name}: not the unscaled ADC regime (PHASCALE={ev.get('PHASCALE')!r} "
                 f"ZSUPTHR={ev.get('ZSUPTHR')!r})")
        width, off = 0, {}
        for i in range(1, int(ev["TFIELDS"]) + 1):
            tf = ev[f"TFORM{i}"].strip()
            m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])([LXBIJKAEDCM]?\(\d+\))?", tf)
            if m is None or (m.group(3) and m.group(2) not in "PQ"):
                fail(f"{name}: unsupported TFORM{i}={tf!r}")
            rep = int(m.group(1) or 1)
            nb = -(-rep // 8) if m.group(2) == "X" else rep * WIDTH[m.group(2)]
            off[ev.get(f"TTYPE{i}", "").strip()] = (width, tf, i)
            width += nb
        naxis1, naxis2, pcount = int(ev["NAXIS1"]), int(ev["NAXIS2"]), int(ev["PCOUNT"])
        if width != naxis1:
            fail(f"{name}: TFORMs do not add up to NAXIS1")
        want_forms = {"ROI_SIZE": "1J", "NUM_PIX": "1I", "MIN_CHIPX": "1I", "MAX_CHIPX": "1I",
                      "MIN_CHIPY": "1I", "MAX_CHIPY": "1I"}
        for col, tf in want_forms.items():
            if col not in off or off[col][1] != tf:
                fail(f"{name}: column {col} missing or not {tf}")
        if "PIX_PHAS" not in off:
            fail(f"{name}: PIX_PHAS missing")
        pix_off, pix_tf, pix_col = off["PIX_PHAS"]
        mm = re.fullmatch(r"1?QI\((\d+)\)", pix_tf)
        if mm is None:
            fail(f"{name}: PIX_PHAS TFORM {pix_tf!r} is not QI(n)")
        maxlen = int(mm.group(1))
        if any(f"{k}{pix_col}" in ev for k in ("TZERO", "TSCAL", "TNULL")):
            fail(f"{name}: PIX_PHAS has scaling/null keywords")
        heap_start = int(ev.get("THEAP", naxis1 * naxis2))
        got = (naxis1, naxis2, pcount, table_off, heap_start, pix_off)
        pin = tuple(int(src[k]) for k in ("naxis1", "naxis2", "pcount", "table_offset", "heap_start", "pix_offset"))
        if got != pin:
            fail(f"{name}: table geometry {got} differs from pin {pin}")
        if ev.get("CHECKSUM") != src["events_checksum"] or ev.get("DATASUM") != src["events_datasum"]:
            fail(f"{name}: EVENTS CHECKSUM/DATASUM keywords differ from pin")
        tend = table_off + naxis1 * naxis2
        raw = bytearray(head)
        raw += gz.read(tend - len(raw))
        if len(raw) < tend:
            fail(f"{name}: prefix does not cover the EVENTS table")
        desc = []
        for r in range(N_EVENTS):
            b = table_off + r * naxis1
            cnt, hoff = struct.unpack_from(">qq", raw, b + pix_off)
            roi = struct.unpack_from(">i", raw, b + off["ROI_SIZE"][0])[0]
            nump = struct.unpack_from(">h", raw, b + off["NUM_PIX"][0])[0]
            x0, x1, y0, y1 = (struct.unpack_from(">h", raw, b + off[c][0])[0]
                              for c in ("MIN_CHIPX", "MAX_CHIPX", "MIN_CHIPY", "MAX_CHIPY"))
            if not (0 < cnt <= maxlen) or hoff < 0 or hoff + 2 * cnt > pcount:
                fail(f"{name}: row {r + 1}: bad descriptor ({cnt}, {hoff})")
            if cnt != roi or cnt != (x1 - x0 + 1) * (y1 - y0 + 1):
                fail(f"{name}: row {r + 1}: count {cnt} != ROI_SIZE {roi} / rectangle")
            desc.append((cnt, hoff, nump))
        need = table_off + heap_start + max(h + 2 * c for c, h, _ in desc)
        raw += gz.read(need - len(raw))
    if len(raw) < need:
        fail(f"{name}: prefix does not cover the kept PIX_PHAS arrays")
    tdig = hashlib.sha256(memoryview(raw)[table_off:tend]).hexdigest()
    if src["table_sha256"] not in ("", "-") and src["table_sha256"] != tdig:
        fail(f"{name}: table sha256 differs from pin")
    heap0 = table_off + heap_start
    vals = []
    numpix_ok = 0
    contiguous = all(desc[i + 1][1] == desc[i][1] + 2 * desc[i][0] for i in range(len(desc) - 1))
    for cnt, hoff, nump in desc:
        ev_vals = struct.unpack_from(f">{cnt}h", raw, heap0 + hoff)
        numpix_ok += nump <= sum(1 for v in ev_vals if v != 0)
        vals.extend(ev_vals)
    del raw
    n = len(vals)
    cnt_v = Counter(vals)
    lo, hi = min(vals), max(vals)
    if lo == hi or len(cnt_v) < 50:
        fail(f"{name}: degenerate PIX_PHAS")
    zf = cnt_v.get(0, 0) / n
    if zf >= 0.98:
        fail(f"{name}: zero fraction {zf:.4f}")
    if hi <= 255:
        fail(f"{name}: no value above 255")
    if numpix_ok / N_EVENTS < 0.99:
        fail(f"{name}: NUM_PIX consistency {numpix_ok / N_EVENTS:.4f}")
    stem = name.removesuffix(".fits.gz")
    rel = f"samples/{DATASET_ID}/{PRIMARY}/{stem}.bin"
    expected_paths.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    if stored != struct.pack(f"<{n}h", *vals):
        fail(f"{rel}: stored bytes differ from independent decode")
    back = array("h")
    back.frombytes(stored)
    if sys.byteorder != "little":
        back.byteswap()
    if row["value_count"] != n or row["sample_size_bytes"] != len(stored) or row.get("shape") != [n]:
        fail(f"{rel}: index counts/shape wrong")
    if row.get("min") != min(back) or row.get("max") != max(back) or row.get("events") != N_EVENTS:
        fail(f"{rel}: index min/max/events differ from stored int16 values")
    if row.get("role") != "primary":
        fail(f"{rel}: index role differs from manifest")
    d = hashlib.sha256(stored).hexdigest()
    if src["pix_sha256"] not in ("", "-") and src["pix_sha256"] != d:
        fail(f"{name}: sample sha256 differs from pin")
    if row.get("sample_sha256") != d or row.get("table_sha256") != tdig:
        fail(f"{rel}: index hashes differ")
    st = stats.get(name)
    if (st is None or st["values"] != n or st["min"] != lo or st["max"] != hi or st["distinct"] != len(cnt_v)
            or st["heap_contiguous"] != contiguous or st["events"] != N_EVENTS):
        fail(f"{name}: file_stats.json disagrees")
    if d in digests:
        fail(f"{rel}: duplicate primary sample")
    digests.add(d)
    counts.append(n)
    total_bytes += len(stored)
    neg = sum(c for v, c in cnt_v.items() if v < 0)
    a255 = sum(c for v, c in cnt_v.items() if v > 255) / n
    summary.append(a255)
    print(f"ok {name} [{src['object']}]: values={n} range={lo}..{hi} zeros={zf:.3f} >255={a255:.4f} "
          f"neg={neg} distinct={len(cnt_v)} contiguous={contiguous} numpix_ok={numpix_ok / N_EVENTS:.4f}")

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
s = sorted(summary)
print(f"per-file fraction >255: min={s[0]:.4f} median={s[len(s) // 2]:.4f} max={s[-1]:.4f}")
print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")
PY
echo "[$(date -u -Is)] verify complete"
