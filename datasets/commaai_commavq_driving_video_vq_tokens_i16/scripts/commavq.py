#!/usr/bin/env python3
"""commaVQ VQ-VAE token segments -> raw little-endian int16 samples.

Pure standard library. Subcommands:
  selftest      synthetic tar.gz round trip for both parsers
  check-card    dataset card / _info.json identity and license
  check-archive cheap semantic check of the first members of the shard
  build         stream data-0000.tar.gz with tarfile, emit samples + index
  verify        re-derive with an independent hand-written tar/NPY parser
                and compare every sample byte and index field

Selection rule (shared by build and verify): walk the shard in tar order,
consider only members whose name ends in '.token.npy'; a member must carry an
NPY v1/v2 header with descr '<i2', fortran_order False, shape (1200, 8, 16),
a body of exactly 307,200 bytes, and every value in 0..1023 (anything else is
fatal). A valid segment is *excluded* (recorded, never fatal) when it has
fewer than MIN_DISTINCT distinct tokens or when its body duplicates an
already-kept segment. The first TARGET_COUNT kept segments become samples.
"""
import argparse
import ast
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys
import tarfile
import zlib
from array import array

DATASET_ID = "commaai_commavq_driving_video_vq_tokens_i16"
SERIES_ID = "commavq_vq_tokens_i16"
SHAPE = (1200, 8, 16)
VALUE_COUNT = 1200 * 8 * 16
BODY_BYTES = VALUE_COUNT * 2
CODEBOOK_MAX = 1023
MIN_DISTINCT = 100
TARGET_COUNT = 1000
SHARD_TOKEN_MEMBERS = 2500
TOKEN_SUFFIX = ".token.npy"
NAME_RE = re.compile(r"^([0-9a-f]{32})_([0-9]+)\.token\.npy$")


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def to_int16_le(body):
    a = array("h")
    a.frombytes(body)
    if sys.byteorder != "little":
        a.byteswap()
    return a


# ---------------------------------------------------------------- build parser
def parse_npy_build(raw, name):
    """NPY parser used by build (literal_eval of the header dict)."""
    if raw[:6] != b"\x93NUMPY":
        raise ValueError(f"{name}: bad NPY magic")
    major = raw[6]
    if major == 1:
        hlen = struct.unpack("<H", raw[8:10])[0]
        start = 10
    elif major in (2, 3):
        hlen = struct.unpack("<I", raw[8:12])[0]
        start = 12
    else:
        raise ValueError(f"{name}: unsupported NPY version {major}")
    header = raw[start:start + hlen].decode("latin1")
    d = ast.literal_eval(header.strip())
    if not isinstance(d, dict):
        raise ValueError(f"{name}: NPY header is not a dict")
    if d.get("descr") != "<i2":
        raise ValueError(f"{name}: descr {d.get('descr')!r} != '<i2'")
    if d.get("fortran_order") is not False:
        raise ValueError(f"{name}: fortran_order {d.get('fortran_order')!r}")
    if tuple(d.get("shape", ())) != SHAPE:
        raise ValueError(f"{name}: shape {d.get('shape')!r} != {SHAPE}")
    body = raw[start + hlen:]
    if len(body) != BODY_BYTES:
        raise ValueError(f"{name}: body {len(body)} bytes != {BODY_BYTES}")
    return body


def segment_stats(body, name, full=True):
    a = to_int16_le(body)
    lo, hi = min(a), max(a)
    if lo < 0 or hi > CODEBOOK_MAX:
        raise ValueError(f"{name}: token range [{lo},{hi}] outside 0..{CODEBOOK_MAX}")
    distinct = len(set(a))
    st = {"min": lo, "max": hi, "distinct_tokens": distinct}
    if full:
        n = len(a)
        same128 = sum(1 for x, y in zip(a, a[128:]) if x == y)
        same1 = sum(1 for x, y in zip(a, a[1:]) if x == y)
        st["frac_equal_prev_frame"] = round(same128 / (n - 128), 6)
        st["frac_equal_prev_token"] = round(same1 / (n - 1), 6)
        st["zlib9_ratio"] = round(len(body) / len(zlib.compress(body, 9)), 4)
    return st


def iter_token_members_tarfile(archive_path):
    """Yield (ordinal_among_all_members, name, raw_bytes or None) via tarfile."""
    with tarfile.open(archive_path, mode="r|gz") as tf:
        for i, m in enumerate(tf):
            if not m.isfile():
                raise ValueError(f"unexpected non-file member {m.name!r} type {m.type!r}")
            if m.name.endswith(TOKEN_SUFFIX):
                yield i, m.name, tf.extractfile(m).read()
            else:
                yield i, m.name, None


# --------------------------------------------------------------- verify parser
def parse_npy_verify(raw, name):
    """Independent NPY parser used by verify (regex on the header text)."""
    if len(raw) < 10 or raw[0] != 0x93 or raw[1:6] != b"NUMPY":
        raise ValueError(f"{name}: bad NPY magic")
    if raw[6] == 1:
        hlen = raw[8] | (raw[9] << 8)
        off = 10
    elif raw[6] in (2, 3):
        hlen = raw[8] | (raw[9] << 8) | (raw[10] << 16) | (raw[11] << 24)
        off = 12
    else:
        raise ValueError(f"{name}: unsupported NPY version")
    text = raw[off:off + hlen].decode("latin1")
    if (off + hlen) % 16 != 0 or not text.endswith("\n"):
        raise ValueError(f"{name}: NPY header not 16-aligned / newline-terminated")
    m_descr = re.search(r"'descr':\s*'([^']*)'", text)
    m_fort = re.search(r"'fortran_order':\s*(True|False)", text)
    m_shape = re.search(r"'shape':\s*\(([^)]*)\)", text)
    if not (m_descr and m_fort and m_shape):
        raise ValueError(f"{name}: NPY header fields missing")
    shape = tuple(int(s) for s in m_shape.group(1).split(",") if s.strip())
    if m_descr.group(1) != "<i2" or m_fort.group(1) != "False" or shape != SHAPE:
        raise ValueError(f"{name}: NPY header {text.strip()!r} rejected")
    body = raw[off + hlen:]
    if len(body) != BODY_BYTES:
        raise ValueError(f"{name}: body {len(body)} bytes != {BODY_BYTES}")
    return body


def iter_token_members_raw(archive_path):
    """Hand-written ustar walker over the gzip stream (no tarfile module)."""
    with gzip.open(archive_path, "rb") as g:
        ordinal = 0
        long_name = None
        zero_blocks = 0
        while True:
            hdr = g.read(512)
            if len(hdr) == 0:
                break
            if len(hdr) != 512:
                raise ValueError("truncated tar header")
            if hdr == b"\0" * 512:
                zero_blocks += 1
                if zero_blocks >= 2:
                    break
                continue
            stored = sum(hdr[:148]) + 8 * 32 + sum(hdr[156:])
            chk = int(hdr[148:156].split(b"\0")[0].strip() or b"0", 8)
            if stored != chk:
                raise ValueError(f"tar header checksum mismatch at member {ordinal}")
            name = hdr[0:100].split(b"\0")[0].decode("utf-8")
            prefix = hdr[345:500].split(b"\0")[0].decode("utf-8") if hdr[257:262] == b"ustar" else ""
            if prefix:
                name = prefix + "/" + name
            size = int(hdr[124:136].split(b"\0")[0].strip() or b"0", 8)
            typeflag = hdr[156:157]
            padded = (size + 511) // 512 * 512
            data = g.read(padded)
            if len(data) != padded:
                raise ValueError("truncated tar member data")
            data = data[:size]
            if typeflag == b"L":
                long_name = data.split(b"\0")[0].decode("utf-8")
                continue
            if typeflag == b"x":
                for rec in data.decode("utf-8").splitlines():
                    if " path=" in rec:
                        long_name = rec.split(" path=", 1)[1]
                continue
            if typeflag not in (b"0", b"\0"):
                raise ValueError(f"unexpected tar typeflag {typeflag!r} for {name!r}")
            if long_name is not None:
                name, long_name = long_name, None
            if name.endswith(TOKEN_SUFFIX):
                yield ordinal, name, data
            else:
                yield ordinal, name, None
            ordinal += 1


# ----------------------------------------------------------------- selection
def select(members, parse_npy, full_stats):
    kept, excluded = [], []
    seen = {}
    token_members = 0
    total_members = 0
    for ordinal, name, raw in members:
        total_members += 1
        if raw is None:
            continue
        token_members += 1
        if not NAME_RE.match(os.path.basename(name)):
            raise ValueError(f"unexpected token member name {name!r}")
        body = parse_npy(raw, name)
        if len(kept) >= TARGET_COUNT:
            continue  # parsed/validated only (header + length) beyond the subset
        st = segment_stats(body, name, full=full_stats)
        digest = hashlib.sha256(body).hexdigest()
        rec = {"member": name, "member_ordinal": ordinal, "token_member_ordinal": token_members - 1,
               "sha256": digest, **st}
        if st["distinct_tokens"] < MIN_DISTINCT:
            rec["reason"] = f"distinct_tokens<{MIN_DISTINCT}"
            excluded.append(rec)
            continue
        if digest in seen:
            rec["reason"] = f"duplicate_of:{seen[digest]}"
            excluded.append(rec)
            continue
        seen[digest] = name
        kept.append((rec, body))
    return kept, excluded, token_members, total_members


def sample_rel(rank, member):
    stem = os.path.basename(member)[: -len(TOKEN_SUFFIX)]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{rank:04d}_{stem}.bin"


def index_row(rank, rec):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(rank, rec["member"]),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": BODY_BYTES,
        "value_count": VALUE_COUNT,
        "shape": list(SHAPE),
        "axes": ["frame_20fps", "token_row", "token_col"],
        "source_member": rec["member"],
        "segment_name": os.path.basename(rec["member"])[: -len(TOKEN_SUFFIX)],
        "member_ordinal": rec["member_ordinal"],
        "token_member_ordinal": rec["token_member_ordinal"],
        "min": rec["min"],
        "max": rec["max"],
        "distinct_tokens": rec["distinct_tokens"],
        "sha256": rec["sha256"],
    }


# ------------------------------------------------------------------ commands
def cmd_build(args):
    kept, excluded, token_members, total_members = select(
        iter_token_members_tarfile(args.archive), parse_npy_build, full_stats=True)
    check_counts(kept, token_members, total_members)
    sdir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(sdir, f))
    rows = []
    agg = hashlib.sha256()
    for rank, (rec, body) in enumerate(kept):
        row = index_row(rank, rec)
        row.update({k: rec[k] for k in ("frac_equal_prev_frame", "frac_equal_prev_token", "zlib9_ratio")})
        path = os.path.join(args.data_root, row["sample_path"])
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(body)
        os.replace(tmp, path)
        agg.update(body)
        rows.append(row)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index + ".tmp", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)

    def med(key):
        v = sorted(r[key] for r in rows)
        return v[len(v) // 2]
    stats = {
        "dataset_id": DATASET_ID,
        "archive_members": total_members,
        "archive_token_members": token_members,
        "kept_samples": len(rows),
        "excluded": excluded,
        "total_values": len(rows) * VALUE_COUNT,
        "total_bytes": len(rows) * BODY_BYTES,
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "median_distinct_tokens": med("distinct_tokens"),
        "min_distinct_tokens": min(r["distinct_tokens"] for r in rows),
        "median_frac_equal_prev_frame": med("frac_equal_prev_frame"),
        "median_frac_equal_prev_token": med("frac_equal_prev_token"),
        "median_zlib9_ratio": med("zlib9_ratio"),
        "aggregate_sha256": agg.hexdigest(),
        "last_kept_member_ordinal": rows[-1]["member_ordinal"],
    }
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded_count={len(excluded)}")


def check_counts(kept, token_members, total_members):
    if len(kept) != TARGET_COUNT:
        raise ValueError(f"kept {len(kept)} segments, expected {TARGET_COUNT}")
    if token_members != SHARD_TOKEN_MEMBERS:
        raise ValueError(f"shard has {token_members} token members, expected {SHARD_TOKEN_MEMBERS}")
    if total_members != 3 * SHARD_TOKEN_MEMBERS:
        raise ValueError(f"shard has {total_members} members, expected {3 * SHARD_TOKEN_MEMBERS}")


def cmd_verify(args):
    kept, excluded, token_members, total_members = select(
        iter_token_members_raw(args.archive), parse_npy_verify, full_stats=False)
    check_counts(kept, token_members, total_members)
    with open(args.index) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    if len(rows) != len(kept):
        die(f"index has {len(rows)} rows, re-derivation has {len(kept)}")
    sdir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    if len(on_disk) != len(kept):
        die(f"{len(on_disk)} .bin files on disk, expected {len(kept)}")
    agg = hashlib.sha256()
    digests = set()
    total_bytes = 0
    for rank, ((rec, body), row) in enumerate(zip(kept, rows)):
        exp = index_row(rank, rec)
        for k, v in exp.items():
            if row.get(k) != v:
                die(f"index row {rank} field {k}: {row.get(k)!r} != {v!r}")
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            data = fh.read()
        if data != body:
            die(f"sample bytes differ from re-derived segment: {row['sample_path']}")
        if os.path.getsize(path) != row["sample_size_bytes"]:
            die(f"size mismatch {path}")
        a = to_int16_le(data)
        # independent degeneracy checks on the stored bytes
        if len(set(a)) < MIN_DISTINCT:
            die(f"degenerate segment {path}")
        if a[:128 * 600] == a[128 * 600:]:
            die(f"segment halves identical (frozen video?) {path}")
        if row["sha256"] in digests:
            die(f"duplicate sample payload {path}")
        digests.add(row["sha256"])
        agg.update(data)
        total_bytes += len(data)
    with open(args.stats) as fh:
        stats = json.load(fh)
    if stats["aggregate_sha256"] != agg.hexdigest():
        die("aggregate sha256 mismatch vs build stats")
    if [e["member"] for e in stats["excluded"]] != [e["member"] for e in excluded]:
        die("excluded set differs between build and verify")
    if len({r["segment_name"] for r in rows}) != len(rows):
        die("duplicate segment names")
    gmin = min(r["min"] for r in rows)
    gmax = max(r["max"] for r in rows)
    if gmin != 0 or gmax != CODEBOOK_MAX:
        die(f"global range [{gmin},{gmax}] does not span the codebook")
    if args.expect_count is not None and len(rows) != args.expect_count:
        die(f"sample count {len(rows)} != manifest {args.expect_count}")
    if args.expect_bytes is not None and total_bytes != args.expect_bytes:
        die(f"total bytes {total_bytes} != manifest {args.expect_bytes}")
    print(f"verify_ok samples={len(rows)} values={len(rows) * VALUE_COUNT} bytes={total_bytes} "
          f"excluded={len(excluded)} token_members={token_members} aggregate_sha256={agg.hexdigest()}")


def cmd_check_card(args):
    text = open(args.readme, encoding="utf-8").read()
    fm = text.split("---")
    if not text.startswith("---") or len(fm) < 3 or not re.search(r"^license:\s*mit\s*$", fm[1], re.M):
        die("dataset card does not declare 'license: mit' in its YAML front matter")
    if "1200x8x16" not in text or "int16" not in text:
        die("dataset card no longer describes 1200x8x16 int16 segments")
    info = json.load(open(args.info))
    tr = info["splits"]["train"]
    if tr["filenames"][0] != "data-0000.tar.gz" or tr["shard_lengths"][0] != SHARD_TOKEN_MEMBERS:
        die("_info.json does not list data-0000.tar.gz with 2500 segments")
    print("card_ok license=mit shard0_segments=%d" % tr["shard_lengths"][0])


def cmd_check_archive(args):
    n = 0
    for ordinal, name, raw in iter_token_members_raw(args.archive):
        if raw is None:
            continue
        body = parse_npy_verify(raw, name)
        segment_stats(body, name, full=False)
        n += 1
        if n >= 5:
            break
    if n < 5:
        die("archive yielded fewer than 5 token members")
    print(f"archive_head_ok token_members_checked={n}")


# ------------------------------------------------------------------ selftest
def _npy(body, descr="<i2", fortran=False, shape=SHAPE, version=1):
    d = "{'descr': '%s', 'fortran_order': %s, 'shape': %s, }" % (descr, fortran, repr(tuple(shape)))
    pre = 10 if version == 1 else 12
    pad = (64 - (pre + len(d) + 1) % 64) % 64  # numpy aligns headers to 64 bytes
    h = (d + " " * pad + "\n").encode("latin1")
    if version == 1:
        return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(h)) + h + body
    return b"\x93NUMPY\x02\x00" + struct.pack("<I", len(h)) + h + body


def _body(seed, distinct=1024):
    a = array("h", [((i * 2654435761 + seed * 97) >> 7) % distinct for i in range(VALUE_COUNT)])
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def _targz(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        for name, data in members:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def cmd_selftest(args):
    import tempfile
    global TARGET_COUNT, SHARD_TOKEN_MEMBERS
    h = "0123456789abcdef0123456789abcdef"
    good1, good2, low = _body(1), _body(2), _body(3, distinct=50)
    members = []
    for i, body in enumerate([good1, low, good1, good2]):  # good, degenerate, duplicate, good
        stem = f"{h}_{i}"
        members.append((stem + ".token.npy", _npy(body, version=1 if i % 2 == 0 else 2)))
        members.append((stem + ".pose.npy", b"\x93NUMPYxx"))
        members.append((stem + ".json", b"{}"))
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.tar.gz")
        open(p, "wb").write(_targz(members))
        TARGET_COUNT, SHARD_TOKEN_MEMBERS = 2, 4
        a = select(iter_token_members_tarfile(p), parse_npy_build, True)
        b = select(iter_token_members_raw(p), parse_npy_verify, False)
        assert [r["member"] for r, _ in a[0]] == [f"{h}_0.token.npy", f"{h}_3.token.npy"], a[0]
        assert [r["member"] for r, _ in a[0]] == [r["member"] for r, _ in b[0]]
        assert [x[1] for x in a[0]] == [good1, good2] == [x[1] for x in b[0]]
        assert [e["member"] for e in a[1]] == [e["member"] for e in b[1]] == [f"{h}_1.token.npy", f"{h}_2.token.npy"]
        assert a[2] == b[2] == 4 and a[3] == b[3] == 12
        # rejections
        bad = [
            _npy(good1, descr="<u2"), _npy(good1, fortran=True), _npy(good1, shape=(1200, 16, 8)),
            _npy(good1[:-2]), _npy(good1 + b"\0\0"), b"NOTNUMPY" + good1,
        ]
        for raw in bad:
            for parser in (parse_npy_build, parse_npy_verify):
                try:
                    parser(raw, "bad")
                except (ValueError, SyntaxError):
                    pass
                else:
                    raise AssertionError("parser accepted invalid NPY")
        hi = array("h", [0] * VALUE_COUNT)
        hi[5] = 1024
        neg = array("h", [0] * VALUE_COUNT)
        neg[7] = -1
        for arr in (hi, neg):
            try:
                segment_stats(arr.tobytes(), "range")
            except ValueError:
                pass
            else:
                raise AssertionError("range check accepted invalid token")
        # NPY header layout matches what numpy writes (128-byte header for v1)
        assert len(_npy(good1)) - BODY_BYTES == 128
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-card")
    c.add_argument("--readme", required=True)
    c.add_argument("--info", required=True)
    c = sub.add_parser("check-archive")
    c.add_argument("--archive", required=True)
    for name in ("build", "verify"):
        c = sub.add_parser(name)
        c.add_argument("--archive", required=True)
        c.add_argument("--data-root", required=True)
        c.add_argument("--index", required=True)
        c.add_argument("--stats", required=True)
        if name == "verify":
            c.add_argument("--expect-count", type=int)
            c.add_argument("--expect-bytes", type=int)
    args = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "check-card": cmd_check_card, "check-archive": cmd_check_archive,
         "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (ValueError, OSError, KeyError, EOFError, zlib.error, tarfile.TarError) as e:
        die(str(e))


if __name__ == "__main__":
    main()
