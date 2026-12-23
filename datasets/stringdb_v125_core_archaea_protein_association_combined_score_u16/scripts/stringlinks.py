#!/usr/bin/env python3
"""STRING v12.5 core-Archaea protein.links combined_score -> uint16 LE samples.

Pure standard library. Subcommands:

  select  check that the pinned species table selects exactly the pinned taxids
  check   validate every downloaded organism file (download-time semantic check)
  build   emit one little-endian uint16 sample per organism network file
  verify  independently re-derive every sample and check index/stats/manifest
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "stringdb_v125_core_archaea_protein_association_combined_score_u16"
SERIES_ID = DATASET_ID
HEADER = b"protein1 protein2 combined_score"
VMIN, VMAX = 150, 999
MAX_MODE_FRACTION = 0.80
MIN_DISTINCT = 100
FILE_TEMPLATE = "{taxid}.protein.links.v12.5.txt.gz"


def read_pins(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ["taxid", "size_bytes", "string_name_compact"]:
        raise SystemExit(f"unexpected pin header in {path}")
    pins = []
    for line in lines[1:]:
        taxid, size, name = line.split("\t")
        pins.append({"taxid": taxid, "size_bytes": int(size), "name": name})
    taxids = [p["taxid"] for p in pins]
    if len(set(taxids)) != len(taxids) or taxids != sorted(taxids, key=int):
        raise SystemExit("pinned taxids must be unique and sorted numerically")
    return pins


def cmd_select(args: argparse.Namespace) -> None:
    pins = read_pins(Path(args.pins))
    lines = Path(args.species).read_text(encoding="utf-8").splitlines()
    if lines[0] != "#taxon_id\tSTRING_type\tSTRING_name_compact\tofficial_name_NCBI\tdomain":
        raise SystemExit(f"unexpected species header: {lines[0]!r}")
    selected = {}
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) != 5:
            raise SystemExit(f"malformed species row: {line!r}")
        if f[1] == "core" and f[4] == "Archaea":
            selected[f[0]] = f[2]
    pinned = {p["taxid"]: p["name"] for p in pins}
    if selected != pinned:
        missing = sorted(set(selected) ^ set(pinned), key=int)
        raise SystemExit(f"species selection differs from pins (symmetric difference {missing[:10]})")
    print(f"selection_ok core_archaea={len(selected)}")


def iter_rows(path: Path, taxid: str):
    """Yield (protein1, protein2, score) with full row validation (build/check parser)."""
    prefix = taxid.encode() + b"."
    with gzip.open(path, "rb") as fh:
        header = fh.readline().rstrip(b"\n")
        if header != HEADER:
            raise SystemExit(f"{path.name}: unexpected header {header!r}")
        for lineno, line in enumerate(fh, start=2):
            parts = line.rstrip(b"\n").split(b" ")
            if len(parts) != 3:
                raise SystemExit(f"{path.name}:{lineno}: expected 3 fields, got {line!r}")
            p1, p2, s = parts
            if not (p1.startswith(prefix) and p2.startswith(prefix)) or len(p1) <= len(prefix) or len(p2) <= len(prefix):
                raise SystemExit(f"{path.name}:{lineno}: protein id lacks taxid prefix {prefix!r}: {line!r}")
            if not s.isdigit():
                raise SystemExit(f"{path.name}:{lineno}: non-integer score {s!r}")
            v = int(s)
            if not VMIN <= v <= VMAX:
                raise SystemExit(f"{path.name}:{lineno}: score {v} outside [{VMIN},{VMAX}]")
            yield p1, p2, v


def scores_of(path: Path, taxid: str) -> tuple[array.array, dict]:
    values = array.array("H")
    lt = gt = eq = 0
    for p1, p2, v in iter_rows(path, taxid):
        values.append(v)
        if p1 < p2:
            lt += 1
        elif p1 > p2:
            gt += 1
        else:
            eq += 1
    return values, {"rows_p1_lt_p2": lt, "rows_p1_gt_p2": gt, "rows_self": eq}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def le_bytes(values: array.array) -> bytes:
    out = array.array("H", values)
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def distribution(c: collections.Counter) -> dict:
    total = sum(c.values())
    mode_value, mode_count = c.most_common(1)[0]
    return {
        "min": min(c),
        "max": max(c),
        "distinct_values": len(c),
        "mode_value": mode_value,
        "mode_fraction": round(mode_count / total, 6),
        "fraction_ge_400": round(sum(n for k, n in c.items() if k >= 400) / total, 6),
        "fraction_ge_700": round(sum(n for k, n in c.items() if k >= 700) / total, 6),
        "fraction_ge_900": round(sum(n for k, n in c.items() if k >= 900) / total, 6),
    }


def cmd_check(args: argparse.Namespace) -> None:
    pins = read_pins(Path(args.pins))
    dl = Path(args.downloads)
    inv_lines = ["taxid\tfile\tsize_bytes\tsha256\trows"]
    total_rows = 0
    for p in pins:
        path = dl / "links" / FILE_TEMPLATE.format(taxid=p["taxid"])
        size = path.stat().st_size
        if size != p["size_bytes"]:
            raise SystemExit(f"{path.name}: size {size} != pinned {p['size_bytes']}")
        rows = sum(1 for _ in iter_rows(path, p["taxid"]))
        if rows < 1000:
            raise SystemExit(f"{path.name}: only {rows} rows")
        total_rows += rows
        inv_lines.append(f"{p['taxid']}\t{path.name}\t{size}\t{sha256_file(path)}\t{rows}")
        print(f"checked taxid={p['taxid']} rows={rows}", flush=True)
    Path(args.inventory).write_text("\n".join(inv_lines) + "\n", encoding="utf-8")
    print(f"check_ok files={len(pins)} rows={total_rows}")


def cmd_build(args: argparse.Namespace) -> None:
    pins = read_pins(Path(args.pins))
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    inventory = load_inventory(Path(args.inventory))
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    agg = collections.Counter()
    for p in pins:
        src = dl / "links" / FILE_TEMPLATE.format(taxid=p["taxid"])
        src_sha = sha256_file(src)
        if inventory[p["taxid"]]["sha256"] != src_sha:
            raise SystemExit(f"{src.name}: sha256 differs from download inventory")
        values, sym = scores_of(src, p["taxid"])
        if len(values) != inventory[p["taxid"]]["rows"]:
            raise SystemExit(f"{src.name}: row count differs from download inventory")
        counts_c = collections.Counter(values)
        dist = distribution(counts_c)
        if dist["mode_fraction"] >= MAX_MODE_FRACTION:
            raise SystemExit(f"{src.name}: mode fraction {dist['mode_fraction']} >= {MAX_MODE_FRACTION}")
        if dist["distinct_values"] < MIN_DISTINCT:
            raise SystemExit(f"{src.name}: only {dist['distinct_values']} distinct values")
        payload = le_bytes(values)
        out = out_dir / f"{p['taxid']}.bin"
        out.write_bytes(payload)
        agg.update(counts_c)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "taxid": int(p["taxid"]),
            "organism": p["name"],
            "source_file": src.name,
            "source_sha256": src_sha,
            "sha256": hashlib.sha256(payload).hexdigest(),
            **dist,
            **sym,
        }
        index_rows.append(row)
        print(
            f"sample taxid={p['taxid']} values={len(values)} distinct={dist['distinct_values']} "
            f"mode={dist['mode_value']}@{dist['mode_fraction']:.4f} ge700={dist['fraction_ge_700']:.3f}",
            flush=True,
        )
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    counts = sorted(r["value_count"] for r in index_rows)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    stats = {
        "dataset_id": DATASET_ID,
        "samples": n,
        "values": sum(counts),
        "bytes": 2 * sum(counts),
        "min_values": counts[0],
        "median_values": median,
        "max_values": counts[-1],
        "aggregate_distribution": distribution(agg),
        "max_sample_mode_fraction": max(r["mode_fraction"] for r in index_rows),
        "all_files_symmetric_both_directions": all(r["rows_p1_lt_p2"] == r["rows_p1_gt_p2"] and r["rows_self"] == 0 for r in index_rows),
    }
    st = Path(args.stats)
    st.parent.mkdir(parents=True, exist_ok=True)
    st.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


def load_inventory(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0] != "taxid\tfile\tsize_bytes\tsha256\trows":
        raise SystemExit("unexpected inventory header")
    inv = {}
    for line in lines[1:]:
        taxid, name, size, sha, rows = line.split("\t")
        inv[taxid] = {"file": name, "size_bytes": int(size), "sha256": sha, "rows": int(rows)}
    return inv


ROW_RE = re.compile(rb"([0-9]+)\.[^ \n]+ ([0-9]+)\.[^ \n]+ ([0-9]{3})\n")


def independent_scores(path: Path, taxid: str) -> list[int]:
    """Second, regex-based parser over the whole decompressed text (verify only)."""
    text = gzip.decompress(path.read_bytes())
    head, sep, body = text.partition(b"\n")
    if head != HEADER or not sep:
        raise SystemExit(f"{path.name}: verify header mismatch")
    if body and not body.endswith(b"\n"):
        body += b"\n"
    out = []
    pos = 0
    tid = taxid.encode()
    for m in ROW_RE.finditer(body):
        if m.start() != pos:
            raise SystemExit(f"{path.name}: unparsed bytes at offset {pos}")
        pos = m.end()
        if m.group(1) != tid or m.group(2) != tid:
            raise SystemExit(f"{path.name}: taxid prefix mismatch near offset {m.start()}")
        out.append(int(m.group(3)))
    if pos != len(body):
        raise SystemExit(f"{path.name}: trailing unparsed bytes at offset {pos}")
    return out


def cmd_verify(args: argparse.Namespace) -> None:
    pins = read_pins(Path(args.pins))
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    inventory = load_inventory(Path(args.inventory))
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if [str(r["taxid"]) for r in rows] != [p["taxid"] for p in pins]:
        raise SystemExit("index taxids do not match the pinned organism list in order")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(x.name for x in out_dir.glob("*"))
    if on_disk != sorted(f"{p['taxid']}.bin" for p in pins):
        raise SystemExit("sample directory content does not match the pinned organism list")
    total_values = total_bytes = 0
    max_mode = 0.0
    for p, r in zip(pins, rows):
        src = dl / "links" / FILE_TEMPLATE.format(taxid=p["taxid"])
        if src.stat().st_size != p["size_bytes"]:
            raise SystemExit(f"{src.name}: size differs from pin")
        if sha256_file(src) != inventory[p["taxid"]]["sha256"] or r["source_sha256"] != inventory[p["taxid"]]["sha256"]:
            raise SystemExit(f"{src.name}: sha256 differs from inventory/index")
        expected = independent_scores(src, p["taxid"])
        sample = data_root / r["sample_path"]
        raw = sample.read_bytes()
        if len(raw) % 2:
            raise SystemExit(f"{sample}: odd byte length")
        got = [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]
        if got != expected:
            raise SystemExit(f"{sample}: decoded values differ from independent re-parse")
        n = len(got)
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "organism": p["name"],
        }
        for k, v in checks.items():
            if r.get(k) != v:
                raise SystemExit(f"{sample}: index field {k}={r.get(k)!r} expected {v!r}")
        if n != inventory[p["taxid"]]["rows"] or n < 1000:
            raise SystemExit(f"{sample}: value count {n} inconsistent or below 1000")
        c = collections.Counter(got)
        lo, hi = min(c), max(c)
        if lo < VMIN or hi > VMAX or lo != r["min"] or hi != r["max"]:
            raise SystemExit(f"{sample}: range [{lo},{hi}] invalid or differs from index")
        if len(c) < MIN_DISTINCT or len(c) != r["distinct_values"]:
            raise SystemExit(f"{sample}: distinct count {len(c)} too low or differs from index")
        mode_frac = c.most_common(1)[0][1] / n
        if mode_frac >= MAX_MODE_FRACTION:
            raise SystemExit(f"{sample}: degenerate, mode fraction {mode_frac:.3f}")
        max_mode = max(max_mode, mode_frac)
        total_values += n
        total_bytes += len(raw)
        print(f"verified taxid={p['taxid']} values={n} distinct={len(c)} mode_fraction={mode_frac:.4f}", flush=True)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats["samples"] != len(pins) or stats["values"] != total_values or stats["bytes"] != total_bytes:
        raise SystemExit("stats totals differ from re-derived totals")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare exactly one series with the dataset id")
    s = series[0]
    if s["sample_count"] != len(pins) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(pins)}/{total_bytes}"
        )
    print(f"verify_ok samples={len(pins)} values={total_values} bytes={total_bytes} max_mode_fraction={max_mode:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--pins", required=True)
    s.add_argument("--species", required=True)
    for name in ("check", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--pins", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--inventory", required=True)
        if name != "check":
            p.add_argument("--data-root", required=True)
            p.add_argument("--samples-dir", required=True)
            p.add_argument("--index", required=True)
            p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"select": cmd_select, "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
