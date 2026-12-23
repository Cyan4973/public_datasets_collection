#!/usr/bin/env python3
"""Independent verification of dwd_icon_global_nwp_convection_level_heights_codes_u16.

Re-derives every sample from the pinned GRIB2 files with a GRIB2 section walker written
separately from scripts/icon_conv.py and with the second CCSDS/AEC decoder of the
accepted WW recipe (verify_ww.aec_decode: byte-window bit reader, explicit CCSDS inverse
mapping; it shares no code with aec.py, which build.sh uses), and requires byte equality
with the built samples. Then checks the sample index, the code lattice of each series
(HBAS_CON: R = -500, E = -2, D = 0; HTOP_DC: one R = the modal R of the header census,
E = -3, D = 0), the realized scope (consecutive runs, complete step lists, the HTOP_DC
selection equals the modal-R subset of the census), non-degeneracy and manifest totals.

Usage: verify_conv.py <data_root> <manifest.toml>
"""
import array
import collections
import datetime
import hashlib
import json
import os
import struct
import sys
import tomllib
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "datasets", "dwd_icon_global_nwp_significant_weather_ww_codes_u8", "scripts"))
from verify_ww import aec_decode  # noqa: E402  (second, independent AEC decoder)

DATASET_ID = "dwd_icon_global_nwp_convection_level_heights_codes_u16"
N = 2949120
SAMPLE_BYTES = 2 * N
SPEC = {  # series, (category, number), first surface, E, pinned R (None = modal lattice)
    "HTOP_DC": ("htop_dc_codes_u16", (6, 196), 3, -3, None),
    "HBAS_CON": ("hbas_con_codes_u16", (6, 26), 2, -2, -500.0),
}
SERIES_PARAM = {v[0]: k for k, v in SPEC.items()}


def steps_for(run):
    last = 180 if run[11:13] in ("00", "12") else 120
    return list(range(0, last + 1, 12))


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


def walk(data):
    """Separate GRIB2 walker: dict of sections keyed by number, asserts one message per file."""
    assert data[0:4] == b"GRIB" and data[6] == 0 and data[7] == 2, "indicator section"
    assert int.from_bytes(data[8:16], "big") == len(data), "message length = file size"
    assert data[-4:] == b"7777", "end section"
    out = {}
    off = 16
    while off < len(data) - 4:
        ln = int.from_bytes(data[off:off + 4], "big")
        num = data[off + 4]
        assert ln >= 5 and num not in out, "section %d" % num
        out[num] = data[off:off + ln]
        off += ln
    assert off == len(data) - 4, "sections end at trailer"
    assert sorted(out) in ([1, 2, 3, 4, 5, 6, 7], [1, 3, 4, 5, 6, 7]), "section set"
    return out


def header(data, param, run, step_h):
    s = walk(data)
    _series, catnum, surf, e_want, r_pin = SPEC[param]
    s1, s3, s4, s5, s6 = s[1], s[3], s[4], s[5], s[6]
    assert int.from_bytes(s1[5:7], "big") == 78, "centre"
    y = int.from_bytes(s1[12:14], "big")
    assert "%04d-%02d-%02dT%02d:%02d" % (y, s1[14], s1[15], s1[16], s1[17]) == run, "reference time"
    assert int.from_bytes(s3[12:14], "big") == 101 and int.from_bytes(s3[6:10], "big") == N, "grid 3.101"
    assert int.from_bytes(s3[15:18], "big") == 26 and s3[19:35].hex() == "a27b8de618c411e4820ab5b098c6a5c0", "grid uuid"
    assert int.from_bytes(s4[7:9], "big") == 0 and (s4[9], s4[10]) == catnum, "product 4.0 parameter"
    assert s4[11] == 2 and s4[22] == surf and s4[28] == 101, "process / surfaces"
    mult = {0: 1, 1: 60}[s4[17]]
    assert int.from_bytes(s4[18:22], "big") * mult == step_h * 60, "forecast step"
    assert int.from_bytes(s5[5:9], "big") == N and int.from_bytes(s5[9:11], "big") == 42, "template 5.42"
    (R,) = struct.unpack(">f", s5[11:15])
    e_raw = int.from_bytes(s5[15:17], "big")
    E = -(e_raw & 0x7FFF) if e_raw & 0x8000 else e_raw
    assert E == e_want, "binary scale factor %d" % E
    assert s5[17:19] in (b"\x00\x00", b"\x80\x00") and s5[19] == 16 and s5[20] == 0, "D = 0, 16 bits"
    assert (s5[21], s5[22], int.from_bytes(s5[23:25], "big")) == (0x0E, 32, 128), "ccsds parameters"
    if r_pin is not None:
        assert R == r_pin, "pinned R"
    assert len(s6) == 6 and s6[5] == 255, "no bitmap"
    return R, s5[11:15].hex(), E, s[7][5:]


def rederive(task):
    path, param, run, step_h = task
    with open(path, "rb") as fh:
        data = fh.read()
    R, rhex, E, payload = header(data, param, run, step_h)
    raw = aec_decode(payload)
    if len(raw) != N or min(raw) < 0 or max(raw) > 65535:
        raise ValueError("decoded value count/range")
    a = array.array("H", raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes(), R, rhex, E


def read_tsv(path):
    with open(path) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def main():
    data_root, manifest_path = sys.argv[1], sys.argv[2]
    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    prim = {s["id"]: s for s in man["series"] if s.get("role") == "primary"}
    if sorted(prim) != sorted(SERIES_PARAM):
        fail("manifest primary series %s != %s" % (sorted(prim), sorted(SERIES_PARAM)))
    for sid, ser in prim.items():
        if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 16, "little"):
            fail("manifest numeric type of %s" % sid)
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    src = read_tsv(os.path.join(dl, "sources.tsv"))
    runs = sorted({r["run"] for r in src})
    if not 3 <= len(runs) <= 4:
        fail("%d runs in sources.tsv" % len(runs))
    t = [datetime.datetime.strptime(r, "%Y-%m-%dT%H:%M") for r in runs]
    if any(b - a != datetime.timedelta(hours=6) for a, b in zip(t, t[1:])):
        fail("runs not consecutive 6-hourly: %s" % runs)
    for run in runs:
        got = sorted(int(r["step_h"]) for r in src if r["run"] == run and r["param"] == "HBAS_CON")
        if got != steps_for(run):
            fail("HBAS_CON run %s steps %s" % (run, got))
    # HTOP_DC selection must be exactly the modal-R subset of the header census of all target steps
    census = read_tsv(os.path.join(dl, "htop_dc_header_census.tsv"))
    want_cells = {(run, h) for run in runs for h in steps_for(run)}
    if {(c["run"], int(c["step_h"])) for c in census} != want_cells or len(census) != len(want_cells):
        fail("HTOP_DC header census does not cover exactly the target steps of the pinned runs")
    cnt = collections.Counter(c["R_hex"] for c in census)
    top = max(cnt.values())
    modal = min((h for h in cnt if cnt[h] == top), key=lambda h: struct.unpack(">f", bytes.fromhex(h))[0])
    selected = {(c["run"], int(c["step_h"])) for c in census if c["R_hex"] == modal}
    if any(int(c["selected"]) != (c["R_hex"] == modal) for c in census):
        fail("census selection flags disagree with the modal lattice")
    htop_src = {(r["run"], int(r["step_h"])) for r in src if r["param"] == "HTOP_DC"}
    if htop_src != selected:
        fail("pinned HTOP_DC files %d != modal-R census subset %d" % (len(htop_src), len(selected)))
    tasks = []
    for r in src:
        p = os.path.join(dl, "grib", r["local_name"])
        with open(p, "rb") as fh:
            blob = fh.read()
        if len(blob) != int(r["size"]) or hashlib.sha256(blob).hexdigest() != r["sha256"]:
            fail("pinned size/sha256 mismatch: %s" % r["local_name"])
        tasks.append((p, r["param"], r["run"], int(r["step_h"])))

    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    by_key = {}
    for row in idx:
        for key, want in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 16),
                          ("endianness", "little"), ("element_size_bytes", 2), ("sample_size_bytes", SAMPLE_BYTES),
                          ("value_count", N), ("role", "primary")):
            if row.get(key) != want:
                fail("index field %s=%r in %s" % (key, row.get(key), row.get("sample_path")))
        param = SERIES_PARAM.get(row.get("series_id"))
        if param is None or row.get("grib_parameter") != param:
            fail("index series/parameter %r/%r" % (row.get("series_id"), row.get("grib_parameter")))
        by_key[(param, row["run_time_utc"], row["forecast_step_hours"])] = row
    if len(idx) != len(src) or len(by_key) != len(src):
        fail("index rows %d vs sources %d" % (len(idx), len(src)))
    for sid in SERIES_PARAM:
        d = os.path.join(data_root, "samples", DATASET_ID, sid)
        nb = len([n for n in os.listdir(d) if n.endswith(".bin")])
        ns = len([r for r in src if SPEC[r["param"]][0] == sid])
        if nb != ns:
            fail("%s: %d .bin files vs %d sources" % (sid, nb, ns))

    workers = max(1, min(16, (os.cpu_count() or 2) - 1))
    per = collections.defaultdict(lambda: {"n": 0, "bytes": 0, "R": set(), "hist": collections.Counter()})
    digests = set()
    with Pool(workers) as pool:
        for (path, param, run, step_h), (codes, R, rhex, E) in zip(tasks, pool.imap(rederive, tasks)):
            row = by_key.get((param, run, step_h))
            if row is None:
                fail("no index row for %s %s +%d h" % (param, run, step_h))
            sp = os.path.join(data_root, row["sample_path"])
            if row["sample_path"].startswith("/") or not row["sample_path"].startswith(
                    "samples/%s/%s/" % (DATASET_ID, SPEC[param][0])) or not os.path.isfile(sp):
                fail("bad sample_path %s" % row["sample_path"])
            with open(sp, "rb") as fh:
                stored = fh.read()
            if stored != codes:
                fail("sample %s differs from independent re-derivation" % row["sample_path"])
            if param == "HTOP_DC" and rhex != modal:
                fail("%s: R 0x%s off the modal lattice 0x%s" % (row["sample_path"], rhex, modal))
            if row.get("grib_reference_value_hex") != rhex or row.get("grib_reference_value_R") != R or \
                    row.get("grib_binary_scale_factor") != E or row.get("grib_decimal_scale_factor") != 0:
                fail("index R/E/D mismatch for %s" % row["sample_path"])
            vals = array.array("H")
            vals.frombytes(stored)
            if sys.byteorder != "little":
                vals.byteswap()
            hist = collections.Counter(vals)
            top_code, top_n = hist.most_common(1)[0]
            share = top_n / N
            zero = hist.get(0, 0) / N
            if len(hist) < 1000 or share >= 0.80:
                fail("%s degenerate: distinct=%d top=%d share=%.3f" % (row["sample_path"], len(hist), top_code, share))
            if param == "HBAS_CON" and 1 - zero < 0.10:
                fail("%s: convective cells %.3f" % (row["sample_path"], 1 - zero))
            if row.get("top_code") != top_code or abs(row.get("top_code_share", -1) - share) > 1e-6 or \
                    abs(row.get("zero_code_share", -1) - zero) > 1e-6 or row.get("distinct_codes") != len(hist):
                fail("index stats mismatch for %s" % row["sample_path"])
            if row.get("min") != min(hist) or row.get("max") != max(hist):
                fail("index min/max mismatch for %s" % row["sample_path"])
            dg = hashlib.sha256(stored).hexdigest()
            if dg in digests or row.get("sample_sha256") != dg:
                fail("duplicate or mis-hashed sample %s" % row["sample_path"])
            digests.add(dg)
            st = per[SPEC[param][0]]
            st["n"] += 1
            st["bytes"] += len(stored)
            st["R"].add(rhex)
            st["hist"].update(hist)
            print("ok %s/%s R=%r distinct=%d top=%d share=%.4f zero=%.4f" % (
                SPEC[param][0], os.path.basename(sp), R, len(hist), top_code, share, zero), flush=True)
    for sid, ser in prim.items():
        st = per[sid]
        if len(st["R"]) != 1:
            fail("%s spans %d reference values" % (sid, len(st["R"])))
        if ser["sample_count"] != st["n"] or ser["total_size_bytes"] != st["bytes"]:
            fail("manifest %s sample_count/total_size_bytes %d/%d vs realized %d/%d" % (
                sid, ser["sample_count"], ser["total_size_bytes"], st["n"], st["bytes"]))
        tot = sum(st["hist"].values())
        top = st["hist"].most_common(3)
        print("verified series=%s samples=%d bytes=%d distinct=%d top3=%s" % (
            sid, st["n"], st["bytes"], len(st["hist"]), " ".join("%d:%.4f" % (c, k / tot) for c, k in top)))
    print("verified runs=%s samples=%d htop_dc_modal_R=0x%s census=%s" % (
        ",".join(runs), len(src), modal, dict(cnt)))


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, ValueError, KeyError) as exc:
        fail("%s: %s" % (type(exc).__name__, exc))
