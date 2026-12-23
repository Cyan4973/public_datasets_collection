#!/usr/bin/env python3
"""TuTraSt zeolite methane energy grids (Materials Cloud 2019.0011) -> raw LE float64.

Pure standard library. Subcommands:
  selftest                      synthetic Gaussian-cube parser tests
  validate-zip --zip Z          structural check used by download.sh
  build  --zip Z --data-root D --samples-dir S --index I --stats J
  verify --zip Z --data-root D --samples-dir S --index I --stats J --manifest M

build parses each <CODE>/<CODE>.cube member as a stream, line by line, and
enforces the Gaussian-cube row layout (each (a, b) row of n_c values starts on
a new line, wrapped at 6 values per line). verify re-parses every member with
a different code path (whole-member bulk tokenization), byte-compares each
sample, recomputes every index statistic from the stored float64 bytes, and
checks the manifest totals.
"""

import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
import zipfile
from array import array

DATASET_ID = "materialscloud_tutrast_zeolite_methane_energy_grid_f64"
SERIES_ID = "tutrast_methane_energy_grid_f64"
ZIP_PREFIX = "TuTraST_zeolite_methane/"
CUBE_RE = re.compile(r"^TuTraST_zeolite_methane/([A-Z]{3})/\1\.cube$")
# 115 framework directories that carry a .cube member (central directory, 2026-12-23).
EXPECTED_CODES = (
    "AEI AEL AET AFI AFO AFR AFS AFY ASV ATN ATO ATS AWW BEC BOF BOG BOZ BPH BSV CAN "
    "CFI CGS CON DAC DON EMT EON ETR EUO EWS FAU FER GME GON IFO IFR IFW IFY IMF IRR "
    "ISV ITE ITG ITH ITR ITT IWR IWS IWW JRY JSR KFI LAU LTA LTF LTL MAZ MEI MEL MER "
    "MFI MFS MOR MOZ MTF MTT MTW MWF MWW NAT NES OBW OFF OKO OSI OSO PAU PCR PON POS "
    "PSI PUN RHO RRO RTE RTH RWY SAF SAO SAS SBE SBS SBT SEW SFE SFF SFH SFN SFO SFS "
    "SOF SOS SSF SSY STF STI STT STW UFI UOS UOV UTL UWY VET VFI"
).split()
# EWS.cube is a 2,141-byte placeholder: 0 atoms, 5x5x5 grid, one constant value.
EXPECTED_EXCLUDED = {"EWS"}
MIN_VALUES = 1000
MIN_DISTINCT = 1000
MAX_TOP_FRACTION = 0.80
MAX_TOTAL_BYTES = 1_000_000_000
COMMENT1 = "Energy histogram cube file"
# Fortran E-format token, e.g. '-0.458166E+01' (6 mantissa digits in the source).
TOKEN_RE = re.compile(rb"[+-]?[0-9]*\.[0-9]+E[+-][0-9]{2,3}")
LITTLE = sys.byteorder == "little"


class CubeError(ValueError):
    pass


# ---------------------------------------------------------------- header ----

def parse_header(readline):
    """Read the cube header with `readline` (returns str lines). Returns dict."""
    c1 = readline()
    c2 = readline()
    if not c1 or not c2:
        raise CubeError("truncated comment lines")
    def fields(line, n, what):
        parts = line.split()
        if len(parts) < n:
            raise CubeError(f"bad {what} line: {line!r}")
        return parts
    p = fields(readline(), 4, "natoms/origin")
    natoms = int(p[0])
    origin = [float(x) for x in p[1:4]]
    axes = []
    for k in range(3):
        q = fields(readline(), 4, f"axis{k}")
        n = int(q[0])
        if n == 0:
            raise CubeError("zero grid count")
        axes.append((abs(n), [float(x) for x in q[1:4]], n < 0))
    atoms = []
    for _ in range(abs(natoms)):
        q = fields(readline(), 5, "atom")
        atoms.append((int(float(q[0])), [float(x) for x in q[2:5]]))
    if natoms < 0:
        if not readline():
            raise CubeError("missing orbital line after negative natoms")
    return {
        "comment1": c1.strip(),
        "comment2": c2.strip(),
        "natoms": natoms,
        "origin": origin,
        "shape": [axes[0][0], axes[1][0], axes[2][0]],
        "axis_vectors": [axes[0][1], axes[1][1], axes[2][1]],
        "angstrom_units": [axes[0][2], axes[1][2], axes[2][2]],
        "atom_numbers": sorted({a[0] for a in atoms}),
    }


def check_value(x):
    if not math.isfinite(x):
        raise CubeError(f"non-finite value {x!r}")
    return x


# ------------------------------------------------- build parser (stream) ----

def parse_stream(fh_bytes):
    """Stream parser over a binary file object. Returns (header, array('d'))."""
    text = io.TextIOWrapper(fh_bytes, encoding="ascii", newline=None)
    hdr = parse_header(text.readline)
    na, nb, nc = hdr["shape"]
    values = array("d")
    rows = na * nb
    tok_re = TOKEN_RE
    for r in range(rows):
        got = 0
        while got < nc:
            line = text.readline()
            if not line:
                raise CubeError(f"EOF in row {r} after {got}/{nc} values")
            toks = line.split()
            if not toks:
                raise CubeError(f"blank line inside row {r}")
            for t in toks:
                if tok_re.fullmatch(t.encode("ascii")) is None:
                    raise CubeError(f"bad token {t!r} in row {r}")
            got += len(toks)
            if got > nc:
                raise CubeError(f"row {r} overruns: {got} > {nc} values (row layout broken)")
            values.extend(check_value(float(t)) for t in toks)
    for line in text:
        if line.strip():
            raise CubeError(f"trailing data after {rows * nc} values: {line[:60]!r}")
    if len(values) != na * nb * nc:
        raise CubeError("value count mismatch")
    return hdr, values


# ------------------------------------------------ verify parser (bulk) ----

def parse_bulk(data):
    """Independent bulk parser over the whole member bytes. Returns (header, bytes LE)."""
    lines = data.split(b"\n", 6)
    if len(lines) < 7:
        raise CubeError("truncated header")
    natoms = int(lines[2].split()[0])
    shape = [abs(int(lines[k].split()[0])) for k in (3, 4, 5)]
    skip = abs(natoms) + (1 if natoms < 0 else 0)
    rest = lines[6]
    for _ in range(skip):
        nl = rest.find(b"\n")
        if nl < 0:
            raise CubeError("truncated atom lines")
        rest = rest[nl + 1:]
    toks = rest.split()
    n = shape[0] * shape[1] * shape[2]
    if len(toks) != n:
        raise CubeError(f"token count {len(toks)} != {n}")
    fm = TOKEN_RE.fullmatch
    bad = [t for t in toks if fm(t) is None]
    if bad:
        raise CubeError(f"bad tokens {bad[:3]!r}")
    vals = array("d", map(float, toks))
    for x in vals:
        if x != x or x in (math.inf, -math.inf):
            raise CubeError("non-finite value")
    if not LITTLE:
        vals.byteswap()
    return {"natoms": natoms, "shape": shape}, vals.tobytes()


# ----------------------------------------------------------- statistics ----

def value_stats(vals):
    """Statistics computed from stored float64 values (array('d'))."""
    n = len(vals)
    if n == 0:
        raise CubeError("empty sample")
    s = sorted(vals)
    distinct = 1
    top = run = 1
    for i in range(1, n):
        if s[i] == s[i - 1]:
            run += 1
        else:
            distinct += 1
            if run > top:
                top = run
            run = 1
    if run > top:
        top = run
    f32 = array("f", vals)  # rounds to binary32
    f32_exact = sum(1 for a, b in zip(vals, f32) if a == b)
    adj = sum(1 for i in range(1, n) if vals[i] == vals[i - 1])
    neg = sum(1 for x in vals if x < 0.0)
    return {
        "min": s[0],
        "max": s[-1],
        "distinct_count": distinct,
        "top_value_fraction": round(top / n, 6),
        "negative_fraction": round(neg / n, 6),
        "above_1e3_fraction": round(sum(1 for x in vals if x > 1e3) / n, 6),
        "f32_exact_fraction": round(f32_exact / n, 6),
        "adjacent_repeat_fraction": round(adj / max(1, n - 1), 6),
    }


def exclusion_reason(hdr, n, st):
    if hdr["natoms"] == 0:
        return "no_framework_atoms"
    if n < MIN_VALUES:
        return f"value_count_below_{MIN_VALUES}"
    if st["distinct_count"] < MIN_DISTINCT:
        return f"distinct_below_{MIN_DISTINCT}"
    if st["top_value_fraction"] >= MAX_TOP_FRACTION:
        return "top_value_fraction_ge_0.80"
    return None


def cube_members(zf):
    found = {}
    for info in zf.infolist():
        if info.filename.startswith("__MACOSX/"):
            continue
        m = CUBE_RE.match(info.filename)
        if m:
            found[m.group(1)] = info
    codes = sorted(found)
    if codes != sorted(EXPECTED_CODES):
        missing = sorted(set(EXPECTED_CODES) - set(codes))
        extra = sorted(set(codes) - set(EXPECTED_CODES))
        raise CubeError(f"cube member set changed: missing={missing} extra={extra}")
    return [(c, found[c]) for c in codes]


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def index_row(code, info, hdr, sample_rel, nbytes, sha, st):
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": nbytes,
        "value_count": nbytes // 8,
        "framework_code": code,
        "source_member": info.filename,
        "source_member_crc32": f"{info.CRC:08x}",
        "source_member_size": info.file_size,
        "grid_shape_abc": hdr["shape"],
        "natoms": hdr["natoms"],
        "sha256": sha,
    }
    row.update(st)
    return row


# ---------------------------------------------------------------- build ----

def cmd_build(a):
    data_root = os.path.abspath(a.data_root)
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".tmp"):
            os.remove(os.path.join(out_dir, name))
    rows, excluded, seen = [], {}, {}
    total = 0
    with zipfile.ZipFile(a.zip) as zf:
        for code, info in cube_members(zf):
            with zf.open(info) as fh:
                hdr, vals = parse_stream(fh)
            if hdr["comment1"] != COMMENT1:
                raise CubeError(f"{code}: unexpected comment {hdr['comment1']!r}")
            n = len(vals)
            st = value_stats(vals)
            reason = exclusion_reason(hdr, n, st)
            if reason:
                excluded[code] = {"reason": reason, "value_count": n, "natoms": hdr["natoms"],
                                  "member_size": info.file_size}
                print(f"excluded {code}: {reason} (n={n}, natoms={hdr['natoms']})", flush=True)
                continue
            if not LITTLE:
                vals.byteswap()
            raw = vals.tobytes()
            sha = sha256_bytes(raw)
            if sha in seen:
                raise CubeError(f"{code}: byte-identical to {seen[sha]}")
            seen[sha] = code
            path = os.path.join(out_dir, f"{code}.bin")
            with open(path + ".tmp", "wb") as out:
                out.write(raw)
            os.replace(path + ".tmp", path)
            total += len(raw)
            if total > MAX_TOTAL_BYTES:
                raise CubeError(f"primary output exceeds {MAX_TOTAL_BYTES} bytes")
            rel = os.path.relpath(path, data_root)
            rows.append(index_row(code, info, hdr, rel, len(raw), sha, st))
            print(f"kept {code} shape={hdr['shape']} n={n} min={st['min']:.6g} max={st['max']:.6g} "
                  f"distinct={st['distinct_count']} f32exact={st['f32_exact_fraction']} total={total}",
                  flush=True)
    if set(excluded) != EXPECTED_EXCLUDED:
        raise CubeError(f"excluded set {sorted(excluded)} != pinned {sorted(EXPECTED_EXCLUDED)}")
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    counts = [r["value_count"] for r in rows]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "cube_members": len(EXPECTED_CODES),
        "kept_samples": len(rows),
        "excluded": excluded,
        "total_values": sum(counts),
        "total_bytes": total,
        "median_values": sorted(counts)[len(counts) // 2],
        "min_values": min(counts),
        "max_values": max(counts),
    }
    with open(a.stats + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    os.replace(a.stats + ".tmp", a.stats)
    print(json.dumps(stats, sort_keys=True))


# --------------------------------------------------------------- verify ----

def read_manifest_totals(path):
    text = open(path, encoding="utf-8").read()
    m = re.search(r'\[\[series\]\]\s*\nid = "%s"(.*?)(?:\n\[\[|\Z)' % SERIES_ID, text, re.S)
    if not m:
        raise CubeError("series block not found in manifest")
    block = m.group(1)
    sc = int(re.search(r"^sample_count = (\d+)", block, re.M).group(1))
    tb = int(re.search(r"^total_size_bytes = (\d+)", block, re.M).group(1))
    return sc, tb


def cmd_verify(a):
    data_root = os.path.abspath(a.data_root)
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    rows = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_code = {r["framework_code"]: r for r in rows}
    if len(by_code) != len(rows):
        raise CubeError("duplicate framework rows in index")
    on_disk = sorted(f for f in os.listdir(out_dir) if f.endswith(".bin"))
    if on_disk != sorted(f"{c}.bin" for c in by_code):
        raise CubeError("sample files on disk do not match index")
    stats = json.load(open(a.stats, encoding="utf-8"))
    total = 0
    shas = set()
    excluded = set()
    with zipfile.ZipFile(a.zip) as zf:
        for code, info in cube_members(zf):
            data = zf.read(info)  # CRC-checked by zipfile
            hdr, raw = parse_bulk(data)
            vals = array("d")
            vals.frombytes(raw)
            if not LITTLE:
                vals.byteswap()
            st = value_stats(vals)
            reason = exclusion_reason(hdr, len(vals), st)
            if reason:
                excluded.add(code)
                if code in by_code:
                    raise CubeError(f"{code}: should be excluded ({reason}) but is indexed")
                continue
            r = by_code.get(code)
            if r is None:
                raise CubeError(f"{code}: kept by policy but missing from index")
            path = os.path.join(out_dir, f"{code}.bin")
            disk = open(path, "rb").read()
            if disk != raw:
                raise CubeError(f"{code}: sample bytes differ from re-parse")
            dv = array("d")
            dv.frombytes(disk)
            if not LITTLE:
                dv.byteswap()
            dst = value_stats(dv)
            if dst["min"] == dst["max"] or dst["distinct_count"] < MIN_DISTINCT:
                raise CubeError(f"{code}: degenerate sample")
            sha = sha256_bytes(disk)
            if sha in shas:
                raise CubeError(f"{code}: duplicate sample bytes")
            shas.add(sha)
            expect = index_row(code, info, {"shape": hdr["shape"], "natoms": hdr["natoms"]},
                               os.path.relpath(path, data_root), len(disk), sha, dst)
            for k, v in expect.items():
                if r.get(k) != v:
                    raise CubeError(f"{code}: index field {k} = {r.get(k)!r}, expected {v!r}")
            if len(disk) != 8 * hdr["shape"][0] * hdr["shape"][1] * hdr["shape"][2]:
                raise CubeError(f"{code}: size does not match grid shape")
            total += len(disk)
    if excluded != EXPECTED_EXCLUDED:
        raise CubeError(f"excluded set {sorted(excluded)} != pinned {sorted(EXPECTED_EXCLUDED)}")
    if set(stats["excluded"]) != excluded:
        raise CubeError("ingest_stats excluded set mismatch")
    if stats["kept_samples"] != len(rows) or stats["total_bytes"] != total:
        raise CubeError("ingest_stats totals mismatch")
    if total > MAX_TOTAL_BYTES:
        raise CubeError("primary output exceeds 1e9 bytes")
    counts = sorted(r["value_count"] for r in rows)
    if sum(counts) < 10000 or counts[len(counts) // 2] < 1000:
        raise CubeError("acceptance floor not met")
    sc, tb = read_manifest_totals(a.manifest)
    if sc != len(rows) or tb != total:
        raise CubeError(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(rows)}/{total}")
    print(f"verify_ok samples={len(rows)} bytes={total} values={total // 8} excluded={sorted(excluded)}")


# ---------------------------------------------------------- validate-zip ----

def cmd_validate_zip(a):
    with zipfile.ZipFile(a.zip) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise CubeError(f"CRC failure in member {bad}")
        members = cube_members(zf)
        for code, info in members:
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise CubeError(f"{code}: unsupported compression {info.compress_type}")
        with zf.open(dict(members)["ATN"]) as fh:
            head = fh.read(4096).decode("ascii").splitlines()
        if head[0].strip() != COMMENT1 or not head[1].startswith("outer loop a, middle loop b, inner loop c"):
            raise CubeError(f"ATN.cube header unexpected: {head[:2]!r}")
        total_text = sum(i.file_size for _, i in members)
    print(f"zip_ok cube_members={len(members)} cube_text_bytes={total_text}")


# -------------------------------------------------------------- selftest ----

def _synthetic(natoms_sign=1, nc=8, na=2, nb=3, wrap=6, extra_tok=False, bad_tok=None, missing=False):
    vals = [(-1) ** i * (i + 1) * 1.234567 * 10 ** (i % 7 - 3) for i in range(na * nb * nc)]
    out = [COMMENT1, "outer loop a, middle loop b, inner loop c"]
    out.append(f"{2 * natoms_sign:6d}    0.000000    0.000000    0.000000")
    out.append(f"{na:6d}    0.400000    0.000000    0.000000")
    out.append(f"{-nb:6d}    0.000000    0.400000    0.000000")  # negative => Angstrom flag
    out.append(f"{nc:6d}    0.000000    0.000000    0.400000")
    out.append("    14    0.000000    1.000000    2.000000    3.000000")
    out.append("     8    0.000000    4.000000    5.000000    6.000000")
    if natoms_sign < 0:
        out.append("    1    7")
    toks = []
    for x in vals:
        m, e = f"{x:.5E}".split("E")  # d.ddddd -> Fortran 0.dddddd
        exp = int(e) + 1
        digits = m.replace("-", "").replace(".", "")
        toks.append(f"{'-' if x < 0 else ' '}0.{digits}E{'+' if exp >= 0 else '-'}{abs(exp):02d}")
    expected = [float(t) for t in toks]
    if bad_tok is not None:
        toks[5] = bad_tok
    if missing:
        toks = toks[:-1]
    k = 0
    for r in range(na * nb):
        row = toks[r * nc:(r + 1) * nc]
        for j in range(0, len(row), wrap):
            out.append("  " + "  ".join(row[j:j + wrap]))
        k += len(row)
    if extra_tok:
        out[-1] += "   0.100000E+01"
    return ("\n".join(out) + "\n").encode("ascii"), expected


def cmd_selftest(_a):
    for sign in (1, -1):
        data, exp = _synthetic(natoms_sign=sign)
        hdr, vals = parse_stream(io.BytesIO(data))
        assert hdr["shape"] == [2, 3, 8] and hdr["natoms"] == 2 * sign, hdr
        assert hdr["angstrom_units"] == [False, True, False]
        assert list(vals) == exp, "stream values mismatch"
        h2, raw = parse_bulk(data)
        assert h2["shape"] == [2, 3, 8]
        ref = array("d", exp)
        if not LITTLE:
            ref.byteswap()
        assert raw == ref.tobytes(), "bulk bytes mismatch"
        assert raw[:8] == __import__("struct").pack("<d", exp[0])
    # row layout break (wrap 5 still OK since each row starts on a new line)
    data, exp = _synthetic(wrap=5)
    assert list(parse_stream(io.BytesIO(data))[1]) == exp
    failures = {
        "extra token": dict(extra_tok=True),
        "missing token": dict(missing=True),
        "nan token": dict(bad_tok="nan"),
        "underscore token": dict(bad_tok="1_0.0E+01"),
        "overflow stars": dict(bad_tok="************"),
    }
    for label, kw in failures.items():
        data, _ = _synthetic(**kw)
        try:
            parse_stream(io.BytesIO(data))
        except (CubeError, ValueError):
            pass
        else:
            raise AssertionError(f"stream parser accepted {label}")
        try:
            parse_bulk(data)
        except (CubeError, ValueError):
            pass
        else:
            raise AssertionError(f"bulk parser accepted {label}")
    # row overrun: a row wrapped so that a line straddles two rows
    data, _ = _synthetic(nc=7)
    lines = data.decode().split("\n")
    # merge the single-token tail line of row 0 into the first line of row 1
    i = next(k for k, l in enumerate(lines) if k > 8 and len(l.split()) == 1)
    lines[i] = lines[i] + lines[i + 1]
    del lines[i + 1]
    try:
        parse_stream(io.BytesIO("\n".join(lines).encode()))
    except CubeError:
        pass
    else:
        raise AssertionError("stream parser accepted row overrun")
    st = value_stats(array("d", [1.0, 1.0, 2.0, -3.0, 1e29]))
    assert st["distinct_count"] == 4 and abs(st["top_value_fraction"] - 0.4) < 1e-9
    assert st["min"] == -3.0 and st["max"] == 1e29 and st["negative_fraction"] == 0.2
    assert st["f32_exact_fraction"] == 0.8, st  # 1e29 is not binary32-exact
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate-zip")
    v.add_argument("--zip", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--zip", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "validate-zip": cmd_validate_zip,
         "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    except CubeError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
