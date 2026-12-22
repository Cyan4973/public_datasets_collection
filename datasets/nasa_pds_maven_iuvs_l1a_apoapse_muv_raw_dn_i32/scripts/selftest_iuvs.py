#!/usr/bin/env python3
"""Synthetic self-test of iuvs_l1a.py and verify_iuvs.py (no network).

Builds three fake L1A primary-HDU slices + PDS4-like labels in a temp data
root, runs check-label / check-slice / check-downloads / build and the
independent verifier, compares the samples byte-for-byte with expectations
computed here, then checks that tampered inputs are rejected."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import iuvs_l1a as L  # noqa: E402

PY = [sys.executable, "-I"]


def card(key, val=None, comment=""):
    if val is None:
        s = key.ljust(80)
    else:
        if isinstance(val, str) and not val.startswith("@"):
            v = ("'%s'" % val).ljust(20)
        else:
            v = str(val).lstrip("@").rjust(20)
        s = ("%-8s= %s /%s" % (key, v, comment))[:80].ljust(80)
    return s.encode("ascii")


def make_header(stem, naxis3, overrides=None, extra=()):
    c = {"SIMPLE": "@T", "BITPIX": "@32", "NAXIS": "@3", "NAXIS1": "@15", "NAXIS2": "@133",
         "NAXIS3": "@%d" % naxis3, "EXTEND": "@T", "BLANK": "@-1",
         "FILENAME": stem + "_v13_r01.fits", "CAPTURE": "2024/066 Mar 06 10:33:16.25683UTC",
         "XUV": "MUV", "OBS_ID": "@1234", "INT_TIME": "@0.400", "MCP_VOLT": "@595.482",
         "MIR_DEG": "@45.840", "N_FILL": "@0", "BIN_TBL": "LINEAR 0,18 linear_0074",
         "SPA_OFS": "@103", "SPA_SIZE": "@6", "SPE_OFS": "@206", "SPE_SIZE": "@34"}
    c.update(overrides or {})
    out = b"".join(card(k, v) for k, v in c.items() if v is not None)
    out += b"".join(extra)
    out += card("COMMENT Raw data for this observation")
    out += card("END")
    out += b" " * (-len(out) % L.BLOCK)
    return out


def make_label(stem, naxis3, file_name=None, axes=None):
    data_bytes = 4 * 15 * 133 * naxis3
    nxt = 2880 + -(-data_bytes // 2880) * 2880
    axes = axes or [("Time", naxis3), ("Line", 133), ("Sample", 15)]
    ax = "".join("<Axis_Array><axis_name>%s</axis_name>\n<elements>%d</elements><sequence_number>%d</sequence_number></Axis_Array>\n"
                 % (a, n, i + 1) for i, (a, n) in enumerate(axes))
    return ("""<?xml version="1.0"?>\n<Product_Observational><File_Area_Observational><File>
<file_name>%s</file_name></File>
<Header><local_identifier>header_Primary</local_identifier><offset unit="byte">0</offset></Header>
<Array_3D_Spectrum><local_identifier>data_Primary</local_identifier>
<offset unit="byte">2880</offset><axes>3</axes><Element_Array><data_type>SignedMSB4</data_type></Element_Array>
%s</Array_3D_Spectrum>
<Header>
      <local_identifier>header_Integration</local_identifier>
      <offset unit="byte">%d</offset></Header>
</File_Area_Observational></Product_Observational>
""" % (file_name or stem + "_v13_r01.fits", ax, nxt)).encode()


def values_for(seed, n, big=True):
    out, x = [], seed
    for i in range(n):
        x = (1103515245 * x + 12345) & 0x7FFFFFFF
        v = 150 + (x % 4000) * 2
        if big and i % 97 == 0:
            v = 65536 + (x % 100000) * 2
        out.append(v)
    return out


def run(args, expect_ok=True):
    r = subprocess.run(PY + args, capture_output=True, text=True)
    if (r.returncode == 0) != expect_ok:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit("selftest: unexpected %s for %s" % ("failure" if expect_ok else "success", args[:2]))
    return r


def write_inv(path, rows):
    with open(path, "w") as f:
        f.write("\t".join(L.TSV_FIELDS) + "\n")
        for r in rows:
            f.write("\t".join(str(r[k]) for k in L.TSV_FIELDS) + "\n")


def main():
    tmp = tempfile.mkdtemp(prefix="iuvs_selftest_")
    try:
        root = os.path.join(tmp, "data")
        recipe = os.path.join(tmp, "recipe")
        dl = os.path.join(root, "downloads", L.DATASET_ID)
        os.makedirs(os.path.join(dl, "slices"))
        os.makedirs(os.path.join(dl, "labels"))
        os.makedirs(recipe)
        specs = [("mvn_iuv_l1a_apoapse-orbit20744-muv_20240306T103124", "2024/03", 21, 7, True),
                 ("mvn_iuv_l1a_apoapse-orbit20805-muv_20240315T171027", "2024/03", 25, 11, True),
                 ("mvn_iuv_l1a_apoapse-orbit22555-muv_20241206T204503", "2024/12", 22, 13, False)]
        rows, expected = [], {}
        for stem, mdir, n3, seed, big in specs:
            hdr = make_header(stem, n3)
            vals = values_for(seed, 15 * 133 * n3, big)
            sl = hdr + struct.pack(">%di" % len(vals), *vals)
            lab = make_label(stem, n3)
            open(os.path.join(dl, "slices", stem + ".primary.bin"), "wb").write(sl)
            open(os.path.join(dl, "labels", stem + ".xml"), "wb").write(lab)
            rows.append({"month_dir": mdir, "stem": stem, "version": "v13_r01", "orbit": L.STEM_RE.match(stem).group(1),
                         "capture": "x", "naxis3": n3, "header_bytes": 2880, "slice_bytes": len(sl),
                         "header_sha256": hashlib.sha256(hdr).hexdigest(), "label_bytes": len(lab),
                         "label_sha256": hashlib.sha256(lab).hexdigest(), "mir_deg": "45.840"})
            expected[stem] = struct.pack("<%di" % len(vals), *vals)
        inv = os.path.join(recipe, "files.tsv")
        write_inv(inv, rows)
        lib = os.path.join(HERE, "iuvs_l1a.py")
        s0 = rows[0]["stem"]
        run([lib, "check-label", "--inventory", inv, "--label", os.path.join(dl, "labels", s0 + ".xml"), "--stem", s0])
        run([lib, "check-slice", "--inventory", inv, "--slice", os.path.join(dl, "slices", s0 + ".primary.bin"), "--stem", s0])
        run([lib, "check-downloads", "--inventory", inv, "--downloads", dl])
        run([lib, "build", "--inventory", inv, "--data-root", root])
        for stem, want in expected.items():
            got = open(os.path.join(root, "samples", L.DATASET_ID, L.SERIES_ID, stem + ".i32"), "rb").read()
            if got != want:
                raise SystemExit("selftest: sample bytes differ for %s" % stem)
        idx = [json.loads(l) for l in open(os.path.join(root, "index", L.DATASET_ID, "samples.jsonl"))]
        if len(idx) != 3 or idx[0]["value_count"] != 15 * 133 * 21 or idx[0]["min"] != min(struct.unpack("<%di" % (15 * 133 * 21), expected[s0])):
            raise SystemExit("selftest: index content wrong")
        total = sum(len(v) for v in expected.values())
        man = os.path.join(recipe, "manifest.toml")
        man_txt = 'sample_count = 3\ntotal_size_bytes = %d\n' % total
        open(man, "w").write(man_txt)
        ver = os.path.join(HERE, "verify_iuvs.py")
        run([ver, "--recipe", recipe, "--data-root", root, "--inventory", inv])

        # --- negative cases ---
        def tamper_slice(stem, mutate, expect_cmd_fail=("check-slice",)):
            p = os.path.join(dl, "slices", stem + ".primary.bin")
            orig = open(p, "rb").read()
            open(p, "wb").write(mutate(orig))
            run([lib, "check-slice", "--inventory", inv, "--slice", p, "--stem", stem], expect_ok=False)
            open(p, "wb").write(orig)

        # wrong BIN_TBL / MCP / NAXIS3 / BZERO (header SHA also differs, so also check regime_errors directly)
        for ov, extra in (({"BIN_TBL": "LINEAR 0,18 linear_0072"}, ()), ({"MCP_VOLT": "@645.746"}, ()),
                          ({"INT_TIME": "@1.400"}, ()), ({"N_FILL": "@12"}, ()), ({"NAXIS1": "@19"}, ()),
                          ({}, (card("BZERO", "@0"),)), ({"XUV": "FUV"}, ()), ({"NAXIS3": "@5"}, ())):
            h = make_header(s0, 21, ov, extra)
            cards, _, _ = L.parse_header(h)
            if not L.regime_errors(cards, s0):
                raise SystemExit("selftest: regime_errors accepted %r %r" % (ov, extra))
        # header bytes changed (pinned SHA), truncated slice, wrong FILENAME
        tamper_slice(s0, lambda b: b[:100] + b"X" + b[101:])
        tamper_slice(s0, lambda b: b[:-4])
        cards, _, _ = L.parse_header(make_header(s0, 21, {"FILENAME": "other_v13_r01.fits"}))
        if not L.regime_errors(cards, s0):
            raise SystemExit("selftest: FILENAME mismatch accepted")
        # label mismatch cases
        bad_labels = [make_label(s0, 22), make_label(s0, 21, file_name=s0 + "_v13_r02.fits"),
                      make_label(s0, 21, axes=[("Time", 21), ("Line", 15), ("Sample", 133)])]
        for bl in bad_labels:
            r0 = dict(rows[0])
            if not L.label_errors(bl.decode(), r0):
                raise SystemExit("selftest: bad label accepted")
        lp = os.path.join(dl, "labels", s0 + ".xml")
        orig = open(lp, "rb").read()
        open(lp, "wb").write(orig + b" ")
        run([lib, "check-label", "--inventory", inv, "--label", lp, "--stem", s0], expect_ok=False)
        open(lp, "wb").write(orig)
        # data anomalies are withheld (BLANK present)
        st = L.stats([5, -1, 8, 10])
        if not L.data_anomalies(st):
            raise SystemExit("selftest: BLANK value not flagged")
        # verify rejects tampered sample, stray file, wrong manifest totals
        sp = os.path.join(root, "samples", L.DATASET_ID, L.SERIES_ID, s0 + ".i32")
        good = open(sp, "rb").read()
        open(sp, "wb").write(good[:-4] + struct.pack("<i", 2))
        run([ver, "--recipe", recipe, "--data-root", root, "--inventory", inv], expect_ok=False)
        open(sp, "wb").write(good)
        stray = os.path.join(root, "samples", L.DATASET_ID, L.SERIES_ID, "stray.i32")
        open(stray, "wb").write(good)
        run([ver, "--recipe", recipe, "--data-root", root, "--inventory", inv], expect_ok=False)
        os.remove(stray)
        open(man, "w").write('sample_count = 3\ntotal_size_bytes = %d\n' % (total + 4))
        run([ver, "--recipe", recipe, "--data-root", root, "--inventory", inv], expect_ok=False)
        open(man, "w").write(man_txt)
        run([ver, "--recipe", recipe, "--data-root", root, "--inventory", inv])
        # changed slice after download is refused by build
        p = os.path.join(dl, "slices", s0 + ".primary.bin")
        orig = open(p, "rb").read()
        open(p, "wb").write(orig[:-4] + struct.pack(">i", 4))
        run([lib, "build", "--inventory", inv, "--data-root", root], expect_ok=False)
        open(p, "wb").write(orig)
        print("selftest ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
