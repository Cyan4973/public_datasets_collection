#!/usr/bin/env python3
"""WhisperSpeech Libri-Light EnCodec RVQ tokens -> raw little-endian int16 samples.

Pure standard library. Subcommands:
  selftest     synthetic PAX/ustar round trip of the walker and NPY parser
  check-card   dataset card identity and license line
  check-range  semantic check of one downloaded leading byte range
  build        walk every pinned range, emit codebook-0 and codebook-1 samples,
               the sample index and ingest statistics

Each downloaded file is the leading RANGE_BYTES bytes of one pinned shard
librilight-large-{6454,wo6454}-atoks-3kbps-NNNNNN.tar.gz (despite the name,
an uncompressed POSIX tar). Members are <split>/<speaker>/<book>/<chapter>_NNN
.atoks.npy; long names live in a preceding PAX extended header ('x') whose
'path=' record overrides the 100-byte ustar name.

Selection rule (shared with verify_atoks.py): walk the range in tar order and
consider every *complete* regular member whose path ends in '.atoks.npy' (the
member cut by the range end is dropped). Each must be an NPY v1/v2 array with
descr '<i2', fortran_order False, shape (4, T), a body of exactly 8*T bytes
and every value in 0..1023; anything else is fatal. A valid chunk is excluded
(recorded in ingest_stats.json, never silent) when T < MIN_FRAMES, when row 0
or row 1 has fewer than MIN_DISTINCT distinct codes, or when its whole body
duplicates an already-kept chunk. Kept chunk -> row 0 (codebook 0) as one
sample of series encodec_cb0_i16 and row 1 (codebook 1) as one sample of
encodec_cb1_i16, each T little-endian int16 values, unchanged.
"""
import argparse
import ast
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from array import array

DATASET_ID = "hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16"
RANGE_BYTES = 2097152
CODEBOOK_MAX = 1023
N_CODEBOOKS = 4
MIN_FRAMES = 1000
MAX_FRAMES = 2250  # 30 s at 75 Hz
MIN_DISTINCT = 32
SERIES = (("encodec_cb0_i16", 0), ("encodec_cb1_i16", 1))
SUFFIX = ".atoks.npy"
SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]")
CARD_SHA256 = "d10c8cca5e365039c2acc13116d294a87bd245bc7ad817f8a8b85c08d659e8df"


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_shards(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        assert header == ["subset", "shard_number", "path", "size_bytes", "lfs_sha256"], header
        for line in fh:
            if not line.strip():
                continue
            subset, num, rpath, size, sha = line.rstrip("\n").split("\t")
            rows.append({"subset": subset, "shard_number": num, "path": rpath,
                         "size_bytes": int(size), "lfs_sha256": sha,
                         "tag": f"{subset}-{num}",
                         "local_name": os.path.basename(rpath).replace(".tar.gz", ".head2MiB.tar")})
    return rows


# ------------------------------------------------------------------ ustar walker
def _octal(field):
    s = field.rstrip(b"\0 ").lstrip(b" ")
    return int(s.decode("ascii"), 8) if s else 0


def _checksum_ok(h):
    stored = _octal(h[148:156])
    calc = sum(h[:148]) + 32 * 8 + sum(h[156:])
    return stored == calc


def _parse_pax(data):
    out = {}
    pos = 0
    while pos < len(data):
        sp = data.index(b" ", pos)
        length = int(data[pos:sp].decode("ascii"))
        rec = data[sp + 1:pos + length]
        if not rec.endswith(b"\n"):
            raise ValueError("bad PAX record")
        key, _, val = rec[:-1].partition(b"=")
        out[key.decode("utf-8")] = val.decode("utf-8")
        pos += length
    return out


def walk_ustar(buf):
    """Yield (path, data_offset, size) for complete regular members.

    Returns via StopIteration; sets walk_ustar.last_truncated to the path of the
    member (or header) cut by the end of buf, or None.
    """
    walk_ustar.last_truncated = None
    off = 0
    pending = {}
    n = len(buf)
    while True:
        if off + 512 > n:
            if off < n:
                walk_ustar.last_truncated = "<partial header>"
            return
        h = buf[off:off + 512]
        if h == b"\0" * 512:
            return
        if h[257:262] != b"ustar":
            raise ValueError(f"no ustar magic at offset {off}")
        if not _checksum_ok(h):
            raise ValueError(f"bad header checksum at offset {off}")
        name = h[0:100].split(b"\0", 1)[0].decode("utf-8")
        prefix = h[345:500].split(b"\0", 1)[0].decode("utf-8")
        size = _octal(h[124:136])
        typ = h[156:157]
        dstart = off + 512
        dend = dstart + size
        nxt = dstart + ((size + 511) // 512) * 512
        path = pending.get("path") or (prefix + "/" + name if prefix else name)
        if dend > n:
            walk_ustar.last_truncated = path
            return
        if typ == b"x":
            pending = _parse_pax(buf[dstart:dend])
        elif typ == b"g":
            pass
        elif typ == b"L":
            pending = {"path": buf[dstart:dend].split(b"\0", 1)[0].decode("utf-8")}
        else:
            if typ in (b"0", b"\0"):
                yield path, dstart, size
            pending = {}
        off = nxt


# ------------------------------------------------------------------ NPY parser
def parse_npy(data):
    if data[:6] != b"\x93NUMPY":
        raise ValueError("missing NPY magic")
    major = data[6]
    if major == 1:
        hl = int.from_bytes(data[8:10], "little")
        hs = 10
    elif major in (2, 3):
        hl = int.from_bytes(data[8:12], "little")
        hs = 12
    else:
        raise ValueError(f"NPY version {major}")
    hdr = ast.literal_eval(data[hs:hs + hl].decode("latin1"))
    if hdr.get("descr") != "<i2":
        raise ValueError(f"descr {hdr.get('descr')!r}")
    if hdr.get("fortran_order") is not False:
        raise ValueError("fortran_order is not False")
    shape = tuple(hdr.get("shape", ()))
    if len(shape) != 2 or shape[0] != N_CODEBOOKS:
        raise ValueError(f"shape {shape}")
    t = shape[1]
    body = data[hs + hl:]
    if len(body) != 2 * N_CODEBOOKS * t:
        raise ValueError(f"body {len(body)} bytes for shape {shape}")
    return t, body


def to_i16(raw):
    a = array("h")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def split_rows(body, t):
    rows = []
    for k in range(N_CODEBOOKS):
        raw = body[2 * t * k:2 * t * (k + 1)]
        rows.append((raw, to_i16(raw)))
    return rows


def member_parts(path):
    parts = path.split("/")
    if len(parts) != 4 or parts[0] != "large" or not parts[3].endswith(SUFFIX):
        raise ValueError(f"unexpected member path {path!r}")
    return parts[1], parts[2], parts[3][:-len(SUFFIX)]


# ------------------------------------------------------------------ commands
def cmd_check_card(args):
    data = open(args.readme, "rb").read()
    if hashlib.sha256(data).hexdigest() != CARD_SHA256:
        die("dataset card SHA-256 changed")
    text = data.decode("utf-8")
    if "license: cc0-1.0" not in text.split("---")[1]:
        die("dataset card front matter lacks 'license: cc0-1.0'")
    print("card_ok license=cc0-1.0")


def cmd_check_range(args):
    buf = open(args.file, "rb").read()
    if len(buf) != RANGE_BYTES:
        die(f"{args.file}: {len(buf)} bytes, expected {RANGE_BYTES}")
    if buf[257:262] != b"ustar":
        die(f"{args.file}: does not start with a ustar header")
    n = 0
    try:
        for path, off, size in walk_ustar(buf):
            if not path.endswith(SUFFIX):
                continue
            speaker, _, _ = member_parts(path)
            if (args.subset == "large-6454") != (speaker == "6454"):
                die(f"{args.file}: speaker {speaker} inconsistent with subset {args.subset}")
            t, body = parse_npy(buf[off:off + size])
            if not 1 <= t <= MAX_FRAMES:
                die(f"{args.file}: {path}: T={t}")
            for _, vals in split_rows(body, t):
                if min(vals) < 0 or max(vals) > CODEBOOK_MAX:
                    die(f"{args.file}: {path}: value outside 0..{CODEBOOK_MAX}")
            n += 1
    except ValueError as exc:
        die(f"{args.file}: {exc}")
    if n < 50:
        die(f"{args.file}: only {n} complete .atoks.npy members")
    print(f"range_ok {os.path.basename(args.file)} atoks_members={n}")


def cmd_build(args):
    shards = load_shards(args.shards)
    data_root = args.data_root
    rel_root = f"samples/{DATASET_ID}"
    for sid, _ in SERIES:
        os.makedirs(os.path.join(data_root, rel_root, sid), exist_ok=True)
    seen = set()
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "range_bytes": RANGE_BYTES, "min_frames": MIN_FRAMES,
             "min_distinct": MIN_DISTINCT, "shards": []}
    speakers = set()
    for sh in shards:
        fpath = os.path.join(args.downloads, sh["local_name"])
        buf = open(fpath, "rb").read()
        if len(buf) != RANGE_BYTES:
            die(f"{fpath}: size {len(buf)}")
        st = {"tag": sh["tag"], "members_complete": 0, "excluded_short": 0,
              "excluded_low_distinct": 0, "excluded_duplicate": 0, "kept": 0,
              "speakers": [], "truncated_tail": None, "short_frames": []}
        sh_speakers = []
        ordinal = -1
        for path, off, size in walk_ustar(buf):
            if not path.endswith(SUFFIX):
                continue
            ordinal += 1
            st["members_complete"] += 1
            speaker, book, chapter = member_parts(path)
            if (sh["subset"] == "large-6454") != (speaker == "6454"):
                die(f"{sh['tag']}: speaker {speaker} in wrong subset")
            t, body = parse_npy(buf[off:off + size])
            if t > MAX_FRAMES:
                die(f"{path}: T={t} > {MAX_FRAMES}")
            rows = split_rows(body, t)
            for _, vals in rows:
                if min(vals) < 0 or max(vals) > CODEBOOK_MAX:
                    die(f"{path}: value outside 0..{CODEBOOK_MAX}")
            if t < MIN_FRAMES:
                st["excluded_short"] += 1
                st["short_frames"].append(t)
                continue
            if min(len(set(rows[k][1])) for _, k in SERIES) < MIN_DISTINCT:
                st["excluded_low_distinct"] += 1
                continue
            digest = hashlib.sha256(body).hexdigest()
            if digest in seen:
                st["excluded_duplicate"] += 1
                continue
            seen.add(digest)
            st["kept"] += 1
            if speaker not in sh_speakers:
                sh_speakers.append(speaker)
            speakers.add(speaker)
            stem = SAFE_RE.sub("_", f"{ordinal:05d}_{speaker}_{chapter}")
            for sid, k in SERIES:
                raw, vals = rows[k]
                rel = f"{rel_root}/{sid}/{sh['tag']}/{stem}.bin"
                full = os.path.join(data_root, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full + ".tmp", "wb") as fh:
                    fh.write(raw)
                os.replace(full + ".tmp", full)
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": t,
                    "codebook": k, "source_shard": sh["path"], "source_member": path,
                    "member_ordinal": ordinal, "speaker": speaker, "frames": t,
                    "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                })
        st["truncated_tail"] = walk_ustar.last_truncated
        st["speakers"] = sh_speakers
        stats["shards"].append(st)
        print(f"{sh['tag']}: complete={st['members_complete']} kept={st['kept']} short={st['excluded_short']} "
              f"lowdistinct={st['excluded_low_distinct']} dup={st['excluded_duplicate']} speakers={len(sh_speakers)}")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    totals = {}
    for sid, _ in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        totals[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                       "value_count": sum(r["value_count"] for r in rs)}
    stats["totals"] = totals
    stats["distinct_speakers"] = len(speakers)
    stats["kept_chunks"] = sum(s["kept"] for s in stats["shards"])
    for key in ("members_complete", "excluded_short", "excluded_low_distinct", "excluded_duplicate"):
        stats[key] = sum(s[key] for s in stats["shards"])
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({"totals": totals, "distinct_speakers": len(speakers),
                      "kept_chunks": stats["kept_chunks"], "members_complete": stats["members_complete"],
                      "excluded_short": stats["excluded_short"],
                      "excluded_low_distinct": stats["excluded_low_distinct"],
                      "excluded_duplicate": stats["excluded_duplicate"]}, sort_keys=True))


# ------------------------------------------------------------------ selftest
def make_npy(t, seed, descr="<i2", shape=None):
    shape = shape or (N_CODEBOOKS, t)
    hdr = "{'descr': '%s', 'fortran_order': False, 'shape': (%d, %d), }" % (descr, shape[0], shape[1])
    pad = 64 - ((10 + len(hdr) + 1) % 64)
    hdr = hdr + " " * pad + "\n"
    vals = array("h", [((i * 7919 + seed * 104729) ^ (i >> 3)) % 1024 for i in range(shape[0] * shape[1])])
    if sys.byteorder != "little":
        vals.byteswap()
    return b"\x93NUMPY\x01\x00" + len(hdr).to_bytes(2, "little") + hdr.encode("latin1") + vals.tobytes(), vals


def build_synthetic(members, fmt):
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w", format=fmt) as tf:
        for name, data in members:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = 1701546920.25
            tf.addfile(ti, io.BytesIO(data))
    return bio.getvalue()


def cmd_selftest(_args):
    long_dir = "large/10001/" + "a" * 70 + "_librivox_64kb_mp3/"
    members = []
    expect = []
    for i, t in enumerate([1500, 900, 2250, 1200]):
        name = (long_dir if i % 2 else "large/6454/b_mp3/") + f"chap_{i:03d}{SUFFIX}"
        data, vals = make_npy(t, i)
        members.append((name, data))
        expect.append((name, t, vals))
    for fmt in (tarfile.PAX_FORMAT, tarfile.GNU_FORMAT):
        # PAX: long names via 'x' path= records; GNU: 'L' entries and 'ustar  ' magic
        buf = build_synthetic(members, fmt)
        got = list(walk_ustar(buf))
        assert [g[0] for g in got] == [e[0] for e in expect], (fmt, [g[0] for g in got])
        for (path, off, size), (name, t, vals) in zip(got, expect):
            tt, body = parse_npy(buf[off:off + size])
            assert tt == t
            rows = split_rows(body, t)
            for k in range(N_CODEBOOKS):
                assert list(rows[k][1]) == list(vals[k * t:(k + 1) * t])
        assert walk_ustar.last_truncated is None
        # truncation: cut inside the last member's data -> last member dropped
        _, off_last, _ = got[-1]
        cut = buf[:off_last + 100]
        got2 = list(walk_ustar(cut))
        assert [g[0] for g in got2] == [e[0] for e in expect[:-1]]
        assert walk_ustar.last_truncated == expect[-1][0], walk_ustar.last_truncated
        # truncation inside a header
        got3 = list(walk_ustar(buf[:got[1][1] - 300]))
        assert [g[0] for g in got3] == [expect[0][0]], got3
    # bad checksum is fatal
    buf = bytearray(build_synthetic(members, tarfile.PAX_FORMAT))
    buf[0] ^= 1
    try:
        list(walk_ustar(bytes(buf)))
        raise AssertionError("checksum corruption not detected")
    except ValueError:
        pass
    # NPY rejections
    for bad in (make_npy(10, 0, descr="<u2")[0], make_npy(10, 0, shape=(3, 10))[0],
                make_npy(10, 0)[0][:-2]):
        try:
            parse_npy(bad)
            raise AssertionError("bad NPY accepted")
        except ValueError:
            pass
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-card")
    p.add_argument("--readme", required=True)
    p = sub.add_parser("check-range")
    p.add_argument("--file", required=True)
    p.add_argument("--subset", required=True)
    p = sub.add_parser("build")
    p.add_argument("--shards", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-card": cmd_check_card, "check-range": cmd_check_range,
     "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
