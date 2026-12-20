#!/usr/bin/env python3
"""Pure-stdlib reader for the CORT liver dose-influence MAT v5 files.

Only the path needed by this recipe is implemented: a level-5 MAT file
(little-endian 'IM'), whose top-level elements are miCOMPRESSED (zlib) or
plain miMATRIX elements, holding either a full real double/int array or a
real sparse double matrix (mxSPARSE). Small-data-element packing and 8-byte
padding are handled. Anything outside that path raises MatError.

Subcommands:
  build   decode every Gantry*_Couch*_D.mat member of LIVER.zip and emit the
          sparse matrix pr arrays as raw little-endian float64 samples
  verify  re-derive every sample independently and compare
  selftest  round-trip synthetic MAT v5 files written by this module
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import zipfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "gigadb_cort_liver_imrt_beamlet_dose_influence_f64"
SERIES_ID = "liver_beamlet_dose_influence_f64"
ARCHIVE_NAME = "LIVER.zip"
EXPECTED_ZIP_ENTRIES = 140
EXPECTED_D_MEMBERS = 56
EXPECTED_D_UNCOMPRESSED_TOTAL = 601_219_875
EXPECTED_ROWS = 217 * 217 * 168  # CT dose grid from CTVOXEL_INFO_LIVER.txt
D_MEMBER_RE = re.compile(r"^Gantry(-?\d+)_Couch(-?\d+)_D\.mat$")

MI_INT8, MI_UINT8, MI_INT16, MI_UINT16, MI_INT32, MI_UINT32 = 1, 2, 3, 4, 5, 6
MI_SINGLE, MI_DOUBLE, MI_INT64, MI_UINT64 = 7, 9, 12, 13
MI_MATRIX, MI_COMPRESSED = 14, 15
MX_SPARSE, MX_DOUBLE = 5, 6
NUMERIC_CODES = {
    MI_INT8: "b", MI_UINT8: "B", MI_INT16: "h", MI_UINT16: "H",
    MI_INT32: "i", MI_UINT32: "I", MI_SINGLE: "f", MI_DOUBLE: "d",
    MI_INT64: "q", MI_UINT64: "Q",
}


class MatError(ValueError):
    pass


def _pad8(n: int) -> int:
    return (n + 7) & ~7


def read_tag(buf, pos: int):
    """Return (type, nbytes, data_start, next_pos) for the element at pos."""
    if pos + 8 > len(buf):
        raise MatError(f"truncated tag at {pos}")
    first, second = struct.unpack_from("<II", buf, pos)
    if first >> 16:
        mtype, nbytes = first & 0xFFFF, first >> 16
        if nbytes > 4:
            raise MatError(f"small data element with {nbytes} bytes at {pos}")
        return mtype, nbytes, pos + 4, pos + 8
    mtype, nbytes = first, second
    start = pos + 8
    if start + nbytes > len(buf):
        raise MatError(f"element at {pos} overruns buffer ({nbytes} bytes)")
    if mtype == MI_COMPRESSED:
        return mtype, nbytes, start, start + nbytes
    return mtype, nbytes, start, start + _pad8(nbytes)


def inflate(payload) -> bytes:
    # MATLAB streams trip zlib.decompress ("incomplete or truncated stream");
    # decompressobj returns the complete payload.
    d = zlib.decompressobj()
    out = d.decompress(payload)
    out += d.flush()
    if not d.eof:
        raise MatError("zlib stream in miCOMPRESSED element ended early")
    if d.unused_data:
        raise MatError("trailing bytes after zlib stream in miCOMPRESSED element")
    return out


def numeric_array(buf, mtype: int, start: int, nbytes: int) -> array:
    code = NUMERIC_CODES.get(mtype)
    if code is None:
        raise MatError(f"unsupported numeric type {mtype}")
    arr = array(code)
    if nbytes % arr.itemsize:
        raise MatError(f"element size {nbytes} not a multiple of {arr.itemsize}")
    arr.frombytes(bytes(buf[start:start + nbytes]))
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def parse_matrix(buf) -> dict:
    """Parse the sub-elements of a miMATRIX payload (buf excludes its tag)."""
    pos = 0
    mtype, nbytes, start, pos = read_tag(buf, pos)
    if mtype != MI_UINT32 or nbytes != 8:
        raise MatError("array flags sub-element malformed")
    flags_word, nzmax = struct.unpack_from("<II", buf, start)
    mclass = flags_word & 0xFF
    is_complex = bool(flags_word & 0x0800)
    mtype, nbytes, start, pos = read_tag(buf, pos)
    if mtype != MI_INT32 or nbytes < 8:
        raise MatError("dimensions sub-element malformed")
    dims = list(struct.unpack_from(f"<{nbytes // 4}i", buf, start))
    mtype, nbytes, start, pos = read_tag(buf, pos)
    if mtype != MI_INT8:
        raise MatError("array name sub-element malformed")
    name = bytes(buf[start:start + nbytes]).decode("ascii")
    out = {"class": mclass, "complex": is_complex, "nzmax": nzmax, "dims": dims, "name": name}
    if is_complex:
        raise MatError(f"complex array {name!r} not supported")
    if mclass == MX_SPARSE:
        fields = []
        for _ in range(3):
            mtype, nbytes, start, pos = read_tag(buf, pos)
            fields.append((mtype, nbytes, start))
        (ir_t, ir_n, ir_s), (jc_t, jc_n, jc_s), (pr_t, pr_n, pr_s) = fields
        if ir_t != MI_INT32 or jc_t != MI_INT32:
            raise MatError(f"sparse ir/jc types {ir_t}/{jc_t}, expected miINT32")
        if pr_t != MI_DOUBLE:
            raise MatError(f"sparse pr type {pr_t}, expected miDOUBLE")
        out["ir"] = numeric_array(buf, ir_t, ir_s, ir_n)
        out["jc"] = numeric_array(buf, jc_t, jc_s, jc_n)
        out["pr_bytes"] = bytes(buf[pr_s:pr_s + pr_n])
    else:
        mtype, nbytes, start, pos = read_tag(buf, pos)
        out["real"] = numeric_array(buf, mtype, start, nbytes)
    if pos < len(buf):
        # Only an imaginary part could follow; flags said real.
        rest = bytes(buf[pos:])
        if rest.strip(b"\0"):
            raise MatError(f"unexpected trailing sub-elements in {name!r}")
    return out


def parse_mat(data: bytes) -> list[dict]:
    if len(data) < 128:
        raise MatError("file shorter than the 128-byte MAT header")
    if not data[:6] == b"MATLAB":
        raise MatError("missing MATLAB header text")
    version, endian = struct.unpack_from("<H2s", data, 124)
    if endian != b"IM" or version != 0x0100:
        raise MatError(f"unsupported MAT header version={version:#x} endian={endian!r}")
    pos = 128
    variables = []
    while pos < len(data):
        mtype, nbytes, start, nxt = read_tag(data, pos)
        if mtype == MI_COMPRESSED:
            inner = inflate(memoryview(data)[start:start + nbytes])
            itype, inbytes, istart, _ = read_tag(inner, 0)
            if itype != MI_MATRIX:
                raise MatError(f"compressed element holds type {itype}, expected miMATRIX")
            if istart + inbytes > len(inner):
                raise MatError("inflated miMATRIX shorter than its tag claims")
            variables.append(parse_matrix(memoryview(inner)[istart:istart + inbytes]))
        elif mtype == MI_MATRIX:
            variables.append(parse_matrix(memoryview(data)[start:start + nbytes]))
        else:
            raise MatError(f"unexpected top-level element type {mtype}")
        pos = nxt
    return variables


def decode_dose_matrix(data: bytes, check_structure: bool = True) -> dict:
    """Return the single sparse double variable 'D' with full validation."""
    variables = parse_mat(data)
    if len(variables) != 1:
        raise MatError(f"expected one variable, found {len(variables)}")
    var = variables[0]
    if var["class"] != MX_SPARSE or var["name"] != "D":
        raise MatError(f"variable is class={var['class']} name={var['name']!r}, expected sparse 'D'")
    if len(var["dims"]) != 2:
        raise MatError(f"sparse matrix rank {len(var['dims'])}")
    nrows, ncols = var["dims"]
    jc, ir, pr_bytes = var["jc"], var["ir"], var["pr_bytes"]
    if len(jc) != ncols + 1 or jc[0] != 0:
        raise MatError("jc length/origin mismatch")
    nnz = jc[-1]
    if len(pr_bytes) != 8 * nnz:
        raise MatError(f"nnz from jc[-1]={nnz} but pr holds {len(pr_bytes) // 8} values")
    if len(ir) < nnz:
        raise MatError("ir shorter than nnz")
    if check_structure:
        for c in range(ncols):
            a, b = jc[c], jc[c + 1]
            if b < a:
                raise MatError(f"jc decreases at column {c}")
            col = ir[a:b]
            if col and (col[0] < 0 or col[-1] >= nrows):
                raise MatError(f"row index out of range in column {c}")
            if any(x >= y for x, y in zip(col, col[1:])):
                raise MatError(f"row indices not strictly increasing in column {c}")
    return {"nrows": nrows, "ncols": ncols, "nnz": nnz, "pr_bytes": pr_bytes}


def value_stats(pr_bytes: bytes) -> dict:
    vals = array("d")
    vals.frombytes(pr_bytes)
    if sys.byteorder != "little":
        vals.byteswap()
    if not vals:
        raise MatError("empty pr array")
    lo, hi = math.inf, -math.inf
    nonpos = nonfinite = 0
    for v in vals:
        if not math.isfinite(v):
            nonfinite += 1
            continue
        if v <= 0.0:
            nonpos += 1
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    return {"min": lo, "max": hi, "nonpositive": nonpos, "nonfinite": nonfinite, "count": len(vals)}


# ----------------------------------------------------------------- archive

def d_members(zf: zipfile.ZipFile) -> list[tuple[int, int, zipfile.ZipInfo]]:
    infos = zf.infolist()
    if len(infos) != EXPECTED_ZIP_ENTRIES:
        raise MatError(f"{ARCHIVE_NAME} has {len(infos)} entries, expected {EXPECTED_ZIP_ENTRIES}")
    members = []
    for info in infos:
        m = D_MEMBER_RE.match(info.filename)
        if m:
            members.append((int(m.group(1)), int(m.group(2)), info))
    if len(members) != EXPECTED_D_MEMBERS:
        raise MatError(f"found {len(members)} *_D.mat members, expected {EXPECTED_D_MEMBERS}")
    total = sum(i.file_size for _, _, i in members)
    if total != EXPECTED_D_UNCOMPRESSED_TOTAL:
        raise MatError(f"*_D.mat uncompressed total {total}, expected {EXPECTED_D_UNCOMPRESSED_TOTAL}")
    members.sort(key=lambda t: (t[0], t[1]))
    return members


def gantry_couch_angles(zf: zipfile.ZipFile) -> list[tuple[int, int]]:
    var = parse_mat(zf.read("GantryCouchAngles.mat"))
    if len(var) != 1 or var[0]["name"] != "GantryCouch" or var[0]["class"] == MX_SPARSE:
        raise MatError("GantryCouchAngles.mat does not hold the full matrix GantryCouch")
    rows, cols = var[0]["dims"]
    vals = var[0]["real"]
    if cols != 2 or len(vals) != rows * 2:
        raise MatError(f"GantryCouch dims {var[0]['dims']}")
    pairs = []
    for r in range(rows):  # column-major storage
        g, c = vals[r], vals[rows + r]
        if g != int(g) or c != int(c):
            raise MatError(f"non-integer angle pair {g},{c}")
        pairs.append((int(g), int(c)))
    return sorted(pairs)


def beaminfo(zf: zipfile.ZipFile, gantry: int, couch: int) -> dict:
    out = {}
    for var in parse_mat(zf.read(f"Gantry{gantry}_Couch{couch}_BEAMINFO.mat")):
        if var["class"] == MX_SPARSE:
            raise MatError("sparse variable in BEAMINFO")
        out[var["name"]] = list(var["real"])
    return out


def pr_tail_independent(data: bytes, nnz: int) -> bytes:
    """Second extraction path: pr is the last sub-element of the inflated
    miMATRIX, so its bytes are the final 8*nnz bytes after a full tag."""
    pos = 128
    mtype, nbytes = struct.unpack_from("<II", data, pos)
    if mtype != MI_COMPRESSED:
        raise MatError("expected a single miCOMPRESSED element")
    inner = zlib.decompressobj().decompress(data[pos + 8:pos + 8 + nbytes])
    itype, ibytes = struct.unpack_from("<II", inner, 0)
    if itype != MI_MATRIX or 8 + ibytes != len(inner):
        raise MatError("inflated payload is not one exact miMATRIX")
    tail_tag = inner[len(inner) - 8 * nnz - 8:len(inner) - 8 * nnz]
    if struct.unpack("<II", tail_tag) != (MI_DOUBLE, 8 * nnz):
        raise MatError("pr tag not found immediately before the final 8*nnz bytes")
    return inner[len(inner) - 8 * nnz:]


def sample_name(gantry: int, couch: int) -> str:
    return f"Gantry{gantry}_Couch{couch}.f64le.bin"


def float_repr(v: float) -> float:
    return struct.unpack("<d", struct.pack("<d", v))[0]


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    archive = Path(args.archive)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    rows = []
    agg = hashlib.sha256()
    total_values = 0
    with zipfile.ZipFile(archive) as zf:
        members = d_members(zf)
        pairs = gantry_couch_angles(zf)
        member_pairs = [(g, c) for g, c, _ in members]
        if pairs != member_pairs:
            raise MatError("GantryCouchAngles.mat does not match the *_D.mat member set")
        for gantry, couch, info in members:
            raw = zf.read(info)  # zipfile checks the member CRC-32
            mat = decode_dose_matrix(raw)
            if mat["nrows"] != EXPECTED_ROWS:
                raise MatError(f"{info.filename}: {mat['nrows']} rows, expected {EXPECTED_ROWS}")
            st = value_stats(mat["pr_bytes"])
            if st["nonfinite"] or st["nonpositive"]:
                raise MatError(f"{info.filename}: {st['nonfinite']} non-finite, {st['nonpositive']} non-positive values")
            if st["min"] == st["max"]:
                raise MatError(f"{info.filename}: constant pr array")
            out = samples_dir / sample_name(gantry, couch)
            tmp = out.with_suffix(".part")
            tmp.write_bytes(mat["pr_bytes"])
            tmp.replace(out)
            agg.update(mat["pr_bytes"])
            total_values += mat["nnz"]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(mat["pr_bytes"]),
                "value_count": mat["nnz"],
                "source_member": info.filename,
                "gantry_deg": gantry,
                "couch_deg": couch,
                "matrix_rows": mat["nrows"],
                "matrix_cols": mat["ncols"],
                "min": float_repr(st["min"]),
                "max": float_repr(st["max"]),
                "sha256": hashlib.sha256(mat["pr_bytes"]).hexdigest(),
            })
            print(f"sample {info.filename}: cols={mat['ncols']} nnz={mat['nnz']} "
                  f"min={st['min']:.6g} max={st['max']:.6g}", flush=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_bytes": 8 * total_values,
        "median_values": sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2,
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    return 0


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    archive = Path(args.archive)
    index_path = Path(args.index)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        raise MatError("duplicate source_member rows in index")
    samples_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.glob("*.bin"))
    if len(on_disk) != EXPECTED_D_MEMBERS or len(rows) != EXPECTED_D_MEMBERS:
        raise MatError(f"{len(on_disk)} sample files / {len(rows)} index rows, expected {EXPECTED_D_MEMBERS}")
    total_values = 0
    agg = hashlib.sha256()
    distinct_hashes = set()
    with zipfile.ZipFile(archive) as zf:
        members = d_members(zf)
        if sorted(sample_name(g, c) for g, c, _ in members) != on_disk:
            raise MatError("sample file names do not match the *_D.mat member set")
        for gantry, couch, info in members:
            row = by_member.get(info.filename)
            if row is None:
                raise MatError(f"index lacks {info.filename}")
            # Independent decode path: zlib via zipfile, MAT walk, structural checks.
            raw = zf.read(info)
            mat = decode_dose_matrix(raw, check_structure=True)
            sample = data_root / row["sample_path"]
            got = sample.read_bytes()
            if got != mat["pr_bytes"]:
                raise MatError(f"{sample}: bytes differ from re-decoded pr array")
            if got != pr_tail_independent(raw, mat["nnz"]):
                raise MatError(f"{sample}: bytes differ from the tail-located pr array")
            beam = beaminfo(zf, gantry, couch)
            if (beam.get("gantryAngle") != [gantry] or beam.get("couchAngle") != [couch]
                    or beam.get("numBeamlets") != [mat["ncols"]]
                    or beam.get("numberNonZerosDij") != [mat["nnz"]]):
                raise MatError(f"{info.filename}: BEAMINFO disagrees with D ({beam.get('numBeamlets')}, {beam.get('numberNonZerosDij')})")
            st = value_stats(got)
            if st["nonfinite"] or st["nonpositive"]:
                raise MatError(f"{sample}: non-finite or non-positive values")
            if st["min"] == st["max"]:
                raise MatError(f"{sample}: constant sample")
            checks = {
                "series_id": SERIES_ID, "dataset_id": DATASET_ID, "numeric_kind": "float",
                "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                "float_format": "ieee754",
                "sample_size_bytes": len(got), "value_count": len(got) // 8,
                "gantry_deg": gantry, "couch_deg": couch,
                "matrix_rows": EXPECTED_ROWS, "matrix_cols": mat["ncols"],
                "min": float_repr(st["min"]), "max": float_repr(st["max"]),
                "sha256": hashlib.sha256(got).hexdigest(),
            }
            for key, want in checks.items():
                if row.get(key) != want:
                    raise MatError(f"{sample}: index {key}={row.get(key)!r}, expected {want!r}")
            if len(got) // 8 < 1000:
                raise MatError(f"{sample}: below 1,000 values")
            if checks["sha256"] in distinct_hashes:
                raise MatError(f"{sample}: duplicate of another sample")
            distinct_hashes.add(checks["sha256"])
            total_values += len(got) // 8
            agg.update(got)
            print(f"ok {sample.name} values={len(got) // 8}", flush=True)
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats.get("total_values") != total_values or stats.get("aggregate_sha256") != agg.hexdigest():
        raise MatError("ingest_stats.json totals disagree with re-derived output")
    if 8 * total_values > 1_000_000_000:
        raise MatError("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={8 * total_values} "
          f"aggregate_sha256={agg.hexdigest()}")
    return 0


# ----------------------------------------------------------------- self-test

def _elem(mtype: int, payload: bytes, small_ok: bool = True) -> bytes:
    if small_ok and len(payload) <= 4:
        return struct.pack("<HH", mtype, len(payload)) + payload.ljust(4, b"\0")
    return struct.pack("<II", mtype, len(payload)) + payload + b"\0" * (_pad8(len(payload)) - len(payload))


def _synthetic_sparse(name: str, nrows: int, cols: list[list[tuple[int, float]]],
                      compressed: bool, small_ok: bool) -> bytes:
    ir, jc, pr = [], [0], []
    for col in cols:
        for r, v in col:
            ir.append(r)
            pr.append(v)
        jc.append(len(ir))
    sub = _elem(MI_UINT32, struct.pack("<II", MX_SPARSE, max(len(ir), 1)), False)
    sub += _elem(MI_INT32, struct.pack("<2i", nrows, len(cols)), False)
    sub += _elem(MI_INT8, name.encode(), small_ok)
    sub += _elem(MI_INT32, struct.pack(f"<{len(ir)}i", *ir), small_ok)
    sub += _elem(MI_INT32, struct.pack(f"<{len(jc)}i", *jc), small_ok)
    sub += _elem(MI_DOUBLE, struct.pack(f"<{len(pr)}d", *pr), small_ok)
    matrix = struct.pack("<II", MI_MATRIX, len(sub)) + sub
    header = b"MATLAB 5.0 MAT-file, synthetic self-test".ljust(116, b" ") + b"\0" * 8 + struct.pack("<H2s", 0x0100, b"IM")
    if compressed:
        z = zlib.compress(matrix)
        return header + struct.pack("<II", MI_COMPRESSED, len(z)) + z
    return header + matrix


def cmd_selftest(_args) -> int:
    import random
    rng = random.Random(12345)
    for compressed in (True, False):
        for small_ok in (True, False):
            nrows = 5000
            cols = []
            for _ in range(7):
                rows_ = sorted(rng.sample(range(nrows), rng.randint(0, 40)))
                cols.append([(r, rng.uniform(1e-7, 1e-2)) for r in rows_])
            data = _synthetic_sparse("D", nrows, cols, compressed, small_ok)
            mat = decode_dose_matrix(data)
            want = b"".join(struct.pack("<d", v) for col in cols for _, v in col)
            assert mat["pr_bytes"] == want, "pr round-trip mismatch"
            assert mat["nrows"] == nrows and mat["ncols"] == 7
            assert mat["nnz"] == sum(len(c) for c in cols)
    # Single-nonzero matrix: ir/jc/pr fit small elements (pr 8 bytes never does).
    data = _synthetic_sparse("D", 10, [[(3, 0.5)]], True, True)
    assert decode_dose_matrix(data)["pr_bytes"] == struct.pack("<d", 0.5)
    # Rejections.
    bad_cases = {
        "wrong name": _synthetic_sparse("X", 10, [[(3, 0.5)]], True, True),
        "unsorted rows": _synthetic_sparse("D", 10, [[(5, 0.5), (3, 0.25)]], False, True),
        "row out of range": _synthetic_sparse("D", 4, [[(7, 0.5)]], False, True),
    }
    for label, blob in bad_cases.items():
        try:
            decode_dose_matrix(blob)
        except MatError:
            continue
        raise AssertionError(f"self-test: {label} not rejected")
    # Truncated jc/pr inconsistency: drop the last pr value but keep jc.
    blob = bytearray(_synthetic_sparse("D", 10, [[(1, 0.5), (2, 0.75)]], False, False))
    try:
        parse_ok = decode_dose_matrix(bytes(blob[:-8]))
    except MatError:
        parse_ok = None
    assert parse_ok is None, "truncated file not rejected"
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--archive", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)
    except (MatError, zipfile.BadZipFile) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
