#!/usr/bin/env python3
"""SuiteSparse vanHeukelum 'cage' DNA-electrophoresis Markov transition matrices: validation, build, verify.

Pure standard library. Subcommands:
  list            print '<name> <file> <tar_gz_bytes>' for every pinned tarball
  check-download  validate downloaded tarballs (size, R2 ETag, member list, banner, headers, size line)
  build           decode every pinned matrix, apply the scope rules, emit '<d' samples + index + stats
  verify          independently re-derive every matrix, every decision, the samples, index and totals
  selftest        exercise both decoders and both rule implementations on synthetic tarballs

Scope. Group vanHeukelum (Alexander van Heukelum, Utrecht University): the cage model of DNA
electrophoresis, one column-stochastic transition matrix per polymer length L (cage<L>), field
E = (0.1, 0.1, 0.1). Each tarball cage<L>.tar.gz holds exactly one file cage<L>/cage<L>.mtx
('coordinate real general', every nonzero stored, no explicit zeros: ssstats nnz == stored entries).
One record = one matrix = one sample: the value column in file (column-major) order.

Pinned: cage5 .. cage14 (all matrices whose cumulative float64 size, smallest first, stays under the
1 GB primary cap: 299,274,352 bytes). cage15 (99,199,551 values = 793,596,408 bytes) would push the
total to 1.09 GB and is not pinned; it is never truncated to a prefix (no partial records). cage3 and
cage4 (19 and 49 entries) are not pinned; they would fail the alphabet floor anyway.

Rules, applied largest matrix first; build and verify implement each one independently:
  0. alphabet floor: exclude a record with fewer than MIN_DISTINCT distinct stored values
     (cage5: 37, cage6: 65 in the probe).
  1. precision: exclude a record when >= F32_SHARE_LIMIT of its non-trivial values (nonzero and
     |x| != 1) equal the binary64 decoding of the shortest decimal that round-trips float32(x).
  2. identical: drop a record whose '<d' stream is byte-identical to a larger kept record.
  3. containment: drop a record when >= CONTAIN_LIMIT of its values, as a multiset of binary64 bit
     patterns, are contained in the value multiset of one larger kept record. Hop probabilities scale
     as (constant x integer) / L, so a matrix whose L divides a larger kept L can reuse its alphabet
     (probe: cage6 is 0.74 contained in cage12); this rule removes such records.

Semantic checks (fatal) on every record: banner, headers ('% name:', '% id:', '% date:', '% author:',
'% kind:' and the '[DNA electrophoresis, <L> monomers in polymer. ...]' title), size line = pinned,
stored entries = pinned nnz, strict column-major order, index bounds, every value finite and in (0, 1],
every token exactly re-rendered from its binary64 value, and every column summing to 1 within
COLSUM_TOL (column-stochastic Markov matrix).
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

DATASET_ID = "suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64"
SERIES_ID = "cage_markov_transition_probability_values_f64"
GROUP = "vanHeukelum"
BANNER = "%%MatrixMarket matrix coordinate real general"
KIND = "directed weighted graph"
DATE = "2003"
AUTHOR = "A. van Heukelum"
R2_PART_BYTES = 8 * 1024 * 1024
F32_SHARE_LIMIT = 0.50
CONTAIN_LIMIT = 0.50
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
MAX_SIG_DIGITS = 17
COLSUM_TOL = 1e-12
PRIMARY_CAP = 1_000_000_000
EXPECTED_TARBALLS = 10
EXPECTED_TAR_BYTES = 166630372
EXPECTED_VALUES = 37409294
CHUNK = 1 << 24

# Source: https://sparse.tamu.edu/files/ssstats.csv (dated 31-Oct-2023), group vanHeukelum rows, and the
# group page https://sparse.tamu.edu/vanHeukelum (ids 904-916 for cage3..cage15). n = rows = cols,
# nnz = listed nonzeros = stored entries. tar_bytes and ETag from HEAD on the R2 redirect target
# https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/vanHeukelum/<name>.tar.gz (Last-Modified
# 2026-11-25), probed 2026-12-25. ETag: plain MD5, or for multipart objects the MD5 of the concatenated
# 8 MiB part MD5s with a -<parts> suffix (confirmed locally on cage12).
# (name, L, id, n, nnz, tar_bytes, etag)
MATRICES = [
    ("cage5", 5, 906, 37, 233, 1495, "2874a826e6bccfa9614bdff7cf5ac906"),
    ("cage6", 6, 907, 93, 785, 3720, "5acf15e8e79d0bb7c75c6aa1c765b878"),
    ("cage7", 7, 908, 340, 3084, 13753, "bcdf091965bfedb840f5c50c2163d836"),
    ("cage8", 8, 909, 1015, 11003, 46111, "5f9a26283ed376e7fadef68ad47ec154"),
    ("cage9", 9, 910, 3534, 41594, 181536, "ff251eb173434f40311c03ab6eff800c"),
    ("cage10", 10, 911, 11397, 150645, 647278, "3a72ccc5b66f1565cde7bdbe53e002c2"),
    ("cage11", 11, 912, 39082, 559722, 2473855, "ea947e08851469309246eac6c659b625"),
    ("cage12", 12, 913, 130228, 2032536, 8965754, "8c6cfc701b79e7301722b8981150418e-2"),
    ("cage13", 13, 914, 445315, 7479343, 33100233, "df0169342a0d92f91abaad58b08c333e-4"),
    ("cage14", 14, 915, 1505785, 27130349, 121196637, "facf31d4ff7d8e37c5453b92d9c5a7dc-15"),
]
# Not pinned (documented): cage15, id 916, n 5154859, nnz 99199551, tar 418138521 bytes.
CAGE15_NNZ = 99199551
RULE_ORDER = [m[0] for m in sorted(MATRICES, key=lambda m: -m[4])]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def matrix_table(matrices=None) -> dict:
    keys = ("name", "L", "id", "n", "nnz", "tar_bytes", "etag")
    return {m[0]: dict(zip(keys, m)) for m in (matrices or MATRICES)}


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
    title = None
    for ln in lines[1:-1]:
        if not ln.startswith("%"):
            fail(f"{name}: non-comment line inside header: {ln!r}")
        mt = re.match(r"%\s*(name|id|kind|date|author):\s*(.*?)\s*$", ln)
        if mt and mt.group(1) not in fields:
            fields[mt.group(1)] = mt.group(2)
        # the title is cut at 80 columns for L >= 10 ('... Utrecht U' without '.]'), so match its prefix
        mt = re.match(r"%\s*\[DNA electrophoresis, (\d+) monomers in polymer\. A\. van Heukelum, Utrecht U", ln)
        if mt:
            title = int(mt.group(1))
    expect = {"name": f"{GROUP}/{name}", "id": str(meta["id"]), "kind": KIND, "date": DATE, "author": AUTHOR}
    for k, v in expect.items():
        if fields.get(k) != v:
            fail(f"{name}: header '% {k}:' is {fields.get(k)!r}, expected {v!r}")
    if title != meta["L"]:
        fail(f"{name}: title line gives {title!r} monomers, expected {meta['L']}")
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
        total = sum(m[5] for m in MATRICES)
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
    colsum = array.array("d", bytes(8 * (n + 1)))
    cache: dict[str, float] = {}
    last_i, last_j = 0, 0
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
            if not (0.0 < x <= 1.0):
                fail(f"{name}: value {tok!r} outside the probability range (0, 1]")
            cache[tok] = x
        colsum[j] += x
        vals.append(x)
    if len(vals) != nnz:
        fail(f"{name}: {len(vals)} stored entries != header/pinned nnz {nnz}")
    worst = max(abs(colsum[j] - 1.0) for j in range(1, n + 1))
    if worst > COLSUM_TOL:
        fail(f"{name}: a column sums to 1 +/- {worst:.3g} > {COLSUM_TOL} (not column-stochastic)")
    if sys.byteorder != "little":
        vals.byteswap()
    return vals, {"distinct_tokens": len(cache), "max_abs_colsum_error": worst}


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
    return {
        "value_count": len(vals),
        "distinct_values": len(counts),
        "f32_share": round(f32_hits / nt_total, 6) if nt_total else 1.0,
        "top_value": top_value,
        "top_share": round(top_count / len(vals), 6),
        "min": min(counts),
        "max": max(counts),
    }


def bits_counter(raw: bytes) -> collections.Counter:
    return collections.Counter(q for (q,) in struct.iter_unpack("<Q", raw))


def containment(a: collections.Counter, b: collections.Counter) -> float:
    tot = sum(a.values())
    if not tot:
        return 1.0
    return sum(min(c, b.get(k, 0)) for k, c in a.items()) / tot


def decide_build(records: dict, rule_order=None) -> dict:
    """records: name -> {'raw': bytes, 'stats': dict}. Returns name -> decision dict."""
    decisions = {}
    kept: list[tuple[str, str, collections.Counter]] = []
    for name in rule_order or RULE_ORDER:
        if name not in records:
            continue
        rec = records[name]
        st = rec["stats"]
        sha = hashlib.sha256(rec["raw"]).hexdigest()
        if st["distinct_values"] < MIN_DISTINCT:
            decisions[name] = {"decision": "excluded_small_alphabet", "distinct_values": st["distinct_values"]}
            continue
        if st["f32_share"] >= F32_SHARE_LIMIT:
            decisions[name] = {"decision": "excluded_precision", "f32_share": st["f32_share"]}
            continue
        ident = next((k for k, ksha, _ in kept if ksha == sha), None)
        if ident:
            decisions[name] = {"decision": "dropped_identical", "reference": ident}
            continue
        bits = bits_counter(rec["raw"])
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
    bits = {n: bits_counter(records[n]["raw"]) for n in names}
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
    if sum(m["nnz"] for m in table.values()) * 8 > PRIMARY_CAP or (sum(m["nnz"] for m in table.values()) + CAGE15_NNZ) * 8 <= PRIMARY_CAP:
        fail("cap arithmetic drifted: cage5..14 must fit and cage15 must not")
    records = {}
    for name, meta in table.items():
        path = downloads / tar_file_name(name)
        check_one(downloads, meta)
        with tarfile.open(path, "r:gz") as tf:
            fobj, finish = open_member(tf, name)
            vals, info = decode_build(fobj, meta)
            finish()
        raw = vals.tobytes()
        del vals
        st = record_stats(raw)
        st.update(info)
        records[name] = {"raw": raw, "stats": st}
        print(f"decoded {name} values={st['value_count']} distinct={st['distinct_values']} f32_share={st['f32_share']} "
              f"top_share={st['top_share']} colsum_err={info['max_abs_colsum_error']:.2e}", flush=True)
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
        if st["top_share"] >= FILL_LIMIT:
            fail(f"{name}: degenerate (top_share {st['top_share']})")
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
            "polymer_length_monomers": meta["L"],
            "matrix_order": meta["n"],
            "source_member": f"{name}/{name}.mtx",
            "distinct_values": st["distinct_values"],
            "f32_share": st["f32_share"],
            "top_share": st["top_share"],
        })
        total_values += st["value_count"]
        total_bytes += len(raw)
    if total_bytes > PRIMARY_CAP:
        fail(f"primary bytes {total_bytes} exceed the cap")
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats = {
        "dataset_id": DATASET_ID,
        "rules": {"min_distinct": MIN_DISTINCT, "f32_share_limit": F32_SHARE_LIMIT, "contain_limit": CONTAIN_LIMIT,
                  "colsum_tol": COLSUM_TOL, "rule_order": RULE_ORDER},
        "records": {name: {"stats": records[name]["stats"], **decisions[name]} for name in table},
        "pairwise_value_containment": pairwise,
        "kept_samples": len(index_rows),
        "kept_values": total_values,
        "kept_bytes": total_bytes,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    return 0


# ----------------------------------------------------------------------------------------------
# independent decoder (verify): chunked bytes + regex, Decimal exactness, struct packing,
# per-column math.fsum, token-level multiset counts, Decimal/array('f') float32 test

ENTRY_RE = re.compile(rb"[ \t]*(\d+)[ \t]+(\d+)[ \t]+(\S+)[ \t]*\r?")


def decode_verify_stream(fobj, meta: dict) -> tuple[bytes, dict]:
    """Returns (raw '<d' bytes, {bit_pattern: count})."""
    name, n, nnz = meta["name"], meta["n"], meta["nnz"]
    buf = b""
    header = []
    while True:
        while b"\n" not in buf:
            more = fobj.read(CHUNK)
            if not more:
                fail(f"verify {name}: file ends inside header")
            buf += more
        line, buf = buf.split(b"\n", 1)
        ln = line.decode("ascii").rstrip("\r")
        header.append(ln)
        if not ln.startswith("%"):
            break
        if len(header) > 200:
            fail(f"verify {name}: header too long")
    parse_header_lines(header, meta)
    out = bytearray()
    pack = struct.Struct("<d").pack
    seen: dict[bytes, tuple[bytes, float]] = {}
    tok_counts: collections.Counter = collections.Counter()
    prev = (0, 0)
    count = 0
    col_vals: list[float] = []
    cur_col = 0
    cols_seen = 0
    worst = 0.0

    def close_col():
        nonlocal worst
        if col_vals:
            worst = max(worst, abs(math.fsum(col_vals) - 1.0))

    eof = False
    while not eof:
        more = fobj.read(CHUNK)
        if more:
            buf += more
            cut = buf.rfind(b"\n")
            if cut < 0:
                continue
            block, buf = buf[:cut], buf[cut + 1:]
        else:
            eof = True
            block, buf = buf, b""
        if eof and not block:
            break
        for line in block.split(b"\n"):
            if not line.strip():
                continue  # blank lines carry no entry (build skips them too); the count check still applies
            mt = ENTRY_RE.fullmatch(line)
            if not mt:
                fail(f"verify {name}: malformed entry line {line[:60]!r}")
            i, j = int(mt.group(1)), int(mt.group(2))
            if not (0 < i <= n and 0 < j <= n) or (j, i) <= (prev[1], prev[0]):
                fail(f"verify {name}: bad index/order at ({i},{j})")
            prev = (i, j)
            if j != cur_col:
                close_col()
                col_vals = []
                cur_col = j
                cols_seen += 1
            tok = mt.group(3)
            hit = seen.get(tok)
            if hit is None:
                s = tok.decode("ascii")
                dec = Decimal(s)
                x = float(dec)
                if not math.isfinite(x) or not (0.0 < x <= 1.0):
                    fail(f"verify {name}: token {s!r} outside (0, 1]")
                digits = len(dec.normalize().as_tuple().digits)
                if digits > MAX_SIG_DIGITS:
                    fail(f"verify {name}: token {s!r} too long")
                with localcontext() as ctx:
                    ctx.prec = digits
                    ctx.rounding = ROUND_HALF_EVEN
                    if +Decimal(x) != dec:
                        fail(f"verify {name}: token {s!r} not exact at its precision")
                hit = (pack(x), x)
                seen[tok] = hit
            out += hit[0]
            col_vals.append(hit[1])
            tok_counts[tok] += 1
            count += 1
    close_col()
    if count != nnz:
        fail(f"verify {name}: matched {count} entry lines, expected {nnz}")
    if cols_seen != n:
        fail(f"verify {name}: {cols_seen} non-empty columns, expected {n}")
    if worst > COLSUM_TOL:
        fail(f"verify {name}: column sum error {worst:.3g} > {COLSUM_TOL}")
    multiset: dict[int, int] = {}
    for tok, c in tok_counts.items():
        key = int.from_bytes(seen[tok][0], "little")
        multiset[key] = multiset.get(key, 0) + c
    return bytes(out), multiset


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


def f32_share_verify(multiset: dict) -> float:
    tot = hits = 0
    for key, c in multiset.items():
        v = struct.unpack("<d", key.to_bytes(8, "little"))[0]
        if v == 0.0 or v == 1.0 or v == -1.0:
            continue
        tot += c
        if is_f32_precision_verify(v):
            hits += c
    return hits / tot if tot else 1.0


def contained_share_verify(a: dict, b: dict) -> float:
    """Multiset intersection by walking the sorted distinct keys of both alphabets."""
    ka, kb = sorted(a), sorted(b)
    i = j = hit = 0
    while i < len(ka) and j < len(kb):
        if ka[i] == kb[j]:
            hit += min(a[ka[i]], b[kb[j]])
            i += 1
            j += 1
        elif ka[i] < kb[j]:
            i += 1
        else:
            j += 1
    tot = sum(a.values())
    return hit / tot if tot else 1.0


def decide_verify(raws: dict, multisets: dict) -> dict:
    out = {}
    kept: list[str] = []
    order = sorted(raws, key=lambda nm: -len(raws[nm]))
    for name in order:
        if len(multisets[name]) < MIN_DISTINCT:
            out[name] = "excluded_small_alphabet"
            continue
        if f32_share_verify(multisets[name]) >= F32_SHARE_LIMIT:
            out[name] = "excluded_precision"
            continue
        if any(raws[k] == raws[name] for k in kept):
            out[name] = "dropped_identical"
            continue
        if any(contained_share_verify(multisets[name], multisets[k]) >= CONTAIN_LIMIT for k in kept):
            out[name] = "dropped_contained"
            continue
        out[name] = "kept"
        kept.append(name)
    return out


def cmd_verify(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root).resolve()
    table = matrix_table()
    raws, multisets = {}, {}
    for name, meta in table.items():
        path = downloads / tar_file_name(name)
        if path.stat().st_size != meta["tar_bytes"]:
            fail(f"verify {name}: tarball size drift")
        with tarfile.open(path, "r:gz") as tf:
            names = [m.name for m in tf.getmembers() if m.isfile()]
            if names != [f"{name}/{name}.mtx"]:
                fail(f"verify {name}: member list {names}")
            raws[name], multisets[name] = decode_verify_stream(tf.extractfile(f"{name}/{name}.mtx"), meta)
        print(f"verify_decoded {name} values={len(raws[name]) // 8} distinct={len(multisets[name])}", flush=True)
    decisions = decide_verify(raws, multisets)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    for name, dec in decisions.items():
        if stats["records"][name]["decision"] != dec:
            fail(f"verify {name}: decision {dec} != build {stats['records'][name]['decision']}")
        print(f"verify_decision {name} {dec}")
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
        vals = array.array("d")
        vals.frombytes(blob)
        if sys.byteorder != "little":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        if not (math.isfinite(lo) and math.isfinite(hi) and 0.0 < lo and hi <= 1.0):
            fail(f"verify {name}: values outside (0, 1]")
        if row["min"] != lo or row["max"] != hi:
            fail(f"verify {name}: min/max mismatch")
        ms = multisets[name]
        if len(ms) < MIN_DISTINCT or lo == hi:
            fail(f"verify {name}: only {len(ms)} distinct values")
        top = max(ms.values()) / n
        if top >= FILL_LIMIT:
            fail(f"verify {name}: top value fill >= {FILL_LIMIT}")
        total_bytes += len(blob)
        total_values += n
        print(f"verify_ok {name} values={n} distinct={len(ms)} top_share={top:.4f} min={lo!r} max={hi!r}")
    if total_bytes > PRIMARY_CAP:
        fail("verify: primary bytes exceed the cap")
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
             size_line: str | None = None, monomers: int | None = None) -> bytes:
    hdr = [banner, "%" + "-" * 20, "% UF Sparse Matrix Collection, Tim Davis",
           f"% http://www.cise.ufl.edu/research/sparse/matrices/{GROUP}/{meta['name']}",
           f"% name: {GROUP}/{meta['name']}",
           f"% [DNA electrophoresis, {monomers if monomers is not None else meta['L']} monomers in polymer. A. van Heukelum, Utrecht U.]",
           f"% id: {meta['id']}", f"% date: {DATE}", f"% author: {AUTHOR}", "% ed: T. Davis",
           "% fields: title A name id date author ed kind",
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
    global CHUNK
    toks = [".888888888888889", ".0333456298287053", ".0166728149143527", ".75", ".625", "1", ".5",
            "3.5e-05", "0.1000000000000000055511151231257827"[:19]]
    for t in toks:
        assert token_value(t) == float(t)
    expect_fail(lambda: token_value("0.10000000000000000555"), "21-digit token")
    expect_fail(lambda: token_value("nan"), "nan token")
    expect_fail(lambda: token_value("1e999"), "inf token")
    expect_fail(lambda: token_value("1.2.3"), "malformed token")
    probe = [0.75, 0.625, 0.0166728149143527, 0.888888888888889, 0.25, 1.5e-7, 0.1, 1e30,
             0.0333456298287053, 1.1754943508222875e-38, 16777217.0, 0.3333333]
    for v in probe:
        assert (f32_shortest_value(v) == v) == is_f32_precision_verify(v), v
    assert is_f32_precision_verify(0.75) and not is_f32_precision_verify(0.888888888888889)
    # containment: both implementations agree
    va = struct.pack("<6d", 0.5, 0.5, 0.25, 0.125, 0.125, 0.3)
    vb = struct.pack("<5d", 0.5, 0.25, 0.25, 0.7, 0.125)
    ca = containment(bits_counter(va), bits_counter(vb))
    to_ms = lambda raw: dict(collections.Counter(q for (q,) in struct.iter_unpack("<Q", raw)))
    assert abs(ca - 0.5) < 1e-12 and abs(contained_share_verify(to_ms(va), to_ms(vb)) - 0.5) < 1e-12
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        big = tdp / "big.bin"
        blob = bytes(range(256)) * (R2_PART_BYTES // 256) + b"tail"
        big.write_bytes(blob)
        want = hashlib.md5(hashlib.md5(blob[:R2_PART_BYTES]).digest() + hashlib.md5(b"tail").digest()).hexdigest() + "-2"
        assert r2_etag(big, "x-2") == want
        assert r2_etag(big, "plain") == hashlib.md5(blob).hexdigest()
        # synthetic 3x3 column-stochastic matrix
        meta = {"name": "cage99", "L": 99, "id": 9999, "n": 3, "nnz": 0, "tar_bytes": 0, "etag": ""}
        entries = [(1, 1, ".888888888888889"), (3, 1, ".111111111111111"),
                   (1, 2, ".25"), (2, 2, ".75"),
                   (2, 3, ".0166728149143527"), (3, 3, ".9833271850856473")]
        meta["nnz"] = len(entries)
        payload = make_mtx(meta, entries)
        tpath = tdp / tar_file_name(meta["name"])
        make_tar(tpath, meta["name"], payload)
        with tarfile.open(tpath, "r:gz") as tf:
            fobj, finish = open_member(tf, meta["name"])
            vals, info = decode_build(fobj, meta)
            finish()
        want_vals = [float(v) for _, _, v in entries]
        assert list(vals) == want_vals
        assert vals.tobytes() == struct.pack("<%dd" % len(want_vals), *want_vals)
        saved_chunk = CHUNK
        try:
            for ch in (7, 64, 1 << 20):  # chunk boundaries inside header and body lines
                CHUNK = ch
                raw_v, ms_v = decode_verify_stream(io.BytesIO(payload), meta)
                assert raw_v == vals.tobytes(), ch
                assert ms_v == to_ms(raw_v)
        finally:
            CHUNK = saved_chunk
        st = record_stats(vals.tobytes())
        assert st["min"] == 0.0166728149143527 and st["max"] == 0.9833271850856473 and st["value_count"] == 6

        def build_dec(m, p):
            make_tar(tpath, m["name"], p)
            with tarfile.open(tpath, "r:gz") as tf:
                fo, _ = open_member(tf, m["name"])
                decode_build(fo, m)

        bad_cases = {
            "symmetric banner": make_mtx(meta, entries, banner="%%MatrixMarket matrix coordinate real symmetric"),
            "pattern banner": make_mtx(meta, entries, banner="%%MatrixMarket matrix coordinate pattern general"),
            "wrong kind": make_mtx(meta, entries, kind="power network problem"),
            "wrong monomers": make_mtx(meta, entries, monomers=12),
            "wrong size line": make_mtx(meta, entries, size_line="3 3 99"),
            "count mismatch": make_mtx(meta, entries[:-1]),
            "out of order": make_mtx(meta, [entries[1], entries[0]] + entries[2:]),
            "out of bounds": make_mtx(meta, entries[:-1] + [(4, 3, ".9833271850856473")]),
            "explicit zero": make_mtx(meta, entries[:-1] + [(3, 3, "0")]),
            "negative value": make_mtx(meta, entries[:-1] + [(3, 3, "-.5")]),
            "above one": make_mtx(meta, entries[:-1] + [(3, 3, "1.5")]),
            "nan value": make_mtx(meta, entries[:-1] + [(3, 3, "nan")]),
            "long token": make_mtx(meta, entries[:-1] + [(3, 3, "0.10000000000000000555")]),
            "not stochastic": make_mtx(meta, entries[:-1] + [(3, 3, ".98")]),
            "empty column": make_mtx(dict(meta, n=4), entries),
        }
        for label, p in bad_cases.items():
            m = dict(meta, n=4) if label == "empty column" else meta
            expect_fail(lambda p=p, m=m: build_dec(m, p), f"build {label}")
            expect_fail(lambda p=p, m=m: decode_verify_stream(io.BytesIO(p), m), f"verify {label}")
        expect_fail(lambda: build_dec(dict(meta, id=1234), payload), "wrong id header")
        make_tar(tpath, meta["name"], payload, extra=True)
        with tarfile.open(tpath, "r:gz") as tf:
            fo, fin = open_member(tf, meta["name"])
            decode_build(fo, meta)
            expect_fail(fin, "extra member")
    # decision rules on synthetic records, both implementations
    big = [0.0125046111857645 * (1 + (k % 150)) / 200 for k in range(3000)]
    nested = big[:2000] + [0.5] * 10
    smallalpha = [0.03, 0.06, 0.09] * 100
    lowprec = [0.75, 0.625, 0.5, 0.375] * 30 + [0.001 * (k + 1) / 7 for k in range(110)]
    fresh = [0.0166728149143527 * (k + 1) / 400 for k in range(250)]
    recs = {"A": big, "B": nested, "C": smallalpha, "D": lowprec, "E": fresh}
    raws = {k: struct.pack("<%dd" % len(v), *v) for k, v in recs.items()}
    order = sorted(raws, key=lambda k: -len(raws[k]))
    bdec = decide_build({k: {"raw": r, "stats": record_stats(r)} for k, r in raws.items()}, order)
    vdec = decide_verify(raws, {k: to_ms(r) for k, r in raws.items()})
    assert {k: d["decision"] for k, d in bdec.items()} == vdec == {
        "A": "kept", "B": "dropped_contained", "C": "excluded_small_alphabet",
        "D": "excluded_precision", "E": "kept"}, (bdec, vdec)
    assert len(MATRICES) == EXPECTED_TARBALLS and sum(m[5] for m in MATRICES) == EXPECTED_TAR_BYTES
    assert sum(m[4] for m in MATRICES) == EXPECTED_VALUES
    assert EXPECTED_VALUES * 8 <= PRIMARY_CAP < (EXPECTED_VALUES + CAGE15_NNZ) * 8
    assert [m[2] for m in MATRICES] == [901 + m[1] for m in MATRICES]
    print("selftest_ok")
    return 0


def cmd_list(args) -> int:
    for m in MATRICES:
        print(f"{m[0]} {tar_file_name(m[0])} {m[5]}")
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
