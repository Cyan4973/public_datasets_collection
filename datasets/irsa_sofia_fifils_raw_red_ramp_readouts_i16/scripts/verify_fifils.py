#!/usr/bin/env python3
"""Independent verifier for irsa_sofia_fifils_raw_red_ramp_readouts_i16.

usage: verify_fifils.py DATA_ROOT FILES_TSV [MANIFEST_TOML]

Re-derives every sample from the local raw FITS files with a second decoder that does
not share code with fifils_raw.py: it locates the BINTABLE by scanning header blocks
for the END card, reads the keywords it needs with its own card parser, unpacks every
readout row with struct ('>8H468h'), selects the science pixels by (spexel, spaxel)
coordinates (spexel rows 1..16, spaxel columns 0..24 of the 18 x 26 frame), and
packs each pixel's readouts with struct ('<Nh'). The result must be byte-identical
to the built sample. It also checks file sha256 (against downloads/.../sha256.tsv and
the files.tsv pins), sample sha256, index fields, min/max, rail fraction, fill
(most common value < 80 %), distinct values, constant pixel streams, floors, the 1 GB
cap and the manifest totals.
"""
import collections
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "irsa_sofia_fifils_raw_red_ramp_readouts_i16"
SERIES_ID = "fifils_red_ramp_readout_i16"
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    sys.stderr.write("VERIFY FAIL: %s\n" % msg)
    sys.exit(1)


def headers(buf):
    """Yield (cards dict, data_offset) for each HDU, walking 2880-byte blocks."""
    pos = 0
    out = []
    while pos < len(buf):
        kv = {}
        while True:
            blk = buf[pos:pos + 2880]
            if len(blk) < 2880:
                fail("truncated header")
            pos += 2880
            done = False
            for i in range(0, 2880, 80):
                c = blk[i:i + 80].decode("ascii", "replace")
                if c[:8] == "END     ":
                    done = True
                    break
                if c[8:10] == "= ":
                    v = c[10:]
                    if v.lstrip().startswith("'"):
                        v = v.lstrip()[1:].split("'", 1)[0].strip()
                    else:
                        v = v.split("/", 1)[0].strip()
                    kv.setdefault(c[:8].strip(), v)
            if done:
                break
        naxis = int(kv.get("NAXIS", "0"))
        nbytes = 0
        if naxis:
            nbytes = abs(int(kv["BITPIX"])) // 8
            for a in range(1, naxis + 1):
                nbytes *= int(kv["NAXIS%d" % a])
        out.append((kv, pos))
        pos += -(-nbytes // 2880) * 2880
    if pos != len(buf):
        fail("HDU chain does not end at EOF")
    return out


def derive(path, n_expected):
    buf = open(path, "rb").read()
    hdus = headers(buf)
    if len(hdus) != 2:
        fail("%s: %d HDUs" % (path, len(hdus)))
    prim, _ = hdus[0]
    want = {"INSTRUME": "FIFI-LS", "DETCHAN": "RED", "OBSTYPE": "OBJECT",
            "INSTMODE": "SYMMETRIC_CHOP", "C_SCHEME": "2POINT"}
    for k, v in want.items():
        if prim.get(k, "").upper() != v:
            fail("%s: %s=%r" % (path, k, prim.get(k)))
    if int(prim.get("RAMPLN_R", "0")) != 32:
        fail("%s: RAMPLN_R=%r" % (path, prim.get("RAMPLN_R")))
    tab, off = hdus[1]
    if tab.get("EXTNAME") != "FIFILS_rawdata" or tab.get("TFORM2", "").strip() != "468I" \
            or tab.get("TDIM2", "").replace(" ", "") != "(26,18)" or int(tab["NAXIS1"]) != 952:
        fail("%s: unexpected table layout" % path)
    if "TZERO2" in tab and float(tab["TZERO2"]) != 0.0:
        fail("%s: DATA has TZERO2" % path)
    n = int(tab["NAXIS2"])
    if n != n_expected:
        fail("%s: NAXIS2 %d != pinned %d" % (path, n, n_expected))
    rows = []
    for r in range(n):
        vals = struct.unpack_from(">8H468h", buf, off + r * 952)
        if vals[4] != 32768 + r % 32 or vals[5] != 32768 + r // 32:
            fail("%s: ramp structure broken at row %d" % (path, r))
        rows.append(vals[8:])
    coords = [(s, x) for s in range(1, 17) for x in range(25)]
    parts = []
    for s, x in coords:
        k = s * 26 + x
        parts.append(struct.pack("<%dh" % n, *[row[k] for row in rows]))
    return b"".join(parts), n, len(coords)


def read_tsv(path):
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        return [dict(zip(head, l.rstrip("\n").split("\t"))) for l in f if l.strip()]


def main(argv):
    if len(argv) not in (3, 4):
        sys.stderr.write(__doc__)
        return 2
    root, files_tsv = argv[1], argv[2]
    manifest = argv[3] if len(argv) == 4 else None
    files = sorted(read_tsv(files_tsv), key=lambda r: r["local_name"])
    dl = os.path.join(root, "downloads", DATASET_ID)
    sums = {}
    sums_path = os.path.join(dl, "sha256.tsv")
    if os.path.isfile(sums_path):
        for line in open(sums_path):
            if line.strip():
                h, name = line.rstrip("\n").split("\t")
                sums[name] = h
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path) if l.strip()]
    if len(index) != len(files):
        fail("index has %d rows, files.tsv %d" % (len(index), len(files)))
    total_bytes = total_vals = 0
    sizes = []
    rails_total = 0
    for r, row in zip(files, index):
        src = os.path.join(dl, "files", r["local_name"])
        fsha = hashlib.sha256(open(src, "rb").read()).hexdigest()
        if r["local_name"] in sums and sums[r["local_name"]] != fsha:
            fail("%s: sha256 differs from download record" % src)
        if not sums and manifest:
            fail("downloads sha256.tsv missing")
        if r.get("sha256", "-") not in ("-", "") and r["sha256"] != fsha:
            fail("%s: sha256 differs from files.tsv pin" % src)
        for k in INDEX_KEYS:
            if k not in row:
                fail("index row lacks %s" % k)
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID \
                or row["numeric_kind"] != "int" or row["bit_width"] != 16 \
                or row["endianness"] != "little" or row["element_size_bytes"] != 2:
            fail("index metadata wrong for %s" % row["sample_path"])
        if row["source_file"] != r["local_name"]:
            fail("index order/source mismatch: %s vs %s" % (row["source_file"], r["local_name"]))
        expected, n, npix = derive(src, int(r["n_readouts"]))
        sample_path = os.path.join(root, row["sample_path"])
        got = open(sample_path, "rb").read()
        if got != expected:
            fail("%s differs from independent re-derivation" % sample_path)
        if len(got) != row["sample_size_bytes"] or row["value_count"] * 2 != len(got) \
                or row["value_count"] != n * npix or row["shape"] != [npix, n]:
            fail("%s: size fields wrong" % sample_path)
        if hashlib.sha256(got).hexdigest() != row["sha256"]:
            fail("%s: sample sha256 mismatch" % sample_path)
        vals = struct.unpack("<%dh" % (len(got) // 2), got)
        if min(vals) != row["min"] or max(vals) != row["max"]:
            fail("%s: min/max mismatch" % sample_path)
        if min(vals) == max(vals):
            fail("%s: constant sample" % sample_path)
        cnt = collections.Counter(vals)
        mode_share = cnt.most_common(1)[0][1] / len(vals)
        if mode_share >= 0.8:
            fail("%s: fill, most common value share %.3f" % (sample_path, mode_share))
        if len(cnt) < 1000:
            fail("%s: only %d distinct values" % (sample_path, len(cnt)))
        rails = cnt.get(-32768, 0) + cnt.get(32767, 0)
        rails_total += rails
        if rails / len(vals) > 0.01:
            fail("%s: rail fraction %.4f > 1%%" % (sample_path, rails / len(vals)))
        const = sum(1 for p in range(npix) if len(set(vals[p * n:(p + 1) * n])) == 1)
        if const != row["constant_pixel_streams"] or const > npix // 10:
            fail("%s: %d constant pixel streams" % (sample_path, const))
        total_bytes += len(got)
        total_vals += len(vals)
        sizes.append(len(vals))
        print("ok %s values=%d min=%d max=%d distinct=%d mode_share=%.5f rails=%d const_pix=%d"
              % (row["source_file"], len(vals), min(vals), max(vals), len(cnt), mode_share,
                 rails, const), flush=True)
    sizes.sort()
    if total_vals < 10000 and total_bytes < 100000:
        fail("below repository floor")
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1000 values")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB")
    if manifest:
        import tomllib
        doc = tomllib.loads(open(manifest, encoding="utf-8").read())
        ser = [s for s in doc["series"] if s["id"] == SERIES_ID][0]
        if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
            fail("manifest totals (%d, %d) != realized (%d, %d)" % (
                ser["sample_count"], ser["total_size_bytes"], len(index), total_bytes))
    print("verify ok samples=%d total_bytes=%d total_values=%d rail_fraction=%.8f" % (
        len(index), total_bytes, total_vals, rails_total / total_vals))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
