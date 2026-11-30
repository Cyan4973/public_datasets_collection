#!/usr/bin/env python3
"""FAST ESA L2 ion survey (fa_esa_l2_ies) raw 8-bit count codes: license
checks, payload validation and build. All local-only; download.sh does the
curl I/O.

Subcommands:
  check-license DATACITE_JSON SPASE_HTML NASA_HTML
                     DataCite record of DOI 10.48322/9t9w-1q28 must carry
                     rightsIdentifier cc0-1.0 and point to the SPASE record;
                     the SPASE record must name CC0-1.0; the NASA Science Data
                     license page must state CC0 for NASA-led mission data.
  s3-etag FILE PARTS  print the S3 ETag of a local file (single-part MD5, or
                     multipart MD5-of-MD5s over 8 MiB parts when PARTS > 0)
  inventory          open every pinned file, run all identity/layout checks,
                     decode the per-sweep variables and 'data', write
                     download_inventory.json
  build              emit samples, index and ingest stats

One sample = the kept sweeps of one orbit file, in stored record order, each
sweep the 32 angle-bin x 48 energy-step active block of the CDF_UINT1 'data'
zVariable (stored [64][96]; rows 0-31, columns 0-47; row-major, energy
fastest), unchanged 8-bit telemetry codes. Only mode_ind = 0 sweeps
(nbins 32, nenergy 48) are kept; the interleaved mode_ind = 1 sweeps
(64 x 48) are dropped.

Code 255: the CDF declares FILLVAL 255, but 255 is also the top code of the
onboard compression, and the file's data_quality variable defines bit 2 as
"counter overflow". A sweep containing 255 is kept (255 = saturated code) iff
its data_quality has bit 2 set and no angle row of its active block is all
255; otherwise the sweep is dropped as fill.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import CDF, CPR_GZIP, BytesSource, CDFError  # noqa: E402

DATASET_ID = "nasa_spdf_fast_esa_ies_raw_counts_u8"
SERIES_ID = "fast_iesa_survey_mode0_count_codes_u8"
BASE_URL = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
KEY_PREFIX = "spdf/cdaweb/data/fast/esa/l2/ies/"
SOURCES_SHA256 = "0ab20a0d81ddfac3f1c3669ec54b6d59222886342d52a5c91c54368df5b2968c"
SOURCES_COUNT = 80
PART_SIZE = 8 * 1024 * 1024

VAR = "data"
ROWS, COLS = 64, 96           # stored CDF dims [64 angle][96 energy], row-major
KEEP_ROWS = 32                # mode_ind 0: nbins = 32
KEEP_COLS = 48                # mode_ind 0: nenergy = 48
REC_BYTES = ROWS * COLS
KEEP_VALUES = KEEP_ROWS * KEEP_COLS
FILL = 255
OVERFLOW_BIT = 2              # data_quality: "add 2 for counter overflow"
MODE = 0
MIN_SAMPLE_VALUES = 1000
MAX_ZERO_FRACTION = 0.90
PER_SWEEP_VARS = {"nbins": 11, "nenergy": 11, "mode_ind": 11, "valid": 2, "data_quality": 11,
                  "time_delta": 45}
DT_SPLIT = 1.9               # s; ~1.27 s vs ~2.5 s accumulations (counted only)
DQ_FIELDNAM = ("Quality flag, 0 for good quality, add 2 for counter overflow overflow, "
               "add 4 for excess dead_time above 0.90")
CATDESC = "Survey Ion Raw Counts data with dimensions (96, 64, NUM_DISTS)"

DOI = "10.48322/9t9w-1q28"
SPASE_URL = "https://spase-metadata.org/NASA/NumericalData/FAST/ESA/L2/Ion/Survey/PT0.625S"
NASA_LICENSE_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)

if sys.byteorder != "little":
    raise SystemExit("this recipe assumes a little-endian host")


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "sources.tsv"
    raw = path.read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {got} != pinned {SOURCES_SHA256}")
    lines = raw.decode().splitlines()
    if lines[0].split("\t") != ["start", "orbit", "key", "size_bytes", "s3_etag", "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    out = []
    for ln in lines[1:]:
        start, orbit, key, size, etag, lm = ln.split("\t")
        m = re.fullmatch(re.escape(KEY_PREFIX) + r"(\d{4})/(\d{2})/fa_esa_l2_ies_(\d{14})_(\d{5})_v02\.cdf", key)
        if not m or m.group(3) != start or m.group(4) != orbit:
            raise SystemExit(f"bad sources.tsv row {ln!r}")
        out.append({"start": start, "orbit": orbit, "key": key, "size": int(size), "etag": etag,
                    "last_modified": lm, "name": key.rsplit("/", 1)[1]})
    if len(out) != SOURCES_COUNT:
        raise SystemExit(f"sources.tsv has {len(out)} rows, expected {SOURCES_COUNT}")
    return out


def s3_etag(path: Path, parts: int) -> str:
    if parts == 0:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = b""
    n = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(PART_SIZE)
            if not chunk:
                break
            digests += hashlib.md5(chunk).digest()
            n += 1
    return f"{hashlib.md5(digests).hexdigest()}-{n}"


# --------------------------------------------------------------------- license
def cmd_check_license(datacite: Path, spase: Path, nasa: Path) -> None:
    d = json.loads(datacite.read_text())["data"]
    attrs = d["attributes"]
    if d.get("id", "").lower() != DOI:
        raise SystemExit(f"DataCite record id {d.get('id')} != {DOI}")
    rights = attrs.get("rightsList") or []
    if not any((r.get("rightsIdentifier") or "").lower() == "cc0-1.0" for r in rights):
        raise SystemExit(f"DataCite rightsList lacks cc0-1.0: {rights}")
    titles = " ".join(t.get("title", "") for t in attrs.get("titles", []))
    if "FAST Electrostatic Analyzer" not in titles or "Ion Survey" not in titles:
        raise SystemExit(f"DataCite title unexpected: {titles}")
    if attrs.get("url") != SPASE_URL:
        raise SystemExit(f"DataCite url {attrs.get('url')} != {SPASE_URL}")
    s = spase.read_text(errors="replace")
    if "spdx.org/licenses/CC0-1.0" not in s or "FAST/ESA/L2/Ion/Survey/PT0.625S" not in s:
        raise SystemExit("SPASE record lacks the CC0-1.0 license or the product identifier")
    n = nasa.read_text(encoding="utf-8", errors="replace")
    n = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", n)))
    if NASA_LICENSE_SENTENCE not in n or "There are no restrictions on the usage of these data" not in n:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led missions")
    print(f"license ok: DataCite {DOI} cc0-1.0, SPASE CC0-1.0, NASA CC0 policy")


# --------------------------------------------------------------------- decode
def open_cdf(path: Path, src: dict) -> CDF:
    data = path.read_bytes()
    if len(data) != src["size"]:
        raise CDFError(f"{path.name}: size {len(data)} != pinned {src['size']}")
    return CDF(BytesSource(data), len(data))


def check_identity(c: CDF, src: dict) -> None:
    g = {k: (v[0] if v else None) for k, v in c.global_attrs.items()}
    want = {"Logical_source": "fa_esa_l2_ies", "Project": "FAST", "Mission_group": "FAST",
            "Logical_file_id": src["name"], "Generated_by": "FAST SOC",
            "Data_type": "l2_ies>Level 2 data: Iesa Survey"}
    for k, v in want.items():
        if g.get(k) != v:
            raise CDFError(f"{src['name']}: global {k} = {g.get(k)!r}, expected {v!r}")
    if not c.row_major:
        raise CDFError(f"{src['name']}: CDF is column-major; layout assumption broken")
    v = c.zvars.get(VAR)
    if v is None or v.data_type != 11 or v.dims != [ROWS, COLS] or v.dim_varys != [True, True] \
            or v.num_elems != 1:
        raise CDFError(f"{src['name']}: 'data' is not CDF_UINT1 [64,96]")
    if c.compression(VAR)[0] not in (0, CPR_GZIP):
        raise CDFError(f"{src['name']}: 'data' compression {c.compression(VAR)} is neither none nor GZIP")
    a = c.var_attrs[VAR]
    for k, want_v in (("FILLVAL", [FILL]), ("UNITS", "Counts"), ("DEPEND_1", "energy_channel"),
                      ("DEPEND_2", "pitch_angle_bin"), ("CATDESC", CATDESC)):
        if a.get(k) != want_v:
            raise CDFError(f"{src['name']}: data:{k} = {a.get(k)!r}, expected {want_v!r}")
    if c.var_attrs.get("data_quality", {}).get("FIELDNAM") != DQ_FIELDNAM:
        raise CDFError(f"{src['name']}: data_quality FIELDNAM changed; overflow-bit policy unverified")
    nrec = v.max_rec + 1
    if not 1 <= nrec <= 100000:
        raise CDFError(f"{src['name']}: implausible record count {nrec}")
    for name, dt in PER_SWEEP_VARS.items():
        pv = c.zvars.get(name)
        if pv is None or pv.data_type != dt or pv.dims != [] or pv.max_rec != v.max_rec:
            raise CDFError(f"{src['name']}: per-sweep variable {name} missing or inconsistent")


def per_sweep(c: CDF, name: str) -> list:
    raw = c.read_raw(name)
    if c.zvars[name].data_type == 2:
        return list(struct.unpack(f"<{len(raw) // 2}h", raw))
    if c.zvars[name].data_type == 45:
        return list(struct.unpack(f"<{len(raw) // 8}d", raw))
    return list(raw)


def extract(c: CDF, src: dict) -> tuple[bytes, dict]:
    """Return (sample bytes, stats) for one orbit file."""
    check_identity(c, src)
    nrec = c.zvars[VAR].max_rec + 1
    meta = {n: per_sweep(c, n) for n in PER_SWEEP_VARS}
    data = c.read_raw(VAR)
    if len(data) != nrec * REC_BYTES:
        raise CDFError(f"{src['name']}: data decoded to {len(data)} bytes")
    out = bytearray()
    st = {"source_records": nrec, "kept_sweeps": 0, "dropped_invalid": 0, "dropped_other_mode": 0,
          "dropped_fill": 0, "kept_data_quality_nonzero": 0, "kept_overflow_sweeps": 0,
          "kept_sweeps_dt_lt_1p9s": 0, "kept_sweeps_dt_ge_1p9s": 0}
    zero_cols = bytes(COLS - KEEP_COLS)
    zero_rows = bytes((ROWS - KEEP_ROWS) * COLS)
    full_fill_row = bytes([FILL]) * KEEP_COLS
    for r in range(nrec):
        if meta["valid"][r] != 1:
            st["dropped_invalid"] += 1
            continue
        if meta["mode_ind"][r] != MODE or meta["nbins"][r] != KEEP_ROWS or meta["nenergy"][r] != KEEP_COLS:
            st["dropped_other_mode"] += 1
            continue
        rec = data[r * REC_BYTES:(r + 1) * REC_BYTES]
        if rec[KEEP_ROWS * COLS:] != zero_rows:
            raise CDFError(f"{src['name']}: record {r} has nonzero values in angle rows 32-63 "
                           "although nbins = 32")
        rows = [rec[i * COLS:i * COLS + KEEP_COLS] for i in range(KEEP_ROWS)]
        for i in range(KEEP_ROWS):
            if rec[i * COLS + KEEP_COLS:(i + 1) * COLS] != zero_cols:
                raise CDFError(f"{src['name']}: record {r} has nonzero values in energy columns "
                               "48-95 although nenergy = 48")
        block = b"".join(rows)
        dq = meta["data_quality"][r]
        if FILL in block:
            if not (dq & OVERFLOW_BIT) or full_fill_row in rows:
                st["dropped_fill"] += 1
                continue
            st["kept_overflow_sweeps"] += 1
        if dq != 0:
            st["kept_data_quality_nonzero"] += 1
        if meta["time_delta"][r] < DT_SPLIT:
            st["kept_sweeps_dt_lt_1p9s"] += 1
        else:
            st["kept_sweeps_dt_ge_1p9s"] += 1
        out += block
        st["kept_sweeps"] += 1
    return bytes(out), st


def value_stats(b: bytes) -> dict:
    hist = [b.count(bytes([v])) for v in range(256)]
    distinct = sum(1 for n in hist if n)
    nz = [v for v in range(256) if hist[v]]
    return {"zero_fraction": round(hist[0] / len(b), 6) if b else 1.0, "distinct_values": distinct,
            "overflow_values": hist[FILL],
            "min": nz[0] if nz else None, "max": nz[-1] if nz else None}


# --------------------------------------------------------------------- commands
def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    srcs = load_sources(recipe_dir)
    inv = []
    for s in srcs:
        path = downloads / "cdf" / s["name"]
        c = open_cdf(path, s)
        sample, st = extract(c, s)
        st.update({"file": s["name"], "values": len(sample), "cdf_version": list(c.version),
                   "leaves": len(c.leaves(VAR))})
        st.update(value_stats(sample) if sample else {})
        inv.append(st)
        print(f"{s['name']}: records={st['source_records']} kept={st['kept_sweeps']} "
              f"invalid={st['dropped_invalid']} other_mode={st['dropped_other_mode']} "
              f"fill={st['dropped_fill']} overflow={st['kept_overflow_sweeps']} "
              f"zero_frac={st.get('zero_fraction')}")
    if sum(x["kept_sweeps"] for x in inv) == 0:
        raise SystemExit("no mode-0 sweeps in any pinned file")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
    print(f"inventory ok: {len(inv)} files, {sum(x['values'] for x in inv)} kept values")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    srcs = load_sources(recipe_dir)
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_root, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_root.rglob("*.bin"):
        old.unlink()
    rows, skipped, totals = [], [], {}
    for s in srcs:
        c = open_cdf(downloads / "cdf" / s["name"], s)
        sample, st = extract(c, s)
        for k, v in st.items():
            totals[k] = totals.get(k, 0) + v
        vs = value_stats(sample) if sample else {"zero_fraction": 1.0}
        if len(sample) < MIN_SAMPLE_VALUES:
            skipped.append({"file": s["name"], "reason": f"kept values {len(sample)} < {MIN_SAMPLE_VALUES}", **st})
            continue
        if vs["zero_fraction"] >= MAX_ZERO_FRACTION:
            skipped.append({"file": s["name"], "reason": f"zero fraction {vs['zero_fraction']} >= {MAX_ZERO_FRACTION}",
                            **st})
            continue
        rel = Path("samples") / DATASET_ID / SERIES_ID / s["start"][:4] / \
            f"fa_esa_l2_ies_{s['start']}_{s['orbit']}_mode0_counts.bin"
        out = data_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(sample)
        tmp.replace(out)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": str(rel),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(sample), "value_count": len(sample),
            "sample_shape": [st["kept_sweeps"], KEEP_ROWS, KEEP_COLS],
            "start": s["start"], "orbit": int(s["orbit"]), "source_key": s["key"],
            "source_variable": VAR, **st, **vs,
            "sha256": hashlib.sha256(sample).hexdigest(),
        })
        print(f"{rel}: sweeps={st['kept_sweeps']} values={len(sample)} zero_frac={vs['zero_fraction']} "
              f"max={vs['max']} overflow_values={vs['overflow_values']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
             "bytes": sum(r["sample_size_bytes"] for r in rows), "skipped": skipped, "totals": totals}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(f"build: {stats['samples']} samples, {stats['values']} values, {stats['bytes']} bytes, "
          f"{len(skipped)} skipped; totals {totals}")
    if not rows:
        raise SystemExit("no samples emitted")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("datacite", type=Path)
    lic.add_argument("spase", type=Path)
    lic.add_argument("nasa", type=Path)
    e = sub.add_parser("s3-etag")
    e.add_argument("path", type=Path)
    e.add_argument("parts", type=int)
    for name in ("inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(a.datacite, a.spase, a.nasa)
        elif a.cmd == "s3-etag":
            print(s3_etag(a.path, a.parts))
        elif a.cmd == "inventory":
            cmd_inventory(a.downloads, a.recipe_dir)
        else:
            cmd_build(a.downloads, a.recipe_dir, a.data_root)
    except CDFError as exc:
        raise SystemExit(f"CDF error: {exc}") from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
