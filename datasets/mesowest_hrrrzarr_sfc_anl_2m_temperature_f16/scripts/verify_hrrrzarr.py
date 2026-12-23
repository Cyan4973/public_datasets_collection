#!/usr/bin/env python3
"""Independent verifier for mesowest_hrrrzarr_sfc_anl_2m_temperature_f16.

Does not import scripts/hrrrzarr.py. For every plan row it re-checks the local
listing digest, the .zarray, every chunk object's size and MD5, decodes the
chunks with its own Blosc1/LZ4 implementation (preallocated output buffer,
per-block byte-plane interleave written straight into the tile), places the
tiles into a preallocated 1059 x 1799 field, and requires byte equality with
the built sample. Then it checks the index rows, manifest totals, scope, value
domain and non-degeneracy.

usage: verify_hrrrzarr.py DATA_ROOT DATASET_ID MANIFEST PLAN
"""
import hashlib
import json
import os
import struct
import sys
import tomllib

ROWS, COLS, TILE = 1059, 1799, 150
TILE_ROWS = -(-ROWS // TILE)
TILE_COLS = -(-COLS // TILE)
FIELD_BYTES = ROWS * COLS * 2
LEVELS = {"tmp_2m_anl_f16": "2m_above_ground/TMP", "spfh_2m_anl_f16": "2m_above_ground/SPFH"}
DOMAIN = {"tmp_2m_anl_f16": (180.0, 340.0), "spfh_2m_anl_f16": (0.0, 0.05)}
MIN_DISTINCT = {"tmp_2m_anl_f16": 100, "spfh_2m_anl_f16": 300}
WINTER = {f"{y}{md}" for y in range(2016, 2025) for md in ("1201", "1215", "0101", "0115", "0201", "0215")
          if "20161201" <= f"{y}{md}" <= "20240215"}
ZARRAY = ('{"chunks":[150,150],"compressor":{"blocksize":0,"clevel":9,"cname":"lz4","id":"blosc",'
          '"shuffle":1},"dtype":"<f2","fill_value":-10000.0,"filters":null,"order":"C",'
          '"shape":[1059,1799],"zarr_format":2}')


def fail(msg):
    print("VERIFY FAIL:", msg, flush=True)
    sys.exit(1)


def lz4_raw(src, n_out):
    dst = bytearray(n_out)
    op = 0
    ip = 0
    end = len(src)
    while ip < end:
        token = src[ip]
        ip += 1
        run = token >> 4
        if run == 15:
            b = 255
            while b == 255:
                b = src[ip]
                ip += 1
                run += b
        if run:
            if op + run > n_out or ip + run > end:
                raise ValueError("lz4 literal overflow")
            dst[op:op + run] = src[ip:ip + run]
            op += run
            ip += run
        if ip >= end:
            break
        dist = int.from_bytes(src[ip:ip + 2], "little")
        ip += 2
        mlen = (token & 15) + 4
        if (token & 15) == 15:
            b = 255
            while b == 255:
                b = src[ip]
                ip += 1
                mlen += b
        if dist == 0 or dist > op or op + mlen > n_out:
            raise ValueError("lz4 bad match")
        ref = op - dist
        while mlen > 0:  # periodic source: each piece doubles the copyable span
            step = min(mlen, op - ref)
            dst[op:op + step] = dst[ref:ref + step]
            op += step
            mlen -= step
    if op != n_out:
        raise ValueError(f"lz4 produced {op} of {n_out} bytes")
    return dst


def blosc_tile(buf):
    ver, _, flg, ts = buf[0], buf[1], buf[2], buf[3]
    nb, bs, cb = struct.unpack("<3I", buf[4:16])
    if ver not in (1, 2) or ts != 2 or nb != TILE * TILE * 2 or cb != len(buf):
        raise ValueError(f"blosc header ver={ver} ts={ts} nbytes={nb} cbytes={cb} len={len(buf)}")
    if flg & 0x0C:
        raise ValueError(f"blosc flags 0x{flg:02x} (bitshuffle/delta) unexpected")
    if flg & 0x02:
        if len(buf) != 16 + nb:
            raise ValueError("memcpyed frame length")
        return bytearray(buf[16:])
    if (flg >> 5) != 1:
        raise ValueError("codec not lz4")
    tile = bytearray(nb)
    nblk = -(-nb // bs)
    starts = struct.unpack(f"<{nblk}I", buf[16:16 + 4 * nblk])
    for k in range(nblk):
        b0 = k * bs
        blen = min(bs, nb - b0)
        leftover = blen < bs
        streams = 2 if (not (flg & 0x10) and not leftover and blen % 2 == 0) else 1
        slen = blen // streams
        p = starts[k]
        pieces = []
        for _ in range(streams):
            cs = int.from_bytes(buf[p:p + 4], "little", signed=True)
            p += 4
            if cs < 0 or p + cs > len(buf):
                raise ValueError("stream size")
            body = buf[p:p + cs]
            p += cs
            pieces.append(bytearray(body) if cs == slen else lz4_raw(body, slen))
        block = b"".join(pieces)
        if flg & 0x01:
            half = blen // 2
            tile[b0:b0 + 2 * half:2] = block[:half]
            tile[b0 + 1:b0 + 2 * half:2] = block[half:2 * half]
            if blen % 2:
                tile[b0 + 2 * half:b0 + blen] = block[2 * half:]
        else:
            tile[b0:b0 + blen] = block
    return tile


def field_from_chunks(listing, chunk_dir):
    field = bytearray(FIELD_BYTES)
    for ti in range(TILE_ROWS):
        for tj in range(TILE_COLS):
            name = f"{ti}.{tj}"
            if name not in listing:
                raise ValueError(f"chunk {name} absent from listing")
            with open(os.path.join(chunk_dir, name), "rb") as fh:
                buf = fh.read()
            size, md5 = listing[name]
            if len(buf) != size or hashlib.md5(buf).hexdigest() != md5:
                raise ValueError(f"chunk {name} size/md5 mismatch")
            tile = blosc_tile(buf)
            r_n = min(TILE, ROWS - ti * TILE)
            c_n = min(TILE, COLS - tj * TILE)
            for r in range(r_n):
                dst = ((ti * TILE + r) * COLS + tj * TILE) * 2
                field[dst:dst + 2 * c_n] = tile[r * TILE * 2:r * TILE * 2 + 2 * c_n]
    return bytes(field)


def main():
    data_root, dataset_id, manifest_path, plan_path = sys.argv[1:5]
    with open(manifest_path, "rb") as fh:
        manifest = tomllib.load(fh)
    plan = []
    with open(plan_path) as fh:
        lines = fh.read().splitlines()
    if lines[0].split("\t") != ["date", "series", "chunk_count", "chunk_bytes", "listing_sha256"]:
        fail("plan header")
    for ln in lines[1:]:
        if ln.strip():
            d, s, n, b, h = ln.split("\t")
            plan.append((d, s, int(n), int(b), h))
    dates_by_series = {s: sorted(d for d, ss, *_ in plan if ss == s) for s in LEVELS}
    if dates_by_series["tmp_2m_anl_f16"] != dates_by_series["spfh_2m_anl_f16"]:
        fail("the two series do not share one date set")
    if set(dates_by_series["tmp_2m_anl_f16"]) != WINTER or len(WINTER) != 48:
        fail(f"date set is not the 48 winter dates: {len(dates_by_series['tmp_2m_anl_f16'])}")
    if any(not d < "20240601" for d, *_ in plan):
        fail("date outside float16 era")

    idx_path = os.path.join(data_root, "index", dataset_id, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(x) for x in fh if x.strip()]
    by_key = {}
    for r in index:
        key = (r["series_id"], os.path.basename(r["sample_path"])[:-4])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    if set(by_key) != {(s, d) for d, s, *_ in plan}:
        fail("index rows do not match the plan")

    dl = os.path.join(data_root, "downloads", dataset_id)
    totals = {s: [0, 0] for s in LEVELS}
    seen_sha = {s: set() for s in LEVELS}
    fill_code = struct.unpack("<H", struct.pack("<e", -10000.0))[0]
    for d, s, nch, nbytes, digest in plan:
        fdir = os.path.join(dl, s, d)
        with open(os.path.join(fdir, "listing.tsv"), "rb") as fh:
            lt = fh.read()
        if hashlib.sha256(lt).hexdigest() != digest:
            fail(f"{s} {d}: listing digest")
        listing = {}
        for ln in lt.decode().splitlines():
            name, size, md5 = ln.split("\t")
            listing[name] = (int(size), md5)
        chunks = {k: v for k, v in listing.items() if k[0].isdigit()}
        if len(chunks) != nch or nch != TILE_ROWS * TILE_COLS or sum(v[0] for v in chunks.values()) != nbytes:
            fail(f"{s} {d}: chunk inventory")
        with open(os.path.join(fdir, ".zarray")) as fh:
            z = json.load(fh)
        if json.dumps(z, sort_keys=True, separators=(",", ":")) != ZARRAY:
            fail(f"{s} {d}: .zarray {z}")
        try:
            ref = field_from_chunks(listing, os.path.join(fdir, "chunks"))
        except (ValueError, struct.error, IndexError) as exc:
            fail(f"{s} {d}: decode error {exc}")
        row = by_key[(s, d)]
        rel = f"samples/{dataset_id}/{s}/{d}.bin"
        if row["sample_path"] != rel:
            fail(f"{s} {d}: sample_path {row['sample_path']}")
        with open(os.path.join(data_root, rel), "rb") as fh:
            got = fh.read()
        if got != ref:
            fail(f"{s} {d}: built sample differs from independent decode")
        sha = hashlib.sha256(got).hexdigest()
        if row.get("sha256") != sha:
            fail(f"{s} {d}: index sha256")
        if sha in seen_sha[s]:
            fail(f"{s} {d}: duplicate sample content")
        seen_sha[s].add(sha)
        expect = {"dataset_id": dataset_id, "series_id": s, "numeric_kind": "float", "bit_width": 16,
                  "float_format": "ieee754", "endianness": "little", "element_size_bytes": 2,
                  "sample_size_bytes": FIELD_BYTES, "value_count": ROWS * COLS}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{s} {d}: index {k}={row.get(k)!r}, want {v!r}")
        counts = {}
        for (c,) in struct.iter_unpack("<H", got):
            counts[c] = counts.get(c, 0) + 1
        if any((c & 0x7C00) == 0x7C00 for c in counts):
            fail(f"{s} {d}: NaN/Inf present")
        vals = {c: struct.unpack("<e", struct.pack("<H", c))[0] for c in counts}
        lo, hi = DOMAIN[s]
        bad = [vals[c] for c in counts if c != fill_code and not (lo <= vals[c] <= hi)]
        if bad:
            fail(f"{s} {d}: {len(bad)} distinct values outside {lo}..{hi}, e.g. {bad[:3]}")
        if len(counts) < MIN_DISTINCT[s]:
            fail(f"{s} {d}: only {len(counts)} distinct codes")
        top = max(counts.values()) / (ROWS * COLS)
        if top >= 0.5:
            fail(f"{s} {d}: one value covers {top:.3f} of the field")
        vmin, vmax = min(vals.values()), max(vals.values())
        if row.get("min") != vmin or row.get("max") != vmax:
            fail(f"{s} {d}: index min/max {row.get('min')}/{row.get('max')} != stored {vmin}/{vmax}")
        if row.get("distinct_codes") != len(counts):
            fail(f"{s} {d}: index distinct_codes")
        if row.get("fill_fraction") != round(counts.get(fill_code, 0) / (ROWS * COLS), 6):
            fail(f"{s} {d}: index fill_fraction")
        totals[s][0] += 1
        totals[s][1] += len(got)
        print(f"ok {s} {d} min={vmin} max={vmax} distinct={len(counts)} top={top:.4f} "
              f"fill={counts.get(fill_code, 0)}", flush=True)

    mseries = {x["id"]: x for x in manifest.get("series", [])}
    if set(mseries) != set(LEVELS):
        fail(f"manifest series {sorted(mseries)}")
    for s, (n, b) in totals.items():
        m = mseries[s]
        if m.get("sample_count") != n or m.get("total_size_bytes") != b:
            fail(f"manifest {s}: sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                 f"!= realized {n}/{b}")
        if m.get("float_format") != "ieee754" or m.get("bit_width") != 16 or m.get("numeric_kind") != "float":
            fail(f"manifest {s}: type fields")
        print(f"series {s}: samples={n} bytes={b}")
    print("verify ok")


if __name__ == "__main__":
    main()
