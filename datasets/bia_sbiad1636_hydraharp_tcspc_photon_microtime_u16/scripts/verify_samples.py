#!/usr/bin/env python3
"""Independent verification of the S-BIAD1636 photon-microtime samples.

Does not import the build code. Re-parses every PTU header with its own tag
walker, re-checks the regime, re-decodes the T3 records field by field
(special bit, 6-bit channel, 15-bit dtime) via memoryview, and byte-compares
the result with each emitted sample. Also checks the sample index, manifest
totals, stored min/max, and rejects constant or non-decay-shaped series.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16"
SERIES_ID = "hydraharp_t3_ch0_donor_photon_microtime_u16"
BLOCK = 1 << 22


def die(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def header(path):
    with open(path, "rb") as fh:
        buf = fh.read(1 << 20)
    if not buf.startswith(b"PQTTTR"):
        die(f"{path}: no PQTTTR magic")
    pos, tags = 16, {}
    while pos + 48 <= len(buf):
        name = buf[pos:pos + 32].rstrip(b"\0").split(b"\0")[0].decode("latin1")
        idx, typ, ival = struct.unpack_from("<iIq", buf, pos + 32)
        fval = struct.unpack_from("<d", buf, pos + 40)[0]
        pos += 48
        if typ & 0xFFFF == 0xFFFF:  # variable-length payload
            pos += ival
            tags[(name, idx)] = None
        elif typ >> 24 == 0x20 or typ >> 24 == 0x21:
            tags[(name, idx)] = fval
        else:
            tags[(name, idx)] = ival
        if name == "Header_End":
            return tags, pos
    die(f"{path}: Header_End not found")


def decode(path, start, nrec):
    """Channel-0 photon dtimes, decoded field by field."""
    out = bytearray()
    pack = struct.Struct("<H").pack
    with open(path, "rb") as fh:
        fh.seek(start)
        left = nrec
        while left:
            n = min(left, BLOCK)
            mv = memoryview(fh.read(4 * n))
            if len(mv) != 4 * n:
                die(f"{path}: truncated record block")
            for (r,) in struct.iter_unpack("<I", mv):
                special = r >> 31
                channel = (r >> 25) & 0x3F
                if special == 0 and channel == 0:
                    out += pack((r >> 10) & 0x7FFF)
            left -= n
    return bytes(out)


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    ser = series[0]

    selection = []
    with open(os.path.join(recipe_dir, "scripts", "selection.tsv"), encoding="utf-8") as fh:
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if f[0] in ("session", "") or f[0].startswith("#"):
                continue
            selection.append(f)
    if len(selection) != 48:
        die(f"selection has {len(selection)} rows")

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    by_src = {r["source_path"]: r for r in rows}
    if len(rows) != len(selection) or len(by_src) != len(rows):
        die(f"index has {len(rows)} rows for {len(selection)} selected files (no drops allowed)")

    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sdir) if x.endswith(".u16"))
    if len(on_disk) != len(rows):
        die(f"{len(on_disk)} sample files on disk vs {len(rows)} index rows")

    total_bytes = total_vals = 0
    sizes = []
    for session, name, relpath, size, _sha in selection:
        row = by_src.get(relpath)
        if row is None:
            die(f"no index row for {relpath}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != v:
                die(f"{relpath}: index {k}={row.get(k)!r}")
        src = os.path.join(data_root, "downloads", DATASET_ID, "ptu", f"{session[:-5]}__{name}")
        fsize = os.path.getsize(src)
        if fsize != int(size):
            die(f"{src}: size {fsize} != {size}")
        tags, start = header(src)
        nrec = tags.get(("TTResult_NumberOfRecords", -1))
        checks = [
            tags.get(("TTResultFormat_TTTRRecType", -1)) == 0x01010304,
            abs(tags.get(("MeasDesc_Resolution", -1), 0.0) - 1e-12) < 1e-15,
            31_990_000 <= tags.get(("TTResult_SyncRate", -1), 0) <= 32_010_000,
            tags.get(("HWInpChan_Offset", 0)) == 320,
            tags.get(("HWInpChan_ModuleIdx", 0)) == 2,
            start + 4 * nrec == fsize,
        ]
        if not all(checks):
            die(f"{relpath}: regime checks {checks}")
        expect = decode(src, start, nrec)
        path = os.path.join(data_root, row["sample_path"])
        with open(path, "rb") as fh:
            got = fh.read()
        if got != expect:
            die(f"{relpath}: sample bytes differ from independent decode")
        n = len(got) // 2
        if row["value_count"] != n or row["sample_size_bytes"] != len(got):
            die(f"{relpath}: index counts wrong")
        vals = struct.unpack(f"<{n}H", got)
        lo, hi = min(vals), max(vals)
        if (lo, hi) != (row["min_value"], row["max_value"]):
            die(f"{relpath}: stored min/max {lo},{hi} != index")
        if lo == hi or hi > 32767:
            die(f"{relpath}: degenerate range {lo}..{hi}")
        # Decay-shape check (rejects unsynchronised/uniform '_r'-type streams):
        hist = [0] * 33
        for v in vals:
            hist[v // 1000] += 1
        peak = max(range(33), key=hist.__getitem__)
        tail = sorted(hist[20:30])[5] or 1
        if not (1 <= peak <= 6) or hist[peak] < 20 * tail:
            die(f"{relpath}: not decay-shaped (peak bin {peak}, {hist[peak]} vs tail {tail})")
        if len(set(vals)) < 5000:
            die(f"{relpath}: only {len(set(vals))} distinct codes")
        total_bytes += len(got)
        total_vals += n
        sizes.append(n)
        print(f"ok {relpath} photons={n} range={lo}..{hi} peak_bin={peak} peak/tail={hist[peak] // tail}",
              flush=True)

    sizes.sort()
    median = sizes[len(sizes) // 2]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
            f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000 or median < 1000 or total_vals < 10_000:
        die("acceptance floor/cap violated")
    print(f"verify ok samples={len(rows)} total_bytes={total_bytes} total_values={total_vals} "
          f"median_values={median}")


if __name__ == "__main__":
    main()
