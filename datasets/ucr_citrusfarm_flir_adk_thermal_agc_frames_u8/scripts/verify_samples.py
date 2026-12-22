#!/usr/bin/env python3
"""Independent verification. Does not import adk_bag.py: it re-parses the raw
bag heads, index tails and chunk ranges with its own record walker, recomputes
the chunk selection and the degenerate-frame rule, and compares every sample
byte-for-byte with the re-decoded thermal frame."""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "ucr_citrusfarm_flir_adk_thermal_agc_frames_u8"
SERIES_ID = "adk_thermal_agc_u8"
TOPIC = b"/flir/adk/image_thermal"
STRIDE = 26
H, W = 512, 640
N = H * W
MIN_LEVELS, MAX_MODE, MIN_SPAN = 64, 0.5, 64
MAX_SKIPPED_CHUNKS = 8
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def die(msg):
    sys.exit("VERIFY FAIL: " + msg)


def fields_of(b):
    out, p = {}, 0
    while p < len(b):
        ln = int.from_bytes(b[p:p + 4], "little")
        kv = b[p + 4:p + 4 + ln]
        if len(kv) != ln:
            raise ValueError("short field")
        k, _, v = kv.partition(b"=")
        out[k] = v
        p += 4 + ln
    return out


def records(buf, pos=0, end=None):
    end = len(buf) if end is None else end
    while pos < end:
        hl = int.from_bytes(buf[pos:pos + 4], "little")
        f = fields_of(buf[pos + 4:pos + 4 + hl])
        dl = int.from_bytes(buf[pos + 4 + hl:pos + 8 + hl], "little")
        ds = pos + 8 + hl
        if ds + dl > end:
            raise ValueError("record overruns")
        yield f, ds, dl
        pos = ds + dl
    if pos != end:
        raise ValueError("records do not end at boundary")


def bag_index(head, tail):
    if head[:13] != b"#ROSBAG V2.0\n":
        raise ValueError("magic")
    f, _, _ = next(records(head, 13))  # header + data = 4096 bytes, plus two u32 lengths
    if f[b"op"] != b"\x03":
        raise ValueError("no bag header")
    index_pos = struct.unpack("<Q", f[b"index_pos"])[0]
    chunk_count = struct.unpack("<I", f[b"chunk_count"])[0]
    thermal = None
    chunks = []
    for f, ds, dl in records(tail):
        if f[b"op"] == b"\x07" and f[b"topic"] == TOPIC:
            if thermal is not None:
                raise ValueError("two thermal connections")
            thermal = struct.unpack("<I", f[b"conn"])[0]
        elif f[b"op"] == b"\x06":
            cnt = struct.unpack("<I", f[b"count"])[0]
            per = dict(struct.unpack_from("<II", tail, ds + 8 * i) for i in range(cnt))
            chunks.append((struct.unpack("<Q", f[b"chunk_pos"])[0], per))
    chunks.sort()
    if len(chunks) != chunk_count or thermal is None:
        raise ValueError("index inconsistent")
    return index_pos, thermal, chunks


def select(index_pos, thermal, chunks):
    n = len(chunks)
    m = max(1, int(round(n / float(STRIDE))))
    used, out = set(), []
    for k in range(m):
        j = int((k + 0.5) * n / m)
        while j < n and (j in used or chunks[j][1].get(thermal, 0) == 0):
            j += 1
        if j >= n:
            raise ValueError("no chunk")
        used.add(j)
        out.append((j, chunks[j][0], (chunks[j + 1][0] if j + 1 < n else index_pos) - 1))
    return out


def thermal_frames(buf, conn):
    it = records(buf)
    f, ds, dl = next(it)
    if f[b"op"] != b"\x05" or f[b"compression"] != b"none" or struct.unpack("<I", f[b"size"])[0] != dl:
        raise ValueError("bad chunk record")
    for f2, _, _ in it:
        if f2[b"op"] != b"\x04":
            raise ValueError("non-index record after chunk")
    frames = []
    for g, ms, ml in records(buf, ds, ds + dl):
        if g[b"op"] != b"\x02" or struct.unpack("<I", g[b"conn"])[0] != conn:
            continue
        m = buf[ms:ms + ml]
        seq = int.from_bytes(m[0:4], "little")
        fl = int.from_bytes(m[12:16], "little")
        p = 16 + fl
        h, w, el = struct.unpack_from("<III", m, p)
        p += 12
        enc = m[p:p + el]
        p += el
        be = m[p]
        step, n = struct.unpack_from("<II", m, p + 1)
        p += 9
        if (h, w, step, enc, be, n) != (H, W, W, b"mono8", 0, N) or p + n != len(m):
            raise ValueError("unexpected image layout %r" % ((h, w, step, enc, be, n),))
        frames.append((seq, m[p:p + n]))
    return frames


def degenerate(data):
    hist = [data.count(i) for i in range(256)]
    nz = [i for i in range(256) if hist[i]]
    return len(nz) < MIN_LEVELS or max(hist) > MAX_MODE * len(data) or nz[-1] - nz[0] < MIN_SPAN, len(nz)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]

    rows = []
    with open(os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")) as f:
        for line in f:
            rows.append(json.loads(line))
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                die("index row missing %s" % k)
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                DATASET_ID, SERIES_ID, "uint", 8, "little", 1, N, N):
            die("index row fields wrong: %s" % r["sample_path"])
        if r["sample_path"] in by_path:
            die("duplicate index row %s" % r["sample_path"])
        by_path[r["sample_path"]] = r

    expected_paths = set()
    skipped = 0
    seqs, bags = {}, set()
    hashes = set()
    levels_all = []
    with open(os.path.join(a.recipe_dir, "scripts", "bags.tsv")) as f:
        f.readline()
        pins = [line.rstrip("\n").split("\t") for line in f if line.strip()]
    for seq, key, size, etag, ipos, ccount, tconn, tmsgs in pins:
        stem = os.path.basename(key)[:-4]
        with open(os.path.join(dl, "index", stem + ".head"), "rb") as f:
            head = f.read()
        with open(os.path.join(dl, "index", stem + ".tail"), "rb") as f:
            tail = f.read()
        if len(tail) != int(size) - int(ipos):
            die("tail length %s" % stem)
        index_pos, thermal, chunks = bag_index(head, tail)
        if (index_pos, thermal, len(chunks)) != (int(ipos), int(tconn), int(ccount)):
            die("index pins drift %s" % stem)
        if sum(c[1].get(thermal, 0) for c in chunks) != int(tmsgs):
            die("thermal message total drift %s" % stem)
        for j, start, end in select(index_pos, thermal, chunks):
            name = "%s_%s_c%05d" % (seq, stem, j)
            with open(os.path.join(dl, "chunks", name + ".chunk"), "rb") as f:
                buf = f.read()
            if len(buf) != end - start + 1:
                die("chunk range size %s" % name)
            frames = thermal_frames(buf, thermal)
            if not frames:
                die("no thermal frame in %s" % name)
            chosen = None
            for k, (fseq, data) in enumerate(frames):
                bad, nlev = degenerate(data)
                if not bad:
                    chosen = (k, fseq, data, nlev)
                    break
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".u8")
            if chosen is None:
                skipped += 1
                if rel in by_path:
                    die("all-degenerate chunk emitted %s" % name)
                continue
            expected_paths.add(rel)
            r = by_path.get(rel)
            if r is None:
                die("missing index row %s" % rel)
            with open(os.path.join(a.data_root, rel), "rb") as f:
                got = f.read()
            k, fseq, data, nlev = chosen
            if got != data:
                die("sample bytes differ from re-decoded frame %s" % rel)
            if (r["frame_in_chunk"], r["image_header_seq"], r["chunk_index"], r["chunk_pos"], r["distinct_levels"]) != (
                    k, fseq, j, start, nlev):
                die("index metadata mismatch %s" % rel)
            dig = hashlib.sha256(got).hexdigest()
            if dig != r["sha256"]:
                die("sha256 mismatch %s" % rel)
            if dig in hashes:
                die("byte-identical duplicate frame %s" % rel)
            hashes.add(dig)
            if got.count(got[0]) == len(got):
                die("constant frame %s" % rel)
            seqs[seq] = seqs.get(seq, 0) + 1
            bags.add(key)
            levels_all.append(nlev)
    if skipped > MAX_SKIPPED_CHUNKS:
        die("%d all-degenerate chunks" % skipped)
    if set(by_path) != expected_paths:
        die("index rows not matching the recomputed selection: extra=%d missing=%d"
            % (len(set(by_path) - expected_paths), len(expected_paths - set(by_path))))
    sample_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, n) for n in os.listdir(sample_dir)}
    if on_disk != expected_paths:
        die("sample directory has stray or missing files")
    if sorted(seqs) != ["01", "02", "03", "04", "05", "06", "07"] or len(bags) != 8:
        die("scope: sequences %s, bags %d" % (sorted(seqs), len(bags)))
    total = len(expected_paths) * N
    if series["sample_count"] != len(expected_paths) or series["total_size_bytes"] != total:
        die("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
            % (series["sample_count"], series["total_size_bytes"], len(expected_paths), total))
    levels_all.sort()
    print("verify ok samples=%d bytes=%d skipped_chunks=%d per_seq=%s distinct_levels min/median/max=%d/%d/%d"
          % (len(expected_paths), total, skipped, json.dumps(seqs, sort_keys=True),
             levels_all[0], levels_all[len(levels_all) // 2], levels_all[-1]))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, struct.error, StopIteration) as e:
        die("%s: %s" % (type(e).__name__, e))
