"""Independent verification of the uOttawa encoder-voltage samples.

Does not import uottawa.py. Parses the zip end-of-central-directory and
central directory itself, raw-inflates each pinned member from its local
header, checks size + CRC-32 + publisher SHA-256, walks the MAT v5 elements
with its own reader, selects 'Channel_2' by name, byte-compares the sample,
recomputes index statistics from the stored float64 values, and rejects
constant, degenerate, non-bimodal (e.g. swapped vibration channel) or
off-lattice samples. Finally checks manifest totals.

Usage: verify_samples.py <members.tsv> <zip> <index.jsonl> <manifest.toml>
                         <data_root> <dataset_id> <series_id>
       verify_samples.py --selftest
"""
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]
N = 2_000_000
N_FILES = 60
STEP0 = 0.0003287743      # ADC code width (V) measured on H-D-2 Channel_2
MODE_LIMIT = 0.80
DISTINCT_MIN = 1000
LOW_BAND = (-0.5, 0.6)    # encoder low state (~0.04 V)
HIGH_BAND = (3.4, 4.9)    # encoder high state (~4.2 V)


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def central_directory(f, size):
    f.seek(max(0, size - 65558))
    tail = f.read()
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        fail("no end-of-central-directory record")
    _s, _d, _cd, _n, total, cd_size, cd_off, _c = struct.unpack_from("<IHHHHIIH", tail, i)
    f.seek(cd_off)
    cd = f.read(cd_size)
    out, p = {}, 0
    for _ in range(total):
        (sig, _vm, _vn, _fl, meth, _t, _dt, crc, csize, usize, fnl, el, cl,
         _dn, _ia, _ea, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        if sig != 0x02014B50:
            fail("bad central-directory signature")
        name = cd[p + 46:p + 46 + fnl].decode("utf-8")
        out[name] = (meth, crc, csize, usize, lho)
        p += 46 + fnl + el + cl
    return out


def read_member(f, entry):
    meth, crc, csize, usize, lho = entry
    f.seek(lho)
    sig, _v, _fl, _m, _t, _d, _c, _cs, _us, fnl, el = struct.unpack("<IHHHHHIIIHH", f.read(30))
    if sig != 0x04034B50 or meth != 8:
        fail("bad local header or non-deflate member")
    f.seek(lho + 30 + fnl + el)
    d = zlib.decompressobj(-15)
    raw = d.decompress(f.read(csize)) + d.flush()
    if len(raw) != usize or zlib.crc32(raw) & 0xFFFFFFFF != crc:
        fail("member size/CRC-32 mismatch after inflate")
    return raw


def sub(buf, pos):
    word, n = struct.unpack_from("<II", buf, pos)
    if word & 0xFFFF0000:
        return word & 0xFFFF, word >> 16, pos + 4, pos + 8
    return word, n, pos + 8, pos + 8 + (-(-n // 8)) * 8


def find_var(mat, want):
    if mat[:19] != b"MATLAB 5.0 MAT-file" or mat[126:128] != b"IM":
        fail("bad MAT v5 header")
    pos, hits, names = 128, [], []
    while pos < len(mat):
        t, n = struct.unpack_from("<II", mat, pos)
        if t == 15:
            elem = zlib.decompress(mat[pos + 8:pos + 8 + n])
            pos += 8 + n
        elif t == 14:
            elem = mat[pos:pos + 8 + n]
            pos += 8 + (-(-n // 8)) * 8
        else:
            fail(f"top-level element type {t}")
        mt, _mn, p, _ = sub(elem, 0)
        if mt != 14:
            fail("element is not a matrix")
        _ft, _fn, fp, p = sub(elem, p)
        flags = struct.unpack_from("<I", elem, fp)[0]
        _dt, dn, dp, p = sub(elem, p)
        dims = list(struct.unpack_from(f"<{dn // 4}i", elem, dp))
        _nt, nn, npos, p = sub(elem, p)
        name = elem[npos:npos + nn].decode("latin-1")
        names.append(name)
        if name == want:
            rt, rn, rp, _ = sub(elem, p)
            hits.append((flags, dims, rt, elem[rp:rp + rn]))
    if pos != len(mat):
        fail("MAT element chain does not end at file end")
    if len(hits) != 1:
        fail(f"variable {want!r} found {len(hits)} times in {names}")
    return hits[0], names


def check_signal(stem, vals):
    """Encoder pulse-train sanity: bimodal two-level signal on one ADC lattice."""
    n = len(vals)
    lo = sum(1 for v in vals if LOW_BAND[0] <= v <= LOW_BAND[1])
    hi = sum(1 for v in vals if HIGH_BAND[0] <= v <= HIGH_BAND[1])
    mid = n - lo - hi
    if not (0.2 <= lo / n <= 0.8 and 0.2 <= hi / n <= 0.8):
        fail(f"{stem}: not bimodal (low {lo / n:.3f}, high {hi / n:.3f}); swapped vibration channel?")
    if mid / n > 0.10:
        fail(f"{stem}: {mid / n:.3f} of values between the two encoder levels")
    changes = sum(1 for a, b in zip(vals, vals[1:]) if (a < 2.0) != (b < 2.0))
    if changes < 1000:
        fail(f"{stem}: only {changes} state changes")
    distinct = sorted(set(vals))
    span = distinct[-1] - distinct[0]
    k = round(span / STEP0)
    step = span / k
    if abs(step / STEP0 - 1) > 0.005:
        fail(f"{stem}: ADC step {step:.10f} differs from {STEP0}")
    worst = max(abs((v - distinct[0]) / step - round((v - distinct[0]) / step)) for v in distinct)
    if worst > 0.05:
        fail(f"{stem}: values off the affine ADC lattice (worst residual {worst:.3f} code)")
    return lo / n, hi / n, mid / n, changes, len(distinct), step, worst


def selftest():
    # A synthetic pulse train on a lattice passes; a vibration-like signal fails.
    x0 = 0.0363458
    good = [x0 + STEP0 * ((i * 7) % 5) if (i // 4) % 2 == 0 else x0 + STEP0 * (12650 + (i * 3) % 11)
            for i in range(20000)]
    check_signal("synthetic_pulse", good)
    pid = os.fork()
    if pid == 0:
        sys.stderr = open(os.devnull, "w")
        check_signal("synthetic_vibration", [STEP0 * ((i * 37) % 301 - 150) for i in range(20000)])
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    if os.WEXITSTATUS(status) == 0:
        print("verify selftest FAILED: vibration-like signal accepted", file=sys.stderr)
        sys.exit(1)
    print("verify selftest ok: lattice pulse train accepted, vibration-like signal rejected")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return
    members_path, zip_path, index_path, manifest_path, data_root, dataset_id, series_id = sys.argv[1:8]
    rows = [ln.rstrip("\n").split("\t") for ln in open(members_path, encoding="utf-8")
            if ln.strip() and not ln.startswith("#")]
    members = sorted((dict(zip(rows[0], r)) for r in rows[1:]), key=lambda m: m["filename"])
    if len(members) != N_FILES:
        fail(f"{len(members)} pinned members, expected {N_FILES}")
    idx = [json.loads(ln) for ln in open(index_path, encoding="utf-8") if ln.strip()]
    if len(idx) != len(members):
        fail(f"index rows {len(idx)} != {len(members)}")
    sample_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    on_disk = sorted(os.listdir(sample_dir))
    expect = sorted(m["filename"][:-4] + ".f64" for m in members)
    if on_disk != expect:
        fail(f"sample files differ from pinned members: {set(on_disk) ^ set(expect)}")
    if sorted(os.listdir(os.path.join(data_root, "samples", dataset_id))) != [series_id]:
        fail("unexpected extra series directories")
    size = os.path.getsize(zip_path)
    total_vals = total_bytes = 0
    steps, digests = [], set()
    with open(zip_path, "rb") as f:
        cd = central_directory(f, size)
        for m, row in zip(members, idx):
            stem = m["filename"][:-4]
            for k in REQ:
                if k not in row:
                    fail(f"{stem}: index missing {k}")
            if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                    row["element_size_bytes"], row["float_format"]) != (dataset_id, series_id, "float", 64, "little", 8, "ieee754"):
                fail(f"{stem}: index type fields wrong")
            if row["sample_path"] != f"samples/{dataset_id}/{series_id}/{stem}.f64":
                fail(f"{stem}: sample_path {row['sample_path']}")
            entry = cd.get(m["zip_member"])
            if entry is None:
                fail(f"{stem}: member missing from zip")
            raw = read_member(f, entry)
            if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                fail(f"{stem}: publisher SHA-256 mismatch")
            (flags, dims, rt, data), names = find_var(raw, "Channel_2")
            if names != ["Channel_1", "Channel_2"]:
                fail(f"{stem}: variables {names}")
            if flags & 0xFF != 6 or flags & 0x800 or rt != 9 or dims != [N, 1] or len(data) != 8 * N:
                fail(f"{stem}: Channel_2 not a real miDOUBLE {N}x1 double (flags {flags:#x}, dims {dims}, type {rt})")
            sample = open(os.path.join(data_root, row["sample_path"]), "rb").read()
            if sample != data:
                fail(f"{stem}: sample bytes differ from re-derived Channel_2")
            if row["value_count"] != N or row["sample_size_bytes"] != len(sample):
                fail(f"{stem}: index counts wrong")
            dig = hashlib.sha256(sample).hexdigest()
            if row.get("sha256") != dig:
                fail(f"{stem}: sha256 mismatch")
            if dig in digests:
                fail(f"{stem}: duplicate sample content")
            digests.add(dig)
            vals = struct.unpack(f"<{N}d", sample)
            if not all(math.isfinite(v) for v in vals):
                fail(f"{stem}: non-finite values")
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                fail(f"{stem}: constant sample")
            if row["min"] != vmin or row["max"] != vmax:
                fail(f"{stem}: index min/max differ from stored float64")
            mode_n = collections.Counter(vals).most_common(1)[0][1]
            if mode_n / N >= MODE_LIMIT:
                fail(f"{stem}: one value fills {mode_n / N:.3f}")
            lo, hi, mid, changes, distinct, step, worst = check_signal(stem, vals)
            if distinct < DISTINCT_MIN:
                fail(f"{stem}: only {distinct} distinct values")
            if row["state_changes"] != changes:
                fail(f"{stem}: index state_changes {row['state_changes']} != {changes}")
            steps.append(step)
            total_vals += N
            total_bytes += len(sample)
            print(f"ok {stem}: min={vmin:.5f} max={vmax:.5f} low={lo:.3f} high={hi:.3f} mid={mid:.4f} "
                  f"changes={changes} distinct={distinct} mode={mode_n / N:.3f} step={step:.10f} resid={worst:.3f}")
    if max(steps) / min(steps) - 1 > 0.002:
        fail(f"ADC step varies across files: {min(steps):.10f}..{max(steps):.10f}")
    man = tomllib.load(open(manifest_path, "rb"))
    ser = [s for s in man["series"] if s["id"] == series_id]
    if len(man["series"]) != 1 or len(ser) != 1:
        fail("manifest must declare exactly this one series")
    if ser[0]["sample_count"] != len(idx) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1e9 bytes")
    print(f"verify summary: samples={len(idx)} values={total_vals} bytes={total_bytes} "
          f"adc_step={min(steps):.10f}..{max(steps):.10f}")


if __name__ == "__main__":
    main()
