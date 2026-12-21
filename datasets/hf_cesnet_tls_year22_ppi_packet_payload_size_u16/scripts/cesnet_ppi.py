"""CESNET-TLS-Year22 PPI packet-size projection: footer planning, chunk validation, build.

Subcommands (all offline; network I/O is done by curl in the shell scripts):

  select TREE_JSON                 print the pinned day selection from the HF tree listing
  footer-len TAIL8                 print the FileMetaData length from the last 8 bytes
  plan FOOTER FILE_SIZE            validate the footer; print rg<TAB>column<TAB>start<TAB>length
  footer-info FOOTER FILE_SIZE     print rows, row groups, ppi_size leaf count, chunk bytes
  check DAYDIR FILE_SIZE ROWS      decode every fetched chunk of one day, write DAYDIR/check.json
  build DATA_ROOT DAYS_TSV         write samples/<id>/ppi_size_u16/D<day>.bin + index + stats

Only ppi_size.list.element is emitted. ppi_len (the per-flow PPI length, REQUIRED in
practice: OPTIONAL with zero nulls) is fetched solely to cross-check flow boundaries and
leaf counts; it is never written to the output.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cesnet_pq as pq  # noqa: E402

DATASET_ID = "hf_cesnet_tls_year22_ppi_packet_payload_size_u16"
SERIES_ID = "ppi_size_u16"
PPI_COL = "ppi_size.list.element"
LEN_COL = "ppi_len"
COLUMNS = {PPI_COL: "ppi_size", LEN_COL: "ppi_len"}
MAX_SIZE = 1460  # Ethernet MTU 1500 - 20 B IPv4 - 20 B TCP: the largest TCP payload on these links
MAX_PPI_LEN = 30  # ipfixprobe PPI plugin keeps at most 30 packets per flow
SELECT_START = 9  # 10th available day file (D20220110)
SELECT_STEP = 18  # every 18th available day file in sorted order -> 20 days
# The only 2 of 357 day files whose footer statistics show a ppi_size above 1460 (max 1480 in
# 3 of 1,202 row groups, surveyed 2026-12-20). A selected excluded day is replaced by the next file.
EXCLUDE = {"D20221115.parquet", "D20221219.parquet"}


class CheckError(ValueError):
    pass


def u16_bytes(values: array) -> bytes:
    out = array("H", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def _stat_int(b):
    return None if b is None else struct.unpack("<i", b)[0]


def plan(meta, file_size: int):
    """Validate the footer and return [(rg, short column name, start, length)]."""
    leaves = pq.leaf_levels(meta)
    for path, want in ((PPI_COL, (1, 3)), (LEN_COL, (0, 1))):
        if path not in leaves:
            raise CheckError(f"footer lacks column {path}")
        el, mr, md = leaves[path]
        if el.get(1) != pq.INT32 or (mr, md) != want:
            raise CheckError(f"{path}: unexpected type/levels {el.get(1)} {(mr, md)}")
    out = []
    rgs = pq.row_groups(meta)
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        raise CheckError("row-group rows do not sum to the file row count")
    for i, rg in enumerate(rgs):
        for path, short in COLUMNS.items():
            c = rg["columns"].get(path)
            if c is None:
                raise CheckError(f"rg{i} lacks {path}")
            if c["codec"] not in (0, 6):
                raise CheckError(f"rg{i} {path}: codec {c['codec']}")
            if c["start"] < 4 or c["start"] + c["compressed"] > file_size - 8:
                raise CheckError(f"rg{i} {path}: chunk outside the file")
            if c["null_count"] not in (None, 0):
                raise CheckError(f"rg{i} {path}: null_count {c['null_count']}")
            if path == LEN_COL and c["num_values"] != rg["num_rows"]:
                raise CheckError(f"rg{i} ppi_len num_values != num_rows")
            if path == PPI_COL:
                lo, hi = _stat_int(c["stat_min"]), _stat_int(c["stat_max"])
                if lo is not None and lo < 1:
                    raise CheckError(f"rg{i} ppi_size statistics min {lo} < 1 (zero padding?)")
                if hi is not None and hi > MAX_SIZE:
                    raise CheckError(f"rg{i} ppi_size statistics max {hi} > {MAX_SIZE}")
            out.append((i, short, c["start"], c["compressed"]))
    return out


def decode_rowgroup(size_buf: bytes, len_buf: bytes, rg: dict, leaves: dict, stats: dict | None = None):
    """Decode and cross-check one row group; return (array('i') sizes, list ppi_len)."""
    nrows = rg["num_rows"]
    lc = rg["columns"][LEN_COL]
    el, mr, md = leaves[LEN_COL]
    lens, _, ldefs = pq.read_chunk_levels(len_buf, lc, el, mr, md, stats)
    if len(lens) != nrows or (ldefs and min(ldefs) != md):
        raise CheckError(f"ppi_len has nulls or wrong count ({len(lens)} of {nrows})")
    if min(lens) < 1 or max(lens) > MAX_PPI_LEN:
        raise CheckError(f"ppi_len outside 1..{MAX_PPI_LEN}: min {min(lens)} max {max(lens)}")
    sc = rg["columns"][PPI_COL]
    el, mr, md = leaves[PPI_COL]
    vals, reps, defs = pq.read_chunk_levels(size_buf, sc, el, mr, md, stats)
    ndef = defs.count(md)
    if ndef != len(defs):
        hist = {d: defs.count(d) for d in range(md + 1)}
        raise CheckError(f"ppi_size has null lists / empty lists / null elements: def histogram {hist}")
    if ndef != sc["num_values"] - (sc["null_count"] or 0) or len(vals) != ndef:
        raise CheckError("ppi_size def==3 count != num_values - null_count")
    total = sum(lens)
    if len(vals) != total:
        raise CheckError(f"ppi_size leaf count {len(vals)} != sum(ppi_len) {total}")
    starts = [i for i, r in enumerate(reps) if r == 0]
    if len(starts) != nrows or (starts and starts[0] != 0):
        raise CheckError(f"ppi_size has {len(starts)} list starts for {nrows} rows")
    starts.append(len(reps))
    flow_lens = [starts[k + 1] - starts[k] for k in range(nrows)]
    if flow_lens != list(lens):
        bad = next(k for k in range(nrows) if flow_lens[k] != lens[k])
        raise CheckError(f"row {bad}: list length {flow_lens[bad]} != ppi_len {lens[bad]}")
    lo, hi = min(vals), max(vals)
    if lo < 1 or hi > MAX_SIZE:
        zeros = vals.count(0)
        over = sum(1 for v in vals if v > MAX_SIZE)
        neg = sum(1 for v in vals if v < 0)
        raise CheckError(f"ppi_size out of range: zeros={zeros} negative={neg} over_{MAX_SIZE}={over} "
                         f"min={lo} max={hi} (values are never clipped)")
    return vals, list(lens)


def decode_day(daydir: Path, footer_meta, stats: dict | None = None):
    """Decode all row groups of one day; return (u16 bytes, info dict)."""
    leaves = pq.leaf_levels(footer_meta)
    parts = []
    flows = 0
    values = 0
    hist_len = [0] * (MAX_PPI_LEN + 1)
    for i, rg in enumerate(pq.row_groups(footer_meta)):
        sb = (daydir / f"rg{i}.ppi_size.bin").read_bytes()
        lb = (daydir / f"rg{i}.ppi_len.bin").read_bytes()
        vals, lens = decode_rowgroup(sb, lb, rg, leaves, stats)
        parts.append(u16_bytes(vals))
        flows += len(lens)
        values += len(vals)
        for n in lens:
            hist_len[n] += 1
    data = b"".join(parts)
    info = {"row_groups": len(parts), "flows": flows, "values": values,
            "sha256_u16le": hashlib.sha256(data).hexdigest(), "ppi_len_hist": hist_len}
    return data, info


def read_days(path: Path):
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        rows.append({"day": f[0], "file": f[1], "size": int(f[2]), "lfs_sha256": f[3],
                     "footer_len": int(f[4]), "footer_sha256": f[5], "rows": int(f[6]),
                     "row_groups": int(f[7]), "ppi_values": int(f[8]), "ppi_chunk_bytes": int(f[9]),
                     "len_chunk_bytes": int(f[10])})
    return rows


def load_footer(daydir: Path, file_size: int):
    meta = pq.parse_footer((daydir / "footer.bin").read_bytes())
    plan(meta, file_size)
    return meta


# ------------------------------------------------------------------ commands --


def cmd_select(tree_json):
    tree = json.loads(Path(tree_json).read_text())
    files = sorted((e for e in tree if e["path"].endswith(".parquet")), key=lambda e: e["path"])
    if len(files) != 357:
        raise CheckError(f"expected 357 day files, tree lists {len(files)}")
    for i in range(SELECT_START, len(files), SELECT_STEP):
        while files[i]["path"] in EXCLUDE:
            i += 1
        e = files[i]
        print(f"{e['path'][1:9]}\t{e['path']}\t{e['size']}\t{e['lfs']['oid']}")


def cmd_footer_len(tail8):
    print(pq.footer_length(Path(tail8).read_bytes()))


def cmd_plan(footer, size):
    meta = pq.parse_footer(Path(footer).read_bytes())
    for rg, col, start, length in plan(meta, int(size)):
        print(f"{rg}\t{col}\t{start}\t{length}")


def cmd_footer_info(footer, size):
    meta = pq.parse_footer(Path(footer).read_bytes())
    pl = plan(meta, int(size))
    nvals = sum(rg["columns"][PPI_COL]["num_values"] for rg in pq.row_groups(meta))
    ppi_b = sum(p[3] for p in pl if p[1] == "ppi_size")
    len_b = sum(p[3] for p in pl if p[1] == "ppi_len")
    print(f"{meta[3]}\t{len(meta[4])}\t{nvals}\t{ppi_b}\t{len_b}")


def cmd_check(daydir, size, rows):
    daydir = Path(daydir)
    meta = load_footer(daydir, int(size))
    if meta[3] != int(rows):
        raise CheckError(f"footer rows {meta[3]} != pinned {rows}")
    stats: dict = {}
    _, info = decode_day(daydir, meta, stats)
    info["pages"] = stats
    (daydir / "check.json").write_text(json.dumps(info, sort_keys=True) + "\n")
    print(f"check ok flows={info['flows']} values={info['values']} pages={stats}")


def cmd_build(data_root, days_tsv):
    root = Path(data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = []
    per_day = {}
    for day in read_days(Path(days_tsv)):
        daydir = dl / day["day"]
        if hashlib.sha256((daydir / "footer.bin").read_bytes()).hexdigest() != day["footer_sha256"]:
            raise CheckError(f"{day['day']}: footer differs from the pinned footer")
        meta = load_footer(daydir, day["size"])
        if meta[3] != day["rows"] or len(meta[4]) != day["row_groups"]:
            raise CheckError(f"{day['day']}: row count / row groups differ from days.tsv")
        data, info = decode_day(daydir, meta)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/D{day['day']}.bin"
        (root / rel).write_bytes(data)
        n = len(data) // 2
        vals = array("H", data)
        if sys.byteorder != "little":
            vals.byteswap()
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": n,
            "min": min(vals), "max": max(vals), "source_file": day["file"],
            "collection_day": day["day"], "flows": info["flows"],
            "sha256": info["sha256_u16le"],
        })
        per_day[day["day"]] = info
        print(f"build {day['day']} flows={info['flows']} values={n} bytes={len(data)}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
               "bytes": sum(r["sample_size_bytes"] for r in rows),
               "flows": sum(r["flows"] for r in rows), "per_day": per_day}
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build done samples={summary['samples']} values={summary['values']} bytes={summary['bytes']} "
          f"flows={summary['flows']}")


def main(argv):
    cmds = {"select": (cmd_select, 1), "footer-len": (cmd_footer_len, 1), "plan": (cmd_plan, 2),
            "footer-info": (cmd_footer_info, 2),
            "check": (cmd_check, 3), "build": (cmd_build, 2)}
    if len(argv) < 2 or argv[1] not in cmds or len(argv) - 2 != cmds[argv[1]][1]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        cmds[argv[1]][0](*argv[2:])
    except (CheckError, pq.ParquetError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
