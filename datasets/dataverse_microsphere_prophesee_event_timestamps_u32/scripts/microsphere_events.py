#!/usr/bin/env python3
"""Event-timestamp tooling for Harvard Dataverse doi:10.7910/DVN/4DTC8B (v2.0).

Pure standard library. Subcommands:

  discover     derive selection.tsv from the version-pinned dataset JSON and
               the zip tails (central directory + EOCD) fetched by probes
  selftest     exercise the zip/CSV path on synthetic zips (positive and
               negative cases)
  check-meta   validate the dataset JSON (license, version, file pins)
  check-cd     re-derive every selection row from the downloaded central
               directory blobs and require exact equality with selection.tsv
  check-member validate one downloaded member slice (local header, raw
               deflate, CRC32, length, full CSV semantics)
  build        emit one uint32 little-endian sample per recording + index
  verify       independently re-derive and compare everything

Each N.csv member is headerless "x,y,p,t" rows: x in [0,1280), y in [0,720),
p in {0,1}, t = event timestamp in microseconds. Only t is emitted.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import io
import json
import operator
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "dataverse_microsphere_prophesee_event_timestamps_u32"
SERIES_ID = "event_t_us_u32"
CONDITION_DIR = "4um/10x_low"
SENSOR_W = 1280
SENSOR_H = 720
U32_LIMIT = 1 << 32
READ_CHUNK = 1 << 22  # 4 MiB of compressed input per step
MIN_ROWS = 100_000
MIN_DISTINCT = 10_000
ALLOWED = b"0123456789,\n"

SEL_COLUMNS = [
    "seq", "sample_id", "condition", "recording", "file_id", "zip_size", "zip_md5",
    "cd_offset", "cd_bytes", "cd_sha256", "member", "csv_lho", "range_bytes",
    "comp_size", "uncomp_size", "crc32", "flags",
]
INT_COLUMNS = {"seq", "recording", "file_id", "zip_size", "cd_offset", "cd_bytes",
               "csv_lho", "range_bytes", "comp_size", "uncomp_size", "flags"}


class Bad(Exception):
    pass


# ---------------------------------------------------------------- zip parsing

def parse_central_directory(blob: bytes, cd_offset: int, zip_size: int) -> list[dict]:
    """Parse a blob holding bytes [cd_offset, zip_size) of a zip: CD + EOCD."""
    if len(blob) != zip_size - cd_offset:
        raise Bad(f"cd blob length {len(blob)} != {zip_size - cd_offset}")
    if b"PK\x06\x06" in blob or b"PK\x06\x07" in blob:
        raise Bad("zip64 records present (not expected for these archives)")
    e = blob.rfind(b"PK\x05\x06")
    if e < 0:
        raise Bad("no EOCD")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len) = struct.unpack(
        "<IHHHHIIH", blob[e:e + 22])
    if e + 22 + comment_len != len(blob):
        raise Bad("EOCD is not at the end of the blob")
    if disk or cd_disk or n_disk != n_total:
        raise Bad("multi-disk zip")
    if cd_off != cd_offset or cd_size != e:
        raise Bad(f"EOCD cd_off/cd_size {cd_off}/{cd_size} disagree with blob {cd_offset}/{e}")
    if 0xFFFF in (n_total,) or 0xFFFFFFFF in (cd_size, cd_off):
        raise Bad("zip64 sentinel in EOCD")
    entries = []
    p = 0
    for _ in range(n_total):
        if blob[p:p + 4] != b"PK\x01\x02":
            raise Bad(f"bad central header signature at {p}")
        h = struct.unpack("<IHHHHHHIIIHHHHHII", blob[p:p + 46])
        name_len, extra_len, cmt_len = h[10], h[11], h[12]
        name = blob[p + 46:p + 46 + name_len].decode("utf-8")
        ent = {
            "name": name, "flags": h[3], "method": h[4], "crc32": h[7],
            "comp_size": h[8], "uncomp_size": h[9], "lho": h[16],
        }
        if 0xFFFFFFFF in (ent["comp_size"], ent["uncomp_size"], ent["lho"]):
            raise Bad(f"zip64 sentinel in central entry {name}")
        entries.append(ent)
        p += 46 + name_len + extra_len + cmt_len
    if p != e:
        raise Bad("central directory size mismatch")
    return entries


def csv_selection_fields(entries: list[dict], recording: int, cd_offset: int) -> dict:
    name = f"{recording}.csv"
    hits = [x for x in entries if x["name"] == name]
    if len(hits) != 1:
        raise Bad(f"expected exactly one {name}, got {len(hits)}")
    ent = hits[0]
    if ent["method"] != 8:
        raise Bad(f"{name}: compression method {ent['method']} != 8 (deflate)")
    if ent["flags"] & 0x1:
        raise Bad(f"{name}: encrypted")
    later = sorted(x["lho"] for x in entries if x["lho"] > ent["lho"])
    end = later[0] if later else cd_offset
    return {
        "member": name, "csv_lho": ent["lho"], "range_bytes": end - ent["lho"],
        "comp_size": ent["comp_size"], "uncomp_size": ent["uncomp_size"],
        "crc32": f"{ent['crc32']:08x}", "flags": ent["flags"],
    }


def member_data_span(buf_head: bytes, total_len: int, row: dict) -> tuple[int, int]:
    """Validate the local file header; return (data_start, comp_size)."""
    if buf_head[:4] != b"PK\x03\x04":
        raise Bad("bad local header signature")
    (_sig, _ver, flags, method, _t, _d, crc, csize, usize, nlen, xlen) = struct.unpack(
        "<IHHHHHIIIHH", buf_head[:30])
    name = buf_head[30:30 + nlen].decode("utf-8")
    if name != row["member"]:
        raise Bad(f"local name {name!r} != {row['member']!r}")
    if method != 8 or flags & 0x1:
        raise Bad("unexpected method/encryption in local header")
    if (flags & 0x8) != (row["flags"] & 0x8):
        raise Bad("data-descriptor flag differs between local and central header")
    if not flags & 0x8:
        if (crc, csize, usize) != (int(row["crc32"], 16), row["comp_size"], row["uncomp_size"]):
            raise Bad("local header crc/sizes disagree with central directory")
    # bit 3 set: sizes come from the central directory (selection row)
    start = 30 + nlen + xlen
    trailing = total_len - start - row["comp_size"]
    allowed = (0,) if not flags & 0x8 else (12, 16)
    if trailing not in allowed:
        raise Bad(f"unexpected {trailing} trailing bytes after member data")
    return start, row["comp_size"]


def iter_inflated(path: Path, row: dict):
    """Yield raw CSV bytes of the member; check exact length and CRC32."""
    size = path.stat().st_size
    if size != row["range_bytes"]:
        raise Bad(f"{path.name}: {size} bytes != pinned {row['range_bytes']}")
    with path.open("rb") as fh:
        head = fh.read(30 + 1024)
        start, csize = member_data_span(head, size, row)
        fh.seek(start)
        d = zlib.decompressobj(-15)
        crc = 0
        out = 0
        left = csize
        while left:
            chunk = fh.read(min(READ_CHUNK, left))
            if not chunk:
                raise Bad("truncated member")
            left -= len(chunk)
            data = d.decompress(chunk)
            if data:
                crc = zlib.crc32(data, crc)
                out += len(data)
                yield data
        data = d.flush()
        if data:
            crc = zlib.crc32(data, crc)
            out += len(data)
            yield data
        if not d.eof or d.unused_data:
            raise Bad("deflate stream did not end exactly at the compressed size")
    if out != row["uncomp_size"]:
        raise Bad(f"inflated {out} bytes != {row['uncomp_size']}")
    if f"{crc:08x}" != row["crc32"]:
        raise Bad(f"crc32 {crc:08x} != {row['crc32']}")


# ---------------------------------------------------------------- CSV parsing

def parse_block(buf: bytes, prev_t: int) -> array.array:
    """Parse complete newline-terminated rows (fast columnar path)."""
    if buf.translate(None, ALLOWED):
        raise Bad("unexpected characters in CSV (header row, sign, space, CR or non-digit)")
    nlines = buf.count(b"\n")
    fields = buf.replace(b"\n", b",").split(b",")
    if fields[-1] != b"":
        raise Bad("block does not end with a newline")
    fields.pop()
    if len(fields) != 4 * nlines or buf.count(b",") != 3 * nlines:
        raise Bad("row does not have exactly 4 fields")
    try:
        xs = list(map(int, fields[0::4]))
        ys = list(map(int, fields[1::4]))
        ps = set(fields[2::4])
        ts = list(map(int, fields[3::4]))
    except ValueError as exc:
        raise Bad(f"empty or non-integer field: {exc}") from None
    if min(xs) < 0 or max(xs) >= SENSOR_W:
        raise Bad("x outside [0,1280)")
    if min(ys) < 0 or max(ys) >= SENSOR_H:
        raise Bad("y outside [0,720)")
    if not ps <= {b"0", b"1"}:
        raise Bad(f"polarity outside {{0,1}}: {sorted(ps)[:5]}")
    if ts[0] < prev_t:
        raise Bad("timestamp decreases across block boundary")
    if not all(map(operator.le, ts, ts[1:])):
        raise Bad("timestamp decreases inside block")
    if ts[-1] >= U32_LIMIT:
        raise Bad("timestamp >= 2^32")
    return array.array("I", ts)


def iter_t_blocks(raw_iter):
    """Yield array('I') blocks of t from raw CSV bytes (strict validation)."""
    carry = b""
    prev = 0
    first = True
    for data in raw_iter:
        buf = carry + data
        cut = buf.rfind(b"\n")
        if cut < 0:
            carry = buf
            continue
        block, carry = buf[:cut + 1], buf[cut + 1:]
        if first and not block[:1].isdigit():
            raise Bad("first row is not numeric (header row?)")
        first = False
        arr = parse_block(block, prev)
        prev = arr[-1]
        yield arr
    if carry:
        # last row without a trailing newline
        arr = parse_block(carry + b"\n", prev)
        yield arr
    if first and not carry:
        raise Bad("empty CSV")


def le_bytes(arr: array.array) -> bytes:
    if arr.itemsize != 4:
        raise Bad("array('I') itemsize is not 4 on this platform")
    if sys.byteorder != "little":
        arr = array.array("I", arr)
        arr.byteswap()
    return arr.tobytes()


def summarize_member(path: Path, row: dict, sink=None) -> dict:
    """Parse one member; optionally stream LE uint32 bytes to sink."""
    h = hashlib.sha256()
    n = 0
    zero = 0
    max_delta = 0
    t_first = None
    t_last = None
    for arr in iter_t_blocks(iter_inflated(path, row)):
        b = le_bytes(arr)
        h.update(b)
        if sink is not None:
            sink.write(b)
        if t_first is None:
            t_first = arr[0]
        else:
            d0 = arr[0] - t_last
            zero += d0 == 0
            max_delta = max(max_delta, d0)
        if len(arr) > 1:
            deltas = list(map(operator.sub, arr[1:], arr[:-1]))
            zero += deltas.count(0)
            max_delta = max(max_delta, max(deltas))
        t_last = arr[-1]
        n += len(arr)
    if n < MIN_ROWS:
        raise Bad(f"only {n} events")
    distinct = n - zero
    if distinct < MIN_DISTINCT or t_last <= t_first:
        raise Bad("degenerate timestamp column")
    return {"value_count": n, "t_min": t_first, "t_max": t_last, "distinct_values": distinct,
            "zero_delta_count": zero, "max_delta_us": max_delta, "sha256": h.hexdigest()}


# ---------------------------------------------------------------- selection

def read_selection(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if lines[0].split("\t") != SEL_COLUMNS:
        raise Bad("selection.tsv header changed")
    rows = []
    for ln in lines[1:]:
        vals = ln.split("\t")
        r = dict(zip(SEL_COLUMNS, vals))
        for k in INT_COLUMNS:
            r[k] = int(r[k])
        rows.append(r)
    return rows


def find_row(rows: list[dict], seq: int) -> dict:
    for r in rows:
        if r["seq"] == seq:
            return r
    raise Bad(f"no selection row seq={seq}")


def member_path(downloads: Path, r: dict) -> Path:
    return downloads / "members" / f"{r['seq']:02d}_{r['sample_id']}.zmember"


def cd_path(downloads: Path, r: dict) -> Path:
    return downloads / "cd" / f"{r['file_id']}.bin"


def zip_files_from_json(meta: dict) -> dict[int, dict]:
    out = {}
    for f in meta["files"]:
        df = f["dataFile"]
        out[df["id"]] = {"dir": f.get("directoryLabel", ""), "filename": df["filename"],
                         "filesize": df["filesize"], "md5": df.get("md5"),
                         "restricted": f.get("restricted")}
    return out


def cmd_discover(a) -> int:
    meta = json.loads(Path(a.dataset_json).read_text())["data"]
    files = zip_files_from_json(meta)
    picked = []
    for fid, f in files.items():
        if f["dir"] == CONDITION_DIR and f["filename"].endswith(".zip"):
            picked.append((int(f["filename"][:-4]), fid, f))
    picked.sort()
    rows = []
    for seq, (rec, fid, f) in enumerate(picked, 1):
        tail = Path(a.tails_dir, f"{fid}.bin").read_bytes()
        size = f["filesize"]
        base = size - len(tail)
        e = tail.rfind(b"PK\x05\x06")
        cd_off = struct.unpack("<I", tail[e + 16:e + 20])[0]
        blob = tail[cd_off - base:]
        entries = parse_central_directory(blob, cd_off, size)
        sel = csv_selection_fields(entries, rec, cd_off)
        rows.append({"seq": seq, "sample_id": f"10x_low_{rec:02d}", "condition": CONDITION_DIR,
                     "recording": rec, "file_id": fid, "zip_size": size, "zip_md5": f["md5"],
                     "cd_offset": cd_off, "cd_bytes": len(blob),
                     "cd_sha256": hashlib.sha256(blob).hexdigest(), **sel})
    with open(a.out, "w") as fh:
        fh.write("\t".join(SEL_COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in SEL_COLUMNS) + "\n")
    print(f"wrote {len(rows)} rows; member bytes {sum(r['range_bytes'] for r in rows)}; "
          f"cd bytes {sum(r['cd_bytes'] for r in rows)}; csv bytes {sum(r['uncomp_size'] for r in rows)}")
    return 0


def cmd_check_meta(a) -> int:
    rows = read_selection(Path(a.selection))
    meta = json.loads(Path(a.dataset_json).read_text())["data"]
    lic = meta.get("license") or {}
    if lic.get("name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("uri", ""):
        raise Bad(f"license changed: {lic}")
    if (meta.get("versionNumber"), meta.get("versionMinorNumber"), meta.get("versionState")) != (2, 0, "RELEASED"):
        raise Bad("dataset version is not 2.0 RELEASED")
    files = zip_files_from_json(meta)
    for r in rows:
        f = files.get(r["file_id"])
        if f is None:
            raise Bad(f"file id {r['file_id']} missing from dataset record")
        want = (CONDITION_DIR, f"{r['recording']}.zip", r["zip_size"], r["zip_md5"], False)
        got = (f["dir"], f["filename"], f["filesize"], f["md5"], f["restricted"])
        if got != want:
            raise Bad(f"file pin changed for {r['file_id']}: {got} != {want}")
    n_cond = sum(1 for f in files.values() if f["dir"] == CONDITION_DIR and f["filename"].endswith(".zip"))
    if n_cond != len(rows):
        raise Bad(f"{CONDITION_DIR} now has {n_cond} zips, selection has {len(rows)}")
    print(f"check-meta ok: CC BY 4.0, v2.0 RELEASED, {len(rows)} pinned zips")
    return 0


def cmd_check_cd(a) -> int:
    rows = read_selection(Path(a.selection))
    downloads = Path(a.downloads)
    for r in rows:
        blob = cd_path(downloads, r).read_bytes()
        if hashlib.sha256(blob).hexdigest() != r["cd_sha256"]:
            raise Bad(f"cd sha256 mismatch for {r['file_id']}")
        entries = parse_central_directory(blob, r["cd_offset"], r["zip_size"])
        sel = csv_selection_fields(entries, r["recording"], r["cd_offset"])
        for k, v in sel.items():
            if r[k] != v:
                raise Bad(f"{r['sample_id']}: {k} {v} != pinned {r[k]}")
    print(f"check-cd ok: {len(rows)} central directories re-derive selection.tsv")
    return 0


def cmd_check_member(a) -> int:
    rows = read_selection(Path(a.selection))
    r = find_row(rows, a.seq)
    s = summarize_member(Path(a.path), r)
    print(f"check-member ok {r['sample_id']}: events={s['value_count']} t={s['t_min']}..{s['t_max']} "
          f"distinct={s['distinct_values']} max_delta={s['max_delta_us']}")
    return 0


def index_row(r: dict, s: dict, rel: str) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
        "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": 4 * s["value_count"],
        "value_count": s["value_count"], "min": s["t_min"], "max": s["t_max"],
        "distinct_values": s["distinct_values"], "zero_delta_count": s["zero_delta_count"],
        "max_delta_us": s["max_delta_us"], "sha256": s["sha256"],
        "condition": r["condition"], "recording": r["recording"], "file_id": r["file_id"],
        "source_member": r["member"], "source_crc32": r["crc32"],
    }


def cmd_build(a) -> int:
    rows = read_selection(Path(a.selection))
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    idx = []
    for r in rows:
        target = out_dir / f"{r['sample_id']}.bin"
        tmp = target.with_suffix(".bin.tmp")
        with tmp.open("wb") as sink:
            s = summarize_member(member_path(downloads, r), r, sink)
        tmp.rename(target)
        if target.stat().st_size != 4 * s["value_count"]:
            raise Bad("written size mismatch")
        idx.append(index_row(r, s, str(target.relative_to(data_root))))
        print(f"built {r['sample_id']}: events={s['value_count']} t_max={s['t_max']} "
              f"distinct={s['distinct_values']}", flush=True)
    write_index_and_stats(idx, Path(a.index), Path(a.stats))
    print(f"build ok: samples={len(idx)} values={sum(x['value_count'] for x in idx)} "
          f"bytes={sum(x['sample_size_bytes'] for x in idx)}")
    return 0


def stats_doc(idx: list[dict]) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(idx),
        "total_values": sum(x["value_count"] for x in idx),
        "total_size_bytes": sum(x["sample_size_bytes"] for x in idx),
        "min_value_count": min(x["value_count"] for x in idx),
        "max_value_count": max(x["value_count"] for x in idx),
        "max_t_us": max(x["max"] for x in idx),
    }


def write_index_and_stats(idx, index_path: Path, stats_path: Path) -> None:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w") as fh:
        for x in idx:
            fh.write(json.dumps(x, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats_doc(idx), indent=2, sort_keys=True) + "\n")


# ---------------------------------------------------------------- verify

def slow_t_values(raw_iter):
    """Independent row-by-row re-parse (different code path from parse_block)."""
    carry = b""
    prev = -1
    for data in raw_iter:
        lines = (carry + data).split(b"\n")
        carry = lines.pop()
        out = array.array("I")
        for ln in lines:
            x, y, p, t = ln.split(b",")
            if not (x.isdigit() and y.isdigit() and t.isdigit() and p in (b"0", b"1")):
                raise Bad(f"bad row {ln[:40]!r}")
            if int(x) >= SENSOR_W or int(y) >= SENSOR_H:
                raise Bad("pixel out of range")
            tv = int(t)
            if tv < prev or tv >= U32_LIMIT:
                raise Bad("non-monotone or out-of-range t")
            prev = tv
            out.append(tv)
        yield out
    if carry:
        yield from slow_t_values([carry + b"\n"])


def cmd_verify(a) -> int:
    import tomllib
    rows = read_selection(Path(a.selection))
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    out_dir = Path(a.samples_dir) / SERIES_ID
    expected_files = {f"{r['sample_id']}.bin" for r in rows}
    present = {p.name for p in out_dir.iterdir()}
    if present != expected_files:
        raise Bad(f"sample directory mismatch: extra={present - expected_files} missing={expected_files - present}")
    idx_rows = [json.loads(ln) for ln in Path(a.index).read_text().splitlines()]
    if len(idx_rows) != len(rows):
        raise Bad("index row count mismatch")
    seen_hashes = set()
    rebuilt = []
    for r, ix in zip(rows, idx_rows):
        sample = out_dir / f"{r['sample_id']}.bin"
        stored = array.array("I")
        with sample.open("rb") as fh:
            stored.frombytes(fh.read())
        if sys.byteorder != "little":
            stored.byteswap()
        # independent re-derivation from the member
        pos = 0
        for blk in slow_t_values(iter_inflated(member_path(downloads, r), r)):
            if stored[pos:pos + len(blk)] != blk:
                raise Bad(f"{r['sample_id']}: sample differs from source near value {pos}")
            pos += len(blk)
        if pos != len(stored):
            raise Bad(f"{r['sample_id']}: sample has {len(stored)} values, source {pos}")
        # checks on the stored words alone
        if not all(map(operator.le, stored, stored[1:])):
            raise Bad(f"{r['sample_id']}: stored timestamps decrease")
        deltas = list(map(operator.sub, stored[1:], stored[:-1]))
        zero = deltas.count(0)
        s = {"value_count": len(stored), "t_min": min(stored), "t_max": max(stored),
             "distinct_values": len(stored) - zero, "zero_delta_count": zero,
             "max_delta_us": max(deltas), "sha256": hashlib.sha256(sample.read_bytes()).hexdigest()}
        if s["value_count"] < MIN_ROWS or s["distinct_values"] < MIN_DISTINCT or s["t_max"] <= s["t_min"]:
            raise Bad(f"{r['sample_id']}: degenerate sample")
        if s["sha256"] in seen_hashes:
            raise Bad(f"{r['sample_id']}: duplicate sample")
        seen_hashes.add(s["sha256"])
        want = index_row(r, s, str(sample.relative_to(data_root)))
        if want != ix:
            raise Bad(f"{r['sample_id']}: index row differs: {ix} vs {want}")
        rebuilt.append(want)
        print(f"verified {r['sample_id']}: events={s['value_count']} t={s['t_min']}..{s['t_max']}", flush=True)
    st = json.loads(Path(a.stats).read_text())
    if st != stats_doc(rebuilt):
        raise Bad("ingest_stats.json differs from re-derived summary")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [x for x in man["series"] if x["id"] == SERIES_ID]
    if len(ser) != 1:
        raise Bad("manifest series missing")
    if ser[0]["sample_count"] != len(rebuilt) or ser[0]["total_size_bytes"] != st["total_size_bytes"]:
        raise Bad(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
                  f"!= realized {len(rebuilt)}/{st['total_size_bytes']}")
    if st["total_size_bytes"] > 1_000_000_000:
        raise Bad("primary output exceeds 1 GB")
    print(f"verify ok: samples={len(rebuilt)} values={st['total_values']} bytes={st['total_size_bytes']}")
    return 0


# ---------------------------------------------------------------- selftest

def _synthetic_zip(rec: int, csv_text: bytes) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{rec}.avi", b"\x00" * 5000)
        z.writestr(f"{rec}.csv", csv_text)
        z.writestr(f"{rec}.event_label.txt", b"1,0,10,1,1,2,2,1,5\n")
    return bio.getvalue()


def _selftest_case(rec: int, csv_text: bytes, tmp: Path) -> dict:
    z = _synthetic_zip(rec, csv_text)
    e = z.rfind(b"PK\x05\x06")
    cd_off = struct.unpack("<I", z[e + 16:e + 20])[0]
    entries = parse_central_directory(z[cd_off:], cd_off, len(z))
    sel = csv_selection_fields(entries, rec, cd_off)
    row = {"seq": 1, "sample_id": "t", **sel}
    p = tmp / f"m{rec}.zmember"
    p.write_bytes(z[sel["csv_lho"]:sel["csv_lho"] + sel["range_bytes"]])
    return row, p


def cmd_selftest(_a) -> int:
    import random
    import tempfile
    rng = random.Random(7)
    t = 0
    rows = []
    ts = []
    for _ in range(150_000):
        t += int(rng.expovariate(1 / 20.0))
        ts.append(t)
        rows.append(f"{rng.randrange(SENSOR_W)},{rng.randrange(SENSOR_H)},{rng.randrange(2)},{t}\n")
    good = "".join(rows).encode()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        row, p = _selftest_case(3, good, tmp)
        sink = io.BytesIO()
        s = summarize_member(p, row, sink)
        assert s["value_count"] == len(ts), s
        assert sink.getvalue() == struct.pack(f"<{len(ts)}I", *ts)
        assert s["t_max"] == ts[-1] and s["t_min"] == ts[0]
        # independent slow parser agrees
        slow = array.array("I")
        for blk in slow_t_values(iter_inflated(p, row)):
            slow.extend(blk)
        assert list(slow) == ts
        # no trailing newline is accepted identically
        row2, p2 = _selftest_case(4, good[:-1], tmp)
        assert summarize_member(p2, row2)["sha256"] == s["sha256"]
        # negative cases
        bad_cases = {
            "header": b"x,y,p,t\n" + good,
            "decrease": good + b"5,5,0,1\n",
            "fields": good + b"5,5,0\n",
            "polarity": good + f"5,5,2,{ts[-1]}\n".encode(),
            "xrange": good + f"1280,5,0,{ts[-1]}\n".encode(),
            "wrap": good + f"5,5,0,{U32_LIMIT}\n".encode(),
            "cr": good.replace(b"\n", b"\r\n", 3),
            "neg": good + f"5,5,0,-{ts[-1]}\n".encode(),
            "empty_row": good + b"\n",
        }
        for i, (label, text) in enumerate(bad_cases.items()):
            rb, pb = _selftest_case(10 + i, text, tmp)
            try:
                summarize_member(pb, rb)
            except Bad:
                pass
            else:
                raise AssertionError(f"selftest: {label} was not rejected")
            try:
                for _ in slow_t_values(iter_inflated(pb, rb)):
                    pass
            except (Bad, ValueError):
                pass
            else:
                raise AssertionError(f"selftest slow: {label} was not rejected")
        # corrupted member bytes -> CRC/inflate failure
        raw = bytearray(p.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        p.write_bytes(bytes(raw))
        try:
            summarize_member(p, row)
        except (Bad, zlib.error):
            pass
        else:
            raise AssertionError("selftest: corrupted member accepted")
        # truncated member -> length check
        p.write_bytes(bytes(raw[:-10]))
        try:
            summarize_member(p, row)
        except Bad:
            pass
        else:
            raise AssertionError("selftest: truncated member accepted")
        # wrong local name
        row_bad = dict(row2, member="9.csv")
        try:
            summarize_member(p2, row_bad)
        except Bad:
            pass
        else:
            raise AssertionError("selftest: wrong member name accepted")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover")
    s.add_argument("--dataset-json", required=True)
    s.add_argument("--tails-dir", required=True)
    s.add_argument("--out", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("check-meta")
    s.add_argument("--selection", required=True)
    s.add_argument("--dataset-json", required=True)
    s = sub.add_parser("check-cd")
    s.add_argument("--selection", required=True)
    s.add_argument("--downloads", required=True)
    s = sub.add_parser("check-member")
    s.add_argument("--selection", required=True)
    s.add_argument("--seq", type=int, required=True)
    s.add_argument("--path", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--selection", required=True)
        s.add_argument("--downloads", required=True)
        s.add_argument("--samples-dir", required=True)
        s.add_argument("--index", required=True)
        s.add_argument("--stats", required=True)
        s.add_argument("--data-root", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
    a = ap.parse_args()
    fn = {"discover": cmd_discover, "selftest": cmd_selftest, "check-meta": cmd_check_meta,
          "check-cd": cmd_check_cd, "check-member": cmd_check_member, "build": cmd_build,
          "verify": cmd_verify}[a.cmd]
    try:
        return fn(a)
    except Bad as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
