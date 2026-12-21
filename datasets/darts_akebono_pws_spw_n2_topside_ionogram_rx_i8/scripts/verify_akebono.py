"""Independent verification for darts_akebono_pws_spw_n2_topside_ionogram_rx_i8.

Does NOT import the build's CDF reader: it re-walks every pinned CDF file with
its own minimal code (CDR -> GDR -> zVDR chain by name -> VXR tree -> VVR),
re-derives the Gain filter and the keep rule, byte-compares every sample,
checks the index rows, the download checksums, degeneracy guards, the
repository floors and the manifest totals.
"""

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "darts_akebono_pws_spw_n2_topside_ionogram_rx_i8"
SERIES_ID = "akebono_spw_n2_rx_i8"
FILE_SIZE = 73055
NVAL = 256 * 128


class Bad(Exception):
    pass


def _u(fmt, b, o):
    return struct.unpack_from(fmt, b, o)


def find_var(b, want):
    """Return (dtype, maxrec, vxr_head, flags, dims) of zVariable `want`."""
    if b[:8] != b"\xcd\xf3\x00\x01\x00\x00\xff\xff":
        raise Bad("magic")
    (gdr,) = _u(">q", b, 20)
    if _u(">i", b, gdr + 8)[0] != 2:
        raise Bad("GDR type")
    (vdr,) = _u(">q", b, gdr + 20)
    hops = 0
    while vdr:
        hops += 1
        if hops > 64 or _u(">i", b, vdr + 8)[0] != 8:
            raise Bad("zVDR chain")
        name = b[vdr + 84:vdr + 340].split(b"\0")[0].decode("ascii")
        if name == want:
            dtype, maxrec, vxr = _u(">iiq", b, vdr + 20)
            flags, srec = _u(">ii", b, vdr + 44)
            (nd,) = _u(">i", b, vdr + 340)
            dims = list(_u(f">{nd}i", b, vdr + 344))
            if srec:
                raise Bad("sparse")
            return dtype, maxrec, vxr, flags, dims
        (vdr,) = _u(">q", b, vdr + 12)
    raise Bad(f"no variable {want}")


def collect(b, vxr, recsz, acc, depth=0):
    if depth > 8:
        raise Bad("VXR depth")
    while vxr:
        size, typ, nxt, n, used = _u(">qiqii", b, vxr)
        if typ != 6:
            raise Bad("VXR type")
        firsts = _u(f">{n}i", b, vxr + 28)
        lasts = _u(f">{n}i", b, vxr + 28 + 4 * n)
        offs = _u(f">{n}q", b, vxr + 28 + 8 * n)
        for k in range(used):
            csize, ctyp = _u(">qi", b, offs[k])
            if offs[k] + csize > len(b):
                raise Bad("child outside file")
            if ctyp == 6:
                collect(b, offs[k], recsz, acc, depth + 1)
            elif ctyp == 7:
                nbytes = (lasts[k] - firsts[k] + 1) * recsz
                if csize - 12 < nbytes:
                    raise Bad("short VVR")
                for r in range(firsts[k], lasts[k] + 1):
                    if r in acc:
                        raise Bad("record overlap")
                    o = offs[k] + 12 + (r - firsts[k]) * recsz
                    acc[r] = b[o:o + recsz]
            else:
                raise Bad(f"child type {ctyp}")
        vxr = nxt


def records(b, name, recsz):
    dtype, maxrec, vxr, flags, dims = find_var(b, name)
    if flags & 4:
        raise Bad("compressed variable")
    acc = {}
    collect(b, vxr, recsz, acc)
    try:
        return dtype, dims, maxrec, b"".join(acc[r] for r in range(maxrec + 1))
    except KeyError as e:
        raise Bad(f"{name}: record {e} not covered")


def independent_rx_gain(b):
    """-> (rx bytes [256*128], gain list [256])."""
    dtype, dims, maxrec, rx = records(b, "RX", 128)
    if (dtype, dims, maxrec) != (1, [128], 255):
        raise Bad(f"RX dtype/dims/maxrec {dtype} {dims} {maxrec}")
    gdt, gdims, gmax, graw = records(b, "Gain", 1)
    if (gdt, gdims, gmax) != (1, [], 255):
        raise Bad("Gain shape")
    return rx, list(struct.unpack("256b", graw))


def jumps(vals):
    """Independent count of big adjacent-delay jumps: rows of 128 delays, pairs
    (j, j+1) for j in 1..126, both cells != 0, |diff| >= 25."""
    total = 0
    for base in range(0, NVAL, 128):
        for j in range(1, 127):
            x, y = vals[base + j], vals[base + j + 1]
            if x and y and (x - y >= 25 or y - x >= 25):
                total += 1
    return total


def rule(rx):
    """-> (decision, Counter, big_jump_pairs)."""
    vals = struct.unpack(f"{NVAL}b", rx)
    cnt = collections.Counter(vals)
    if any(v < 0 or v > 80 or v % 5 for v in cnt):
        raise Bad(f"off-lattice values {sorted(cnt)}")
    nj = jumps(vals)
    if cnt.get(0, 0) * 4 > NVAL:
        return "drop:mostly_null", cnt, nj
    if max(cnt.values()) * 5 >= NVAL * 4:
        return "drop:dominant_value", cnt, nj
    if len(cnt) < 2:
        return "drop:constant", cnt, nj
    if nj > 1000:
        return "drop:corrupt_frame", cnt, nj
    return "keep", cnt, nj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    errors = []

    def fail(msg):
        errors.append(msg)
        if len(errors) < 30:
            print("FAIL", msg, file=sys.stderr)

    src = [l.rstrip("\n").split("\t") for l in open(a.sources)][1:]
    sums = {}
    for line in open(os.path.join(dl, "SHA256SUMS")):
        h, rel = line.split()
        sums[rel] = h
    if len(sums) != len(src):
        fail(f"SHA256SUMS has {len(sums)} entries, sources {len(src)}")
    validation = {}
    with open(os.path.join(dl, "validation.tsv")) as fh:
        fh.readline()
        for line in fh:
            d, name, st = line.rstrip("\n").split("\t", 2)
            validation[name] = st

    index = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected = []
    decisions = collections.Counter()
    gcount = collections.Counter()
    ceil_frac = []
    null_soundings = 0
    max_jumps = 0
    days = set()
    low_soundings = low_total = 0
    for y, d, name, size, gain in src:
        fp = os.path.join(dl, d, name)
        b = open(fp, "rb").read()
        if len(b) != FILE_SIZE or len(b) != int(size):
            fail(f"{name}: size {len(b)}")
            continue
        if hashlib.sha256(b).hexdigest() != sums.get(f"{d}/{name}"):
            fail(f"{name}: sha256 differs from SHA256SUMS")
        st = validation.get(name)
        if st is None:
            fail(f"{name}: missing from validation.tsv")
            continue
        if st != "ok":
            # only the reader's deliberate refusals or a gain change may skip
            if not (st.startswith("skip:unsupported:") or st.startswith("skip:gain:")):
                fail(f"{name}: bad validation status {st}")
            decisions["skip"] += 1
            continue
        try:
            rx, gains = independent_rx_gain(b)
            dec, cnt, nj = rule(rx)
        except (Bad, struct.error) as e:
            fail(f"{name}: {e}")
            continue
        if set(gains) != {-20}:
            fail(f"{name}: gains {sorted(set(gains))} but validated ok")
            continue
        decisions[dec] += 1
        if dec != "keep":
            continue
        max_jumps = max(max_jumps, nj)
        gcount.update(cnt)
        days.add(d)
        low_cells = sum(cnt.get(k, 0) for k in (5, 10, 15, 20))
        if low_cells:
            low_soundings += 1
            low_total += low_cells
        ceil_frac.append(cnt.get(75, 0) / NVAL)
        if cnt.get(0, 0):
            null_soundings += 1
        stem = name[len("ak_h1_pws_spw_"):-len("_n2_v01.cdf")]
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".i8")
        expected.append(rel)
        r = by_path.get(rel)
        if r is None:
            fail(f"{rel}: not in index")
            continue
        sp = os.path.join(root, rel)
        if not os.path.exists(sp):
            fail(f"{rel}: sample missing")
            continue
        sb = open(sp, "rb").read()
        if sb != rx:
            fail(f"{rel}: bytes differ from independent decode")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                "sample_size_bytes": NVAL, "value_count": NVAL, "gain_db": -20,
                "source_file": f"{y}/{d}/{name}",
                "min": min(cnt), "max": max(cnt), "distinct": len(cnt),
                "null_cells": cnt.get(0, 0), "ceiling75_cells": cnt.get(75, 0),
                "big_jump_pairs": nj,
                "sha256": hashlib.sha256(rx).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
    if sorted(expected) != sorted(by_path):
        fail(f"index has {len(by_path)} rows, expected {len(expected)}")
    on_disk = sorted(f for f in os.listdir(sdir)) if os.path.isdir(sdir) else []
    if len(on_disk) != len(expected):
        fail(f"{len(on_disk)} files in samples dir, expected {len(expected)}")

    n = len(expected)
    total = n * NVAL
    print(f"decisions={dict(decisions)} samples={n} total_bytes={total}")
    if n:
        tot_vals = sum(gcount.values())
        dist = {k: round(v / tot_vals, 4) for k, v in sorted(gcount.items())}
        print(f"global code distribution={dist}")
        cf = sorted(ceil_frac)
        print(f"ceiling(75) fraction per sounding: min={cf[0]:.3f} median={cf[n // 2]:.3f} "
              f"p95={cf[int(0.95 * (n - 1))]:.3f} max={cf[-1]:.3f}; "
              f"soundings with null(0) cells={null_soundings}")
        print(f"days={len(days)} span={min(days)}..{max(days)}; codes 5..20: {low_total} cells "
              f"in {low_soundings} soundings; max big_jump_pairs kept={max_jumps}")
        if len(gcount) < 8:
            fail(f"only {len(gcount)} distinct codes overall")
        if max(gcount.values()) / tot_vals > 0.80:
            fail("global modal share > 0.80")
    if len({r["sha256"] for r in index}) != len(index):
        fail("duplicate sample contents")
    # repository floors (primary only)
    if total < 10000 and total < 100000:
        fail("aggregate floor")
    if NVAL < 1000:
        fail("median floor")
    if n < 20:
        fail(f"only {n} samples")
    # manifest totals
    m = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in m["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    else:
        if prim[0]["sample_count"] != n:
            fail(f"manifest sample_count {prim[0]['sample_count']} != {n}")
        if prim[0]["total_size_bytes"] != total:
            fail(f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {total}")
    if errors:
        sys.exit(f"verify FAILED with {len(errors)} errors")
    print("verify OK")


if __name__ == "__main__":
    main()
