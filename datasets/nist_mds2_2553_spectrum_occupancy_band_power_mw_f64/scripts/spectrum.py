#!/usr/bin/env python3
"""NIST mds2-2553 spectrum-occupancy 'time series' band power -> raw float64 samples.

Pure standard library. Subcommands:

  selftest                      synthetic tar.gz round trip (complete / truncated /
                                extended-header / malformed-cell cases)
  check-prefix FILE NAME SIZE   exit 0 if the truncated tar.gz prefix holds the
                                complete first member (plus its padding and the
                                next 512-byte header), 10 if more bytes are
                                needed, 1 if the payload is invalid
  build  --data-root DIR --pins FILE
  verify --data-root DIR --pins FILE --manifest FILE

Rule: only the FIRST tar member of each 'time series/<site>.tar.gz' is used.
It must be a plain regular file header (typeflag '0' or NUL); GNU longname /
PAX extended headers before it are rejected (none were observed).

Build streams the prefix through zlib.decompressobj(31) with a hand-written
ustar header parser and splits CSV lines on bytes. Verify re-derives the
values independently with tarfile (stream mode) + gzip + csv.reader and
compares SHA-256 digests of the packed values, then recomputes every index
statistic from the sample files themselves.
"""
from __future__ import annotations

import argparse
import array
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
import sys
import tarfile
import zlib
from pathlib import Path

DATASET_ID = "nist_mds2_2553_spectrum_occupancy_band_power_mw_f64"
SERIES_ID = "band_power_mw_f64"
N_BINS = 210
N_COLS = 3 + N_BINS
BIN0 = 0.195
BIN_STEP = 0.0005
INF = float("inf")
READ_CHUNK = 1 << 20
TS_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,6})?$")
NAME_RE = re.compile(r"^(\d\d|hospital) \d{4}-\d\d-\d\d_\d\dh\d\dm\d\ds\.csv$")
# Degeneracy thresholds shared by build and verify.
MIN_VALUES = 100_000
MIN_DISTINCT = 1000
MAX_ADJ_REPEAT = 0.9
MAX_MODE_SHARE = 0.5


class Invalid(Exception):
    pass


# ---------------------------------------------------------------- pins

def read_pins(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) != 8:
            raise SystemExit(f"bad pins line: {line!r}")
        rows.append({
            "site": f[0], "archive_size": int(f[1]), "archive_sha256": f[2],
            "member_name": f[3], "member_size": int(f[4]),
            "prefix_bytes": None if f[5] == "-" else int(f[5]),
            "prefix_sha256": None if f[6] == "-" else f[6],
            "member_sha256": None if f[7] == "-" else f[7],
        })
    if len(rows) != 14 or len({r["site"] for r in rows}) != 14:
        raise SystemExit("pins.tsv must list 14 distinct sites")
    return rows


# ---------------------------------------------------------------- tar header (build path)

def parse_tar_header(h: bytes) -> dict:
    if len(h) != 512:
        raise Invalid("short tar header")
    if h == b"\0" * 512:
        raise Invalid("zero block where a tar header was expected")
    stored = h[148:156].replace(b"\0", b" ").strip()
    try:
        stored_sum = int(stored.decode("ascii"), 8)
    except ValueError:
        raise Invalid(f"bad tar checksum field {stored!r}")
    calc = sum(h[:148]) + 8 * 32 + sum(h[156:])
    if calc != stored_sum:
        raise Invalid(f"tar header checksum mismatch {calc} != {stored_sum}")
    magic = h[257:265]
    if magic not in (b"ustar  \0", b"ustar\x0000"):
        raise Invalid(f"unexpected tar magic {magic!r}")
    typeflag = h[156:157]
    if typeflag in (b"L", b"K", b"x", b"g"):
        raise Invalid(f"extended header (typeflag {typeflag!r}) before the first member; first-member rule not applicable")
    if typeflag not in (b"0", b"\0"):
        raise Invalid(f"first member is not a regular file (typeflag {typeflag!r})")
    raw_size = h[124:136]
    if raw_size[0] & 0x80:
        raise Invalid("base-256 size field not expected")
    size = int(raw_size.replace(b"\0", b" ").strip().decode("ascii"), 8)
    name = h[0:100].split(b"\0", 1)[0].decode("utf-8")
    if magic == b"ustar\x0000":
        prefix = h[345:500].split(b"\0", 1)[0].decode("utf-8")
        if prefix:
            name = prefix + "/" + name
    return {"name": name, "size": size, "typeflag": typeflag.decode("latin-1")}


class PrefixStream:
    """Decompress a (possibly truncated) gzip prefix sequentially."""

    def __init__(self, path: Path):
        self.f = open(path, "rb")
        self.d = zlib.decompressobj(31)
        self.buf = bytearray()
        self.consumed = 0
        self.eof_input = False

    def _fill(self, need: int) -> None:
        while len(self.buf) < need and not self.eof_input:
            raw = self.f.read(READ_CHUNK)
            if not raw:
                self.eof_input = True
                self.buf += self.d.flush()
                break
            self.consumed += len(raw)
            self.buf += self.d.decompress(raw)
            if self.d.eof:
                self.eof_input = True

    def read(self, n: int) -> bytes:
        self._fill(n)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def read_chunks(self, n: int):
        left = n
        while left > 0:
            self._fill(min(left, 4 * READ_CHUNK))
            if not self.buf:
                return
            take = min(left, len(self.buf))
            out = bytes(self.buf[:take])
            del self.buf[:take]
            left -= take
            yield out

    def close(self):
        self.f.close()


def check_prefix(path: Path, name: str, size: int) -> tuple[int, dict]:
    """0 complete, 10 need more, 1 invalid."""
    s = PrefixStream(path)
    try:
        h = s.read(512)
        if len(h) < 512:
            return 10, {"reason": "tar header not yet complete"}
        try:
            hd = parse_tar_header(h)
        except Invalid as e:
            return 1, {"reason": str(e)}
        if hd["name"] != name or hd["size"] != size:
            return 1, {"reason": f"first member {hd['name']!r}/{hd['size']} != pinned {name!r}/{size}"}
        got = 0
        sha = hashlib.sha256()
        for c in s.read_chunks(size):
            got += len(c)
            sha.update(c)
        if got < size:
            return 10, {"reason": f"member bytes {got}/{size}"}
        pad = (-size) % 512
        p = s.read(pad)
        if len(p) < pad:
            return 10, {"reason": "padding incomplete"}
        if p != b"\0" * pad:
            return 1, {"reason": "non-zero tar padding after member"}
        nxt = s.read(512)
        if len(nxt) < 512:
            return 10, {"reason": "next header incomplete"}
        if nxt == b"\0" * 512:
            next_name = "<end-of-archive>"
        else:
            try:
                next_name = parse_tar_header(nxt)["name"]
            except Invalid as e:
                next_name = f"<unparsed: {e}>"
        return 0, {"member_sha256": sha.hexdigest(), "next_member": next_name,
                   "compressed_bytes_read": s.consumed}
    except zlib.error as e:
        return 1, {"reason": f"zlib error: {e}"}
    finally:
        s.close()


# ---------------------------------------------------------------- CSV (build path)

def check_header_fields(fields: list[str]) -> None:
    if len(fields) != N_COLS or fields[:3] != ["Time", "Frequency", "Sweep"]:
        raise Invalid(f"unexpected CSV header ({len(fields)} cols, starts {fields[:4]})")
    for i, lab in enumerate(fields[3:]):
        if abs(float(lab) - (BIN0 + i * BIN_STEP)) > 1e-9:
            raise Invalid(f"bin label {i} = {lab!r} not on the 0.195 + 0.0005*i grid")


def parse_row_values(parts: list, lineno: int, out: array.array) -> tuple[str, str]:
    """Validate one data row (list of str) and append its 210 bin values."""
    if len(parts) != N_COLS:
        raise Invalid(f"line {lineno}: {len(parts)} columns, expected {N_COLS}")
    ts, freq, sweep = parts[0], parts[1], parts[2]
    if not TS_RE.match(ts):
        raise Invalid(f"line {lineno}: bad timestamp {ts!r}")
    fv = float(freq)
    if not (0.0 < fv < 1e5):
        raise Invalid(f"line {lineno}: bad frequency {freq!r}")
    if not sweep.isdigit():
        raise Invalid(f"line {lineno}: bad sweep {sweep!r}")
    try:
        vals = [float(x) for x in parts[3:]]
    except ValueError:
        raise Invalid(f"line {lineno}: unparseable or blank power cell")
    for v in vals:
        if not (0.0 < v < INF):  # rejects NaN, inf, zero, negative
            raise Invalid(f"line {lineno}: non-finite or non-positive power {v!r}")
    out.extend(vals)
    return ts, freq


def stream_member_values(prefix: Path, name: str, size: int, out_fh) -> dict:
    s = PrefixStream(prefix)
    try:
        hd = parse_tar_header(s.read(512))
        if hd["name"] != name or hd["size"] != size:
            raise Invalid(f"first member {hd['name']!r}/{hd['size']} != pinned {name!r}/{size}")
        msha = hashlib.sha256()
        vsha = hashlib.sha256()
        tail = b""
        got = 0
        header_seen = False
        lineno = 0
        rows = 0
        nvals = 0
        freqs = set()
        first_ts = last_ts = None
        ts_decreases = 0
        sweeps_max = 0

        def handle(lines):
            nonlocal header_seen, lineno, rows, nvals, first_ts, last_ts, ts_decreases
            arr = array.array("d")
            for ln in lines:
                lineno += 1
                if ln.endswith(b"\r"):
                    ln = ln[:-1]
                parts = ln.decode("utf-8").split(",")
                if not header_seen:
                    check_header_fields(parts)
                    header_seen = True
                    continue
                ts, fr = parse_row_values(parts, lineno, arr)
                freqs.add(fr)
                if first_ts is None:
                    first_ts = ts
                elif ts < last_ts:
                    ts_decreases += 1
                last_ts = ts
                rows += 1
            if sys.byteorder != "little":
                arr.byteswap()
            b = arr.tobytes()
            vsha.update(b)
            out_fh.write(b)
            nvals += len(arr)

        for c in s.read_chunks(size):
            got += len(c)
            msha.update(c)
            data = tail + c
            lines = data.split(b"\n")
            tail = lines.pop()
            handle(lines)
        if got != size:
            raise Invalid(f"first member incomplete in prefix: {got}/{size} bytes")
        if tail:
            if tail.strip(b"\r"):
                handle([tail])
        if not header_seen or rows == 0:
            raise Invalid("member has no data rows")
        return {"member_sha256": msha.hexdigest(), "values_sha256": vsha.hexdigest(),
                "rows": rows, "value_count": nvals, "frequency_label_count": len(freqs),
                "frequency_labels": sorted(freqs, key=float),
                "first_time": first_ts, "last_time": last_ts,
                "timestamp_decreases": ts_decreases}
    finally:
        s.close()


# ---------------------------------------------------------------- stats (shared)

def sample_stats(path: Path) -> dict:
    """Recompute statistics from the stored little-endian float64 file."""
    n = 0
    mn = INF
    mx = -INF
    fs = []
    counts: dict[float, int] = {}
    adj = 0
    prev = None
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(8 * (1 << 20))
            if not b:
                break
            if len(b) % 8:
                raise Invalid(f"{path}: size not a multiple of 8")
            sha.update(b)
            a = array.array("d")
            a.frombytes(b)
            if sys.byteorder != "little":
                a.byteswap()
            for v in a:
                if not (0.0 < v < INF):
                    raise Invalid(f"{path}: non-finite or non-positive stored value {v!r}")
            n += len(a)
            mn = min(mn, min(a))
            mx = max(mx, max(a))
            fs.append(math.fsum(a))
            for v in a:
                counts[v] = counts.get(v, 0) + 1
            if prev is not None and a[0] == prev:
                adj += 1
            adj += sum(1 for i in range(1, len(a)) if a[i] == a[i - 1])
            prev = a[-1]
    if n == 0:
        raise Invalid(f"{path}: empty sample")
    mode = max(counts.values())
    return {"value_count": n, "min": mn, "max": mx, "mean": math.fsum(fs) / n,
            "distinct_count": len(counts), "mode_share": mode / n,
            "adjacent_repeat_fraction": adj / max(1, n - 1), "sha256": sha.hexdigest()}


def check_degenerate(site: str, st: dict) -> None:
    if st["value_count"] < MIN_VALUES:
        raise Invalid(f"site {site}: only {st['value_count']} values")
    if st["min"] == st["max"]:
        raise Invalid(f"site {site}: constant series")
    if st["distinct_count"] < MIN_DISTINCT:
        raise Invalid(f"site {site}: only {st['distinct_count']} distinct values")
    if st["adjacent_repeat_fraction"] > MAX_ADJ_REPEAT:
        raise Invalid(f"site {site}: adjacent repeat fraction {st['adjacent_repeat_fraction']:.3f}")
    if st["mode_share"] > MAX_MODE_SHARE:
        raise Invalid(f"site {site}: mode share {st['mode_share']:.3f}")


# ---------------------------------------------------------------- build

def cmd_build(args) -> int:
    root = Path(args.data_root)
    pins = read_pins(Path(args.pins))
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*"):
        old.unlink()
    rows_out = []
    prov = []
    for p in pins:
        site = p["site"]
        prefix = dl / f"{site}.prefix.tar.gz"
        if not prefix.is_file():
            raise SystemExit(f"missing {prefix}; run download.sh")
        psize = prefix.stat().st_size
        psha = sha256_file(prefix)
        if p["prefix_bytes"] is not None and psize != p["prefix_bytes"]:
            raise SystemExit(f"site {site}: prefix {psize} bytes != pinned {p['prefix_bytes']}")
        if p["prefix_sha256"] is not None and psha != p["prefix_sha256"]:
            raise SystemExit(f"site {site}: prefix SHA-256 mismatch")
        out = sdir / f"site_{site}.bin"
        tmp = out.with_suffix(".bin.tmp")
        with open(tmp, "wb") as fh:
            info = stream_member_values(prefix, p["member_name"], p["member_size"], fh)
        if p["member_sha256"] is not None and info["member_sha256"] != p["member_sha256"]:
            tmp.unlink()
            raise SystemExit(f"site {site}: member SHA-256 mismatch")
        os.replace(tmp, out)
        st = sample_stats(out)
        if st["sha256"] != info["values_sha256"] or st["value_count"] != info["value_count"]:
            raise SystemExit(f"site {site}: written sample does not match parsed values")
        if st["value_count"] != info["rows"] * N_BINS:
            raise SystemExit(f"site {site}: value count != rows * 210")
        check_degenerate(site, st)
        rel = out.relative_to(root).as_posix()
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": out.stat().st_size, "value_count": st["value_count"],
            "site": site, "source_member": p["member_name"],
            "source_member_size": p["member_size"], "source_member_sha256": info["member_sha256"],
            "prefix_bytes": psize, "prefix_sha256": psha,
            "rows": info["rows"], "bins_per_row": N_BINS,
            "frequency_label_count": info["frequency_label_count"],
            "first_time": info["first_time"], "last_time": info["last_time"],
            "timestamp_decreases": info["timestamp_decreases"],
            "min": st["min"], "max": st["max"], "mean": st["mean"],
            "distinct_count": st["distinct_count"], "mode_share": st["mode_share"],
            "adjacent_repeat_fraction": st["adjacent_repeat_fraction"],
            "sha256": st["sha256"],
        }
        rows_out.append(row)
        prov.append({"site": site, "prefix_bytes": psize, "prefix_sha256": psha,
                     "member_sha256": info["member_sha256"],
                     "frequency_labels": info["frequency_labels"]})
        print(f"site={site} rows={info['rows']} values={st['value_count']} bytes={row['sample_size_bytes']} "
              f"min={st['min']:.3g} max={st['max']:.3g} distinct={st['distinct_count']} "
              f"freqs={info['frequency_label_count']} ts_decreases={info['timestamp_decreases']}", flush=True)
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (fdir / "provenance.json").write_text(json.dumps(prov, indent=1), encoding="utf-8")
    tot = sum(r["sample_size_bytes"] for r in rows_out)
    vals = sum(r["value_count"] for r in rows_out)
    print(f"build_ok samples={len(rows_out)} values={vals} bytes={tot}")
    print("pins (prefix_bytes prefix_sha256 member_sha256):")
    for r in rows_out:
        print(f"  {r['site']}\t{r['prefix_bytes']}\t{r['prefix_sha256']}\t{r['source_member_sha256']}")
    return 0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- verify (independent path)

def rederive_tarfile(prefix: Path, name: str, size: int) -> tuple[str, str, int, int]:
    """tarfile + gzip + csv.reader re-derivation. Returns (member_sha, values_sha, rows, nvals)."""
    msha = hashlib.sha256()
    vsha = hashlib.sha256()
    with gzip.open(prefix, "rb") as gz:
        tf = tarfile.open(fileobj=gz, mode="r|")
        ti = tf.next()
        if ti is None or ti.name != name or ti.size != size or not ti.isreg():
            raise Invalid(f"tarfile: first member {getattr(ti, 'name', None)!r} != pinned {name!r}")
        if ti.pax_headers:
            raise Invalid("tarfile: PAX headers on first member")
        raw = tf.extractfile(ti)

        class Tee(io.RawIOBase):
            def readable(self):
                return True

            def readinto(self, b):
                d = raw.read(len(b))
                msha.update(d)
                b[:len(d)] = d
                return len(d)

        text = io.TextIOWrapper(io.BufferedReader(Tee(), 1 << 20), encoding="utf-8", newline="")
        rd = csv.reader(text)
        header = next(rd)
        check_header_fields(header)
        rows = 0
        nvals = 0
        arr = array.array("d")
        lineno = 1
        for rec in rd:
            lineno += 1
            parse_row_values(rec, lineno, arr)
            rows += 1
            if len(arr) >= 1 << 20:
                if sys.byteorder != "little":
                    arr.byteswap()
                vsha.update(arr.tobytes())
                nvals += len(arr)
                arr = array.array("d")
        if sys.byteorder != "little":
            arr.byteswap()
        vsha.update(arr.tobytes())
        nvals += len(arr)
        # drain so msha covers the whole member
        while text.read(1 << 20):
            pass
    return msha.hexdigest(), vsha.hexdigest(), rows, nvals


def manifest_series(path: Path) -> dict:
    import tomllib
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    prim = [s for s in doc.get("series", []) if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0].get("id") != SERIES_ID:
        raise Invalid("manifest must declare exactly one primary series band_power_mw_f64")
    return prim[0]


def cmd_verify(args) -> int:
    root = Path(args.data_root)
    pins = read_pins(Path(args.pins))
    ser = manifest_series(Path(args.manifest))
    dl = root / "downloads" / DATASET_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(pins):
        raise Invalid(f"index has {len(rows)} rows, expected {len(pins)}")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.iterdir())
    expected = sorted(f"site_{p['site']}.bin" for p in pins)
    if on_disk != expected:
        raise Invalid(f"sample directory content {on_disk} != expected {expected}")
    by_site = {r.get("site"): r for r in rows}
    total = 0
    for p in pins:
        site = p["site"]
        r = by_site.get(site)
        if r is None:
            raise Invalid(f"index lacks site {site}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                     ("element_size_bytes", 8),
                     ("sample_path", f"samples/{DATASET_ID}/{SERIES_ID}/site_{site}.bin")):
            if r.get(k) != v:
                raise Invalid(f"site {site}: index {k}={r.get(k)!r} != {v!r}")
        sp = root / r["sample_path"]
        st = sample_stats(sp)
        check_degenerate(site, st)
        if sp.stat().st_size != r["sample_size_bytes"] or st["value_count"] != r["value_count"]:
            raise Invalid(f"site {site}: size/value_count mismatch with index")
        if r["value_count"] * 8 != r["sample_size_bytes"]:
            raise Invalid(f"site {site}: sample_size_bytes != 8 * value_count")
        for k in ("min", "max", "distinct_count", "sha256"):
            if st[k] != r[k]:
                raise Invalid(f"site {site}: {k} {st[k]!r} != index {r[k]!r}")
        for k in ("mean", "mode_share", "adjacent_repeat_fraction"):
            if abs(st[k] - r[k]) > 1e-12 * max(1.0, abs(r[k])):
                raise Invalid(f"site {site}: {k} {st[k]!r} != index {r[k]!r}")
        prefix = dl / f"{site}.prefix.tar.gz"
        psha = sha256_file(prefix)
        if psha != r["prefix_sha256"] or prefix.stat().st_size != r["prefix_bytes"]:
            raise Invalid(f"site {site}: prefix changed since build")
        if p["prefix_sha256"] is not None and psha != p["prefix_sha256"]:
            raise Invalid(f"site {site}: prefix SHA-256 differs from pins.tsv")
        msha, vsha, nrows, nvals = rederive_tarfile(prefix, p["member_name"], p["member_size"])
        if msha != r["source_member_sha256"]:
            raise Invalid(f"site {site}: re-derived member SHA-256 differs from index")
        if p["member_sha256"] is not None and msha != p["member_sha256"]:
            raise Invalid(f"site {site}: member SHA-256 differs from pins.tsv")
        if vsha != st["sha256"] or nvals != st["value_count"] or nrows != r["rows"] or nvals != nrows * N_BINS:
            raise Invalid(f"site {site}: independent csv/tarfile re-derivation differs from sample")
        total += r["sample_size_bytes"]
        print(f"verify site={site} values={nvals} rows={nrows} sha256={vsha[:16]} ok", flush=True)
    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total:
        raise Invalid(f"manifest sample_count/total_size_bytes ({ser.get('sample_count')}, "
                      f"{ser.get('total_size_bytes')}) != realized ({len(rows)}, {total})")
    print(f"verify_ok samples={len(rows)} bytes={total}")
    return 0


# ---------------------------------------------------------------- selftest

def _tar_header(name: str, size: int, typeflag: bytes = b"0", gnu: bool = True) -> bytes:
    h = bytearray(512)
    h[0:len(name)] = name.encode()
    h[100:108] = b"0000644\0"
    h[108:116] = b"0001750\0"
    h[116:124] = b"0001750\0"
    h[124:136] = f"{size:011o}\0".encode()
    h[136:148] = b"14000000000\0"
    h[148:156] = b" " * 8
    h[156:157] = typeflag
    h[257:265] = b"ustar  \0" if gnu else b"ustar\x0000"
    chk = sum(h)
    h[148:156] = f"{chk:06o}\0 ".encode()
    return bytes(h)


def _synthetic_csv(nrows: int, seed: int = 1) -> tuple[bytes, list[float]]:
    import random
    rnd = random.Random(seed)
    hdr = ["Time", "Frequency", "Sweep"] + [f"{BIN0 + i * BIN_STEP:.4g}" for i in range(N_BINS)]
    lines = [",".join(hdr)]
    vals = []
    for r in range(nrows):
        row = [f"2020-06-17 13:56:{r % 60:02d}.{r:06d}", "%.3g" % (5170.0 + r), str(r // 21)]
        for _ in range(N_BINS):
            v = float("%.3g" % (10 ** rnd.uniform(-9, -4)))
            vals.append(v)
            row.append("%.3g" % v)
        lines.append(",".join(row))
    return ("\n".join(lines) + "\n").encode(), vals


def _gz(data: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, 31)
    return c.compress(data) + c.flush()


def cmd_selftest(_args) -> int:
    import tempfile
    tdir = Path(tempfile.mkdtemp(prefix="spectrum_selftest_"))
    try:
        body, vals = _synthetic_csv(300)
        body2, _ = _synthetic_csv(50, seed=2)
        name = "07 2020-09-23_06h00m57s.csv"
        tar = (_tar_header(name, len(body)) + body + b"\0" * ((-len(body)) % 512)
               + _tar_header("07 2020-09-24_06h00m57s.csv", len(body2)) + body2 + b"\0" * ((-len(body2)) % 512)
               + b"\0" * 1024)
        gz = _gz(tar)
        full = tdir / "full.tar.gz"
        full.write_bytes(gz)
        # tarfile must agree that our synthetic archive is well formed
        with tarfile.open(full, "r:gz") as tf:
            assert [m.name for m in tf.getmembers()][0] == name
        rc, info = check_prefix(full, name, len(body))
        assert rc == 0 and info["next_member"].startswith("07 2020-09-24"), (rc, info)
        assert info["member_sha256"] == hashlib.sha256(body).hexdigest()
        # truncated prefixes need more bytes until the member + next header are present
        need = None
        for cut in range(64, len(gz), 97):
            tp = tdir / "cut.tar.gz"
            tp.write_bytes(gz[:cut])
            rc, _ = check_prefix(tp, name, len(body))
            assert rc in (0, 10), rc
            if rc == 0 and need is None:
                need = cut
            if need is not None:
                assert rc == 0
        assert need is not None and need < len(gz)
        tp = tdir / "cut.tar.gz"
        tp.write_bytes(gz[:need])
        out = tdir / "out.bin"
        with open(out, "wb") as fh:
            info = stream_member_values(tp, name, len(body), fh)
        a = array.array("d")
        a.frombytes(out.read_bytes())
        assert list(a) == vals, "build path values differ"
        assert info["rows"] == 300 and info["value_count"] == 300 * N_BINS
        msha, vsha, nrows, nvals = rederive_tarfile(tp, name, len(body))
        assert msha == info["member_sha256"] and vsha == info["values_sha256"] and nrows == 300
        st = sample_stats(out)
        assert st["min"] == min(vals) and st["max"] == max(vals) and st["value_count"] == len(vals)
        # a prefix that stops inside the member must be rejected by build
        short = tdir / "short.tar.gz"
        short.write_bytes(gz[: max(64, need // 3)])
        try:
            with open(tdir / "x.bin", "wb") as fh:
                stream_member_values(short, name, len(body), fh)
            raise AssertionError("truncated member accepted")
        except Invalid:
            pass
        # wrong pinned name -> invalid
        assert check_prefix(full, "07 other.csv", len(body))[0] == 1
        # GNU longname header before the member -> invalid
        ln = (_tar_header("././@LongLink", 10, b"L") + b"x" * 10 + b"\0" * 502 + tar)
        lp = tdir / "ln.tar.gz"
        lp.write_bytes(_gz(ln))
        assert check_prefix(lp, name, len(body))[0] == 1
        # blank, NaN, zero, negative cells and short rows are fatal
        for bad in (b",", b",nan,", b",0,", b",-1e-08,", b",inf,"):
            lines = body.split(b"\n")
            parts = lines[5].split(b",")
            parts[10] = bad.strip(b",")
            lines[5] = b",".join(parts)
            bb = b"\n".join(lines)
            t2 = _tar_header(name, len(bb)) + bb + b"\0" * ((-len(bb)) % 512) + b"\0" * 1024
            bp = tdir / "bad.tar.gz"
            bp.write_bytes(_gz(t2))
            for fn in (lambda: stream_member_values(bp, name, len(bb), open(tdir / "y.bin", "wb")),
                       lambda: rederive_tarfile(bp, name, len(bb))):
                try:
                    fn()
                    raise AssertionError(f"bad cell {bad!r} accepted")
                except Invalid:
                    pass
        lines = body.split(b"\n")
        lines[7] = b",".join(lines[7].split(b",")[:-1])
        bb = b"\n".join(lines)
        bp.write_bytes(_gz(_tar_header(name, len(bb)) + bb + b"\0" * ((-len(bb)) % 512) + b"\0" * 1024))
        try:
            stream_member_values(bp, name, len(bb), open(tdir / "y.bin", "wb"))
            raise AssertionError("short row accepted")
        except Invalid:
            pass
        print("selftest_ok")
        return 0
    finally:
        for p in tdir.glob("*"):
            p.unlink()
        tdir.rmdir()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-prefix")
    c.add_argument("file")
    c.add_argument("name")
    c.add_argument("size", type=int)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--pins", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--data-root", required=True)
    v.add_argument("--pins", required=True)
    v.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        return cmd_selftest(args)
    if args.cmd == "check-prefix":
        rc, info = check_prefix(Path(args.file), args.name, args.size)
        print(json.dumps(info))
        return rc
    try:
        return cmd_build(args) if args.cmd == "build" else cmd_verify(args)
    except Invalid as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
