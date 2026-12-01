"""Independently re-derive and check the UR5 TCP-pose samples.

usage: verify.py <DATA_ROOT> <RECIPE_DIR>

Independent of build.py: lines are parsed with ast.literal_eval (not the
regex parser), group shapes and finiteness are re-checked, group 10 is
re-packed as '<6d' per row and compared byte-for-byte with every sample file.
Also checks pinned download sizes/hashes, the header workbook column names,
the index rows, the manifest totals and degeneracy (constant lanes, low
distinct counts, duplicate runs, float32-widened values).
"""

import ast
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zipfile
import xml.etree.ElementTree as ET

DATASET_ID = "nist_ur5_degradation_rtde_tcp_pose_force_f64"
SERIES_ID = "tcp_pose"
SHAPE = [1] + [6] * 12
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    raise SystemExit("FATAL: " + msg)


def header_columns(path):
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        shared = ["".join(t.text or "" for t in si.iter(ns + "t"))
                  for si in ET.fromstring(zf.read("xl/sharedStrings.xml")).findall(ns + "si")]
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    names = []
    for row in sheet.iter(ns + "row"):
        if row.get("r") != "1":
            continue
        for c in row.findall(ns + "c"):
            v = c.find(ns + "v")
            names.append(shared[int(v.text)] if c.get("t") == "s" else v.text)
    return names


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)

    # header: 73 columns; columns 55..60 = tool pose (group 10 = 1 + 9*6 .. )
    names = header_columns(os.path.join(dl, "ur5testresult_header.xlsx"))
    if len(names) != 73:
        fail("header has %d columns" % len(names))
    want = ["ROBOT_CARTESIAN_COORD_TOOL (%s)" % a for a in ("x", "y", "z", "rx", "ry", "rz")]
    if names[55:61] != want:
        fail("header columns 55..60 are %r" % names[55:61])
    if names[61] != "ROBOT_TCP_FORCE (x)" or names[0] != "ROBOT_TIME":
        fail("header layout changed")

    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    if len(sources) != 18 or len({s["run_id"] for s in sources}) != 18:
        fail("sources.tsv must list 18 distinct runs")

    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(index) != 18 or len(by_path) != 18:
        fail("index has %d rows, expected 18" % len(index))

    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(sample_dir) if n.endswith(".bin"))
    if on_disk != sorted(s["run_id"] + ".bin" for s in sources):
        fail("sample files on disk do not match sources.tsv: %r" % on_disk)

    total_bytes = 0
    digests = set()
    for src in sources:
        path = os.path.join(dl, "runs", src["file_name"])
        if os.path.getsize(path) != int(src["size_bytes"]):
            fail("%s size mismatch" % src["file_name"])
        with open(path, "rb") as fh:
            raw = fh.read()
        if src["sha256"] != "unpinned" and hashlib.sha256(raw).hexdigest() != src["sha256"]:
            fail("%s sha256 mismatch" % src["file_name"])
        expected = bytearray()
        rows = 0
        prev_t = None
        for line in raw.decode("ascii").splitlines():
            if not line.strip():
                continue
            tup = ast.literal_eval(line.strip())
            if not isinstance(tup, tuple) or [len(g) for g in tup] != SHAPE:
                fail("%s row %d shape %r" % (src["file_name"], rows + 1, [len(g) for g in tup] if isinstance(tup, tuple) else type(tup)))
            for g in tup:
                for v in g:
                    if type(v) is not float or not math.isfinite(v):
                        fail("%s row %d bad value %r" % (src["file_name"], rows + 1, v))
            t = tup[0][0]
            if prev_t is not None and not t > prev_t:
                fail("%s ROBOT_TIME not increasing at row %d" % (src["file_name"], rows + 1))
            prev_t = t
            expected += struct.pack("<6d", *tup[10])
            rows += 1
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, src["run_id"] + ".bin")
        with open(os.path.join(data_root, rel), "rb") as fh:
            got = fh.read()
        if got != bytes(expected):
            fail("%s differs from re-derived bytes" % rel)
        row = by_path.get(rel)
        if row is None:
            fail("index lacks %s" % rel)
        for key in REQUIRED:
            if key not in row:
                fail("index row %s lacks %s" % (rel, key))
        vals = struct.unpack("<%dd" % (len(got) // 8), got)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(got), "value_count": rows * 6, "shape": [rows, 6],
            "sha256": hashlib.sha256(got).hexdigest(), "source_file": src["file_name"],
            "min": min(vals), "max": max(vals),
        }
        for key, value in checks.items():
            if row.get(key) != value:
                fail("index %s field %s=%r expected %r" % (rel, key, row.get(key), value))
        if rows * 6 < 1000:
            fail("%s below 1,000 values" % rel)
        # degeneracy: every lane varies with many distinct values
        for k in range(6):
            lane = vals[k::6]
            if len(set(lane)) < 100:
                fail("%s lane %d has only %d distinct values" % (rel, k, len(set(lane))))
            if max(lane) - min(lane) <= 0:
                fail("%s lane %d constant" % (rel, k))
        f32_exact = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v) / len(vals)
        if f32_exact > 0.5:
            fail("%s is %.2f float32-exact: widened, not native float64" % (rel, f32_exact))
        mode = max(vals.count(v) for v in set(vals[::97])) / len(vals)
        if mode > 0.5:
            fail("%s dominated by one value (%.2f)" % (rel, mode))
        d = hashlib.sha256(got).hexdigest()
        if d in digests:
            fail("%s duplicates another run" % rel)
        digests.add(d)
        total_bytes += len(got)
        print("ok %s rows=%d values=%d f32_exact=%.3f distinct=%.4f"
              % (src["run_id"], rows, rows * 6, f32_exact, len(set(vals)) / len(vals)))

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks series %s" % SERIES_ID)
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
             % (s["sample_count"], s["total_size_bytes"], len(index), total_bytes))
    print("verify ok samples=%d total_size_bytes=%d" % (len(index), total_bytes))


if __name__ == "__main__":
    main()
