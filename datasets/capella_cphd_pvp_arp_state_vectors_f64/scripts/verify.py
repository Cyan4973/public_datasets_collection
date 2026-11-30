"""Independent verification for capella_cphd_pvp_arp_state_vectors_f64.

Does not import cphd.py or recipe.py. Re-parses each local head with its own
regex KVL/XML reader, re-decodes every PVP record with struct.unpack_from at
the XML-declared word offsets, re-packs the expected little-endian float64
samples, and byte-compares them (sha256) with the stored samples. Then checks
the sample index, the manifest totals, the missing-value policy (no value may
be non-finite; nothing is dropped) and non-degeneracy.
"""

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "capella_cphd_pvp_arp_state_vectors_f64"
SERIES = {"pos": "capella_cphd_arp_pos_ecef_f64", "vel": "capella_cphd_arp_vel_ecef_f64"}
PARAMS = {"pos": ("TxPos", "RcvPos"), "vel": ("TxVel", "RcvVel")}
NORM = {"pos": (6.6e6, 7.2e6), "vel": (7.0e3, 7.8e3)}
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def kvl_int(text, key):
    m = re.search(rf"^{key} := (\d+)$", text, re.M)
    if not m:
        fail(f"KVL lacks {key}")
    return int(m.group(1))


def xml_param(xml, name):
    m = re.search(rf"<{name}><Offset>(\d+)</Offset><Size>(\d+)</Size><Format>([^<]*)</Format></{name}>", xml)
    if not m:
        fail(f"XML PVP lacks {name}")
    return int(m.group(1)), int(m.group(2)), m.group(3)


def xml_int(xml, tag):
    m = re.findall(rf"<{tag}>(\d+)</{tag}>", xml)
    if len(m) != 1:
        fail(f"XML {tag} occurs {len(m)} times")
    return int(m[0])


def expected_samples(head, pvp):
    """Return ({'pos': bytes, 'vel': bytes}, n) from the raw head and PVP bytes."""
    text = head[:head.index(b"\x0c\n")].decode("ascii")
    if text.split("\n", 1)[0] != "CPHD/1.0.1":
        fail("not CPHD/1.0.1")
    xo, xs = kvl_int(text, "XML_BLOCK_BYTE_OFFSET"), kvl_int(text, "XML_BLOCK_SIZE")
    po, ps = kvl_int(text, "PVP_BLOCK_BYTE_OFFSET"), kvl_int(text, "PVP_BLOCK_SIZE")
    xml = head[xo:xo + xs].decode("utf-8")
    for needle in ('xmlns="http://api.nsgreg.nga.mil/schema/cphd/1.0.1"',
                   "<CollectType>MONOSTATIC</CollectType>", "<ModeType>SPOTLIGHT</ModeType>",
                   "<ModeID>SP</ModeID>", "<TxPol>H</TxPol>", "<RcvPol>H</RcvPol>",
                   "<NumCPHDChannels>1</NumCPHDChannels>",
                   '<Parameter name="capella_software_version">2.49.0</Parameter>'):
        if needle not in xml:
            fail(f"XML lacks {needle}")
    rec = xml_int(xml, "NumBytesPVP")
    n = xml_int(xml, "NumVectors")
    if len(head) != po or len(pvp) != ps or ps != n * rec:
        fail(f"block sizes inconsistent: head={len(head)} po={po} pvp={len(pvp)} ps={ps} n*rec={n * rec}")
    out = {}
    for key, (tx, rcv) in PARAMS.items():
        (to, tsz, tf), (ro, rsz, rf) = xml_param(xml, tx), xml_param(xml, rcv)
        if tsz != 3 or rsz != 3 or tf != "X=F8;Y=F8;Z=F8;" or rf != tf:
            fail(f"unexpected {tx}/{rcv} size/format")
        buf = bytearray(48 * n)
        pk = struct.Struct("<6d").pack_into
        ut, ur = struct.Struct(">3d").unpack_from, struct.Struct(">3d").unpack_from
        for i in range(n):
            base = i * rec
            pk(buf, 48 * i, *ut(pvp, base + 8 * to), *ur(pvp, base + 8 * ro))
        out[key] = bytes(buf)
    return out, n, xml_param(xml, "TxTime")[0], rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    with open(os.path.join(a.recipe_dir, "sources.tsv"), newline="") as f:
        sources = list(csv.DictReader(f, delimiter="\t"))
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as f:
        index = [json.loads(line) for line in f if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    if len(index) != 2 * len(sources):
        fail(f"index rows {len(index)} != 2 x {len(sources)} sources")
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    totals = {sid: [0, 0, 0] for sid in SERIES.values()}  # samples, bytes, values
    for s in sources:
        name = s["name"]
        with open(os.path.join(dl, name + ".head"), "rb") as f:
            head = f.read()
        if hashlib.sha256(head).hexdigest() != s["head_sha256"]:
            fail(f"{name}: head sha256 mismatch")
        with open(os.path.join(dl, name + ".pvp"), "rb") as f:
            pvp = f.read()
        if s["pvp_sha256"] and hashlib.sha256(pvp).hexdigest() != s["pvp_sha256"]:
            fail(f"{name}: PVP sha256 mismatch")
        exp, n, txt_off, rec = expected_samples(head, pvp)
        if n != int(s["num_vectors"]):
            fail(f"{name}: NumVectors mismatch")
        # TxTime strictly increasing (pulse order preserved)
        tprev = -math.inf
        for i in range(n):
            t = struct.unpack_from(">d", pvp, i * rec + 8 * txt_off)[0]
            if not t > tprev:
                fail(f"{name}: TxTime not increasing at pulse {i}")
            tprev = t
        for key, sid in SERIES.items():
            rel = f"samples/{DATASET_ID}/{sid}/{name}.bin"
            row = by_path.get(rel)
            if row is None:
                fail(f"index lacks {rel}")
            for k in REQUIRED:
                if k not in row:
                    fail(f"{rel}: index lacks {k}")
            with open(os.path.join(a.data_root, rel), "rb") as f:
                data = f.read()
            if hashlib.sha256(data).digest() != hashlib.sha256(exp[key]).digest():
                fail(f"{rel}: bytes differ from independent re-derivation")
            vals = array.array("d")
            vals.frombytes(data)
            if sys.byteorder != "little":
                vals.byteswap()
            want = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float",
                    "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": len(data), "value_count": 6 * n,
                    "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(data).hexdigest()}
            for k, v in want.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            if row.get("float_format", "ieee754") != "ieee754":
                fail(f"{rel}: float_format")
            if not all(math.isfinite(v) for v in vals):
                fail(f"{rel}: non-finite value")
            lo, hi = NORM[key]
            for i in range(0, 6 * n, 3):
                nn = math.sqrt(vals[i] ** 2 + vals[i + 1] ** 2 + vals[i + 2] ** 2)
                if not lo <= nn <= hi:
                    fail(f"{rel}: |vector| {nn} outside [{lo}, {hi}] at value {i}")
            for c in range(6):
                if len(set(vals[c::6])) < n // 2:
                    fail(f"{rel}: component {c} degenerate (<n/2 distinct values)")
            same = sum(1 for i in range(0, 6 * n, 6) if vals[i:i + 3] == vals[i + 3:i + 6])
            if same > n // 1000:
                fail(f"{rel}: {same} pulses with bit-identical Tx and Rcv vectors")
            t = totals[sid]
            t[0] += 1
            t[1] += len(data)
            t[2] += len(vals)
        print(f"ok {name} pulses={n}", flush=True)
    for ser in manifest["series"]:
        sid = ser["id"]
        if ser.get("role") != "primary":
            continue
        if sid not in totals:
            fail(f"manifest primary series {sid} not produced")
        c, b, v = totals[sid]
        if ser["sample_count"] != c or ser["total_size_bytes"] != b:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ser['sample_count']}/"
                 f"{ser['total_size_bytes']} != realized {c}/{b}")
        sizes = sorted(r["value_count"] for r in index if r["series_id"] == sid)
        print(f"series {sid}: samples={c} bytes={b} values={v} median_values={sizes[len(sizes) // 2]}")
    if set(totals) != {s["id"] for s in manifest["series"] if s.get("role") == "primary"}:
        fail("manifest primary series set differs from realized")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
