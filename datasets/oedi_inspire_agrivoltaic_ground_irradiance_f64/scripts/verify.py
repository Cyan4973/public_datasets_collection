"""Independently re-derive and check the InSPIRE ground_irradiance samples.

Usage: python3 -I verify.py <data_root> <recipe_dir>

Re-decodes every pinned chunk from the downloads, re-applies the missing-value
policy (any NaN in a gid -> gid excluded; infinities fatal), and checks that
the emitted sample set, bytes, index fields and manifest totals match exactly.
Also rejects degenerate samples and float32-promoted (width-dishonest) data.
"""

import array
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "oedi_inspire_agrivoltaic_ground_irradiance_f64"
SERIES_ID = "ground_irradiance_f64"
N_ROWS = 523385
VALUES = 8760 * 10
NBYTES = VALUES * 8
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
LOW29 = (1 << 29) - 1


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]

    sources = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            sources.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    # Pinned sizes still hold locally.
    for s in sources:
        p = os.path.join(dl, s["filename"])
        if os.path.getsize(p) != int(s["size_bytes"]):
            fail("download size changed: %s" % s["filename"])

    gids = array.array("i")
    for k in range(8):
        name = "gid_%d.blosc" % k
        gids.frombytes(blosc_lz4.decompress(open(os.path.join(dl, name), "rb").read(),
                                            expected_nbytes=65424 * 4, expected_typesize=4))
    if sys.byteorder != "little":
        gids.byteswap()

    # Re-derive the expected sample set.
    expected = {}
    dropped = 0
    for s in sources:
        if s["kind"] != "ground_irradiance_chunk":
            continue
        k = int(s["key"].rsplit("/", 1)[1].split(".")[0])
        raw = blosc_lz4.decompress(open(os.path.join(dl, s["filename"]), "rb").read(),
                                   expected_nbytes=40 * NBYTES, expected_typesize=8)
        for r in range(40):
            row = k * 40 + r
            if row >= N_ROWS:
                continue
            part = raw[r * NBYTES:(r + 1) * NBYTES]
            vals = struct.unpack("<%dd" % VALUES, part)
            if any(x != x for x in vals):
                dropped += 1
                continue
            if any(x in (float("inf"), float("-inf")) for x in vals):
                fail("infinite value in row %d" % row)
            rel = "samples/%s/%s/gid_%07d.bin" % (DATASET_ID, SERIES_ID, gids[row])
            expected[rel] = (hashlib.sha256(part).hexdigest(), vals, row, gids[row])

    rows = [json.loads(line) for line in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"))]
    paths = [r["sample_path"] for r in rows]
    if len(set(paths)) != len(paths):
        fail("duplicate sample paths in index")
    if set(paths) != set(expected):
        fail("index sample set differs from re-derived set (%d vs %d)" % (len(paths), len(expected)))
    on_disk = sorted(os.listdir(os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)))
    if len(on_disk) != len(rows):
        fail("sample directory has %d files, index has %d" % (len(on_disk), len(rows)))

    hashes = set()
    total_bytes = 0
    zero_fracs = []
    f32_exact = nonzero_checked = low29_zero = 0
    for r in rows:
        for key in REQUIRED:
            if key not in r:
                fail("index row missing %s" % key)
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail("bad index typing for %s" % r["sample_path"])
        if r["value_count"] != VALUES or r["sample_size_bytes"] != NBYTES:
            fail("bad sizes for %s" % r["sample_path"])
        data = open(os.path.join(data_root, r["sample_path"]), "rb").read()
        if len(data) != NBYTES:
            fail("file size mismatch %s" % r["sample_path"])
        digest = hashlib.sha256(data).hexdigest()
        exp_digest, vals, row, gid = expected[r["sample_path"]]
        if digest != exp_digest or digest != r["sha256"]:
            fail("content mismatch %s" % r["sample_path"])
        if digest in hashes:
            fail("duplicate sample content %s" % r["sample_path"])
        hashes.add(digest)
        if r["nsrdb_gid"] != gid or r["zarr_row"] != row:
            fail("gid/row mismatch %s" % r["sample_path"])
        lo, hi = min(vals), max(vals)
        if lo != r["min"] or hi != r["max"]:
            fail("min/max mismatch %s" % r["sample_path"])
        if not hi > lo or hi < 100.0:
            fail("degenerate range %s" % r["sample_path"])
        zeros = sum(1 for x in vals if x == 0.0)
        zf = zeros / VALUES
        if abs(zf - r["zero_fraction"]) > 1e-6:
            fail("zero_fraction mismatch %s" % r["sample_path"])
        if not 0.2 < zf < 0.8:
            fail("implausible zero fraction %.3f in %s" % (zf, r["sample_path"]))
        nz = [x for x in vals if x != 0.0]
        if len(set(nz)) < 0.5 * len(nz):
            fail("too few distinct daytime values in %s" % r["sample_path"])
        # The 10 inter-row positions must not be identical copies.
        if all(vals[i * 10:(i + 1) * 10].count(vals[i * 10]) == 10 for i in range(8760)):
            fail("constant across positions %s" % r["sample_path"])
        for x in nz[:4000]:
            nonzero_checked += 1
            if struct.unpack("<f", struct.pack("<f", x))[0] == x:
                f32_exact += 1
            if struct.unpack("<Q", struct.pack("<d", x))[0] & LOW29 == 0:
                low29_zero += 1
        zero_fracs.append(zf)
        total_bytes += len(data)

    if f32_exact > 0.01 * nonzero_checked or low29_zero > 0.01 * nonzero_checked:
        fail("values look float32-promoted (f32-exact %d, low29-zero %d of %d)"
             % (f32_exact, low29_zero, nonzero_checked))
    if len(rows) != series["sample_count"] or total_bytes != series["total_size_bytes"]:
        fail("manifest totals (%d, %d) != realized (%d, %d)" % (
            series["sample_count"], series["total_size_bytes"], len(rows), total_bytes))
    if len(rows) < 20:
        fail("too few samples")
    zero_fracs.sort()
    print("verify ok samples=%d bytes=%d dropped_nan_gids=%d zero_fraction[min/median/max]=%.3f/%.3f/%.3f "
          "f32_exact=%d low29_zero=%d of %d checked"
          % (len(rows), total_bytes, dropped, zero_fracs[0], zero_fracs[len(zero_fracs) // 2],
             zero_fracs[-1], f32_exact, low29_zero, nonzero_checked))


if __name__ == "__main__":
    main()
