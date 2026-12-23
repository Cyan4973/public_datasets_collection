#!/usr/bin/env python3
"""MRO MCS Level-2 DDR retrieved temperature (T) -> little-endian float64.

Subcommands
  check-download  structural validation of one downloaded DDR.TAB/LBL pair
  build           line/column-name parser: emit one float64 sample per product
  verify          independent fixed-byte (PDS label layout) re-derivation and
                  byte comparison of every sample, index and manifest totals

Pure standard library. Values are the printed 3-decimal Kelvin strings parsed
with float() (correctly rounded to binary64); the -9999 fill is dropped.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64"
SERIES_ID = "mcs_ddr_retrieved_temperature_k_f64"
PIPELINE = "Level 2 pipeline v6.2.1 processed with mode = 1 in 2D"
DATA_SET_ID = '"MRO-M-MCS-5-DDR-V6.2"'
ROW_BYTES = 17954          # one profile record (DDR1 header + 105 DDR2 levels)
DDR1_BYTES = 1049          # DDR1 profile header incl. LF; container START_BYTE 1050
LEVEL_BYTES = 161          # DDR2 level row incl. LF
LEVELS = 105
T_START, T_BYTES = 17, 8   # MCS_DDR2.FMT column T (1-based START_BYTE)
DDR2_NAMES = ["1", "Pres", "T", "T_err", "Dust", "Dust_err", "H2Ovap", "H2Ovap_err",
              "H2Oice", "H2Oice_err", "CO2ice", "CO2ice_err", "Alt", "Lat", "Lon"]
FILL = -9999.0
T_MIN_K, T_MAX_K = 80.0, 360.0   # hard plausibility bounds (fatal outside)
T_RE = re.compile(r"\d{2,3}\.\d{3}")
FILL_RE = re.compile(r"-9999(\.0+)?")


# ----------------------------------------------------------------- helpers
def read_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if not rows:
        raise SystemExit("sources.tsv is empty")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(8 << 20):
            h.update(block)
    return h.hexdigest()


def parse_label(text: str, fname: str) -> tuple[int, int]:
    """Return (table_offset_1based, rows) after checking the fixed layout."""
    def kv(key: str) -> str:
        m = re.search(rf"^\s*{key}\s*=\s*(.+?)\s*$", text, re.M)
        return m.group(1) if m else ""
    m = re.search(r'\^TABLE\s*=\s*\("([^"]+)",\s*(\d+)\s*<BYTES>\)', text)
    if not m or m.group(1) != fname:
        raise SystemExit(f"{fname}: label ^TABLE pointer missing or mismatched")
    if kv("DATA_SET_ID") != DATA_SET_ID or kv("PRODUCT_ID") != f'"{fname}"':
        raise SystemExit(f"{fname}: label DATA_SET_ID/PRODUCT_ID mismatch")
    rows = int(kv("ROWS"))
    if int(kv("ROW_BYTES")) != ROW_BYTES or int(kv("FILE_RECORDS")) != rows:
        raise SystemExit(f"{fname}: unexpected ROW_BYTES/FILE_RECORDS")
    cont = re.search(r"OBJECT\s*=\s*CONTAINER(.*?)END_OBJECT\s*=\s*CONTAINER", text, re.S)
    if not cont:
        raise SystemExit(f"{fname}: no FRAME_STRUCTURE container")
    c = cont.group(1)
    want = {"START_BYTE": DDR1_BYTES + 1, "BYTES": LEVEL_BYTES, "REPETITIONS": LEVELS}
    for key, val in want.items():
        mm = re.search(rf"^\s*{key}\s*=\s*(\d+)", c, re.M)
        if not mm or int(mm.group(1)) != val:
            raise SystemExit(f"{fname}: container {key} != {val}")
    return int(m.group(2)), rows


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array("d", values)
        values.byteswap()
    return values.tobytes()


def paths(repo_root: Path, data_dir: str) -> dict[str, Path]:
    root = Path(data_dir)
    if not root.is_absolute():
        root = repo_root / root
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def sample_name(src: dict[str, str]) -> str:
    return f"{src['volume']}_{src['filename'][:-4]}_T.f64"


# --------------------------------------------------------- check-download
def cmd_check_download(args: argparse.Namespace) -> int:
    tab, lbl = Path(args.tab), Path(args.lbl)
    fname = tab.name
    offset, rows = parse_label(lbl.read_text(encoding="ascii"), fname)
    size = tab.stat().st_size
    if rows != int(args.profiles) or size != offset - 1 + rows * ROW_BYTES or size != int(args.size):
        raise SystemExit(f"{fname}: size/rows mismatch size={size} rows={rows}")
    with tab.open("rb") as fh:
        head = fh.read(offset - 1).decode("ascii")
        if PIPELINE not in head or f"# Produced {rows} profiles" not in head:
            raise SystemExit(f"{fname}: header is not {PIPELINE!r} / {rows} profiles")
        names = [c.strip() for c in head.rstrip("\n").split("\n")[-1].split(",")]
        if names != DDR2_NAMES:
            raise SystemExit(f"{fname}: DDR2 column-name line changed: {names}")
        for k in range(rows):
            rec = fh.read(ROW_BYTES)
            if len(rec) != ROW_BYTES or not rec.startswith(b'0, "') or rec[DDR1_BYTES - 1] != 10:
                raise SystemExit(f"{fname}: profile record {k} malformed")
            for i in range(LEVELS):
                if rec[DDR1_BYTES + i * LEVEL_BYTES + LEVEL_BYTES - 1] != 10:
                    raise SystemExit(f"{fname}: level row {k}/{i} not LF-terminated")
        if fh.read(1):
            raise SystemExit(f"{fname}: trailing bytes after last record")
    if args.sha256 and sha256_file(tab) != args.sha256:
        raise SystemExit(f"{fname}: SHA-256 mismatch")
    print(f"check_download=ok file={fname} bytes={size} profiles={rows}")
    return 0


# ------------------------------------------------------------------ build
def parse_lines(text: str, fname: str, profiles: int) -> tuple[array, dict]:
    """Line-oriented parse keyed on the '1,'-prefixed DDR2 column-name line."""
    lines = text.split("\n")
    if lines[-1] != "":
        raise SystemExit(f"{fname}: file does not end with LF")
    lines.pop()
    pos = 0
    while pos < len(lines) and lines[pos].startswith("#"):
        if lines[pos].startswith("# Level 2 pipeline") and PIPELINE not in lines[pos]:
            raise SystemExit(f"{fname}: foreign pipeline line {lines[pos]!r}")
        pos += 1
    name_lines = []
    while pos < len(lines) and lines[pos].startswith("1,"):
        name_lines.append(lines[pos])
        pos += 1
    if len(name_lines) != 2:
        raise SystemExit(f"{fname}: expected DDR1+DDR2 column-name lines, got {len(name_lines)}")
    names = [c.strip() for c in name_lines[1].split(",")]
    if names[:3] != ["1", "Pres", "T"] or "T" not in names:
        raise SystemExit(f"{fname}: DDR2 names unexpected {names}")
    nf, t_idx = len(names), names.index("T")
    out = array("d")
    stats = {"profiles": 0, "level_rows": 0, "fill_dropped": 0, "nonzero_flag_kept": 0}
    cur_levels = None
    for ln in lines[pos:]:
        if '"' in ln:  # DDR1 profile header row (quoted Date/UTC strings)
            if cur_levels is not None and cur_levels != LEVELS:
                raise SystemExit(f"{fname}: profile with {cur_levels} levels")
            stats["profiles"] += 1
            cur_levels = 0
            continue
        fields = ln.split(",")
        if len(fields) != nf or cur_levels is None:
            raise SystemExit(f"{fname}: unexpected line {ln[:80]!r}")
        cur_levels += 1
        stats["level_rows"] += 1
        tok = fields[t_idx].strip()
        if FILL_RE.fullmatch(tok):
            stats["fill_dropped"] += 1
            continue
        if not T_RE.fullmatch(tok):
            raise SystemExit(f"{fname}: T token not a 3-decimal Kelvin value: {tok!r}")
        v = float(tok)
        if round(v * 1000.0) != int(tok.replace(".", "")):
            raise SystemExit(f"{fname}: milli-K round trip failed for {tok!r}")
        if not (T_MIN_K <= v <= T_MAX_K):
            raise SystemExit(f"{fname}: implausible temperature {tok} K")
        if fields[0].strip() != "0":
            stats["nonzero_flag_kept"] += 1
        out.append(v)
    if cur_levels != LEVELS or stats["profiles"] != profiles:
        raise SystemExit(f"{fname}: profiles={stats['profiles']} expected {profiles}")
    return out, stats


def cmd_build(args: argparse.Namespace) -> int:
    p = paths(Path(args.repo_root), args.data_dir)
    sources = read_sources(Path(args.sources))
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.f64"):
        old.unlink()
    records, src_hashes = [], []
    for src in sources:
        tab = p["downloads"] / src["volume"] / src["filename"]
        if not tab.is_file() or tab.stat().st_size != int(src["size_bytes"]):
            raise SystemExit(f"missing or wrong-sized local product {tab}")
        digest = sha256_file(tab)
        if src.get("sha256") and src["sha256"] != digest:
            raise SystemExit(f"{tab.name}: SHA-256 mismatch")
        vals, st = parse_lines(tab.read_bytes().decode("ascii"), src["filename"], int(src["profiles"]))
        if len(vals) < 1000:
            raise SystemExit(f"{tab.name}: only {len(vals)} valid T values")
        data = to_le_bytes(vals)
        out = p["samples"] / sample_name(src)
        out.write_bytes(data)
        stored = struct.unpack(f"<{len(vals)}d", data)
        records.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(p["root"])),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "min": min(stored),
            "max": max(stored),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_volume": src["volume"],
            "source_file": src["filename"],
            "source_sha256": digest,
            **st,
        })
        src_hashes.append((src["volume"], src["filename"], src["size_bytes"], digest))
        print(f"sample {out.name} values={len(vals)} profiles={st['profiles']} "
              f"fill={st['fill_dropped']} min={min(stored)} max={max(stored)}", flush=True)
    p["index"].write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
    counts = [r["value_count"] for r in records]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(records),
        "total_values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in records),
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "profiles": sum(r["profiles"] for r in records),
        "fill_dropped": sum(r["fill_dropped"] for r in records),
        "nonzero_flag_kept": sum(r["nonzero_flag_kept"] for r in records),
        "t_min": min(r["min"] for r in records),
        "t_max": max(r["max"] for r in records),
    }
    (p["filtered"] / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (p["filtered"] / "source_sha256.tsv").write_text(
        "volume\tfilename\tsize_bytes\tsha256\n" + "".join("\t".join(h) + "\n" for h in src_hashes),
        encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


# ----------------------------------------------------------------- verify
def fixed_layout_values(tab: Path, lbl: Path) -> array:
    """Independent decode: PDS label byte layout, T at DDR2 bytes 17..24."""
    offset, rows = parse_label(lbl.read_text(encoding="ascii"), tab.name)
    data = tab.read_bytes()
    if len(data) != offset - 1 + rows * ROW_BYTES:
        raise SystemExit(f"{tab.name}: size disagrees with label")
    out = array("d")
    for k in range(rows):
        base = offset - 1 + k * ROW_BYTES + DDR1_BYTES
        for i in range(LEVELS):
            lv = base + i * LEVEL_BYTES
            if data[lv + T_START - 2] != 0x2C or data[lv + T_START - 1 + T_BYTES] != 0x2C:
                raise SystemExit(f"{tab.name}: T column delimiters missing at {k}/{i}")
            tok = data[lv + T_START - 1: lv + T_START - 1 + T_BYTES].decode("ascii").strip()
            v = float(tok)
            if v == FILL:
                continue
            if not (T_MIN_K <= v <= T_MAX_K) or len(tok.split(".")[1]) != 3:
                raise SystemExit(f"{tab.name}: bad T token {tok!r}")
            out.append(v)
    return out


def cmd_verify(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    p = paths(repo_root, args.data_dir)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("manifest primary series missing")
    index = [json.loads(ln) for ln in p["index"].read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(index) != len(sources):
        raise SystemExit(f"index rows {len(index)} != sources {len(sources)}")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    if on_disk != sorted(sample_name(s) for s in sources):
        raise SystemExit("sample directory does not match the pinned source list")
    seen, counts, total_bytes = set(), [], 0
    for src, rec in zip(sources, index):
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "source_file": src["filename"], "source_volume": src["volume"],
        }
        for k, v in expect.items():
            if rec.get(k) != v:
                raise SystemExit(f"index field {k} mismatch for {src['filename']}: {rec.get(k)!r}")
        tab = p["downloads"] / src["volume"] / src["filename"]
        lbl = tab.with_suffix(".LBL")
        vals = fixed_layout_values(tab, lbl)
        ref = to_le_bytes(vals)
        sample = p["root"] / rec["sample_path"]
        got = sample.read_bytes()
        if got != ref:
            raise SystemExit(f"{sample.name}: bytes differ from independent fixed-layout decode")
        n = len(vals)
        if rec["value_count"] != n or rec["sample_size_bytes"] != 8 * n:
            raise SystemExit(f"{sample.name}: index counts wrong")
        if rec["min"] != min(vals) or rec["max"] != max(vals):
            raise SystemExit(f"{sample.name}: index min/max wrong")
        distinct = len(set(vals))
        if n < 1000 or distinct < 100 or min(vals) == max(vals):
            raise SystemExit(f"{sample.name}: degenerate (n={n}, distinct={distinct})")
        h = hashlib.sha256(got).hexdigest()
        if h in seen or h != rec["sha256"]:
            raise SystemExit(f"{sample.name}: duplicate sample or hash mismatch")
        seen.add(h)
        counts.append(n)
        total_bytes += len(got)
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals stale: samples={len(index)} bytes={total_bytes}")
    med = statistics.median(counts)
    if sum(counts) < 10000 or med < 1000:
        raise SystemExit("acceptance floor not met")
    print(f"verify=ok samples={len(index)} values={sum(counts)} bytes={total_bytes} "
          f"median_values={med} min_values={min(counts)} max_values={max(counts)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-download")
    for k in ("--tab", "--lbl", "--size", "--profiles"):
        c.add_argument(k, required=True)
    c.add_argument("--sha256", default="")
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--repo-root", required=True)
        b.add_argument("--data-dir", required=True)
        b.add_argument("--sources", required=True)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
