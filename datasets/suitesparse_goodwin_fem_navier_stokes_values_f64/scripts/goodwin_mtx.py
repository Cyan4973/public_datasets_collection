#!/usr/bin/env python3
"""SuiteSparse Goodwin finite-element Navier-Stokes Newton matrices: validation, build, verification.

Pure standard library. Subcommands:
  list            print '<name> <tar_gz_bytes>' for every pinned tarball
  check-download  validate downloaded tarballs (size, R2 ETag, member list, banner, headers, size line)
  build           decode every pinned matrix, apply the precision / duplicate rules, emit '<d' samples
  verify          independently re-derive every matrix, every decision, the samples, index and totals
  selftest        exercise both decoders and both rule implementations on synthetic tarballs

Scope. The ten 2018 Goodwin_<NNN> matrices (Ralph Goodwin, UIUC): finite-element discretizations of
the Navier-Stokes and similar transport equations, one geometry family at ten mesh resolutions. Each
tarball <name>.tar.gz holds exactly one file <name>/<name>.mtx ('coordinate real general', every
nonzero stored, no explicit zeros: ssstats nnz == stored entries). One record = one matrix = one
sample, written as the value column in file (column-major) order.

The two 1995 Goodwin-group matrices are not pinned (probe evidence in README.md): 'goodwin' is
float32-precision (all values are <= 4-significant-digit decimals; float32 share 1.00) and 'rim' is a
single matrix of 16-digit dense mantissas in a different compression regime (zlib about 2x versus
23-32x for the mesh family).

Rules, applied in pinned rule order (largest matrix first), build and verify implement each one
independently:
  1. precision: exclude a record when >= F32_SHARE_LIMIT of its non-trivial values (nonzero and
     |x| != 1) equal the binary64 decoding of the shortest decimal that round-trips float32(x).
  2. identical: drop a record whose '<d' stream is byte-identical to an earlier kept record.
  3. containment: drop a record when >= CONTAIN_LIMIT of its nonzero values, as a multiset of binary64
     bit patterns, are contained in the nonzero-value multiset of one earlier kept record. The rule
     order is largest first, so a coarse mesh nested inside a finer one would be caught.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import re
import struct
import sys
import tarfile
import tempfile
import tomllib
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from pathlib import Path

DATASET_ID = "suitesparse_goodwin_fem_navier_stokes_values_f64"
SERIES_ID = "goodwin_fem_navier_stokes_matrix_values_f64"
GROUP = "Goodwin"
BANNER = "%%MatrixMarket matrix coordinate real general"
KIND = "computational fluid dynamics"
DATE = "2018"
AUTHOR = "R. Goodwin"
R2_PART_BYTES = 8 * 1024 * 1024
F32_SHARE_LIMIT = 0.50
CONTAIN_LIMIT = 0.50
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
MAX_SIG_DIGITS = 17
EXPECTED_TARBALLS = 10
EXPECTED_TAR_BYTES = 67077312
EXPECTED_VALUES = 13076206

# Source: https://sparse.tamu.edu/files/ssstats.csv (dated 31-Oct-2023), group Goodwin rows;
# id = SuiteSparse matrix id (ssstats row number), n = rows = cols, nnz = listed nonzeros = stored
# entries. tar_bytes and ETag from HEAD on the R2 redirect target
# https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/Goodwin/<name>.tar.gz
# (Last-Modified 2026-11-25), probed 2026-12-20. ETag: plain MD5, or for multipart objects the
# MD5 of the concatenated 8 MiB part MD5s with a -<parts> suffix.
# (name, id, n, nnz, tar_bytes, etag)
MATRICES = [
    ("Goodwin_010", 2817, 1182, 32282, 164731, "2c9ec65b9ca60dbf8ef30e991b38b351"),
    ("Goodwin_013", 2818, 1965, 56069, 287832, "fb543ef1ba12f70a5b150e15b23d4d05"),
    ("Goodwin_017", 2819, 3317, 97773, 497151, "8c5a42bd53c02344b43dfe8f8680b9d3"),
    ("Goodwin_023", 2820, 6005, 182168, 936228, "ebc7358a994f392f35fb8263d8670a37"),
    ("Goodwin_030", 2821, 10142, 312814, 1598389, "99e66ab7c8ae5788a31e6a40340a21ed"),
    ("Goodwin_040", 2822, 17922, 561677, 2882792, "950d0fef6f6a56cf7570b8bf8f176f57"),
    ("Goodwin_054", 2823, 32510, 1030878, 5272753, "e08b0013d819eed7479b9ee61c668d2e"),
    ("Goodwin_071", 2824, 56021, 1797934, 9369192, "cb1f9f7b9d271e3879b9b125abef4565-2"),
    ("Goodwin_095", 2825, 100037, 3226066, 16592108, "dd0835461409f3ae6dc91a6f868b1b4f-2"),
    ("Goodwin_127", 2826, 178437, 5778545, 29476136, "2c28b9829976868adf65771ad8d23bdf-4"),
]
# Rule order: largest stored-entry count first (a smaller mesh is tested against every larger kept one).
RULE_ORDER = [m[0] for m in sorted(MATRICES, key=lambda m: -m[3])]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def matrix_table(matrices=None) -> dict:
    return {m[0]: dict(zip(("name", "id", "n", "nnz", "tar_bytes", "etag"), m)) for m in (matrices or MATRICES)}


def tar_file_name(name: str) -> str:
    return f"{GROUP}__{name}.tar.gz"


def sample_name(meta: dict) -> str:
    return f"{meta['id']}_{meta['name']}.f64"


# ----------------------------------------------------------------------------------------------
# download validation


def r2_etag(path: Path, parts_hint: str) -> str:
    if "-" not in parts_hint:
        h = hashlib.md5()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = []
    with path.open("rb") as f:
        while True:
            part = f.read(R2_PART_BYTES)
            if not part:
                break
            digests.append(hashlib.md5(part).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def open_member(tf: tarfile.TarFile, name: str):
    """Return (member_fileobj, finish) for the single <name>/<name>.mtx member; finish() asserts no
    other regular members follow. A directory entry '<name>' is tolerated."""
    want = f"{name}/{name}.mtx"
    while True:
        m = tf.next()
        if m is None:
            fail(f"{name}: tarball has no member {want}")
        if m.isdir() and m.name.rstrip("/") == name:
            continue
        if m.name != want or not m.isfile():
            fail(f"{name}: unexpected tar member {m.name!r} (want only {want})")
        break

    def finish():
        while True:
            extra = tf.next()
            if extra is None:
                return
            if not (extra.isdir() and extra.name.rstrip("/") == name):
                fail(f"{name}: unexpected extra tar member {extra.name!r}")

    return tf.extractfile(m), finish


def parse_header_lines(lines: list[str], meta: dict) -> None:
    """lines: header comment lines (banner first) plus the size line last."""
    name = meta["name"]
    if lines[0].rstrip() != BANNER:
        fail(f"{name}: banner {lines[0].rstrip()!r} != {BANNER!r}")
    fields = {}
    for ln in lines[1:-1]:
        if not ln.startswith("%"):
            fail(f"{name}: non-comment line inside header: {ln!r}")
        mt = re.match(r"%\s*(name|id|kind|date|author):\s*(.*?)\s*$", ln)
        if mt and mt.group(1) not in fields:
            fields[mt.group(1)] = mt.group(2)
    expect = {"name": f"{GROUP}/{name}", "id": str(meta["id"]), "kind": KIND, "date": DATE, "author": AUTHOR}
    for k, v in expect.items():
        if fields.get(k) != v:
            fail(f"{name}: header '% {k}:' is {fields.get(k)!r}, expected {v!r}")
    size = lines[-1].split()
    if size != [str(meta["n"]), str(meta["n"]), str(meta["nnz"])]:
        fail(f"{name}: size line {lines[-1].strip()!r} != '{meta['n']} {meta['n']} {meta['nnz']}'")


def read_header(fobj, meta: dict) -> list[str]:
    lines = []
    while True:
        raw = fobj.readline()
        if not raw:
            fail(f"{meta['name']}: file ends inside header")
        ln = raw.decode("ascii").rstrip("\r\n")
        lines.append(ln)
        if not ln.startswith("%"):
            break
        if len(lines) > 200:
            fail(f"{meta['name']}: header longer than 200 lines")
    parse_header_lines(lines, meta)
    return lines


def check_one(downloads: Path, meta: dict) -> None:
    path = downloads / tar_file_name(meta["name"])
    if not path.is_file():
        fail(f"missing {path}")
    size = path.stat().st_size
    if size != meta["tar_bytes"]:
        fail(f"{meta['name']}: size {size} != pinned {meta['tar_bytes']}")
    etag = r2_etag(path, meta["etag"])
    if etag != meta["etag"]:
        fail(f"{meta['name']}: R2 ETag {etag} != pinned {meta['etag']}")
    with tarfile.open(path, "r:gz") as tf:
        fobj, _finish = open_member(tf, meta["name"])
        read_header(fobj, meta)


def cmd_check_download(args) -> int:
    downloads = Path(args.downloads)
    table = matrix_table()
    names = [args.name] if args.name else [m[0] for m in MATRICES]
    for name in names:
        if name not in table:
            fail(f"unknown matrix {name}")
        check_one(downloads, table[name])
        print(f"check_ok {name} bytes={table[name]['tar_bytes']} etag={table[name]['etag']}")
    if not args.name:
        total = sum(m[4] for m in MATRICES)
        if len(MATRICES) != EXPECTED_TARBALLS or total != EXPECTED_TAR_BYTES:
            fail("pinned table drifted from EXPECTED_TARBALLS / EXPECTED_TAR_BYTES")
        print(f"check_download_ok tarballs={len(MATRICES)} bytes={total}")
    return 0


# ----------------------------------------------------------------------------------------------
# primary decoder (build): line-streamed, token cache, Decimal re-render check


def sig_digits(tok: str) -> int:
    t = tok.lstrip("+-")
    mant = re.split(r"[eEdD]", t)[0].replace(".", "").lstrip("0").rstrip("0")
    return max(1, len(mant))


def token_value(tok: str) -> float:
    """float(tok), asserting the token is exactly the rendering of the decoded double at the token's own
    significant-digit count (so no decimal information is lost)."""
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", tok):
        fail(f"malformed value token {tok!r}")
    x = float(tok)
    if not math.isfinite(x):
        fail(f"non-finite value token {tok!r}")
    d = sig_digits(tok)
    if d > MAX_SIG_DIGITS:
        fail(f"value token {tok!r} has {d} > {MAX_SIG_DIGITS} significant digits")
    if x != 0.0 and Decimal("%.*e" % (d - 1, x)) != Decimal(tok):
        fail(f"value token {tok!r} does not re-render from its binary64 value {x!r}")
    return x


def decode_build(fobj, meta: dict) -> tuple[array.array, dict]:
    name, n, nnz = meta["name"], meta["n"], meta["nnz"]
    read_header(fobj, meta)
    vals = array.array("d")
    cache: dict[str, float] = {}
    last_i, last_j = 0, 0
    zeros = 0
    text = io.TextIOWrapper(fobj, encoding="ascii", newline=None)
    for ln in text:
        parts = ln.split()
        if not parts:
            continue
        if len(parts) != 3:
            fail(f"{name}: entry line with {len(parts)} fields: {ln!r}")
        i, j = int(parts[0]), int(parts[1])
        if not (1 <= i <= n and 1 <= j <= n):
            fail(f"{name}: index ({i},{j}) out of bounds 1..{n}")
        if j < last_j or (j == last_j and i <= last_i):
            fail(f"{name}: entries not in strict column-major order at ({i},{j}) after ({last_i},{last_j})")
        last_i, last_j = i, j
        tok = parts[2]
        x = cache.get(tok)
        if x is None:
            x = token_value(tok)
            cache[tok] = x
        if x == 0.0:
            zeros += 1
        vals.append(x)
    if len(vals) != nnz:
        fail(f"{name}: {len(vals)} stored entries != header/pinned nnz {nnz}")
    if zeros:
        fail(f"{name}: {zeros} explicit stored zeros, but ssstats lists nnz == stored entries")
    if sys.byteorder != "little":
        vals.byteswap()
    return vals, {"distinct_tokens": len(cache)}


def f32_shortest_value(x: float) -> float:
    b = struct.unpack("<f", struct.pack("<f", x))[0] if abs(x) < 3.4e38 else math.inf
    if not math.isfinite(b):
        return math.nan
    for d in range(1, 10):
        s = "%.*g" % (d, b)
        if struct.unpack("<f", struct.pack("<f", float(s)))[0] == b:
            return float(s)
    return b


def record_stats(raw: bytes) -> dict:
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    counts = collections.Counter(vals)
    nontrivial = {v: c for v, c in counts.items() if v != 0.0 and abs(v) != 1.0}
    nt_total = sum(nontrivial.values())
    f32_hits = sum(c for v, c in nontrivial.items() if f32_shortest_value(v) == v)
    top_value, top_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    stored_min = min(vals)
    stored_max = max(vals)
    return {
        "value_count": len(vals),
        "distinct_values": len(counts),
        "f32_share": round(f32_hits / nt_total, 6) if nt_total else 1.0,
        "top_value": top_value,
        "top_share": round(top_count / len(vals), 6),
        "negative_count": sum(c for v, c in counts.items() if v < 0),
        "positive_count": sum(c for v, c in counts.items() if v > 0),
        "min": stored_min,
        "max": stored_max,
    }


def nonzero_bits_counter(raw: bytes) -> collections.Counter:
    c = collections.Counter(q for (q,) in struct.iter_unpack("<Q", raw))
    c.pop(0, None)
    c.pop(1 << 63, None)
    return c


def containment(a: collections.Counter, b: collections.Counter) -> float:
    tot = sum(a.values())
    if not tot:
        return 1.0
    return sum(min(c, b.get(k, 0)) for k, c in a.items()) / tot


def decide_build(records: dict) -> dict:
    """records: name -> {'raw': bytes, 'stats': dict}. Returns name -> decision dict."""
    decisions = {}
    kept: list[tuple[str, str, collections.Counter]] = []
    for name in RULE_ORDER:
        if name not in records:
            continue
        rec = records[name]
        st = rec["stats"]
        sha = hashlib.sha256(rec["raw"]).hexdigest()
        if st["f32_share"] >= F32_SHARE_LIMIT:
            decisions[name] = {"decision": "excluded_precision", "f32_share": st["f32_share"]}
            continue
        ident = next((k for k, ksha, _ in kept if ksha == sha), None)
        if ident:
            decisions[name] = {"decision": "dropped_identical", "reference": ident}
            continue
        bits = nonzero_bits_counter(rec["raw"])
        best, best_ref = 0.0, None
        for k, _ksha, kbits in kept:
            c = containment(bits, kbits)
            if c > best:
                best, best_ref = c, k
        if best >= CONTAIN_LIMIT:
            decisions[name] = {"decision": "dropped_contained", "reference": best_ref, "containment": round(best, 6)}
            continue
        decisions[name] = {"decision": "kept", "max_containment": round(best, 6), "max_containment_in": best_ref}
        kept.append((name, sha, bits))
    return decisions


def pairwise_containment(records: dict) -> dict:
    names = [m[0] for m in MATRICES if m[0] in records]
    bits = {n: nonzero_bits_counter(records[n]["raw"]) for n in names}
    return {a: {b: round(containment(bits[a], bits[b]), 4) for b in names if b != a} for a in names}


def cmd_build(args) -> int:
    downloads = Path(args.downloads)
    samples_root = Path(args.samples_dir)
    data_root = Path(args.data_root).resolve()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    series_dir = samples_root / SERIES_ID
    if series_dir.exists():
        for p in series_dir.glob("*.f64"):
            p.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    table = matrix_table()
    records = {}
    for name, meta in table.items():
        path = downloads / tar_file_name(name)
        check_one(downloads, meta)
        with tarfile.open(path, "r:gz") as tf:
            fobj, finish = open_member(tf, name)
            vals, info = decode_build(fobj, meta)
            finish()
        raw = vals.tobytes()
        st = record_stats(raw)
        st.update(info)
        records[name] = {"raw": raw, "stats": st}
        print(f"decoded {name} values={st['value_count']} distinct={st['distinct_values']} f32_share={st['f32_share']} top_share={st['top_share']}", flush=True)
    decisions = decide_build(records)
    pairwise = pairwise_containment(records)
    index_rows = []
    total_values = total_bytes = 0
    for name, meta in table.items():
        dec = decisions[name]
        print(f"decision {name} {json.dumps(dec, sort_keys=True)}")
        if dec["decision"] != "kept":
            continue
        raw = records[name]["raw"]
        st = records[name]["stats"]
        if st["top_share"] >= FILL_LIMIT or st["distinct_values"] < MIN_DISTINCT:
            fail(f"{name}: degenerate (top_share {st['top_share']}, distinct {st['distinct_values']})")
        out = series_dir / sample_name(meta)
        out.write_bytes(raw)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "min": st["min"],
            "max": st["max"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "suitesparse_id": meta["id"],
            "matrix_name": f"{GROUP}/{name}",
            "matrix_order": meta["n"],
            "source_member": f"{name}/{name}.mtx",
            "distinct_values": st["distinct_values"],
            "f32_share": st["f32_share"],
            "top_share": st["top_share"],
        })
        total_values += st["value_count"]
        total_bytes += len(raw)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats = {
        "dataset_id": DATASET_ID,
        "rules": {"f32_share_limit": F32_SHARE_LIMIT, "contain_limit": CONTAIN_LIMIT, "rule_order": RULE_ORDER},
        "records": {name: {"stats": records[name]["stats"], **decisions[name]} for name in table},
        "pairwise_nonzero_containment": pairwise,
        "kept_samples": len(index_rows),
        "kept_values": total_values,
        "kept_bytes": total_bytes,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    return 0


# ----------------------------------------------------------------------------------------------
# independent decoder (verify): whole-member bytes, regex, struct packing, Decimal float32 test

ENTRY_RE = re.compile(rb"^[ \t]*(\d+)[ \t]+(\d+)[ \t]+(\S+)[ \t]*\r?$", re.M)


def decode_verify(data: bytes, meta: dict) -> bytes:
    name, n, nnz = meta["name"], meta["n"], meta["nnz"]
    pos = 0
    header = []
    while True:
        end = data.index(b"\n", pos)
        ln = data[pos:end].decode("ascii").rstrip("\r")
        header.append(ln)
        pos = end + 1
        if not ln.startswith("%"):
            break
    parse_header_lines(header, meta)
    body = data[pos:]
    stripped = body.rstrip()
    nonblank = stripped.count(b"\n") + 1 if stripped else 0  # blank lines inside the body are not allowed
    out = bytearray()
    pack = struct.Struct("<d").pack
    seen: dict[bytes, bytes] = {}
    prev = (0, 0)
    count = 0
    for mt in ENTRY_RE.finditer(body):
        i, j = int(mt.group(1)), int(mt.group(2))
        if not (0 < i <= n and 0 < j <= n) or (j, i) <= (prev[1], prev[0]):
            fail(f"verify {name}: bad index/order at ({i},{j})")
        prev = (i, j)
        tok = mt.group(3)
        b = seen.get(tok)
        if b is None:
            s = tok.decode("ascii")
            dec = Decimal(s)
            x = float(dec)
            if not math.isfinite(x) or x == 0.0:
                fail(f"verify {name}: non-finite or zero token {s!r}")
            digits = len(dec.normalize().as_tuple().digits)
            if digits > MAX_SIG_DIGITS:
                fail(f"verify {name}: token {s!r} too long")
            with localcontext() as ctx:
                ctx.prec = digits
                ctx.rounding = ROUND_HALF_EVEN
                if +Decimal(x) != dec:
                    fail(f"verify {name}: token {s!r} not exact at its precision")
            b = pack(x)
            seen[tok] = b
        out += b
        count += 1
    if count != nnz or nonblank != nnz:
        fail(f"verify {name}: matched {count} / non-blank {nonblank} entry lines, expected {nnz}")
    return bytes(out)


def is_f32_precision_verify(x: float) -> bool:
    if abs(x) >= 3.4e38:
        return False
    b = array.array("f", [x])[0]
    exact = Decimal(b)
    for d in range(1, 10):
        with localcontext() as ctx:
            ctx.prec = d
            ctx.rounding = ROUND_HALF_EVEN
            cand = +exact
        if array.array("f", [float(cand)])[0] == b:
            return float(cand) == x
    return b == x


def nz_sorted(raw: bytes) -> list[int]:
    v = array.array("Q")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    return sorted(q for q in v if q & 0x7FFFFFFFFFFFFFFF)


def contained_share_verify(a_raw, b_raw) -> float:
    """Sorted-merge multiset intersection of nonzero bit patterns (bytes or pre-sorted lists)."""
    a = a_raw if isinstance(a_raw, list) else nz_sorted(a_raw)
    b = b_raw if isinstance(b_raw, list) else nz_sorted(b_raw)
    i = j = hit = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            hit += 1
            i += 1
            j += 1
        elif a[i] < b[j]:
            i += 1
        else:
            j += 1
    return hit / len(a) if a else 1.0


def f32_share_verify(raw: bytes) -> float:
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    distinct: dict[float, int] = {}
    for v in vals:
        if v != 0.0 and v != 1.0 and v != -1.0:
            distinct[v] = distinct.get(v, 0) + 1
    tot = sum(distinct.values())
    hits = sum(c for v, c in distinct.items() if is_f32_precision_verify(v))
    return hits / tot if tot else 1.0


def decide_verify(raws: dict) -> dict:
    out = {}
    kept: list[str] = []
    sorted_cache: dict[str, list[int]] = {}
    order = sorted(raws, key=lambda nm: -len(raws[nm]))
    for name in order:
        share = f32_share_verify(raws[name])
        if share >= F32_SHARE_LIMIT:
            out[name] = "excluded_precision"
            continue
        if any(raws[k] == raws[name] for k in kept):
            out[name] = "dropped_identical"
            continue
        mine = nz_sorted(raws[name])
        if any(contained_share_verify(mine, sorted_cache[k]) >= CONTAIN_LIMIT for k in kept):
            out[name] = "dropped_contained"
            continue
        out[name] = "kept"
        kept.append(name)
        sorted_cache[name] = mine
    return out


def cmd_verify(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root).resolve()
    table = matrix_table()
    raws = {}
    for name, meta in table.items():
        path = downloads / tar_file_name(name)
        if path.stat().st_size != meta["tar_bytes"]:
            fail(f"verify {name}: tarball size drift")
        with tarfile.open(path, "r:gz") as tf:
            names = [m.name for m in tf.getmembers() if m.isfile()]
            if names != [f"{name}/{name}.mtx"]:
                fail(f"verify {name}: member list {names}")
            data = tf.extractfile(f"{name}/{name}.mtx").read()
        raws[name] = decode_verify(data, meta)
        print(f"verify_decoded {name} values={len(raws[name]) // 8}", flush=True)
    decisions = decide_verify(raws)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    for name, dec in decisions.items():
        if stats["records"][name]["decision"] != dec:
            fail(f"verify {name}: decision {dec} != build {stats['records'][name]['decision']}")
    kept = [name for name in table if decisions[name] == "kept"]
    rows = [json.loads(ln) for ln in Path(args.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if [r["matrix_name"] for r in rows] != [f"{GROUP}/{n}" for n in kept]:
        fail(f"verify: index records {[r['matrix_name'] for r in rows]} != kept {kept}")
    required = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count", "float_format")
    hashes = set()
    total_bytes = total_values = 0
    series_dir = (Path(args.samples_dir) / SERIES_ID).resolve()
    on_disk = sorted(p.name for p in series_dir.glob("*"))
    if on_disk != sorted(sample_name(table[n]) for n in kept):
        fail(f"verify: sample files on disk {on_disk} do not match kept set")
    for row, name in zip(rows, kept):
        for k in required:
            if k not in row:
                fail(f"verify {name}: index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"verify {name}: index row type fields wrong")
        path = data_root / row["sample_path"]
        if path.parent.resolve() != series_dir:
            fail(f"verify {name}: sample path outside series dir")
        blob = path.read_bytes()
        if blob != raws[name]:
            fail(f"verify {name}: sample bytes differ from independent decode")
        sha = hashlib.sha256(blob).hexdigest()
        if sha != row["sha256"] or sha in hashes:
            fail(f"verify {name}: sha mismatch or duplicate sample")
        hashes.add(sha)
        n = len(blob) // 8
        if row["sample_size_bytes"] != len(blob) or row["value_count"] != n or n != table[name]["nnz"]:
            fail(f"verify {name}: size/count mismatch")
        vals = struct.unpack("<%dd" % n, blob)
        if not all(math.isfinite(v) for v in vals):
            fail(f"verify {name}: non-finite value")
        if row["min"] != min(vals) or row["max"] != max(vals):
            fail(f"verify {name}: min/max mismatch")
        counts = collections.Counter(vals)
        if len(counts) < MIN_DISTINCT:
            fail(f"verify {name}: only {len(counts)} distinct values")
        if max(counts.values()) / n >= FILL_LIMIT:
            fail(f"verify {name}: top value fill >= {FILL_LIMIT}")
        if not (any(v < 0 for v in counts) and any(v > 0 for v in counts)):
            fail(f"verify {name}: values not of mixed sign")
        total_bytes += len(blob)
        total_values += n
        print(f"verify_ok {name} values={n} distinct={len(counts)} top_share={max(counts.values()) / n:.4f}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("verify: manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"verify: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verify_done samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


# ----------------------------------------------------------------------------------------------
# selftest


def make_mtx(meta: dict, entries: list[tuple[int, int, str]], banner: str = BANNER, kind: str = KIND,
             size_line: str | None = None) -> bytes:
    hdr = [banner, "%" + "-" * 20, "% SuiteSparse Matrix Collection, Tim Davis",
           f"% name: {GROUP}/{meta['name']}", "% [Finite element, Navier-Stokes & other transport eqns]",
           f"% id: {meta['id']}", f"% date: {DATE}", f"% author: {AUTHOR}", "% ed: T. Davis",
           f"% kind: {kind}", "%" + "-" * 20,
           size_line or f"{meta['n']} {meta['n']} {meta['nnz']}"]
    body = [f"{i} {j} {v}" for i, j, v in entries]
    return ("\n".join(hdr + body) + "\n").encode("ascii")


def make_tar(path: Path, name: str, payload: bytes, extra: bool = False) -> None:
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo(f"{name}/{name}.mtx")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
        if extra:
            info2 = tarfile.TarInfo(f"{name}/{name}_b.mtx")
            info2.size = 3
            tf.addfile(info2, io.BytesIO(b"abc"))


def expect_fail(fn, label: str) -> None:
    try:
        fn()
    except SystemExit as e:
        if not str(e).startswith("FATAL"):
            raise
        return
    raise AssertionError(f"selftest: expected failure for {label}")


def cmd_selftest(args) -> int:
    toks = [".02777777777778", "-.05", "1", "-.0006727036587904", ".004534198808474", "-1.193681670453297",
            "9.621609097945091", "3.5e-05", "-2.5E+03", "0.1000000000000000055511151231257827"[:19], ".1972"]
    for t in toks:
        x = token_value(t)
        assert x == float(t)
    expect_fail(lambda: token_value("0.10000000000000000555"), "21-digit token")
    expect_fail(lambda: token_value("nan"), "nan token")
    expect_fail(lambda: token_value("1e999"), "inf token")
    expect_fail(lambda: token_value("1.2.3"), "malformed token")
    # float32 rule: both implementations agree
    probe = [0.1972, -0.05, 0.02777777777778, -0.0006727036587904, 0.25, 1.5e-7, 3.0, 0.1, 1e30,
             0.004534198808474, -76.99271712061395, 1.1754943508222875e-38, 16777217.0, 0.3333333]
    for v in probe:
        a = f32_shortest_value(v) == v
        b = is_f32_precision_verify(v)
        assert a == b, (v, a, b)
    assert is_f32_precision_verify(0.1972) and not is_f32_precision_verify(0.02777777777778)
    # containment: both implementations agree
    va = struct.pack("<6d", 0.5, 0.5, 0.25, 0.0, -0.0, 3.0)
    vb = struct.pack("<5d", 0.5, 0.25, 0.25, 7.0, 0.0)
    assert abs(containment(nonzero_bits_counter(va), nonzero_bits_counter(vb)) - 0.5) < 1e-12
    assert abs(contained_share_verify(va, vb) - 0.5) < 1e-12
    # ETag computation on a synthetic multipart-size file
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        big = tdp / "big.bin"
        blob = bytes(range(256)) * (R2_PART_BYTES // 256) + b"tail"
        big.write_bytes(blob)
        want = hashlib.md5(hashlib.md5(blob[:R2_PART_BYTES]).digest() + hashlib.md5(b"tail").digest()).hexdigest() + "-2"
        assert r2_etag(big, "x-2") == want
        assert r2_etag(big, "plain") == hashlib.md5(blob).hexdigest()
        # synthetic matrix: decoders agree, rules behave
        meta = {"name": "Goodwin_999", "id": 9999, "n": 6, "nnz": 0, "tar_bytes": 0, "etag": ""}
        entries = [(1, 1, "1"), (3, 1, "-.00121221199314"), (6, 1, ".02777777777778"), (2, 2, "-.05"),
                   (5, 2, "3.5e-05"), (1, 3, ".02777777777778"), (4, 4, "-1"), (6, 6, "-2.5E+03")]
        meta["nnz"] = len(entries)
        payload = make_mtx(meta, entries)
        tpath = tdp / tar_file_name(meta["name"])
        make_tar(tpath, meta["name"], payload)
        with tarfile.open(tpath, "r:gz") as tf:
            fobj, finish = open_member(tf, meta["name"])
            vals, _ = decode_build(fobj, meta)
            finish()
        want_vals = [float(v) for _, _, v in entries]
        assert list(vals) == want_vals
        assert vals.tobytes() == struct.pack("<%dd" % len(want_vals), *want_vals)
        assert decode_verify(payload, meta) == vals.tobytes()
        st = record_stats(vals.tobytes())
        assert st["min"] == -2500.0 and st["max"] == 1.0 and st["value_count"] == len(entries)

        def build_dec(m, p):
            make_tar(tpath, m["name"], p)
            with tarfile.open(tpath, "r:gz") as tf:
                fo, _ = open_member(tf, m["name"])
                decode_build(fo, m)

        bad_cases = {
            "symmetric banner": (make_mtx(meta, entries, banner="%%MatrixMarket matrix coordinate real symmetric"), meta),
            "pattern banner": (make_mtx(meta, entries, banner="%%MatrixMarket matrix coordinate pattern general"), meta),
            "wrong kind": (make_mtx(meta, entries, kind="power network problem"), meta),
            "wrong size line": (make_mtx(meta, entries, size_line="6 6 99"), meta),
            "count mismatch": (make_mtx(meta, entries[:-1]), meta),
            "out of order": (make_mtx(meta, [entries[1], entries[0]] + entries[2:]), meta),
            "out of bounds": (make_mtx(meta, entries[:-1] + [(7, 6, "1.5")]), meta),
            "explicit zero": (make_mtx(meta, entries[:-1] + [(6, 6, "0")]), meta),
            "nan value": (make_mtx(meta, entries[:-1] + [(6, 6, "nan")]), meta),
            "long token": (make_mtx(meta, entries[:-1] + [(6, 6, "0.10000000000000000555")]), meta),
        }
        for label, (p, m) in bad_cases.items():
            expect_fail(lambda p=p, m=m: build_dec(m, p), f"build {label}")
            expect_fail(lambda p=p, m=m: decode_verify(p, m), f"verify {label}")
        wrong_id = dict(meta, id=1234)
        expect_fail(lambda: build_dec(wrong_id, payload), "wrong id header")
        make_tar(tpath, meta["name"], payload, extra=True)
        with tarfile.open(tpath, "r:gz") as tf:
            fo, fin = open_member(tf, meta["name"])
            decode_build(fo, meta)
            expect_fail(fin, "extra member")
    # decision rules on synthetic records: precision exclusion and containment drop, both impls
    global RULE_ORDER
    saved = RULE_ORDER
    try:
        big = [0.02777777777778 + k * 1e-9 for k in range(300)]
        small_nested = big[:200] + [-0.05]
        lowprec = [0.1972, 0.25, -11.17] * 50
        fresh = [-0.0006727036587904 * (k + 1) for k in range(150)]
        recs = {"A": big, "B": small_nested, "C": lowprec, "D": fresh}
        raws = {k: struct.pack("<%dd" % len(v), *v) for k, v in recs.items()}
        RULE_ORDER = sorted(raws, key=lambda k: -len(raws[k]))
        bdec = decide_build({k: {"raw": r, "stats": record_stats(r)} for k, r in raws.items()})
        vdec = decide_verify(raws)
        assert {k: d["decision"] for k, d in bdec.items()} == vdec == {
            "A": "kept", "B": "dropped_contained", "C": "excluded_precision", "D": "kept"}, (bdec, vdec)
    finally:
        RULE_ORDER = saved
    assert len(MATRICES) == EXPECTED_TARBALLS and sum(m[4] for m in MATRICES) == EXPECTED_TAR_BYTES
    assert sum(m[3] for m in MATRICES) == EXPECTED_VALUES
    print("selftest_ok")
    return 0


def cmd_list(args) -> int:
    for m in MATRICES:
        print(f"{m[0]} {tar_file_name(m[0])} {m[4]}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("selftest")
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.add_argument("--name")
    for cmd in ("build", "verify"):
        p = sub.add_parser(cmd)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if cmd == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"list": cmd_list, "selftest": cmd_selftest, "check-download": cmd_check_download,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
