#!/usr/bin/env python3
"""Independent verification of the CADICA cine-frame samples.

  cadica_verify.py <DATA_ROOT> <manifest.toml>

Reader B: the outer zip is parsed by hand (EOCD, central directory, local
header) and its member is raw-inflated in ONE streaming pass; the inflated
CADICA.zip byte stream is walked local header by local header (each deflated
member inflated with its own zlib object, the following data descriptor read
from the unused input and checked against CRC32/sizes), then its central
directory is parsed from the same stream and cross-checked against the local
headers. The video list and the evenly spaced selection are re-derived with
separately written code, every selected PNG is decoded with PNG decoder B
(flat-buffer unfilter, different from build's decoder A), and every sample
file, index field, the sample directory contents and the manifest counts are
checked.
"""
from __future__ import annotations

import binascii
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import time
import tomllib
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadica_pins as P  # noqa: E402


class VerifyError(Exception):
    pass


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------
# Outer zip: manual parse + raw inflate of its single member.
# --------------------------------------------------------------------------

def outer_member_chunks(zip_path: str, pinned: bool = True):
    """Yield inflated chunks of the single member; checks CRC/size at the end."""
    size = os.path.getsize(zip_path)
    with open(zip_path, "rb") as fh:
        fh.seek(max(0, size - 65557))
        tail = fh.read()
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            raise VerifyError("outer EOCD not found")
        n_total, cd_size, cd_off = struct.unpack_from("<HLL", tail, i + 10)
        if n_total != 1:
            raise VerifyError(f"outer zip has {n_total} entries")
        fh.seek(cd_off)
        cd = fh.read(cd_size)
        if cd[:4] != b"PK\x01\x02":
            raise VerifyError("outer central directory signature")
        method, = struct.unpack_from("<H", cd, 10)
        crc, csize, usize = struct.unpack_from("<LLL", cd, 16)
        nlen, = struct.unpack_from("<H", cd, 28)
        lho, = struct.unpack_from("<L", cd, 42)
        name = cd[46:46 + nlen].decode("utf-8")
        if method != 8:
            raise VerifyError("outer member is not deflated")
        if pinned and (size, name, crc, csize, usize) != (
                P.ZIP_SIZE, P.OUTER_MEMBER, P.OUTER_MEMBER_CRC32, P.OUTER_MEMBER_CSIZE, P.OUTER_MEMBER_USIZE):
            raise VerifyError("outer zip differs from the pins")
        fh.seek(lho)
        lh = fh.read(30)
        if lh[:4] != b"PK\x03\x04":
            raise VerifyError("outer local header signature")
        ln, le = struct.unpack_from("<HH", lh, 26)
        fh.seek(lho + 30 + ln + le)
        dec = zlib.decompressobj(-15)
        left = csize
        got_crc = 0
        got = 0
        while left:
            buf = fh.read(min(1 << 20, left))
            if not buf:
                raise VerifyError("outer member truncated")
            left -= len(buf)
            out = dec.decompress(buf)
            if out:
                got_crc = binascii.crc32(out, got_crc)
                got += len(out)
                yield out
        out = dec.flush()
        if out:
            got_crc = binascii.crc32(out, got_crc)
            got += len(out)
            yield out
        if not dec.eof or (got_crc, got) != (crc, usize):
            raise VerifyError(f"outer member CRC/size mismatch {got_crc:#x}/{got}")


# --------------------------------------------------------------------------
# Inner zip: streaming local-header walker.
# --------------------------------------------------------------------------

class ByteStream:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.buf = b""
        self.pos = 0
        self.consumed_before = 0  # absolute offset of buf[0]

    def _more(self) -> bool:
        nxt = next(self.chunks, None)
        if nxt is None:
            return False
        if self.pos > (4 << 20) or self.pos == len(self.buf):
            self.consumed_before += self.pos
            self.buf = self.buf[self.pos:] + nxt
            self.pos = 0
        else:
            self.buf += nxt
        return True

    def offset(self) -> int:
        return self.consumed_before + self.pos

    def ensure(self, n: int) -> None:
        while len(self.buf) - self.pos < n:
            if not self._more():
                raise VerifyError("inner zip stream ended early")

    def read(self, n: int) -> bytes:
        self.ensure(n)
        b = self.buf[self.pos:self.pos + n]
        self.pos += n
        return b

    def peek(self, n: int) -> bytes:
        self.ensure(n)
        return self.buf[self.pos:self.pos + n]

    def drain(self) -> bytes:
        while self._more():
            pass
        b = self.buf[self.pos:]
        self.pos = len(self.buf)
        return b

    def inflate(self, keep: bool):
        """Inflate one raw-deflate member starting here; return (data|None, crc, csize, usize)."""
        d = zlib.decompressobj(-15)
        parts = []
        crc = 0
        usize = 0
        csize = 0
        while not d.eof:
            if self.pos >= len(self.buf) and not self._more():
                raise VerifyError("inner member truncated")
            piece = self.buf[self.pos:self.pos + 65536]
            out = d.decompress(piece)
            used = len(piece) - len(d.unused_data)
            self.pos += used
            csize += used
            if out:
                crc = binascii.crc32(out, crc)
                usize += len(out)
                if keep:
                    parts.append(out)
        return (b"".join(parts) if keep else None), crc, csize, usize


def walk_inner(chunks, keep_pred):
    """Return (entries, kept, sums): entries = [(offset, name)] in stream order,
    sums = {name: (crc32, uncompressed size)} for every member."""
    s = ByteStream(chunks)
    entries = []
    kept = {}
    sums = {}
    while True:
        sig = s.peek(4)
        if sig == b"PK\x01\x02":
            break
        if sig != b"PK\x03\x04":
            raise VerifyError(f"unexpected signature {sig!r} at inner offset {s.offset()}")
        off = s.offset()
        hdr = s.read(30)
        flags, method = struct.unpack_from("<HH", hdr, 6)
        h_crc, h_csize, h_usize = struct.unpack_from("<LLL", hdr, 14)
        nlen, elen = struct.unpack_from("<HH", hdr, 26)
        name = s.read(nlen).decode("utf-8")
        s.read(elen)
        if flags & 1:
            raise VerifyError(f"encrypted member {name!r}")
        keep = keep_pred(name)
        if method == 8:
            data, crc, csize, usize = s.inflate(keep)
        elif method == 0:
            if flags & 8:
                raise VerifyError(f"stored member with data descriptor {name!r}")
            raw = s.read(h_csize)
            data = raw if keep else None
            crc, csize, usize = binascii.crc32(raw), h_csize, h_csize
        else:
            raise VerifyError(f"unsupported method {method} for {name!r}")
        if flags & 8:
            if s.peek(4) == b"PK\x07\x08":
                s.read(4)
            d_crc, d_csize, d_usize = struct.unpack("<LLL", s.read(12))
        else:
            d_crc, d_csize, d_usize = h_crc, h_csize, h_usize
        if (d_crc, d_csize, d_usize) != (crc, csize, usize):
            raise VerifyError(f"CRC/size mismatch for {name!r}")
        entries.append((off, name))
        sums[name] = (crc, usize)
        if keep:
            kept[name] = data
    cd = s.drain()
    cd_names = []
    p = 0
    while cd[p:p + 4] == b"PK\x01\x02":
        nlen, elen, clen = struct.unpack_from("<HHH", cd, p + 28)
        lho, = struct.unpack_from("<L", cd, p + 42)
        cd_names.append((lho, cd[p + 46:p + 46 + nlen].decode("utf-8")))
        p += 46 + nlen + elen + clen
    if cd[p:p + 4] != b"PK\x05\x06":
        raise VerifyError("inner central directory not followed by EOCD")
    if cd_names != entries:
        raise VerifyError(f"inner central directory ({len(cd_names)}) disagrees with local headers ({len(entries)})")
    return entries, kept, sums


def remove_strays(names, sums, strays):
    """Drop pinned publisher strays after checking their CRC32/size and twin."""
    for stray, (crc, size, twin) in strays.items():
        if names.count(stray) != 1 or sums.get(stray) != (crc, size):
            raise VerifyError(f"pinned stray {stray!r} absent, repeated or changed")
        if names.count(twin) != 1 or sums.get(twin) != (crc, size):
            raise VerifyError(f"twin of pinned stray {stray!r} absent or different")
    return [n for n in names if n not in strays]


# --------------------------------------------------------------------------
# Video list and selection (independent re-derivation).
# --------------------------------------------------------------------------

def derive_videos(names):
    vids = {}
    for name in names:
        if name.endswith("/"):
            continue
        parts = name.split("/")
        if [q for q in parts if q[:1] == "." or q[:8] == "__MACOSX"]:
            continue  # OS metadata entries are never frames
        is_png = name.lower().endswith(".png")
        if len(parts) != 6 or parts[4] != "input":
            if is_png or "/input/" in name:
                raise VerifyError(f"unexpected PNG/input path {name!r}")
            continue
        root, folder, pdir, vdir, _inp, fname = parts
        if root != "CADICA" or folder not in P.FOLDERS:
            raise VerifyError(f"unexpected input path {name!r}")
        if not (pdir[:1] == "p" and pdir[1:].isdigit() and vdir[:1] == "v" and vdir[1:].isdigit()):
            raise VerifyError(f"bad patient/video dir in {name!r}")
        prefix = f"{pdir}_{vdir}_"
        if not (fname.startswith(prefix) and fname.endswith(".png") and fname[len(prefix):-4].isdigit()):
            raise VerifyError(f"bad frame file name {name!r}")
        key = (int(pdir[1:]), int(vdir[1:]))
        fno = int(fname[len(prefix):-4])
        if key in vids and vids[key][0] != folder:
            raise VerifyError(f"video {key} in two folders")
        entry = vids.setdefault(key, (folder, {}))
        if fno in entry[1]:
            raise VerifyError(f"duplicate frame {fno} in {key}")
        entry[1][fno] = name
    return vids


def evenly_spaced(keys, n):
    ordered = sorted(keys)
    total = len(ordered)
    picks = []
    for k in range(n):
        picks.append(ordered[(2 * k + 1) * total // (2 * n)])
    return picks


# --------------------------------------------------------------------------
# PNG decoder B.
# --------------------------------------------------------------------------

def png_decode_b(data: bytes, width: int, height: int) -> bytearray:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise VerifyError("PNG signature")
    off = 8
    idat = []
    chunk_types = []
    while True:
        if off + 8 > len(data):
            raise VerifyError("PNG truncated")
        length, = struct.unpack_from(">L", data, off)
        ctype = data[off + 4:off + 8]
        body = data[off + 8:off + 8 + length]
        if len(body) != length or off + 12 + length > len(data):
            raise VerifyError("PNG chunk truncated")
        crc, = struct.unpack_from(">L", data, off + 8 + length)
        if binascii.crc32(body, binascii.crc32(ctype)) != crc:
            raise VerifyError("PNG chunk CRC")
        chunk_types.append(ctype)
        off += 12 + length
        if ctype == b"IHDR":
            if len(chunk_types) != 1 or length != 13:
                raise VerifyError("IHDR placement")
            if struct.unpack(">LL5B", body) != (width, height, 8, 0, 0, 0, 0):
                raise VerifyError(f"IHDR mismatch {struct.unpack('>LL5B', body)}")
        elif ctype == b"IDAT":
            if idat and chunk_types[-2] != b"IDAT":
                raise VerifyError("IDAT not consecutive")
            idat.append(body)
        elif ctype == b"IEND":
            if off != len(data):
                raise VerifyError("bytes after IEND")
            break
        elif ctype in (b"PLTE", b"tRNS") or not (ctype[0] & 32):
            raise VerifyError(f"unexpected chunk {ctype!r}")
    if not chunk_types or chunk_types[0] != b"IHDR" or not idat:
        raise VerifyError("missing IHDR/IDAT")
    z = zlib.decompressobj()
    raw = z.decompress(b"".join(idat))
    if not z.eof or z.unused_data:
        raise VerifyError("zlib stream incomplete or followed by garbage")
    stride = width + 1
    if len(raw) != stride * height:
        raise VerifyError("inflated length")
    # out holds one zero row (the virtual row above row 0), then the image.
    out = bytearray(width * (height + 1))
    for y in range(height):
        ft = raw[y * stride]
        src = y * stride + 1
        dst = (y + 1) * width
        up = y * width
        if ft == 0:
            out[dst:dst + width] = raw[src:src + width]
        elif ft == 1:
            acc = 0
            for x in range(width):
                acc = (raw[src + x] + acc) & 0xFF
                out[dst + x] = acc
        elif ft == 2:
            for x in range(width):
                out[dst + x] = (raw[src + x] + out[up + x]) & 0xFF
        elif ft == 3:
            for x in range(width):
                a = out[dst + x - 1] if x else 0
                out[dst + x] = (raw[src + x] + ((a + out[up + x]) // 2)) & 0xFF
        elif ft == 4:
            for x in range(width):
                if x:
                    a = out[dst + x - 1]
                    c = out[up + x - 1]
                else:
                    a = c = 0
                b = out[up + x]
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                out[dst + x] = (raw[src + x] + pr) & 0xFF
        else:
            raise VerifyError(f"filter type {ft}")
    del out[:width]
    return out


def check_video(job):
    key, frame_nos, pngs, sample_file = job
    h = hashlib.sha256()
    counts = [0] * 256
    with open(sample_file, "rb") as fh:
        stored = fh.read()
    pos = 0
    worst_runs = 0
    top_frames = 0
    for fno, data in zip(frame_nos, pngs):
        try:
            px = png_decode_b(data, P.FRAME_WIDTH, P.FRAME_HEIGHT)
        except VerifyError as exc:
            raise RuntimeError(f"p{key[0]}/v{key[1]} frame {fno}: {exc}") from None
        if stored[pos:pos + len(px)] != px:
            raise RuntimeError(f"p{key[0]}/v{key[1]} frame {fno}: sample bytes differ from decoder B")
        pos += len(px)
        h.update(px)
        present = [False] * 256
        for c in set(px):
            counts[c] += px.count(c)
            present[c] = True
        lo = present.index(True)
        hi = 255 - present[::-1].index(True)
        runs = sum(1 for c in range(lo + 1, hi + 1) if present[c - 1] and not present[c])
        worst_runs = max(worst_runs, runs)
        top_frames += present[255]
    if pos != len(stored):
        raise RuntimeError(f"p{key[0]}/v{key[1]}: sample has {len(stored)} bytes, decoded {pos}")
    used = [c for c in range(256) if counts[c]]
    return {
        "key": key,
        "sha256": h.hexdigest(),
        "bytes": pos,
        "min": used[0],
        "max": used[-1],
        "distinct_values": len(used),
        "zero_fraction": round(counts[0] / pos, 6),
        "modal_fraction": round(max(counts) / pos, 6),
        "used_code_mask": format(sum(1 << c for c in used), "064x"),
        "max_frame_code_gap_runs": worst_runs,
        "frames_using_code_255": top_frames,
    }


def main() -> None:
    data_root, manifest_path = sys.argv[1], sys.argv[2]
    zip_path = os.path.join(data_root, "downloads", P.DATASET_ID, P.ZIP_FILE)
    sample_dir = os.path.join(data_root, "samples", P.DATASET_ID, P.SERIES_ID)
    index_path = os.path.join(data_root, "index", P.DATASET_ID, "samples.jsonl")
    with open(manifest_path, "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == P.SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise VerifyError("manifest must declare exactly the one primary series")
    series = series[0]
    with open(index_path) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_key = {}
    for r in rows:
        for k, v in (("dataset_id", P.DATASET_ID), ("series_id", P.SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != v:
                raise VerifyError(f"index field {k}={r.get(k)!r} in {r.get('sample_path')}")
        key = (r["patient"], r["video"])
        if key in by_key:
            raise VerifyError(f"duplicate index row {key}")
        expect_path = os.path.join("samples", P.DATASET_ID, P.SERIES_ID, f"p{key[0]}_v{key[1]}.bin")
        if r["sample_path"] != expect_path:
            raise VerifyError(f"sample_path {r['sample_path']} != {expect_path}")
        by_key[key] = r
    on_disk = sorted(os.listdir(sample_dir))
    expected_files = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if on_disk != expected_files:
        raise VerifyError("sample directory contents differ from the index")
    for r in rows:
        if os.path.getsize(os.path.join(data_root, r["sample_path"])) != r["sample_size_bytes"]:
            raise VerifyError(f"size mismatch {r['sample_path']}")

    prefixes = tuple(r["source_input_dir"] for r in rows)
    t0 = time.time()
    log("streaming the bulk zip once (reader B)")
    entries, kept, sums = walk_inner(outer_member_chunks(zip_path),
                               lambda name: name.startswith(prefixes) and name.endswith(".png"))
    log(f"inner entries={len(entries)} kept_png={len(kept)} in {time.time() - t0:.0f}s")
    vids = derive_videos(remove_strays([n for _o, n in entries], sums, P.KNOWN_STRAYS))
    picks = evenly_spaced([k for k in vids if k[0] in P.NATIVE_WINDOW_PATIENTS], P.N_SELECT)
    if sorted(picks) != sorted(by_key):
        raise VerifyError("re-derived selection differs from the index")
    jobs = []
    for key in picks:
        folder, frames = vids[key]
        r = by_key[key]
        order = sorted(frames)
        want = {"source_folder": folder, "frame_count": len(order), "first_frame": order[0],
                "last_frame": order[-1], "missing_frame_numbers": order[-1] - order[0] + 1 - len(order),
                "source_input_dir": f"CADICA/{folder}/p{key[0]}/v{key[1]}/input/",
                "sample_shape": [len(order), P.FRAME_HEIGHT, P.FRAME_WIDTH]}
        for k, v in want.items():
            if r.get(k) != v:
                raise VerifyError(f"index {k}={r.get(k)!r} != {v!r} for p{key[0]}/v{key[1]}")
        jobs.append((key, order, [kept[frames[f]] for f in order], os.path.join(data_root, r["sample_path"])))
    kept.clear()

    nproc = max(1, min(len(jobs), os.cpu_count() or 1, 64))
    with multiprocessing.get_context("fork").Pool(nproc) as pool:
        results = pool.map(check_video, jobs, chunksize=1)
    shas = set()
    total = 0
    for res in results:
        key = res["key"]
        r = by_key[key]
        for k in ("sha256", "min", "max", "distinct_values", "zero_fraction", "modal_fraction", "used_code_mask",
                  "max_frame_code_gap_runs", "frames_using_code_255"):
            if r.get(k) != res[k]:
                raise VerifyError(f"index {k} mismatch for p{key[0]}/v{key[1]}: {r.get(k)!r} vs {res[k]!r}")
        if res["bytes"] != r["sample_size_bytes"] or r["value_count"] != res["bytes"]:
            raise VerifyError(f"size/value_count mismatch p{key[0]}/v{key[1]}")
        if res["distinct_values"] < P.MIN_DISTINCT_PER_SAMPLE or res["min"] == res["max"]:
            raise VerifyError(f"degenerate sample p{key[0]}/v{key[1]}")
        if res["max_frame_code_gap_runs"] > P.MAX_FRAME_CODE_GAP_RUNS or res["frames_using_code_255"]:
            raise VerifyError(f"p{key[0]}/v{key[1]} outside the native-window export regime")
        if res["sha256"] in shas:
            raise VerifyError(f"duplicate payload p{key[0]}/v{key[1]}")
        shas.add(res["sha256"])
        total += res["bytes"]
    if total > P.MAX_PRIMARY_BYTES:
        raise VerifyError(f"primary bytes {total} over cap")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise VerifyError(f"manifest sample_count/total_size_bytes {series['sample_count']}/"
                          f"{series['total_size_bytes']} != realized {len(rows)}/{total}")
    log(f"verify ok samples={len(rows)} total_size_bytes={total} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        raise SystemExit(f"FATAL: {exc}")
