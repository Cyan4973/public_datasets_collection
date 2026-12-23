#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip file with its own
# FITS card reader (it does not import the recipe's scripts/), recomputes the
# BAT_DPH DATASUM with a different implementation, recomputes the column
# offsets from TTYPE/TFORM, re-reads every DPH_COUNTS row as big-endian
# int16 through array.byteswap, and re-applies the same policy as build.sh:
# values outside 0..255 are fatal except TNULL (-32768: row dropped),
# channels 0 and 79 dropped, rows dropped when DATA_FLAGS != 0, EXPOSURE <= 0 or < 20 s
# or any kept in-band value >= 250 (possible 8-bit wrap).  Stored samples
# must equal the independent decode byte for byte; index, per-row decision
# table and manifest totals must agree.  Rejects constant or duplicate
# samples.  Structural zeros (module gaps, disabled detectors) are expected
# and reported, not rejected.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_bat_survey_dph_counts_u8"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I -B - "${SCRIPT_DIR}" "${DATA_ROOT}" <<'PY'
from __future__ import annotations

import array
import csv
import gzip
import hashlib
import json
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "heasarc_swift_bat_survey_dph_counts_u8"
PRIMARY = "swift_bat_survey_dph_counts_u8"
LAYOUT = ["TIME:1D", "EXPOSURE:1D", "DPH_COUNTS:3958240I", "DATA_FLAGS:1I", "GAIN_INDEX:1J",
          "OFFSET_INDEX:1J", "LDPNAME:240A15", "BLOCK_MAP:1I", "NUM_DETS:1J", "APID:1I", "LDP:1J"]
NCH, NX, NY = 80, 286, 173
NV = NCH * NX * NY
KEEP = list(range(1, 79))
NOUT = len(KEEP) * NX * NY
GUARD = 250
MIN_EXP = 20.0
dl = data / "downloads" / DATASET_ID
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
dec_path = data / "filtered" / DATASET_ID / "row_decisions.tsv"
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def hdr(raw: bytes, pos: int):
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


def datalen(c: dict) -> int:
    if int(c.get("NAXIS", "0")) == 0:
        return 0
    n = 1
    for i in range(1, int(c["NAXIS"]) + 1):
        n *= int(c[f"NAXIS{i}"])
    return abs(int(c["BITPIX"])) // 8 * int(c.get("GCOUNT", "1")) * (int(c.get("PCOUNT", "0")) + n)


def fits_datasum(unit: bytes) -> int:
    s = 0
    for (w,) in struct.iter_unpack(">I", unit):
        s += w
    while s >> 32:
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {PRIMARY} or declared[PRIMARY]["role"] != "primary":
    fail(f"manifest series {sorted(declared)} unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
    sources = list(csv.DictReader(fh, delimiter="\t"))
with (dl / "download_plan.tsv").open(encoding="utf-8", newline="") as fh:
    plan = {r["file_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
if not sources or len({s["obsid"] for s in sources}) != len(sources) or len({s["month"] for s in sources}) != len(sources):
    fail("sources.tsv empty or duplicate obsid/month")
for s in sources:
    if not ("2005_01" <= s["month"] <= "2025_12") or not re.fullmatch(r"\d{4}_\d\d", s["month"]):
        fail(f"{s['file_name']}: month {s['month']} outside 2005_01..2025_12")
    if not re.fullmatch(rf"sw{s['obsid']}bsvpbo[0-9a-f]+g[0-9a-f]+\.dph\.gz", s["file_name"]):
        fail(f"{s['file_name']}: not a pointed BAT survey DPH file")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != PRIMARY or row.get("role") != "primary":
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
with dec_path.open(encoding="utf-8", newline="") as fh:
    decisions = {(d["file_name"], int(d["row"])): d["decision"] for d in csv.DictReader(fh, delimiter="\t")}

expected, digests, zero_fracs = set(), set(), []
reasons = {}
total_bytes = total_rows = 0
for k, src in enumerate(sources, 1):
    name = src["file_name"]
    gzb = (dl / "dph" / name).read_bytes()
    if len(gzb) != int(src["size_bytes"]) or hashlib.sha256(gzb).hexdigest() != plan[name]["sha256"]:
        fail(f"{name}: size/sha256 differs from pin/download plan")
    raw = gzip.decompress(gzb)
    prim, pos = hdr(raw, 0)
    if prim.get("SIMPLE") != "T" or prim.get("INSTRUME") != "BAT":
        fail(f"{name}: not a BAT FITS file")
    pos += (datalen(prim) + 2879) // 2880 * 2880
    ext = None
    for _ in range(16):
        c, dpos = hdr(raw, pos)
        if c.get("EXTNAME") == "BAT_DPH":
            ext = c
            break
        pos = dpos + (datalen(c) + 2879) // 2880 * 2880
    if ext is None:
        fail(f"{name}: no BAT_DPH HDU")
    for key, want in (("XTENSION", "BINTABLE"), ("TELESCOP", "SWIFT"), ("INSTRUME", "BAT"),
                      ("DATAMODE", "Survey_80"), ("LDPEBINS", "80"), ("OBS_ID", src["obsid"]),
                      ("TDIM3", "(80,286,173)"), ("TNULL3", "-32768"), ("PCOUNT", "0"),
                      ("NAXIS2", src["naxis2"]), ("DATASUM", src["dph_datasum"])):
        if ext.get(key) != want:
            fail(f"{name}: BAT_DPH {key}={ext.get(key)!r}, want {want!r}")
    if "TZERO3" in ext or "TSCAL3" in ext:
        fail(f"{name}: DPH_COUNTS scaled")
    sig, off, offs = [], 0, {}
    for i in range(1, int(ext["TFIELDS"]) + 1):
        tf = ext[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([LBIJKAED])(\d*)", tf)
        if m is None:
            fail(f"{name}: unsupported TFORM{i}={tf}")
        tt = ext.get(f"TTYPE{i}", "").strip()
        sig.append(f"{tt}:{tf}")
        offs[tt] = off
        off += int(m.group(1) or 1) * WIDTH[m.group(2)]
    n1, n2 = int(ext["NAXIS1"]), int(ext["NAXIS2"])
    if sig != LAYOUT or off != n1:
        fail(f"{name}: BAT_DPH layout {sig} / sum {off} vs NAXIS1 {n1}")
    if not 1 <= n2 <= 8:
        fail(f"{name}: NAXIS2 {n2} outside 1..8")
    unit = raw[dpos:dpos + (n1 * n2 + 2879) // 2880 * 2880]
    unit += b"\0" * ((n1 * n2 + 2879) // 2880 * 2880 - len(unit))
    if fits_datasum(unit) != int(ext["DATASUM"]):
        fail(f"{name}: DATASUM mismatch")
    stem = name.removesuffix(".dph.gz")
    for r in range(n2):
        base = dpos + r * n1
        exposure = struct.unpack_from(">d", raw, base + offs["EXPOSURE"])[0]
        flags = struct.unpack_from(">h", raw, base + offs["DATA_FLAGS"])[0]
        a = array.array("h")
        a.frombytes(raw[base + offs["DPH_COUNTS"]:base + offs["DPH_COUNTS"] + 2 * NV])
        if sys.byteorder == "little":
            a.byteswap()
        lo, hi = min(a), max(a)
        reason = None
        if lo < 0:
            others = [v for v in a if v < 0 and v != -32768]
            if others:
                fail(f"{name} row {r}: negative non-null value {others[0]}")
            reason = "null_values"
        if hi > 255:
            fail(f"{name} row {r}: value {hi} > 255")
        if reason is None:
            vals = bytes(array.array("B", a))
            kept = bytearray(NOUT)
            for j, ch in enumerate(KEEP):
                kept[j::len(KEEP)] = vals[ch::NCH]
            kept = bytes(kept)
            imax = max(kept)
            if flags != 0:
                reason = f"data_flags_{flags}"
            elif not exposure > 0:
                reason = "nonpositive_exposure"
            elif exposure < MIN_EXP:
                reason = f"short_exposure_lt_{MIN_EXP:g}s"
            elif imax >= GUARD:
                reason = f"inband_max_{imax}_ge_{GUARD}"
            else:
                reason = "keep"
        total_rows += 1
        if decisions.get((name, r)) != reason:
            fail(f"{name} row {r}: decision {decisions.get((name, r))!r} != independent {reason!r}")
        if reason != "keep":
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        rel = f"samples/{DATASET_ID}/{PRIMARY}/{stem}_row{r}.bin"
        expected.add(rel)
        idx = by_path.get(rel)
        if idx is None:
            fail(f"missing index row {rel}")
        stored = (data / rel).read_bytes()
        if stored != kept:
            fail(f"{rel}: stored bytes differ from independent decode")
        if idx["value_count"] != NOUT or idx["sample_size_bytes"] != NOUT or idx.get("shape") != [NY, NX, len(KEEP)]:
            fail(f"{rel}: index counts/shape wrong")
        if idx.get("min") != min(kept) or idx.get("max") != imax:
            fail(f"{rel}: index min/max differ from stored values")
        if idx.get("obsid") != src["obsid"] or idx.get("row") != r or idx.get("month") != src["month"]:
            fail(f"{rel}: index provenance wrong")
        if min(kept) == imax:
            fail(f"{rel}: constant sample")
        d = hashlib.sha256(kept).hexdigest()
        if d in digests:
            fail(f"{rel}: duplicate primary sample")
        digests.add(d)
        zf = kept.count(0) / NOUT
        if abs(idx.get("zero_fraction", -1) - round(zf, 6)) > 1e-9:
            fail(f"{rel}: zero_fraction differs")
        if zf > 0.99:
            fail(f"{rel}: degenerate sample (zero fraction {zf:.4f})")
        zero_fracs.append(zf)
        total_bytes += len(stored)
    print(f"verified {k}/{len(sources)} {name}", flush=True)

if len(decisions) != total_rows:
    fail(f"row_decisions.tsv has {len(decisions)} rows, files hold {total_rows}")
if set(by_path) != expected:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected:
    fail(f"unexpected files under samples/: {sorted(on_disk ^ expected)[:5]}")
n = len(expected)
if n < 5:
    fail(f"only {n} samples")
if total_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
ser = declared[PRIMARY]
if ser["sample_count"] != n or ser["total_size_bytes"] != total_bytes:
    fail(f"manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) "
         f"!= realized ({n}, {total_bytes})")
print(f"verify ok: files={len(sources)} rows={total_rows} samples={n} values={total_bytes} bytes={total_bytes} "
      f"values_per_sample={NOUT} dropped={reasons or 0} zero_fraction median={statistics.median(zero_fracs):.3f} "
      f"min={min(zero_fracs):.3f} max={max(zero_fracs):.3f} (structural gaps + empty bins, expected)")
PY
echo "[$(date -u -Is)] verify complete"
