"""Independent verifier for aws_ideam_munchique_sigmet_sqi_u8.

Does not import iris_raw.py: it re-derives every sample from the local IRIS
RAW file with its own record walker and run-length decoder (byte-level,
counting data types from the DSP data mask instead of scanning structure
ids), then checks the sample bytes, the index rows, the manifest totals, the
missing-value policy (code 0 = no data; volumes with missing rays or more than
1% zero codes, fewer than 64 distinct codes or under 0.1% of bins at
code >= 64 (no-echo, transmitter not radiating) are excluded, exactly as build) and non-degeneracy.
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "aws_ideam_munchique_sigmet_sqi_u8"
SERIES_ID = "munchique_preca_sqi_u8"
REC = 6144
NSWEEP, NRAY, NBIN = 4, 360, 747
SQI = 18
MAX_ZERO_FRACTION = 0.01
MIN_DISTINCT_CODES = 64
ECHO_CODE = 64            # SQI >= 0.50
MIN_ECHO_FRACTION = 0.001 # below: receiver-noise-only (no-echo) volume, excluded as in build


def u16(b, o):
    return b[o] | (b[o + 1] << 8)


def sqi_from_raw(b):
    """Return (bytes, n_missing_or_short_rays)."""
    if len(b) % REC or len(b) < 3 * REC:
        raise ValueError("bad file size")
    if struct.unpack_from("<h", b, 0)[0] != 27 or struct.unpack_from("<h", b, REC)[0] != 23:
        raise ValueError("bad structure ids")
    if struct.unpack_from("<i", b, 4)[0] != len(b):
        raise ValueError("product size field differs from file size")
    task = b[REC + 492 + 12 + 120 + 320 + 320 + 160 + 320 + 320 + 4:][:12].rstrip(b"\x00 ")
    site = b[REC + 12 + 150:REC + 12 + 166].rstrip(b"\x00 ")
    if task != b"PRECA" or site != b"munchique":
        raise ValueError(f"task/site {task!r}/{site!r}")
    dsp = REC + 12 + 480 + 12 + 120
    m = struct.unpack_from("<6I", b, dsp + 4)
    ntypes = sum(bin(w).count("1") for i, w in enumerate(m) if i != 1)
    rng = dsp + 640
    if struct.unpack_from("<h", b, rng + 10)[0] != NBIN:
        raise ValueError("bin count")
    if struct.unpack_from("<h", b, rng + 160 + 6)[0] != NSWEEP:
        raise ValueError("sweep count")
    # group records by sweep
    sweeps = collections.OrderedDict()
    for r in range(2, len(b) // REC):
        o = r * REC
        sw = struct.unpack_from("<h", b, o + 2)[0]
        sweeps.setdefault(sw, []).append(b[o + 12:o + REC])
    if len(sweeps) != NSWEEP:
        raise ValueError(f"{len(sweeps)} sweeps")
    out = bytearray()
    bad = 0
    for sw, parts in sweeps.items():
        p = b"".join(parts)
        pos = None
        for t in range(ntypes):
            if struct.unpack_from("<h", p, 76 * t)[0] != 24:
                raise ValueError("ingest_data_header missing")
            bits, dtype = struct.unpack_from("<hH", p, 76 * t + 36)
            if dtype == SQI:
                if bits != 8:
                    raise ValueError("SQI not 8-bit")
                pos = t
        if pos is None:
            raise ValueError("no SQI in sweep")
        i = 76 * ntypes
        end = len(p) - 1
        k = 0
        ray = bytearray()
        got = 0
        while i < end:
            w = u16(p, i)
            i += 2
            if w & 0x8000:
                n = 2 * (w & 0x7FFF)
                if k % ntypes == pos:
                    ray += p[i:i + n]
                i += n
            elif w == 1:
                if k % ntypes == pos:
                    if len(ray) == 0:
                        out += bytes(NBIN)
                        bad += 1
                    else:
                        nb = u16(ray, 8)
                        body = bytes(ray[12:12 + nb])
                        if nb != NBIN or len(body) != NBIN:
                            bad += 1
                        out += body + bytes(NBIN - len(body))
                    got += 1
                    ray = bytearray()
                k += 1
            elif w:
                if k % ntypes == pos:
                    ray += bytes(2 * w)
        if got != NRAY:
            raise ValueError(f"sweep {sw}: {got} SQI rays")
    return bytes(out), bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = a.data_root
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    rows = []
    with open(os.path.join(a.recipe_dir, "sources.tsv")) as f:
        head = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    idx = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    by_key = {r["source_key"]: r for r in idx}
    if len(by_key) != len(idx):
        raise SystemExit("duplicate source keys in index")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in idx):
        raise SystemExit("sample files on disk differ from index")
    seen = set()
    n_ok = n_excl = 0
    total = 0
    global_counts = collections.Counter()
    for r in rows:
        key = r["key"]
        path = os.path.join(root, "downloads", DATASET_ID, "volumes", key.rsplit("/", 1)[-1])
        raw = open(path, "rb").read()
        if hashlib.md5(raw).hexdigest() != r["md5"] or len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{key}: local file differs from pin")
        vals, bad = sqi_from_raw(raw)
        if len(vals) != NSWEEP * NRAY * NBIN:
            raise SystemExit(f"{key}: {len(vals)} values")
        c = collections.Counter(vals)
        digest = hashlib.sha256(vals).hexdigest()
        echo = sum(n for k, n in c.items() if k >= ECHO_CODE) / len(vals)
        exclude = (bad > 0 or c.get(0, 0) / len(vals) > MAX_ZERO_FRACTION or len(c) < MIN_DISTINCT_CODES
                   or echo < MIN_ECHO_FRACTION or digest in seen)
        if exclude:
            if key in by_key:
                raise SystemExit(f"{key}: should have been excluded but is in the index")
            n_excl += 1
            continue
        seen.add(digest)
        if key not in by_key:
            raise SystemExit(f"{key}: missing from index")
        row = by_key[key]
        sample = open(os.path.join(root, row["sample_path"]), "rb").read()
        if sample != vals:
            raise SystemExit(f"{key}: sample bytes differ from independent re-derivation")
        expect = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="uint", bit_width=8,
                      endianness="little", element_size_bytes=1, sample_size_bytes=len(vals),
                      value_count=len(vals), min=min(vals), max=max(vals), sha256=digest)
        for k2, v in expect.items():
            if row.get(k2) != v:
                raise SystemExit(f"{key}: index {k2}={row.get(k2)!r} want {v!r}")
        top = c.most_common(1)[0][1] / len(vals)
        if top > 0.5 or len(c) < MIN_DISTINCT_CODES:
            raise SystemExit(f"{key}: degenerate (top fraction {top:.3f}, {len(c)} codes)")
        global_counts.update(c)
        total += len(vals)
        n_ok += 1
    if n_ok != len(idx):
        raise SystemExit(f"index has {len(idx)} rows, re-derived {n_ok}")
    if ser["sample_count"] != n_ok or ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                         f"!= realized {n_ok}/{total}")
    print(f"verify ok samples={n_ok} excluded={n_excl} total_bytes={total} distinct_codes={len(global_counts)} "
          f"zero_fraction={global_counts.get(0, 0) / total:.6f}")


if __name__ == "__main__":
    main()
