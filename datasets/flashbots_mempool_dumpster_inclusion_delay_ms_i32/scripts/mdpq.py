#!/usr/bin/env python3
"""Minimal pure-stdlib Parquet column-projection helper for Mempool Dumpster.

Supports exactly what the Flashbots Mempool Dumpster daily parquet files use
for the projected columns: thrift-compact footer, REQUIRED INT64 leaf columns,
GZIP (or UNCOMPRESSED) DATA_PAGE / DATA_PAGE_V2 pages with PLAIN encoding.
Anything else is rejected.

Subcommands:
  footer-info TAIL               print JSON summary of a footer tail file
  plan TAIL OUT_TSV              write the column-chunk range plan
  validate-chunks DAY_DIR        decode every downloaded chunk (gzip CRC, counts)
  build ...                      emit int32 samples + index + stats
"""
from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "flashbots_mempool_dumpster_inclusion_delay_ms_i32"
SERIES_ID = "mempool_inclusion_delay_ms_i32"
COLUMNS = ("timestamp", "includedAtBlockHeight", "includedBlockTimestamp", "inclusionDelayMs")
I32_MIN, I32_MAX = -(2**31), 2**31 - 1

# ---------------------------------------------------------------- thrift ----


class Thrift:
    def __init__(self, buf: bytes, pos: int = 0) -> None:
        self.b = buf
        self.p = pos

    def byte(self) -> int:
        if self.p >= len(self.b):
            raise ValueError("thrift: truncated")
        v = self.b[self.p]
        self.p += 1
        return v

    def varint(self) -> int:
        r = 0
        sh = 0
        while True:
            c = self.byte()
            r |= (c & 0x7F) << sh
            sh += 7
            if not c & 0x80:
                return r
            if sh > 70:
                raise ValueError("thrift: varint too long")

    def zigzag(self) -> int:
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def value(self, t: int):
        if t in (1, 2):
            return t == 1
        if t == 3:
            return struct.unpack("<b", bytes([self.byte()]))[0]
        if t in (4, 5, 6):
            return self.zigzag()
        if t == 7:
            v = struct.unpack_from("<d", self.b, self.p)[0]
            self.p += 8
            return v
        if t == 8:
            n = self.varint()
            v = bytes(self.b[self.p : self.p + n])
            if len(v) != n:
                raise ValueError("thrift: truncated binary")
            self.p += n
            return v
        if t in (9, 10):
            h = self.byte()
            n = h >> 4
            et = h & 15
            if n == 15:
                n = self.varint()
            return [self.value(et) for _ in range(n)]
        if t == 11:
            n = self.varint()
            if n == 0:
                return {}
            h = self.byte()
            return {self.value(h >> 4): self.value(h & 15) for _ in range(n)}
        if t == 12:
            return self.struct()
        raise ValueError(f"thrift: unknown type {t}")

    def struct(self) -> dict:
        d: dict = {}
        last = 0
        while True:
            h = self.byte()
            if h == 0:
                return d
            t = h & 15
            delta = h >> 4
            fid = last + delta if delta else self.zigzag()
            d[fid] = self.value(t)
            last = fid


# ---------------------------------------------------------------- footer ----


def parse_tail(tail: bytes) -> dict:
    if tail[-4:] != b"PAR1":
        raise SystemExit("tail does not end with PAR1 magic")
    flen = struct.unpack("<I", tail[-8:-4])[0]
    if flen + 8 > len(tail):
        raise SystemExit(f"tail too short for footer of {flen} bytes")
    fm = Thrift(tail[-8 - flen : -8]).struct()
    schema = fm[2]
    leaves = {}
    for el in schema[1:]:
        if 5 in el:  # group node
            continue
        leaves[el[4].decode()] = el
    for col in COLUMNS:
        el = leaves.get(col)
        if el is None:
            raise SystemExit(f"schema lacks required column {col!r}")
        if el.get(1) != 2 or el.get(3, 0) != 0:
            raise SystemExit(f"column {col!r} is not REQUIRED INT64: {el}")
    rowgroups = []
    total = 0
    for gi, rg in enumerate(fm[4]):
        nrows = rg[3]
        total += nrows
        chunks = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(x.decode() for x in md[3])
            if path not in COLUMNS:
                continue
            if md[1] != 2:
                raise SystemExit(f"rg{gi} {path}: physical type {md[1]} != INT64")
            if md[4] not in (0, 2):
                raise SystemExit(f"rg{gi} {path}: unsupported codec {md[4]}")
            if md[5] != nrows:
                raise SystemExit(f"rg{gi} {path}: num_values {md[5]} != rows {nrows}")
            if md.get(11) is not None:
                raise SystemExit(f"rg{gi} {path}: unexpected dictionary page")
            start = md[9]
            chunks[path] = {"offset": start, "length": md[7], "num_values": md[5], "codec": md[4]}
        missing = [c for c in COLUMNS if c not in chunks]
        if missing:
            raise SystemExit(f"rg{gi}: missing column chunks {missing}")
        rowgroups.append({"rows": nrows, "chunks": chunks})
    if total != fm[3]:
        raise SystemExit(f"row-group rows {total} != file rows {fm[3]}")
    return {
        "footer_len": flen,
        "footer_sha256": hashlib.sha256(tail[-8 - flen :]).hexdigest(),
        "num_rows": fm[3],
        "created_by": (fm.get(6) or b"").decode("utf-8", "replace"),
        "rowgroups": rowgroups,
    }


def chunk_name(col: str, gi: int) -> str:
    return f"{col}.rg{gi:02d}.bin"


# ----------------------------------------------------------------- pages ----


def decode_chunk(buf: bytes, expected_values: int, codec: int) -> array.array:
    out = array.array("q")
    p = 0
    while p < len(buf):
        r = Thrift(buf, p)
        h = r.struct()
        p = r.p
        ptype, unc, comp = h[1], h[2], h[3]
        body = buf[p : p + comp]
        if len(body) != comp:
            raise ValueError("truncated page body")
        p += comp
        if ptype == 0:
            dph = h[5]
            n, enc = dph[1], dph[2]
            if enc != 0:
                raise ValueError(f"unsupported data page encoding {enc}")
            raw = gzip.decompress(body) if codec == 2 else body
        elif ptype == 3:
            v2 = h[8]
            n, enc = v2[1], v2[4]
            if enc != 0 or v2[5] != 0 or v2[6] != 0 or v2[3] != 0:
                raise ValueError(f"unsupported data page v2 header {v2}")
            compressed = v2.get(7, True)
            raw = gzip.decompress(body) if (codec == 2 and compressed) else body
        else:
            raise ValueError(f"unsupported page type {ptype}")
        if len(raw) != unc or len(raw) != 8 * n:
            raise ValueError(f"page size mismatch: raw={len(raw)} unc={unc} n={n}")
        a = array.array("q")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        out.extend(a)
    if p != len(buf):
        raise ValueError("chunk has trailing bytes")
    if len(out) != expected_values:
        raise ValueError(f"decoded {len(out)} values, expected {expected_values}")
    return out


def load_day(day_dir: Path) -> tuple[dict, dict[str, array.array]]:
    info = parse_tail((day_dir / "footer_tail.bin").read_bytes())
    cols: dict[str, array.array] = {c: array.array("q") for c in COLUMNS}
    for gi, rg in enumerate(info["rowgroups"]):
        for col in COLUMNS:
            ch = rg["chunks"][col]
            buf = (day_dir / chunk_name(col, gi)).read_bytes()
            if len(buf) != ch["length"]:
                raise SystemExit(f"{day_dir.name} {chunk_name(col, gi)}: size {len(buf)} != {ch['length']}")
            cols[col].extend(decode_chunk(buf, ch["num_values"], ch["codec"]))
    return info, cols


# --------------------------------------------------------------- summary ----

SUMMARY_TOL = 10  # max |parquet - summary| row-count difference, for every count


def regime_cutoff_ms(day: str) -> int:
    """(D+1) 06:00:00 UTC in epoch ms: hard upper bound on any included row's
    includedBlockTimestamp. Files from 2023-09-25 on are published with an
    inclusion cutoff near D+1 04:00 UTC; the retroactively backfilled files
    (<= 2023-09-24, cutoff 2023-09-24 ~17:56 UTC) violate it and are excluded."""
    import datetime as _dt
    d = _dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=_dt.timezone.utc)
    return int((d + _dt.timedelta(days=1, hours=6)).timestamp()) * 1000


def parse_summary(path: Path, day: str) -> dict:
    text = path.read_text(encoding="utf-8")
    if f"Date: {day}" not in text:
        raise SystemExit(f"{path.name}: does not describe {day}")
    m1 = re.search(r"Unique transactions:\s+([\d,]+)", text)
    m2 = re.search(r"Included on-chain:\s+([\d,]+)", text)
    m3 = re.search(r"Not included:\s+([\d,]+)", text)
    if not m1 or not m2 or not m3:
        raise SystemExit(f"{path.name}: missing transaction counts")
    num = lambda m: int(m.group(1).replace(",", ""))
    return {"unique": num(m1), "included": num(m2), "not_included": num(m3)}


# -------------------------------------------------------------- commands ----


def cmd_footer_info(a) -> None:
    info = parse_tail(Path(a.tail).read_bytes())
    need = sum(ch["length"] for rg in info["rowgroups"] for ch in rg["chunks"].values())
    print(json.dumps({
        "footer_len": info["footer_len"],
        "footer_sha256": info["footer_sha256"],
        "num_rows": info["num_rows"],
        "rowgroups": len(info["rowgroups"]),
        "chunk_bytes": need,
        "created_by": info["created_by"],
    }))


def cmd_plan(a) -> None:
    info = parse_tail(Path(a.tail).read_bytes())
    if a.expect_sha256 and info["footer_sha256"] != a.expect_sha256:
        raise SystemExit(f"footer sha256 {info['footer_sha256']} != pinned {a.expect_sha256}")
    if a.expect_rows and info["num_rows"] != int(a.expect_rows):
        raise SystemExit(f"footer rows {info['num_rows']} != pinned {a.expect_rows}")
    with open(a.out, "w") as f:
        for gi, rg in enumerate(info["rowgroups"]):
            for col in COLUMNS:
                ch = rg["chunks"][col]
                f.write(f"{chunk_name(col, gi)}\t{ch['offset']}\t{ch['offset'] + ch['length'] - 1}\t{ch['length']}\n")


def cmd_validate_chunks(a) -> None:
    day_dir = Path(a.day_dir)
    info, cols = load_day(day_dir)
    summ = parse_summary(Path(a.summary), a.day)
    # Every published count must agree with the publisher's summary within
    # SUMMARY_TOL rows: Unique transactions, Included on-chain, Not included.
    hb, bt = cols["includedAtBlockHeight"], cols["includedBlockTimestamp"]
    included = sum(1 for h in hb if h != 0)
    not_included = info["num_rows"] - included
    d_rows = info["num_rows"] - summ["unique"]
    d_inc = included - summ["included"]
    d_not = not_included - summ["not_included"]
    for label, d in (("unique", d_rows), ("included", d_inc), ("not_included", d_not)):
        if abs(d) > SUMMARY_TOL:
            raise SystemExit(f"{a.day}: {label} parquet-summary delta {d} exceeds {SUMMARY_TOL} rows")
    # Inclusion-resolution regime: included block timestamps must end before D+1 06:00 UTC.
    cutoff = regime_cutoff_ms(a.day)
    max_bt = max((bt[i] for i in range(len(hb)) if hb[i] != 0), default=0)
    if max_bt >= cutoff:
        raise SystemExit(f"{a.day}: max includedBlockTimestamp {max_bt} >= regime cutoff {cutoff} (D+1 06:00 UTC)")
    print(f"day={a.day} rows={info['num_rows']} included={included} "
          f"summary_delta_rows={d_rows} summary_delta_included={d_inc} "
          f"summary_delta_not_included={d_not} max_included_block_ts={max_bt} "
          f"cutoff_margin_s={(cutoff - max_bt) // 1000} validation=ok")


def cmd_build(a) -> None:
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    days = [ln.split("\t")[0] for ln in Path(a.days).read_text().splitlines() if ln and not ln.startswith("#")]
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows_out = []
    per_day = []
    agg = hashlib.sha256()
    for day in days:
        info, cols = load_day(dl / day)
        ts, hb, bt, dly = (cols[c] for c in COLUMNS)
        vals = array.array("i")
        cutoff = regime_cutoff_ms(day)
        for i in range(len(hb)):
            if hb[i] == 0:
                continue
            v = dly[i]
            if v < I32_MIN or v > I32_MAX:
                raise SystemExit(f"{day}: row {i} delay {v} outside int32 (fatal)")
            if bt[i] >= cutoff:
                raise SystemExit(f"{day}: row {i} includedBlockTimestamp {bt[i]} >= regime cutoff {cutoff}")
            vals.append(v)
        if sys.byteorder != "little":
            vals.byteswap()
        raw = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        path = out_dir / f"{day}.bin"
        path.write_bytes(raw)
        agg.update(raw)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(vals),
            "source_day": day,
            "min": min(vals),
            "max": max(vals),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        per_day.append({
            "day": day,
            "parquet_rows": info["num_rows"],
            "included_rows": len(vals),
            "negative_values": sum(1 for v in vals if v < 0),
            "receive_order_inversions": sum(1 for i in range(1, len(ts)) if ts[i] < ts[i - 1]),
        })
        print(f"day={day} rows={info['num_rows']} kept={len(vals)}", flush=True)
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(rows_out),
        "total_values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "median_values": counts[len(counts) // 2],
        "aggregate_sha256": agg.hexdigest(),
        "days": per_day,
    }
    st = Path(a.stats)
    st.parent.mkdir(parents=True, exist_ok=True)
    st.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "days"}))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer-info")
    p.add_argument("tail")
    p.set_defaults(fn=cmd_footer_info)
    p = sub.add_parser("plan")
    p.add_argument("tail")
    p.add_argument("out")
    p.add_argument("--expect-sha256", default="")
    p.add_argument("--expect-rows", default="")
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("validate-chunks")
    p.add_argument("day_dir")
    p.add_argument("summary")
    p.add_argument("day")
    p.set_defaults(fn=cmd_validate_chunks)
    p = sub.add_parser("build")
    for k in ("days", "downloads", "samples-dir", "index", "stats", "data-root"):
        p.add_argument(f"--{k}", required=True)
    p.set_defaults(fn=cmd_build)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
