"""uOttawa variable-speed bearing data (Mendeley v43hmbwxpm v2): download
validation, synthetic self-test and sample build. Pure standard library.

Subcommands
  selftest
      Build a synthetic MAT v5 file (miCOMPRESSED variables, small-element
      tags, an uncompressed miMATRIX) inside a deflate zip and check that the
      decoder returns the right variable by name, byte for byte, and rejects
      malformed/ambiguous input.
  validate-download <download_dir> <members.tsv>
      Check the dataset API JSON (DOI, version, CC BY 4.0, 60 files matching
      the pinned name/size/sha256) and the whole-dataset zip (size, central
      directory vs pinned members, per-member CRC-32 + SHA-256 + MAT header).
      Exit 2 on API problems, 3 on zip problems (caller removes the zip).
  build <download_dir> <members.tsv> <samples_dir> <index.jsonl> <stats.json>
        <dataset_id> <series_id> <data_root>
      Decode MAT variable 'Channel_2' (encoder voltage) of every member and
      write it unchanged as little-endian float64, one file per recording.
"""
import array
import hashlib
import io
import json
import os
import struct
import sys
import zipfile
import zlib

ZIP_NAME = "v43hmbwxpm-2.zip"
ZIP_SIZE = 799407431
ZIP_ETAG = "1a3301b87c51218ad7aa8e70cf1961d6-153"
API_NAME = "dataset_v43hmbwxpm.json"
DOI = "10.17632/v43hmbwxpm.2"
VAR = "Channel_2"
N_VALUES = 2_000_000
N_FILES = 60
HEALTH = {"H": "healthy", "I": "inner_race_fault", "O": "outer_race_fault",
          "B": "ball_fault", "C": "combined_faults"}
SPEED = {"A": "increasing", "B": "decreasing", "C": "increasing_then_decreasing",
         "D": "decreasing_then_increasing"}

MI_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8}


class MatError(ValueError):
    pass


def die(msg, code=1):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- MAT v5 ----
def _pad8(n):
    return (n + 7) & ~7


def _tag(buf, off):
    """(type, nbytes, data_off, next_off) of the data element at off."""
    if off + 8 > len(buf):
        raise MatError(f"tag at {off} runs past end ({len(buf)})")
    t, n = struct.unpack_from("<II", buf, off)
    if t >> 16:  # small data element: upper 16 bits nbytes, lower 16 bits type
        nb, t = t >> 16, t & 0xFFFF
        if nb > 4:
            raise MatError(f"bad small element at {off}")
        return t, nb, off + 4, off + 8
    end = off + 8 + n
    if end > len(buf):
        raise MatError(f"element at {off} (type {t}, {n} bytes) runs past end")
    return t, n, off + 8, off + 8 + _pad8(n)


def parse_header(buf):
    if len(buf) < 128 or not buf.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MAT v5 file")
    ver, endian = struct.unpack_from("<H2s", buf, 124)
    if endian != b"IM" or ver != 0x0100:
        raise MatError(f"unsupported MAT header version={ver:#x} endian={endian!r}")
    return buf[:116].rstrip(b" \x00").decode("latin-1")


def parse_matrix(m):
    t, _n, doff, end = _tag(m, 0)
    if t != 14:
        raise MatError(f"expected miMATRIX, got type {t}")
    ft, fn, fdo, p = _tag(m, doff)
    if ft != 6 or fn != 8:
        raise MatError("bad array-flags subelement")
    flags = struct.unpack_from("<I", m, fdo)[0]
    info = {"class_code": flags & 0xFF, "complex": bool(flags & 0x800)}
    dt, dn, ddo, p = _tag(m, p)
    if dt != 5 or dn % 4 or dn < 8:
        raise MatError("bad dimensions subelement")
    info["dims"] = list(struct.unpack_from(f"<{dn // 4}i", m, ddo))
    nt, nn, ndo, p = _tag(m, p)
    if nt not in (1, 2, 16):
        raise MatError("bad array-name subelement")
    info["name"] = bytes(m[ndo:ndo + nn]).decode("latin-1")
    if 6 <= info["class_code"] <= 15:
        rt, rn, rdo, p = _tag(m, p)
        if rt not in MI_SIZE or rn % MI_SIZE[rt]:
            raise MatError(f"bad real-part subelement of {info['name']!r}")
        info["data_type"] = rt
        info["data"] = bytes(m[rdo:rdo + rn])
        if _pad8(p) != _pad8(end):
            raise MatError(f"{info['name']!r}: trailing subelements (imaginary part?)")
    return info


def read_variables(buf):
    text = parse_header(buf)
    out = []
    off = 128
    while off < len(buf):
        t, n, doff, nxt = _tag(buf, off)
        if t == 15:
            d = zlib.decompressobj()
            m = d.decompress(buf[doff:doff + n])
            if not d.eof:
                raise MatError(f"truncated miCOMPRESSED stream at {off}")
            out.append(parse_matrix(m))
            off = doff + n
        elif t == 14:
            out.append(parse_matrix(buf[off:nxt]))
            off = nxt
        else:
            raise MatError(f"unexpected top-level element type {t} at {off}")
    if off != len(buf):
        raise MatError(f"top-level chain ends at {off}, file size {len(buf)}")
    return text, out


def get_double_column(buf, name, n_values):
    """Return (header_text, little-endian float64 bytes, names) for variable
    `name`, which must be a real double (class 6) n_values x 1 miDOUBLE."""
    text, vs = read_variables(buf)
    names = [v["name"] for v in vs]
    hits = [v for v in vs if v["name"] == name]
    if len(hits) != 1:
        raise MatError(f"variable {name!r} found {len(hits)} times (have {names})")
    v = hits[0]
    if v["class_code"] != 6 or v["complex"]:
        raise MatError(f"{name!r}: class {v['class_code']} complex={v['complex']}, want real double")
    if v["dims"] != [n_values, 1]:
        raise MatError(f"{name!r}: dims {v['dims']}, want [{n_values}, 1]")
    if v["data_type"] != 9 or len(v["data"]) != 8 * n_values:
        raise MatError(f"{name!r}: data type {v['data_type']} / {len(v['data'])} bytes, want miDOUBLE {8 * n_values}")
    return text, v["data"], names


# ------------------------------------------------------------- self-test ----
def _el(t, data, small_ok=True):
    if small_ok and len(data) <= 4:
        return struct.pack("<HH", t, len(data)) + data + b"\0" * (4 - len(data))
    return struct.pack("<II", t, len(data)) + data + b"\0" * (_pad8(len(data)) - len(data))


def _matrix(name, cls, dims, dtype, data, small_name=True):
    body = (_el(6, struct.pack("<II", cls, 0), False)
            + _el(5, struct.pack(f"<{len(dims)}i", *dims), False)
            + _el(1, name.encode(), small_name)
            + _el(dtype, data, False))
    return struct.pack("<II", 14, len(body)) + body


def _mat_file(elements):
    hdr = b"MATLAB 5.0 MAT-file, Platform: PCWIN64, Created on: synthetic selftest"
    hdr = hdr.ljust(116, b" ") + b"\0" * 8 + struct.pack("<H", 0x0100) + b"IM"
    out = hdr
    for e, compress in elements:
        if compress:
            z = zlib.compress(e)
            out += struct.pack("<II", 15, len(z)) + z
        else:
            out += e
    return out


def selftest():
    n = 1003
    ch1 = struct.pack(f"<{n}d", *[0.000328774 * ((i * 37) % 301 - 150) for i in range(n)])
    ch2 = struct.pack(f"<{n}d", *[(4.2 if (i // 3) % 2 else 0.036) + 0.000328774 * (i % 5) for i in range(n)])
    mat = _mat_file([
        (_matrix("Channel_1", 6, [n, 1], 9, ch1), True),
        (_matrix("x", 6, [1, 1], 9, struct.pack("<d", 1.5)), False),  # small name tag, uncompressed
        (_matrix(VAR, 6, [n, 1], 9, ch2), True),
    ])
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("1 Data collected from a healthy bearing/", b"")
        z.writestr("1 Data collected from a healthy bearing/H-A-1.mat", mat)
    with zipfile.ZipFile(io.BytesIO(bio.getvalue())) as z:
        raw = z.read("1 Data collected from a healthy bearing/H-A-1.mat")
    text, data, names = get_double_column(raw, VAR, n)
    assert names == ["Channel_1", "x", VAR], names
    assert data == ch2 and text.startswith("MATLAB 5.0 MAT-file"), "Channel_2 round-trip failed"
    assert get_double_column(raw, "Channel_1", n)[1] == ch1
    bad_cases = {
        "duplicate": _mat_file([(_matrix(VAR, 6, [n, 1], 9, ch2), True)] * 2),
        "single": _mat_file([(_matrix(VAR, 7, [n, 1], 7, ch2[:4 * n]), True)]),
        "dims": _mat_file([(_matrix(VAR, 6, [1, n], 9, ch2), True)]),
        "missing": _mat_file([(_matrix("Channel_1", 6, [n, 1], 9, ch1), True)]),
        "truncated": mat[:-50],
    }
    for label, buf in bad_cases.items():
        try:
            get_double_column(buf, VAR, n)
        except MatError:
            continue
        raise AssertionError(f"decoder accepted malformed input: {label}")
    print("selftest ok: MAT v5 (miCOMPRESSED + uncompressed + small tags) in deflate zip; 5 malformed cases rejected")


# ------------------------------------------------------------ download -----
def load_members(path):
    rows = [ln.rstrip("\n").split("\t") for ln in open(path, encoding="utf-8")
            if ln.strip() and not ln.startswith("#")]
    head = rows[0]
    members = [dict(zip(head, r)) for r in rows[1:]]
    if len(members) != N_FILES or len({m["filename"] for m in members}) != N_FILES:
        die(f"members.tsv must list {N_FILES} distinct files")
    return sorted(members, key=lambda m: m["filename"])


def multipart_etag(path, part=5 * 1024 * 1024):
    digests = []
    with open(path, "rb") as f:
        while True:
            b = f.read(part)
            if not b:
                break
            digests.append(hashlib.md5(b).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def validate_download(dl, members_path):
    members = load_members(members_path)
    api = json.load(open(os.path.join(dl, API_NAME), encoding="utf-8"))
    lic = api.get("data_licence") or {}
    if (api.get("doi") or {}).get("id") != DOI or api.get("version") != 2:
        die(f"API identity mismatch: doi={api.get('doi')} version={api.get('version')}", 2)
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("url", ""):
        die(f"licence changed: {lic.get('short_name')} {lic.get('url')}", 2)
    files = {f["filename"]: f for f in api.get("files", [])}
    if len(files) != N_FILES:
        die(f"API lists {len(files)} files, expected {N_FILES}", 2)
    for m in members:
        f = files.get(m["filename"])
        cd = (f or {}).get("content_details") or {}
        if f is None or cd.get("size") != int(m["size"]) or cd.get("sha256_hash") != m["sha256"]:
            die(f"API record for {m['filename']} differs from pinned size/sha256", 2)
    print(f"api ok: doi={DOI} version=2 licence=CC BY 4.0 files={len(files)} (pinned sizes and sha256 match)")

    zpath = os.path.join(dl, ZIP_NAME)
    if os.path.getsize(zpath) != ZIP_SIZE:
        die(f"zip size {os.path.getsize(zpath)} != {ZIP_SIZE}", 3)
    try:
        with zipfile.ZipFile(zpath) as z:
            infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
            if sorted(infos) != sorted(m["zip_member"] for m in members):
                die(f"zip members differ from pin: {set(infos) ^ {m['zip_member'] for m in members}}", 3)
            for m in members:
                i = infos[m["zip_member"]]
                if (i.file_size, i.compress_size, i.CRC) != (int(m["size"]), int(m["compressed_size"]), int(m["crc32"], 16)):
                    die(f"{m['filename']}: central-directory size/CRC differs from pin", 3)
                raw = z.read(i)  # zipfile checks CRC-32
                if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                    die(f"{m['filename']}: SHA-256 mismatch with publisher hash", 3)
                parse_header(raw)
                print(f"member ok {m['filename']} {len(raw)} B sha256 ok")
    except (zipfile.BadZipFile, zlib.error, MatError) as e:
        die(f"zip invalid: {e}", 3)
    et = multipart_etag(zpath)
    print(f"zip ok: {ZIP_SIZE} B, {N_FILES} members verified; local S3 multipart ETag(5 MiB parts) "
          f"{et} {'matches' if et == ZIP_ETAG else 'differs from'} pinned {ZIP_ETAG} (informational)")


# ---------------------------------------------------------------- build ----
def build(dl, members_path, samples_dir, index_path, stats_path, dataset_id, series_id, data_root):
    if sys.byteorder != "little":
        die("build assumes a little-endian host for array('d') statistics")
    members = load_members(members_path)
    out_dir = os.path.join(samples_dir, series_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    rows = []
    with zipfile.ZipFile(os.path.join(dl, ZIP_NAME)) as z:
        for m in members:
            stem = m["filename"][:-4]
            hc, sp, trial = stem.split("-")
            raw = z.read(m["zip_member"])
            if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                die(f"{stem}: SHA-256 mismatch")
            try:
                text, data, names = get_double_column(raw, VAR, N_VALUES)
            except MatError as e:
                die(f"{stem}: {e}")
            if names != ["Channel_1", "Channel_2"]:
                die(f"{stem}: unexpected variables {names}")
            vals = array.array("d")
            vals.frombytes(data)
            lo = sum(1 for v in vals if v < 2.0)
            changes = sum(1 for a, b in zip(vals, vals[1:]) if (a < 2.0) != (b < 2.0))
            rel = f"samples/{dataset_id}/{series_id}/{stem}.f64"
            with open(os.path.join(data_root, rel), "wb") as f:
                f.write(data)
            row = {
                "dataset_id": dataset_id, "series_id": series_id, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(data), "value_count": N_VALUES,
                "source_file": m["filename"], "zip_member": m["zip_member"],
                "source_sha256": m["sha256"], "mat_variable": VAR,
                "health_condition": HEALTH[hc], "speed_profile": SPEED[sp], "trial": int(trial),
                "sample_rate_hz": 200000, "duration_s": 10.0,
                "min": min(vals), "max": max(vals),
                "low_state_fraction": round(lo / N_VALUES, 6), "state_changes": changes,
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            rows.append(row)
            print(f"ok {stem}: min={row['min']:.6f} max={row['max']:.6f} low={row['low_state_fraction']:.3f} "
                  f"changes={changes} ({text[:40]})")
    with open(index_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": dataset_id, "series_id": series_id, "sample_count": len(rows),
             "total_values": sum(r["value_count"] for r in rows),
             "total_size_bytes": sum(r["sample_size_bytes"] for r in rows)}
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print(f"build summary: {json.dumps(stats)}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "selftest":
        selftest()
    elif cmd == "validate-download":
        validate_download(*sys.argv[2:4])
    elif cmd == "build":
        build(*sys.argv[2:10])
    else:
        die(__doc__)


if __name__ == "__main__":
    main()
