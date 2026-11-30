#!/usr/bin/env python3
"""Reader, download checks and builder for the LCLS silver-nanoparticle
correlated X-ray scattering q111 files (Harvard Dataverse doi:10.7910/DVN/23244).

Pure standard library. Supported HDF5 subset (anything else raises H5Error):
superblock v0 with 8-byte offsets/lengths and base address 0, end-of-file
address equal to the file size; the root group is an old-style symbol-table
group with exactly one link, "data"; that object has a version-1 object header
(continuations followed, shared messages rejected) with a simple dataspace of
rank 2 (N, 4320), an IEEE little-endian binary64 datatype, a version-3
contiguous layout and no filter pipeline.

Commands:
  selftest
  check-metadata <version.json> <sources.tsv>
  check-file <file.hdf5> <expected_rows>
  build --data-dir DIR --sources sources.tsv
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "dataverse_lcls_silver_cxs_q111_ring_intensity_f64"
SERIES_ID = "lcls_cxs_silver_q111_ring_intensity_f64"
NUM_PHI = 4320
ROW_BYTES = NUM_PHI * 8
SENTINEL = -1.0
SENTINEL_BITS = struct.pack("<d", SENTINEL)
SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF
EXPECTED_VERSION = (2, 0)
EXPECTED_FILES = 12  # 11 HDF5 + README

# Shot policy (verify.py re-implements it independently):
#   drop  - any NaN/Inf, fewer than MIN_VALID non-sentinel values, or all
#           non-sentinel values identical (dead / blank shot)
#   flag  - kept, but annotated: mostly_masked (sentinel share > 0.5),
#           other_negative (a negative value that is not exactly -1.0)
MIN_VALID = NUM_PHI // 10
MOSTLY_MASKED_SHARE = 0.5


class H5Error(ValueError):
    pass


def _r(buf: bytes, addr: int, n: int) -> bytes:
    if addr < 0 or n < 0 or addr + n > len(buf):
        raise H5Error(f"read [{addr},{addr + n}) outside file of {len(buf)} bytes")
    return buf[addr:addr + n]


def _object_header(buf: bytes, addr: int) -> list[tuple[int, bytes]]:
    version, _res, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", _r(buf, addr, 16))
    if version != 1:
        raise H5Error(f"object header at {addr}: version {version} != 1")
    blocks = [(addr + 16, hsize)]
    seen = set()
    out: list[tuple[int, bytes]] = []
    while blocks and len(out) < nmsgs:
        start, size = blocks.pop(0)
        if (start, size) in seen:
            raise H5Error("continuation loop")
        seen.add((start, size))
        block = _r(buf, start, size)
        pos = 0
        while pos + 8 <= size and len(out) < nmsgs:
            mtype, msize, mflags = struct.unpack_from("<HHB", block, pos)
            body = block[pos + 8:pos + 8 + msize]
            if len(body) != msize:
                raise H5Error(f"truncated message {mtype:#x}")
            if mflags & 0x02:
                raise H5Error(f"shared message {mtype:#x} unsupported")
            out.append((mtype, body))
            if mtype == 0x0010:
                blocks.append(struct.unpack_from("<QQ", body, 0))
            pos += 8 + msize
    if len(out) != nmsgs:
        raise H5Error(f"object header at {addr}: {len(out)} of {nmsgs} messages")
    return out


def _root_links(buf: bytes, root_oh: int) -> dict[str, int]:
    msgs = _object_header(buf, root_oh)
    if any(t in (0x0002, 0x0006) for t, _ in msgs):
        raise H5Error("new-style root group unsupported")
    stabs = [b for t, b in msgs if t == 0x0011]
    if len(stabs) != 1:
        raise H5Error("root is not an old-style symbol-table group")
    btree, heap = struct.unpack_from("<QQ", stabs[0], 0)
    hh = _r(buf, heap, 32)
    if hh[:4] != b"HEAP" or hh[4] != 0:
        raise H5Error("bad local heap")
    hsize, _free, haddr = struct.unpack_from("<QQQ", hh, 8)
    hdata = _r(buf, haddr, hsize)
    links: dict[str, int] = {}

    def walk(node: int, depth: int) -> None:
        if depth > 8:
            raise H5Error("B-tree too deep")
        head = _r(buf, node, 24)
        if head[:4] != b"TREE":
            raise H5Error("missing TREE signature")
        ntype, level, used = struct.unpack_from("<BBH", head, 4)
        if ntype != 0:
            raise H5Error("group B-tree node type != 0")
        body = _r(buf, node + 24, (2 * used + 1) * 8)
        for i in range(used):
            (child,) = struct.unpack_from("<Q", body, 8 + 16 * i)
            if level:
                walk(child, depth + 1)
                continue
            sn = _r(buf, child, 8)
            if sn[:4] != b"SNOD" or sn[4] != 1:
                raise H5Error("missing SNOD v1")
            (nsym,) = struct.unpack_from("<H", sn, 6)
            table = _r(buf, child + 8, 40 * nsym)
            for k in range(nsym):
                noff, oh, ctype, _ = struct.unpack_from("<QQII", table, 40 * k)
                if ctype == 2:
                    raise H5Error("soft link unsupported")
                end = hdata.find(b"\x00", noff)
                if end < 0:
                    raise H5Error("unterminated name")
                name = hdata[noff:end].decode("ascii")
                if name in links:
                    raise H5Error(f"duplicate link {name}")
                links[name] = oh

    walk(btree, 0)
    return links


def _check_float64_le(body: bytes) -> None:
    dclass, version = body[0] & 0x0F, body[0] >> 4
    if dclass != 1 or version not in (1, 2, 3):
        raise H5Error(f"datatype class {dclass} version {version} is not floating point")
    b0, b1 = body[1], body[2]
    if b0 & 0x41:
        raise H5Error("floating-point datatype is not little-endian")
    if b0 & 0x0E or (b0 >> 4) & 0x03 != 2 or b1 != 63:
        raise H5Error("floating-point padding/normalization/sign layout is not IEEE")
    (size,) = struct.unpack_from("<I", body, 4)
    props = struct.unpack_from("<HHBBBBI", body, 8)
    if size != 8 or props != (0, 64, 52, 11, 0, 52, 1023):
        raise H5Error(f"datatype size {size} props {props} is not IEEE binary64")


def parse_q111(buf: bytes) -> dict:
    """Return {'rows', 'cols', 'address', 'size'} for /data, validating the subset."""
    head = _r(buf, 0, 96)
    if head[:8] != SIGNATURE:
        raise H5Error("missing HDF5 signature")
    sbv, fsv, rootv, _r0, shv, osz, lsz = struct.unpack_from("<7B", head, 8)
    if (sbv, fsv, rootv, shv, osz, lsz) != (0, 0, 0, 0, 8, 8):
        raise H5Error(f"unsupported superblock {(sbv, fsv, rootv, shv, osz, lsz)}")
    base, _free, eof, _drv = struct.unpack_from("<4Q", head, 24)
    if base != 0 or eof != len(buf):
        raise H5Error(f"base {base} / eof {eof} vs file size {len(buf)}")
    root_oh = struct.unpack_from("<QQII", head, 56)[1]
    links = _root_links(buf, root_oh)
    if list(links) != ["data"]:
        raise H5Error(f"root links {sorted(links)} != ['data']")
    shape = layout = None
    dtype_ok = False
    for mtype, body in _object_header(buf, links["data"]):
        if mtype == 0x0001:
            version, rank, flags = body[0], body[1], body[2]
            if version == 1:
                pos = 8
            elif version == 2:
                if body[3] != 1:
                    raise H5Error("dataspace is not simple")
                pos = 4
            else:
                raise H5Error(f"dataspace version {version}")
            if flags & 0x02:
                raise H5Error("dataspace permutation unsupported")
            shape = struct.unpack_from(f"<{rank}Q", body, pos)
        elif mtype == 0x0003:
            _check_float64_le(body)
            dtype_ok = True
        elif mtype == 0x0008:
            if body[0] != 3 or body[1] != 1:
                raise H5Error(f"layout version {body[0]} class {body[1]} is not v3 contiguous")
            layout = struct.unpack_from("<QQ", body, 2)
        elif mtype == 0x000B:
            raise H5Error("filter pipeline present")
        elif mtype in (0x0000, 0x0004, 0x0005, 0x000C, 0x000E, 0x0010, 0x0012):
            pass
        else:
            raise H5Error(f"unexpected message {mtype:#x} in /data")
    if shape is None or layout is None or not dtype_ok:
        raise H5Error("/data lacks dataspace, datatype or layout")
    if len(shape) != 2 or shape[1] != NUM_PHI:
        raise H5Error(f"/data shape {shape} is not (N, {NUM_PHI})")
    address, size = layout
    if address == UNDEF or size != shape[0] * ROW_BYTES or address + size > len(buf):
        raise H5Error(f"layout address {address} size {size} inconsistent with shape {shape}")
    return {"rows": shape[0], "cols": shape[1], "address": address, "size": size}


def classify(row: bytes) -> dict:
    """Shot statistics and keep/drop decision for one stored row."""
    values = struct.unpack(f"<{NUM_PHI}d", row)
    sentinel = 0
    nonfinite = 0
    other_negative = 0
    vmin = math.inf
    vmax = -math.inf
    for v in values:
        if v == SENTINEL:
            sentinel += 1
            continue
        if not math.isfinite(v):
            nonfinite += 1
            continue
        if v < 0:
            other_negative += 1
        if v < vmin:
            vmin = v
        if v > vmax:
            vmax = v
    valid = NUM_PHI - sentinel - nonfinite
    # Sentinel must be bit-exact -1.0 (no -0.99999 etc.); -1.0 has a unique encoding.
    reasons = []
    if nonfinite:
        reasons.append("nonfinite")
    if valid < MIN_VALID:
        reasons.append("too_few_valid")
    elif vmax == vmin:
        reasons.append("constant_valid")
    flags = []
    if sentinel / NUM_PHI > MOSTLY_MASKED_SHARE:
        flags.append("mostly_masked")
    if other_negative:
        flags.append("other_negative")
    return {
        "sentinel_count": sentinel,
        "nonfinite_count": nonfinite,
        "other_negative_count": other_negative,
        "valid_count": valid,
        "valid_min": vmin if valid else None,
        "valid_max": vmax if valid else None,
        "min": min(values) if not nonfinite else None,
        "max": max(values) if not nonfinite else None,
        "drop_reasons": reasons,
        "flags": flags,
    }


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for r in rows:
        for k in ("shot_start", "shot_end", "rows", "file_id", "size_bytes"):
            r[k] = int(r[k])
    expected = 0
    for r in rows:
        if r["shot_start"] != expected or r["rows"] != r["shot_end"] - r["shot_start"] + 1:
            raise SystemExit(f"sources.tsv not contiguous at {r['filename']}")
        expected = r["shot_end"] + 1
    return rows


def cmd_check_metadata(meta_path: Path, sources_path: Path) -> None:
    doc = json.loads(meta_path.read_text(encoding="utf-8"))
    if doc.get("status") != "OK":
        raise SystemExit("metadata status != OK")
    d = doc["data"]
    if (d.get("versionNumber"), d.get("versionMinorNumber")) != EXPECTED_VERSION or d.get("versionState") != "RELEASED":
        raise SystemExit(f"unexpected version {d.get('versionNumber')}.{d.get('versionMinorNumber')} {d.get('versionState')}")
    lic = d.get("license") or {}
    if lic.get("name") != "CC0 1.0" or lic.get("rightsIdentifier") != "CC0-1.0":
        raise SystemExit(f"license is not CC0 1.0: {lic}")
    if d.get("termsOfUse"):
        raise SystemExit("custom termsOfUse present; re-review rights")
    files = {f["dataFile"]["id"]: f for f in d["files"]}
    if len(files) != EXPECTED_FILES:
        raise SystemExit(f"expected {EXPECTED_FILES} files, metadata lists {len(files)}")
    for r in read_sources(sources_path):
        f = files.get(r["file_id"])
        if f is None:
            raise SystemExit(f"file id {r['file_id']} missing from metadata")
        df = f["dataFile"]
        if (df["filename"], df["filesize"], df["md5"]) != (r["filename"], r["size_bytes"], r["md5"]):
            raise SystemExit(f"metadata mismatch for {r['file_id']}: {df['filename']} {df['filesize']} {df['md5']}")
        if f.get("restricted"):
            raise SystemExit(f"file {r['file_id']} is restricted")
    print(f"metadata_ok version=2.0 license=CC0-1.0 files={len(files)}")


def cmd_check_file(path: Path, expected_rows: int) -> None:
    buf = path.read_bytes()
    info = parse_q111(buf)
    if info["rows"] != expected_rows:
        raise SystemExit(f"{path.name}: rows {info['rows']} != expected {expected_rows}")
    # Semantic sanity: the first shot must look like q111 ring data.
    stats = classify(buf[info["address"]:info["address"] + ROW_BYTES])
    if stats["drop_reasons"] or stats["valid_min"] <= 0:
        raise SystemExit(f"{path.name}: first shot is not plausible ring intensity: {stats}")
    print(f"hdf5_ok {path.name} rows={info['rows']} address={info['address']} size={info['size']}")


def cmd_build(data_root: Path, sources_path: Path) -> None:
    sources = read_sources(sources_path)
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    dropped = []
    flagged = []
    sentinel_hist: dict[int, int] = {}
    total_bytes = 0
    for src in sources:
        path = dl / src["filename"]
        if not path.is_file() or path.stat().st_size != src["size_bytes"]:
            raise SystemExit(f"missing or wrong-size local file {path}")
        buf = path.read_bytes()
        if hashlib.md5(buf).hexdigest() != src["md5"]:
            raise SystemExit(f"MD5 mismatch {path}")
        info = parse_q111(buf)
        if info["rows"] != src["rows"]:
            raise SystemExit(f"{src['filename']}: rows {info['rows']} != {src['rows']}")
        for row in range(info["rows"]):
            shot = src["shot_start"] + row
            off = info["address"] + row * ROW_BYTES
            raw = buf[off:off + ROW_BYTES]
            st = classify(raw)
            sentinel_hist[st["sentinel_count"]] = sentinel_hist.get(st["sentinel_count"], 0) + 1
            if st["drop_reasons"]:
                dropped.append({"shot": shot, "file": src["filename"], "row": row, "reasons": st["drop_reasons"]})
                continue
            if st["flags"]:
                flagged.append({"shot": shot, "flags": st["flags"], "sentinel_count": st["sentinel_count"]})
            name = f"shot_{shot:05d}.f64"
            (out_dir / name).write_bytes(raw)
            total_bytes += len(raw)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": NUM_PHI,
                "shape": [NUM_PHI],
                "shot": shot,
                "source_file": src["filename"],
                "source_file_id": src["file_id"],
                "source_row": row,
                "sentinel_value": SENTINEL,
                "sentinel_count": st["sentinel_count"],
                "other_negative_count": st["other_negative_count"],
                "min": st["min"],
                "max": st["max"],
                "valid_min": st["valid_min"],
                "valid_max": st["valid_max"],
                "flags": st["flags"],
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        print(f"file_done {src['filename']} rows={info['rows']} address={info['address']} kept_total={len(index_rows)} dropped_total={len(dropped)}", flush=True)
    if not index_rows:
        raise SystemExit("no samples emitted")
    tmp = idx_dir / "samples.jsonl.part"
    with tmp.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    shares = sorted(r["sentinel_count"] / NUM_PHI for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "shots_total": sum(s["rows"] for s in sources),
        "samples_kept": len(index_rows),
        "samples_dropped": len(dropped),
        "dropped": dropped,
        "flagged_count": len(flagged),
        "flagged": flagged[:200],
        "total_size_bytes": total_bytes,
        "sentinel_share_min": shares[0],
        "sentinel_share_median": shares[len(shares) // 2],
        "sentinel_share_max": shares[-1],
        "sentinel_count_histogram": {str(k): v for k, v in sorted(sentinel_hist.items())},
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "valid_min": min(r["valid_min"] for r in index_rows),
        "valid_max": max(r["valid_max"] for r in index_rows),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("flagged", "dropped")}))
    print(f"build_ok samples={len(index_rows)} dropped={len(dropped)} flagged={len(flagged)} bytes={total_bytes}")


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import synth_h5

    rows = 5
    vals = []
    for r in range(rows):
        for c in range(NUM_PHI):
            vals.append(SENTINEL if c % 9 == 0 else 40000.0 + r * 13.37 + math.sin(c / 50.0) * 1000.0 + c * 1e-3)
    # row 3: dead shot (all valid values equal) -> dropped; row 4: mostly masked -> flagged
    for c in range(NUM_PHI):
        if vals[3 * NUM_PHI + c] != SENTINEL:
            vals[3 * NUM_PHI + c] = 0.0
        if c % 4:
            vals[4 * NUM_PHI + c] = SENTINEL
    payload = struct.pack(f"<{rows * NUM_PHI}d", *vals)
    for gap in (0, 24):
        buf = synth_h5.make_file(rows, NUM_PHI, payload, data_gap=gap)
        info = parse_q111(buf)
        assert info["rows"] == rows and info["cols"] == NUM_PHI, info
        got = buf[info["address"]:info["address"] + info["size"]]
        assert got == payload, "payload bytes differ"
    assert classify(payload[:ROW_BYTES])["drop_reasons"] == []
    assert classify(payload[:ROW_BYTES])["sentinel_count"] == 480
    assert classify(payload[3 * ROW_BYTES:4 * ROW_BYTES])["drop_reasons"] == ["constant_valid"]
    st4 = classify(payload[4 * ROW_BYTES:5 * ROW_BYTES])
    assert st4["flags"] == ["mostly_masked"] and not st4["drop_reasons"], st4
    nan_row = bytearray(payload[:ROW_BYTES])
    nan_row[8:16] = struct.pack("<d", float("nan"))
    assert "nonfinite" in classify(bytes(nan_row))["drop_reasons"]
    for kwargs, label in (({"extra_link": True}, "extra link"), ({"chunked": True}, "chunked"),
                          ({"big_endian": True}, "big endian")):
        try:
            parse_q111(synth_h5.make_file(rows, NUM_PHI, payload, **kwargs))
        except H5Error:
            continue
        raise AssertionError(f"{label} file was accepted")
    try:
        parse_q111(synth_h5.make_file(rows, NUM_PHI, payload)[:-8])
    except H5Error:
        pass
    else:
        raise AssertionError("truncated file was accepted")
    print("selftest_ok cxs_h5")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    m = sub.add_parser("check-metadata")
    m.add_argument("meta")
    m.add_argument("sources")
    f = sub.add_parser("check-file")
    f.add_argument("path")
    f.add_argument("rows", type=int)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-metadata":
        cmd_check_metadata(Path(a.meta), Path(a.sources))
    elif a.cmd == "check-file":
        cmd_check_file(Path(a.path), a.rows)
    else:
        cmd_build(Path(a.data_dir), Path(a.sources))


if __name__ == "__main__":
    main()
