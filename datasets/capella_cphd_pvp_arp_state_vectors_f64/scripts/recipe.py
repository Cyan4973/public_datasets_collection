"""Download validation and build for capella_cphd_pvp_arp_state_vectors_f64.

Subcommands
  check-head  validate one fetched head (KVL header + XML, bytes 0..PVP offset)
  check-pvp   validate one fetched PVP block (length, sha256 if pinned,
              finiteness, physical plausibility, Tx != Rcv)
  build       emit the two primary series + samples.jsonl from local files
"""

import argparse
import csv
import hashlib
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cphd  # noqa: E402

SERIES = {
    "pos": "capella_cphd_arp_pos_ecef_f64",
    "vel": "capella_cphd_arp_vel_ecef_f64",
}
# Physical plausibility windows (LEO, ~500-800 km altitude).
POS_NORM_RANGE = (6.6e6, 7.2e6)   # metres, |TxPos|, |RcvPos|
VEL_NORM_RANGE = (7.0e3, 7.8e3)   # m/s, |TxVel|, |RcvVel|
MAX_TX_RCV_IDENTICAL_FRACTION = 1e-3


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def load_sources(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    for r in rows:
        for k in ("ordinal", "num_vectors", "pvp_offset", "pvp_size", "xml_offset",
                  "xml_size", "object_size"):
            r[k] = int(r[k])
    return rows


def source_row(sources, name):
    for r in sources:
        if r["name"] == name:
            return r
    die(f"{name} not in sources.tsv")


def read_head(path, row):
    with open(path, "rb") as f:
        head = f.read()
    if len(head) != row["pvp_offset"]:
        die(f"{row['name']}: head length {len(head)} != pinned PVP offset {row['pvp_offset']}")
    sha = hashlib.sha256(head).hexdigest()
    if sha != row["head_sha256"]:
        die(f"{row['name']}: head sha256 {sha} != pinned {row['head_sha256']}")
    kvl = cphd.parse_kvl(head)
    meta = cphd.parse_xml(head[kvl["XML_BLOCK_BYTE_OFFSET"]:
                               kvl["XML_BLOCK_BYTE_OFFSET"] + kvl["XML_BLOCK_SIZE"]])
    problems = cphd.regime_problems(kvl, meta)
    if problems:
        die(f"{row['name']}: outside pinned regime: {problems}")
    pinned = {"PVP_BLOCK_BYTE_OFFSET": row["pvp_offset"], "PVP_BLOCK_SIZE": row["pvp_size"],
              "XML_BLOCK_BYTE_OFFSET": row["xml_offset"], "XML_BLOCK_SIZE": row["xml_size"]}
    for k, v in pinned.items():
        if kvl[k] != v:
            die(f"{row['name']}: {k}={kvl[k]} != pinned {v}")
    if meta["num_vectors"] != row["num_vectors"]:
        die(f"{row['name']}: NumVectors {meta['num_vectors']} != pinned {row['num_vectors']}")
    if kvl["SIGNAL_BLOCK_BYTE_OFFSET"] + kvl["SIGNAL_BLOCK_SIZE"] != row["object_size"]:
        die(f"{row['name']}: signal block end != pinned object size")
    return kvl, meta


def decode(pvp, meta):
    words = cphd.decode_pvp_words(pvp, meta["num_bytes_pvp"])
    wpr = meta["num_bytes_pvp"] // 8
    n = meta["num_vectors"]
    return words, wpr, n, cphd.extract_series(words, meta["layout"], wpr, n)


def physical_checks(name, words, wpr, n, series, layout):
    """Raise on any non-finite value, implausible norm, non-monotonic time,
    or Tx/Rcv duplication. Returns a stats dict."""
    for key, rng in (("pos", POS_NORM_RANGE), ("vel", VEL_NORM_RANGE)):
        a = series[key]
        lo, hi = math.inf, -math.inf
        for i in range(0, 6 * n, 3):
            x, y, z = a[i], a[i + 1], a[i + 2]
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                die(f"{name}: non-finite {key} at value {i}")
            nn = math.sqrt(x * x + y * y + z * z)
            lo = min(lo, nn)
            hi = max(hi, nn)
        if lo < rng[0] or hi > rng[1]:
            die(f"{name}: |{key}| range [{lo}, {hi}] outside {rng}")
        if len(set(a[0::6])) < n // 2:
            die(f"{name}: {key} TxX has fewer than n/2 distinct values")
    p = series["pos"]
    ident = sum(1 for i in range(0, 6 * n, 6) if p[i:i + 3] == p[i + 3:i + 6])
    if ident > MAX_TX_RCV_IDENTICAL_FRACTION * n:
        die(f"{name}: {ident}/{n} pulses have bit-identical TxPos and RcvPos")
    tx_t = words[layout["TxTime"][0]::wpr]
    rcv_t = words[layout["RcvTime"][0]::wpr]
    nonmono = sum(1 for i in range(1, n) if not tx_t[i] > tx_t[i - 1])
    if nonmono:
        die(f"{name}: TxTime not strictly increasing at {nonmono} pulses")
    lag = [rcv_t[i] - tx_t[i] for i in (0, n // 2, n - 1)]
    if not all(0 < d < 0.02 for d in lag):
        die(f"{name}: RcvTime-TxTime {lag} outside (0, 20 ms)")
    return {"tx_rcv_identical_pulses": ident, "tx_time_first": tx_t[0], "tx_time_last": tx_t[-1],
            "rcv_minus_tx_s_mid": lag[1], "prf_hz": (n - 1) / (tx_t[-1] - tx_t[0])}


def cmd_check_head(a):
    row = source_row(load_sources(a.sources), a.name)
    kvl, meta = read_head(a.head, row)
    print(f"head_ok {a.name} version={kvl['_version']} collector={meta['collector']} "
          f"vectors={meta['num_vectors']} pvp={kvl['PVP_BLOCK_BYTE_OFFSET']}+{kvl['PVP_BLOCK_SIZE']}")


def cmd_check_pvp(a):
    row = source_row(load_sources(a.sources), a.name)
    _, meta = read_head(a.head, row)
    with open(a.pvp, "rb") as f:
        pvp = f.read()
    if len(pvp) != row["pvp_size"]:
        die(f"{a.name}: PVP length {len(pvp)} != {row['pvp_size']}")
    sha = hashlib.sha256(pvp).hexdigest()
    if row["pvp_sha256"] and sha != row["pvp_sha256"]:
        die(f"{a.name}: PVP sha256 {sha} != pinned {row['pvp_sha256']}")
    words, wpr, n, series = decode(pvp, meta)
    st = physical_checks(a.name, words, wpr, n, series, meta["layout"])
    print(f"pvp_ok {a.name} sha256={sha} pinned={'yes' if row['pvp_sha256'] else 'no'} "
          f"pulses={n} prf_hz={st['prf_hz']:.3f} tx_rcv_identical={st['tx_rcv_identical_pulses']}")
    if a.sha_out:
        with open(a.sha_out, "a") as f:
            f.write(f"{a.name}\t{sha}\n")


def cmd_build(a):
    sources = load_sources(a.sources)
    ds = a.dataset_id
    samples_root = os.path.join(a.data_root, "samples", ds)
    index_dir = os.path.join(a.data_root, "index", ds)
    filtered_dir = os.path.join(a.data_root, "filtered", ds)
    for d in [index_dir, filtered_dir] + [os.path.join(samples_root, s) for s in SERIES.values()]:
        os.makedirs(d, exist_ok=True)
    rows, summary = [], []
    for r in sources:
        name = r["name"]
        head_p = os.path.join(a.download_dir, name + ".head")
        pvp_p = os.path.join(a.download_dir, name + ".pvp")
        if not (os.path.exists(head_p) and os.path.exists(pvp_p)):
            die(f"missing local download for {name}; run download.sh")
        _, meta = read_head(head_p, r)
        with open(pvp_p, "rb") as f:
            pvp = f.read()
        if len(pvp) != r["pvp_size"]:
            die(f"{name}: PVP length mismatch")
        if r["pvp_sha256"] and hashlib.sha256(pvp).hexdigest() != r["pvp_sha256"]:
            die(f"{name}: PVP sha256 mismatch")
        words, wpr, n, series = decode(pvp, meta)
        st = physical_checks(name, words, wpr, n, series, meta["layout"])
        for key, sid in SERIES.items():
            arr = series[key]
            data = cphd.to_le_bytes(arr)
            rel = os.path.join("samples", ds, sid, name + ".bin")
            tmp = os.path.join(a.data_root, rel + ".tmp")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(a.data_root, rel))
            # min/max straight from the stored float64 values
            rows.append({
                "dataset_id": ds, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(data), "value_count": len(arr),
                "pulses": n, "values_per_pulse": 6,
                "value_order": ("TxX,TxY,TxZ,RcvX,RcvY,RcvZ" if key == "pos"
                                else "TxVX,TxVY,TxVZ,RcvVX,RcvVY,RcvVZ"),
                "unit": "m" if key == "pos" else "m/s",
                "min": min(arr), "max": max(arr),
                "distinct_tx_x": len(set(arr[0::6])),
                "sha256": hashlib.sha256(data).hexdigest(),
                "source_name": name, "source_url": r["url"], "satellite": r["satellite"],
                "collector": meta["collector"], "collection_start": meta["collection_start"],
                "pvp_byte_offset": r["pvp_offset"], "pvp_byte_size": r["pvp_size"],
            })
        summary.append(dict(name=name, pulses=n, **st))
        print(f"built {name} pulses={n} prf_hz={st['prf_hz']:.2f}", flush=True)
    rows.sort(key=lambda x: (x["series_id"], x["sample_path"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filtered_dir, "build_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    for sid in SERIES.values():
        sel = [x for x in rows if x["series_id"] == sid]
        print(f"series {sid}: samples={len(sel)} bytes={sum(x['sample_size_bytes'] for x in sel)} "
              f"values={sum(x['value_count'] for x in sel)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("check-head")
    h.add_argument("--sources", required=True)
    h.add_argument("--name", required=True)
    h.add_argument("--head", required=True)
    p = sub.add_parser("check-pvp")
    p.add_argument("--sources", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--pvp", required=True)
    p.add_argument("--sha-out")
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    {"check-head": cmd_check_head, "check-pvp": cmd_check_pvp, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
