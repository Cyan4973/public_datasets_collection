#!/usr/bin/env python3
"""Independent verifier for flashbots_mempool_dumpster_inclusion_delay_ms_i32.

Does not import mdpq.py. Re-parses each pinned footer with its own thrift
reader, re-decodes every projected column chunk with zlib (gzip framing) and
struct, and checks:
  * footer SHA-256 and row count match days.tsv;
  * summary cross-check: |parquet - summary| <= 10 rows for "Unique
    transactions", "Included on-chain" and "Not included";
  * inclusion-resolution regime: every included row's includedBlockTimestamp
    is earlier than (D+1) 06:00:00 UTC;
  * inclusionDelayMs == includedBlockTimestamp - timestamp for every included
    row, and == 0 with includedBlockTimestamp == 0 for non-included rows;
  * each sample file equals the re-derived int32 stream (included rows in
    published order); any delay outside int32 is fatal;
  * index rows / manifest sample_count / total_size_bytes agree, and the
    manifest declares no int32 drops;
  * no sample is constant or tiny.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "flashbots_mempool_dumpster_inclusion_delay_ms_i32"
SERIES_ID = "mempool_inclusion_delay_ms_i32"
COLS = ("timestamp", "includedAtBlockHeight", "includedBlockTimestamp", "inclusionDelayMs")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


class CompactReader:
    """Second, independent thrift-compact reader (dict of field-id -> value)."""

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.d = data
        self.i = pos

    def _u8(self) -> int:
        b = self.d[self.i]
        self.i += 1
        return b

    def _uvar(self) -> int:
        shift = result = 0
        while True:
            b = self._u8()
            result |= (b & 0x7F) << shift
            if b < 0x80:
                return result
            shift += 7

    def _ivar(self) -> int:
        u = self._uvar()
        return -(u >> 1) - 1 if u & 1 else u >> 1

    def _read(self, kind: int):
        if kind == 1:
            return True
        if kind == 2:
            return False
        if kind == 3:
            b = self._u8()
            return b - 256 if b > 127 else b
        if kind in (4, 5, 6):
            return self._ivar()
        if kind == 7:
            self.i += 8
            return None
        if kind == 8:
            n = self._uvar()
            s = self.d[self.i : self.i + n]
            self.i += n
            return bytes(s)
        if kind in (9, 10):
            hdr = self._u8()
            size = hdr >> 4
            if size == 0xF:
                size = self._uvar()
            return [self._read(hdr & 0xF) for _ in range(size)]
        if kind == 11:
            size = self._uvar()
            if not size:
                return {}
            hdr = self._u8()
            out = {}
            for _ in range(size):
                k = self._read(hdr >> 4)
                out[k] = self._read(hdr & 0xF)
            return out
        if kind == 12:
            return self.read_struct()
        fail(f"unknown thrift type {kind}")

    def read_struct(self) -> dict:
        fields: dict = {}
        fid = 0
        while True:
            hdr = self._u8()
            if not hdr:
                return fields
            fid = fid + (hdr >> 4) if hdr >> 4 else self._ivar()
            fields[fid] = self._read(hdr & 0xF)


def read_footer(tail: bytes):
    if not tail.endswith(b"PAR1"):
        fail("footer magic")
    n = int.from_bytes(tail[-8:-4], "little")
    meta = CompactReader(tail[len(tail) - 8 - n : len(tail) - 8]).read_struct()
    sha = hashlib.sha256(tail[len(tail) - 8 - n :]).hexdigest()
    groups = []
    for rg in meta[4]:
        chunks = {}
        for cc in rg[1]:
            cm = cc[3]
            name = ".".join(p.decode() for p in cm[3])
            if name in COLS:
                chunks[name] = (cm[9], cm[7], cm[5], cm[4], cm[1])
        groups.append((rg[3], chunks))
    return meta[3], sha, groups


def decode_values(buf: bytes, nvals: int, codec: int) -> list[int]:
    vals: list[int] = []
    pos = 0
    while pos < len(buf):
        rd = CompactReader(buf, pos)
        ph = rd.read_struct()
        pos = rd.i
        payload = buf[pos : pos + ph[3]]
        pos += ph[3]
        if ph[1] == 0:
            count, encoding = ph[5][1], ph[5][2]
            compressed = True
        elif ph[1] == 3:
            count, encoding = ph[8][1], ph[8][4]
            compressed = ph[8].get(7, True)
        else:
            fail(f"page type {ph[1]}")
        if encoding != 0:
            fail(f"page encoding {encoding}")
        if codec == 2 and compressed:
            dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
            plain = dec.decompress(payload) + dec.flush()
            if not dec.eof or dec.unused_data:
                fail("gzip page framing")
        else:
            plain = payload
        if len(plain) != 8 * count:
            fail("page length vs count")
        vals.extend(v for (v,) in struct.iter_unpack("<q", plain))
    if len(vals) != nvals:
        fail(f"chunk value count {len(vals)} != {nvals}")
    return vals


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in ("recipe-dir", "downloads", "index", "stats", "data-root"):
        ap.add_argument(f"--{k}", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    dl = Path(a.downloads)
    data_root = Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest primary series missing")
    series = series[0]

    pins = []
    for ln in (recipe / "days.tsv").read_text().splitlines():
        if ln and not ln.startswith("#"):
            f = ln.split("\t")
            pins.append((f[0], f[3], int(f[4])))

    index_rows = [json.loads(x) for x in Path(a.index).read_text().splitlines() if x.strip()]
    by_day = {}
    for r in index_rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] != SERIES_ID:
            fail(f"index identity {r}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("int", 32, "little", 4):
            fail(f"index dtype {r}")
        by_day[Path(r["sample_path"]).stem] = r
    if sorted(by_day) != sorted(p[0] for p in pins) or len(index_rows) != len(pins):
        fail("index days differ from pinned day list")

    total_bytes = total_values = 0
    for day, fsha, nrows in pins:
        ddir = dl / day
        rows, sha, groups = read_footer((ddir / "footer_tail.bin").read_bytes())
        if sha != fsha or rows != nrows:
            fail(f"{day}: footer pin mismatch")
        cols = {c: [] for c in COLS}
        for gi, (grows, chunks) in enumerate(groups):
            for c in COLS:
                off, length, nv, codec, ptype = chunks[c]
                if ptype != 2 or nv != grows:
                    fail(f"{day} rg{gi} {c}: type/count")
                buf = (ddir / f"{c}.rg{gi:02d}.bin").read_bytes()
                if len(buf) != length:
                    fail(f"{day} rg{gi} {c}: chunk length")
                cols[c].extend(decode_values(buf, nv, codec))
        ts, hb, bt, dl_ms = (cols[c] for c in COLS)
        text = (ddir / "summary.txt").read_text()
        uniq = int(re.search(r"Unique transactions:\s+([\d,]+)", text).group(1).replace(",", ""))
        inc = int(re.search(r"Included on-chain:\s+([\d,]+)", text).group(1).replace(",", ""))
        not_inc = int(re.search(r"Not included:\s+([\d,]+)", text).group(1).replace(",", ""))
        y, mo, dd = (int(x) for x in day.split("-"))
        cutoff = (calendar.timegm((y, mo, dd, 0, 0, 0)) + 86400 + 6 * 3600) * 1000
        expected = bytearray()
        n_inc = mism = 0
        max_bt = 0
        for t, h, b, d in zip(ts, hb, bt, dl_ms):
            if h:
                n_inc += 1
                if d != b - t:
                    mism += 1
                if not -2147483648 <= d <= 2147483647:
                    fail(f"{day}: delay {d} outside int32")
                if b > max_bt:
                    max_bt = b
                expected += struct.pack("<i", d)
            elif d != 0 or b != 0:
                mism += 1
        n_not = rows - n_inc
        for label, got_n, want in (("unique", rows, uniq), ("included", n_inc, inc), ("not_included", n_not, not_inc)):
            if abs(got_n - want) > 10:
                fail(f"{day}: {label} parquet {got_n} vs summary {want} differs by more than 10 rows")
        if max_bt >= cutoff:
            fail(f"{day}: max includedBlockTimestamp {max_bt} >= (D+1) 06:00 UTC = {cutoff}")
        if mism:
            fail(f"{day}: {mism} rows violate delay == block_ts - receive_ts / not-included zero policy")
        r = by_day[day]
        sample = data_root / r["sample_path"]
        got = sample.read_bytes()
        if got != bytes(expected):
            fail(f"{day}: sample bytes differ from re-derived stream")
        n = len(got) // 4
        if r["value_count"] != n or r["sample_size_bytes"] != len(got) or r["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{day}: index row disagrees with sample")
        vals = [v for (v,) in struct.iter_unpack("<i", got)]
        if n < 1000 or len(set(vals[:200000])) < 100:
            fail(f"{day}: sample too small or degenerate")
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"{day}: index min/max")
        total_bytes += len(got)
        total_values += n
        print(f"day={day} rows={rows} included={n_inc} kept={n} summary_delta="
              f"{rows - uniq}/{n_inc - inc}/{n_not - not_inc} cutoff_margin_s={(cutoff - max_bt) // 1000} ok", flush=True)

    stats = json.loads(Path(a.stats).read_text())
    if stats["total_size_bytes"] != total_bytes or stats["sample_count"] != len(pins):
        fail("build stats disagree with re-derivation")
    if series["sample_count"] != len(pins) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest scope: sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']} "
             f"realized={len(pins)}/{total_bytes}")
    if manifest.get("processing", {}).get("dropped_out_of_int32", 0) != 0:
        fail("manifest declares int32 drops; drops are not allowed")
    print(f"verify ok samples={len(pins)} values={total_values} bytes={total_bytes} dropped_i32=0")


if __name__ == "__main__":
    main()
