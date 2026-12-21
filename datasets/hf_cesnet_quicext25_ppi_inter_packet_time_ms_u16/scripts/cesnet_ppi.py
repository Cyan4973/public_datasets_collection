"""CESNET-QUICEXT-25 PPI inter-packet-time projection: footer planning, chunk validation, build.

Subcommands (all offline; network I/O is done by curl in the shell scripts):

  select TREE_JSON                 print the pinned day selection from the HF tree listing
  footer-len TAIL8                 print the FileMetaData length from the last 8 bytes
  plan FOOTER FILE_SIZE            validate the footer; print rg<TAB>column<TAB>start<TAB>length
  footer-info FOOTER FILE_SIZE     print rows, row groups, ppi_ipt leaf count, chunk bytes
  check DAYDIR FILE_SIZE ROWS      decode every fetched chunk of one day, write DAYDIR/check.json
  build DATA_ROOT DAYS_TSV         write samples/<id>/ppi_ipt_ms_u16/D<day>.bin + index + stats

Only ppi_ipt.list.element is emitted. ppi_len (the per-flow PPI length, OPTIONAL with zero
nulls) is fetched solely to cross-check flow boundaries and leaf counts; it is never written.

ppi_ipt is stored by the parquet conversion as FLOAT (binary32), but the ipfixprobe PPI plugin
exports integer milliseconds. The conversion to uint16 is exact or fatal: each distinct binary32
bit pattern is checked once; +0.0 and -0.0 (0x00000000, 0x80000000) map to 0; every other pattern
must be a finite, positive, integer-valued float <= 65535, else the whole day is rejected (no
rounding, clipping or dropping).
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cesnet_pq as pq  # noqa: E402

DATASET_ID = "hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16"
SERIES_ID = "ppi_ipt_ms_u16"
PPI_COL = "ppi_ipt.list.element"
LEN_COL = "ppi_len"
COLUMNS = {PPI_COL: "ppi_ipt", LEN_COL: "ppi_len"}
MAX_IPT = 65535  # uint16 bound; the upstream values top out just below 65,000 ms
MAX_PPI_LEN = 30  # ipfixprobe PPI plugin keeps at most 30 packets per flow
N_FILES = 360  # day files in the pinned revision (2024-06-01..2025-05-31 minus 5 upstream gaps)
SELECT_DOM = ("01", "15")  # fixed rule: the 1st and the 15th of every month
N_DAYS = 24
# Days whose ppi_ipt fails the exact-integer policy are skipped (never substituted). None so far.
EXCLUDE: set = set()
NEG_ZERO = 0x80000000


class CheckError(ValueError):
    pass


def u16_bytes(values: array) -> bytes:
    out = array("H", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def bits_to_ms(bits: array):
    """Map raw binary32 bit patterns to exact integer ms; return (array('H'), neg_zero_count)."""
    mapping = {}
    bad = []
    for b in set(bits):
        if b == 0 or b == NEG_ZERO:
            mapping[b] = 0
            continue
        f = struct.unpack("<f", struct.pack("<I", b))[0]
        if math.isnan(f) or math.isinf(f) or f < 0 or f != math.floor(f) or f > MAX_IPT:
            bad.append(f)
            continue
        mapping[b] = int(f)
    if bad:
        bad.sort(key=repr)
        raise CheckError(f"ppi_ipt has {len(bad)} distinct values that are NaN/inf/negative/non-integer/"
                         f">{MAX_IPT}, e.g. {bad[:5]} (the day is rejected; values are never rounded)")
    get = mapping.__getitem__
    return array("H", [get(b) for b in bits]), bits.count(NEG_ZERO)


def _stat_f32(b):
    return None if b is None else struct.unpack("<f", b)[0]


def plan(meta, file_size: int):
    """Validate the footer and return [(rg, short column name, start, length)]."""
    leaves = pq.leaf_levels(meta)
    for path, typ, want in ((PPI_COL, pq.FLOAT, (1, 3)), (LEN_COL, pq.INT32, (0, 1))):
        if path not in leaves:
            raise CheckError(f"footer lacks column {path}")
        el, mr, md = leaves[path]
        if el.get(1) != typ or (mr, md) != want:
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
                lo, hi = _stat_f32(c["stat_min"]), _stat_f32(c["stat_max"])
                if lo is not None and (math.isnan(lo) or lo < 0):
                    raise CheckError(f"rg{i} ppi_ipt statistics min {lo} < 0")
                if hi is not None and (math.isnan(hi) or hi > MAX_IPT):
                    raise CheckError(f"rg{i} ppi_ipt statistics max {hi} > {MAX_IPT}")
            out.append((i, short, c["start"], c["compressed"]))
    return out


def decode_rowgroup(ipt_buf: bytes, len_buf: bytes, rg: dict, leaves: dict, stats: dict | None = None):
    """Decode and cross-check one row group.

    Returns (array('H') ms values, list ppi_len, array('I') raw bits, extra dict).
    """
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
    bits, reps, defs = pq.read_chunk_levels(ipt_buf, sc, el, mr, md, stats)
    ndef = defs.count(md)
    if ndef != len(defs):
        hist = {d: defs.count(d) for d in range(md + 1)}
        raise CheckError(f"ppi_ipt has null lists / empty lists / null elements: def histogram {hist}")
    if ndef != sc["num_values"] - (sc["null_count"] or 0) or len(bits) != ndef:
        raise CheckError("ppi_ipt def==3 count != num_values - null_count")
    total = sum(lens)
    if len(bits) != total:
        raise CheckError(f"ppi_ipt leaf count {len(bits)} != sum(ppi_len) {total}")
    starts = [i for i, r in enumerate(reps) if r == 0]
    if len(starts) != nrows or (starts and starts[0] != 0):
        raise CheckError(f"ppi_ipt has {len(starts)} list starts for {nrows} rows")
    first_nonzero = sum(1 for s in starts if bits[s] != 0 and bits[s] != NEG_ZERO)
    starts.append(len(reps))
    flow_lens = [starts[k + 1] - starts[k] for k in range(nrows)]
    if flow_lens != list(lens):
        bad = next(k for k in range(nrows) if flow_lens[k] != lens[k])
        raise CheckError(f"row {bad}: list length {flow_lens[bad]} != ppi_len {lens[bad]}")
    vals, negz = bits_to_ms(bits)
    return vals, list(lens), bits, {"first_ipt_nonzero_flows": first_nonzero, "neg_zero_values": negz}


def decode_day(daydir: Path, footer_meta, stats: dict | None = None, keep_bits: bool = False):
    """Decode all row groups of one day; return (u16 bytes, info dict[, raw bits bytes])."""
    leaves = pq.leaf_levels(footer_meta)
    parts = []
    bit_parts = []
    flows = values = zeros = gt255 = negz = first_nz = 0
    vmax = 0
    hist_len = [0] * (MAX_PPI_LEN + 1)
    distinct: set = set()
    for i, rg in enumerate(pq.row_groups(footer_meta)):
        ib = (daydir / f"rg{i}.ppi_ipt.bin").read_bytes()
        lb = (daydir / f"rg{i}.ppi_len.bin").read_bytes()
        vals, lens, bits, extra = decode_rowgroup(ib, lb, rg, leaves, stats)
        parts.append(u16_bytes(vals))
        if keep_bits:
            b = array("I", bits)
            if sys.byteorder != "little":
                b.byteswap()
            bit_parts.append(b.tobytes())
        flows += len(lens)
        values += len(vals)
        zeros += vals.count(0)
        d = set(vals)
        distinct |= d
        vmax = max(vmax, max(d))
        gt255 += sum(1 for v in vals if v > 255)
        negz += extra["neg_zero_values"]
        first_nz += extra["first_ipt_nonzero_flows"]
        for n in lens:
            hist_len[n] += 1
    data = b"".join(parts)
    info = {"row_groups": len(parts), "flows": flows, "values": values,
            "sha256_u16le": hashlib.sha256(data).hexdigest(), "ppi_len_hist": hist_len,
            "zero_values": zeros, "zero_fraction": round(zeros / values, 6),
            "gt255_values": gt255, "gt255_fraction": round(gt255 / values, 6),
            "neg_zero_values": negz, "first_ipt_nonzero_flows": first_nz,
            "distinct_values": len(distinct), "max_ms": vmax}
    if keep_bits:
        return data, info, b"".join(bit_parts)
    return data, info


def read_days(path: Path):
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        rows.append({"day": f[0], "file": f[1], "size": int(f[2]), "lfs_sha256": f[3],
                     "footer_len": int(f[4]), "footer_sha256": f[5], "rows": int(f[6]),
                     "row_groups": int(f[7]), "ipt_values": int(f[8]), "ipt_chunk_bytes": int(f[9]),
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
    if len(files) != N_FILES:
        raise CheckError(f"expected {N_FILES} day files, tree lists {len(files)}")
    sel = [e for e in files if e["path"][7:9] in SELECT_DOM and e["path"] not in EXCLUDE]
    # upstream gaps on a 1st/15th would simply be absent here: skipped, never substituted
    if len(sel) != N_DAYS - len(EXCLUDE):
        raise CheckError(f"selection rule yields {len(sel)} days, expected {N_DAYS - len(EXCLUDE)}")
    for e in sel:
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
    ipt_b = sum(p[3] for p in pl if p[1] == "ppi_ipt")
    len_b = sum(p[3] for p in pl if p[1] == "ppi_len")
    print(f"{meta[3]}\t{len(meta[4])}\t{nvals}\t{ipt_b}\t{len_b}")


def cmd_check(daydir, size, rows):
    daydir = Path(daydir)
    meta = load_footer(daydir, int(size))
    if meta[3] != int(rows):
        raise CheckError(f"footer rows {meta[3]} != pinned {rows}")
    stats: dict = {}
    _, info = decode_day(daydir, meta, stats)
    info["pages"] = stats
    (daydir / "check.json").write_text(json.dumps(info, sort_keys=True) + "\n")
    print(f"check ok flows={info['flows']} values={info['values']} zero={info['zero_fraction']:.4f} "
          f"gt255={info['gt255_fraction']:.4f} max={info['max_ms']} first_nonzero={info['first_ipt_nonzero_flows']} "
          f"pages={stats}")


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
        if info["values"] != day["ipt_values"]:
            raise CheckError(f"{day['day']}: decoded {info['values']} values, pinned {day['ipt_values']}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/D{day['day']}.bin"
        (root / rel).write_bytes(data)
        n = len(data) // 2
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": n,
            "min": 0 if info["zero_values"] else None, "max": info["max_ms"], "source_file": day["file"],
            "collection_day": day["day"], "flows": info["flows"],
            "sha256": info["sha256_u16le"],
        })
        if rows[-1]["min"] is None:
            raise CheckError(f"{day['day']}: no zero inter-packet times at all (unexpected)")
        per_day[day["day"]] = info
        print(f"build {day['day']} flows={info['flows']} values={n} bytes={len(data)} "
              f"zero={info['zero_fraction']:.4f} gt255={info['gt255_fraction']:.4f} distinct={info['distinct_values']} "
              f"max={info['max_ms']} neg_zero={info['neg_zero_values']} first_nonzero={info['first_ipt_nonzero_flows']}",
              flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tv = sum(r["value_count"] for r in rows)
    summary = {"samples": len(rows), "values": tv,
               "bytes": sum(r["sample_size_bytes"] for r in rows),
               "flows": sum(r["flows"] for r in rows),
               "zero_fraction": round(sum(i["zero_values"] for i in per_day.values()) / tv, 6),
               "gt255_fraction": round(sum(i["gt255_values"] for i in per_day.values()) / tv, 6),
               "first_ipt_nonzero_flows": sum(i["first_ipt_nonzero_flows"] for i in per_day.values()),
               "per_day": per_day}
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build done samples={summary['samples']} values={tv} bytes={summary['bytes']} "
          f"flows={summary['flows']} zero={summary['zero_fraction']} gt255={summary['gt255_fraction']} "
          f"first_ipt_nonzero_flows={summary['first_ipt_nonzero_flows']}")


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
