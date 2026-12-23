#!/usr/bin/env python3
"""Independent verification of the Diviner RDR channel-7 radiance samples.

Does not import the build module. Re-derives every sample by a different
route: the zip's local file header is parsed with struct and the deflate
stream is inflated with zlib (CRC-32 and size checked against the header),
and fields are taken by the fixed START_BYTE/BYTES slices of DLRE_RDR.FMT
(af bytes 172-175, c byte 200, radiance bytes 241-250), whereas the build
uses zipfile + comma splitting + names from the table's '#' column line.
Same pinned policy: c == 7; af >= 0, af // 100 == 1, (af // 10) % 10 in
{1, 2}; radiance -9999/-9998 dropped; kept radiance must be fixed 4-decimal
text in -1000..1000 on the 1e-4 lattice. Then compares the bytes with the
emitted samples, checks index fields (incl. min/max from the stored float64
and drop counters), manifest totals, and rejects degenerate output.

  verify_samples.py --recipe-dir R --data-root D --dataset-id ID
  verify_samples.py --self-test
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from array import array
from collections import Counter

ROW = 342
HDR = 1368
SERIES = "ch7_radiance_f64"
RAD = re.compile(rb"^-?[0-9]+\.[0-9]{4}$")
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")
DROPS = ("dropped_moving", "dropped_not_on_moon", "dropped_not_nadir", "dropped_af_unknown", "dropped_fill")
EXPECTED_PINNED = 96
MIN_KEPT = 1000  # pinned rule: a table with fewer kept nadir soundings is skipped (no sample)
EXPECTED_SAMPLES = 95  # 96 pinned - 1 skipped (201601100340: 441 kept, on-Moon rows are af 190)


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def inflate_member(path, want_name, want_size):
    """Yield decompressed chunks of the single deflate member at offset 0."""
    with open(path, "rb") as fh:
        h = fh.read(30)
        sig, _v, flag, meth, _t, _d, crc, csz, usz, nl, xl = struct.unpack("<IHHHHHIIIHH", h)
        name = fh.read(nl).decode("ascii")
        fh.read(xl)
        if sig != 0x04034B50 or meth != 8 or flag & 0x08:
            raise ValueError(f"unexpected local header sig={sig:#x} method={meth} flag={flag:#x}")
        if name.upper() != want_name or usz != want_size:
            raise ValueError(f"local header member {name}/{usz}, expected {want_name}/{want_size}")
        d = zlib.decompressobj(-15)
        left = csz
        crc_run, n = 0, 0
        while left:
            chunk = fh.read(min(left, 1 << 22))
            if not chunk:
                raise ValueError("truncated deflate stream")
            left -= len(chunk)
            out = d.decompress(chunk)
            crc_run = zlib.crc32(out, crc_run)
            n += len(out)
            yield out
        out = d.flush()
        crc_run = zlib.crc32(out, crc_run)
        n += len(out)
        if out:
            yield out
        if not d.eof or n != usz or crc_run != crc:
            raise ValueError(f"inflate end={d.eof} bytes={n}/{usz} crc={crc_run:#x}/{crc:#x}")


def rederive(path, product, rows, tab_bytes):
    vals = array("d")
    st = Counter()
    pend = b""
    seen = 0
    for chunk in inflate_member(path, f"{product}_RDR.TAB", tab_bytes):
        pend += chunk
        nrec = len(pend) // ROW
        for k in range(nrec):
            rec = pend[k * ROW:(k + 1) * ROW]
            i = seen
            seen += 1
            if rec[-2:] != b"\r\n":
                raise ValueError(f"record {i} not CRLF terminated")
            if i < HDR // ROW:
                if rec[:1] != b"#":
                    raise ValueError(f"header record {i} is not '#'")
                continue
            st["table_rows"] += 1
            c = rec[199:200]
            if rec[198:199] != b" " or rec[200:201] != b",":
                raise ValueError(f"record {i}: channel field not aligned")
            if c != b"7":
                if c not in b"12345689" or c == b"":
                    raise ValueError(f"record {i}: channel {c!r}")
                continue
            st["ch7_rows"] += 1
            af = int(rec[171:175])
            if af in (-9999, -9998):
                st["dropped_af_unknown"] += 1
                continue
            if af < 0:
                st["dropped_moving"] += 1
                continue
            if af // 100 != 1:
                st["dropped_not_on_moon"] += 1
                continue
            if (af // 10) % 10 not in (1, 2):
                st["dropped_not_nadir"] += 1
                continue
            r = rec[240:250].strip()
            if rec[250:251] != b",":
                raise ValueError(f"record {i}: radiance field not aligned")
            if r in (b"-9999", b"-9998") or (RAD.match(r) and float(r) in (-9999.0, -9998.0)):
                st["dropped_fill"] += 1
                continue
            if not RAD.match(r):
                raise ValueError(f"record {i}: radiance {r!r} not fixed 4-decimal")
            v = float(r)
            if not -1000.0 <= v <= 1000.0:
                raise ValueError(f"record {i}: radiance {v} out of range")
            neg = r.startswith(b"-")
            ip, fp = r.lstrip(b"-").split(b".")
            lattice = (int(ip) * 10000 + int(fp)) * (-1 if neg else 1)
            if lattice / 10000 != v:
                raise ValueError(f"record {i}: {r!r} off the 1e-4 lattice")
            vals.append(v)
        pend = pend[nrec * ROW:]
    if pend:
        raise ValueError(f"{len(pend)} trailing bytes")
    if st["table_rows"] != rows:
        raise ValueError(f"{st['table_rows']} table rows, pin says {rows}")
    return vals, st


def self_test():
    import tempfile
    import zipfile
    rows = []
    want = []
    afs = [" 110", " 121", "-110", " 350", " 406", " 160"]
    for i in range(900):
        rec = bytearray(b" " * ROW)
        rec[0] = ord(" ")
        c = str(i % 9 + 1).encode()
        af = afs[(i // 9) % len(afs)].encode()
        rad = f"{(i * 37 % 20011) / 1000 - 0.05:10.4f}".encode()
        rec[171:175] = af
        rec[175] = ord(",")
        rec[199:200] = c
        rec[200] = ord(",")
        rec[240:250] = rad
        rec[250] = ord(",")
        rec[-2:] = b"\r\n"
        rows.append(bytes(rec))
        a = int(af)
        if c == b"7" and a >= 0 and a // 100 == 1 and (a // 10) % 10 in (1, 2):
            want.append(float(rad))
    head = [b"#".ljust(ROW - 2) + b"\r\n"] * 4
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "x.zip")
        data = b"".join(head + rows)
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("201501010000_RDR.TAB", data)
        vals, st = rederive(zp, "201501010000", len(rows), len(data))
        assert list(vals) == want and st["ch7_rows"] == 100, (len(vals), len(want), st)
        try:
            rederive(zp, "201501010000", len(rows), len(data) + 1)
            raise AssertionError("size mismatch accepted")
        except ValueError:
            pass
    print(f"verify self-test=ok kept={len(want)}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    for k in ("recipe-dir", "data-root", "dataset-id"):
        p.add_argument("--" + k)
    a = p.parse_args()
    if a.self_test:
        self_test()
        return
    ds = a.dataset_id
    dl = os.path.join(a.data_root, "downloads", ds)
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    if len(sources) != EXPECTED_PINNED:
        fail(f"{len(sources)} pinned products, expected {EXPECTED_PINNED}")
    with open(os.path.join(a.data_root, "index", ds, "samples.jsonl"), encoding="ascii") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_prod = {}
    for row in index:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["endianness"], row["numeric_kind"], row["bit_width"],
                row["element_size_bytes"], row.get("float_format"), row.get("role")) != \
                (ds, SERIES, "little", "float", 64, 8, "ieee754", "primary"):
            fail(f"bad index row fields {row['sample_path']}")
        by_prod[os.path.basename(row["sample_path"]).split(".")[0]] = row
    if len(index) != EXPECTED_SAMPLES or len(by_prod) != EXPECTED_SAMPLES:
        fail(f"index has {len(index)} rows ({len(by_prod)} unique), expected {EXPECTED_SAMPLES}")

    total_bytes = total_vals = f32_exact = 0
    drops = Counter()
    skipped = []
    regime_max = {}
    all_distinct = set()
    f32 = struct.Struct("<f")
    for src in sources:
        prod = src["product"]
        zp = os.path.join(dl, src["rel_dir"], f"{prod}_rdr.zip")
        if os.path.getsize(zp) != int(src["zip_bytes"]):
            fail(f"{zp}: size differs from pin")
        h = hashlib.md5()
        with open(zp, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        if h.hexdigest() != src["zip_md5"]:
            fail(f"{zp}: MD5 differs from pin")
        try:
            vals, st = rederive(zp, prod, int(src["rows"]), int(src["tab_bytes"]))
        except ValueError as e:
            fail(f"{prod}: {e}")
        n = len(vals)
        if n < MIN_KEPT:
            if prod in by_prod:
                fail(f"{prod}: only {n} kept values but present in the index")
            if os.path.exists(os.path.join(a.data_root, "samples", ds, SERIES, f"{prod}.f64")):
                fail(f"{prod}: only {n} kept values but a sample file exists")
            skipped.append(f"{prod}:{n}")
            print(f"skip {prod} regime={src['regime']} kept={n} < {MIN_KEPT} (pinned rule)", flush=True)
            continue
        row = by_prod.get(prod)
        if not row:
            fail(f"{prod}: no index row")
        if sys.byteorder != "little":
            vals.byteswap()
        want = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        with open(os.path.join(a.data_root, row["sample_path"]), "rb") as fh:
            got = fh.read()
        if got != want:
            fail(f"{row['sample_path']}: bytes differ from the independent re-derivation")
        if row["sample_size_bytes"] != len(got) or row["value_count"] != n:
            fail(f"{prod}: size/count fields wrong")
        stored = array("d")
        stored.frombytes(got)
        if sys.byteorder != "little":
            stored.byteswap()
        lo, hi = min(stored), max(stored)
        if row["min"] != lo or row["max"] != hi:
            fail(f"{prod}: index min/max {row['min']}/{row['max']} != stored {lo}/{hi}")
        for k in ("table_rows", "ch7_rows", *DROPS):
            if row.get(k) != st[k]:
                fail(f"{prod}: index {k}={row.get(k)} != re-derived {st[k]}")
        if row.get("kept") != n or row.get("regime") != src["regime"]:
            fail(f"{prod}: kept/regime fields wrong")
        cnt = Counter(stored)
        top = cnt.most_common(1)[0][1] / n
        if lo == hi or len(cnt) < 100 or top > 0.2:
            fail(f"{prod}: degenerate (min={lo} max={hi} distinct={len(cnt)} top_share={top:.3f})")
        if row.get("distinct_values") != len(cnt):
            fail(f"{prod}: distinct_values field wrong")
        fe = sum(1 for v in stored if f32.unpack(f32.pack(v))[0] == v)
        if row.get("f32_exact_values") != fe:
            fail(f"{prod}: f32_exact_values field wrong")
        f32_exact += fe
        all_distinct.update(cnt)
        total_bytes += len(got)
        total_vals += n
        drops.update({k: st[k] for k in DROPS})
        regime_max.setdefault(src["regime"].split("_")[0], []).append(hi)
        print(f"ok {prod} regime={src['regime']} kept={n} ch7={st['ch7_rows']} min={lo} max={hi} distinct={len(cnt)} "
              f"top_share={top:.4f} " + " ".join(f"{k}={st[k]}" for k in DROPS), flush=True)

    if len(sources) - len(skipped) != EXPECTED_SAMPLES:
        fail(f"{len(skipped)} skipped tables; {len(sources)} - {len(skipped)} != {EXPECTED_SAMPLES}")
    series = {s["id"]: s for s in manifest["series"]}
    s = series.get(SERIES)
    if not s:
        fail(f"manifest lacks series {SERIES}")
    if s["sample_count"] != EXPECTED_SAMPLES or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized "
             f"{EXPECTED_SAMPLES}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    for reg in ("day", "night"):
        if not regime_max.get(reg):
            fail(f"no {reg} samples")
    med = {k: sorted(v)[len(v) // 2] for k, v in regime_max.items()}
    print(f"regime_median_of_sample_max {med}")
    print(f"verify=ok samples={EXPECTED_SAMPLES} values={total_vals} bytes={total_bytes} distinct_all={len(all_distinct)} "
          f"f32_exact_share={f32_exact / total_vals:.5f} skipped={','.join(skipped)} " + " ".join(f"{k}={drops[k]}" for k in DROPS))


if __name__ == "__main__":
    main()
