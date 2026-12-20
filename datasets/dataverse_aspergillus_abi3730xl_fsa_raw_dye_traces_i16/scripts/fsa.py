#!/usr/bin/env python3
"""ABIF (.fsa) tool for dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16.

Pure standard library. Commands:
  selftest                                  parse/reject synthetic ABIF files
  check-metadata <version.json> <sources>   pin Dataverse version, license, ids, sizes, MD5s
  check-downloads <fsa_dir> <sources>       size + MD5 + ABIF structure of every pinned file
  build --data-root DIR --sources TSV       emit DATA1 / DATA4 little-endian int16 samples

ABIF layout (Applied Biosystems "ABIF File Format Specification", 2006):
bytes 0..3 'ABIF', 4..5 big-endian version, 6..33 root directory entry
(name 'tdir', number 1, elemtype 1023, elemsize 28, numelements N, datasize,
dataoffset, handle). The directory holds N 28-byte entries
('>4sihhiiii'); data of <= 4 bytes is stored inline in the dataoffset field.
Raw dye channels are tags DATA1..DATA4, elemtype 4 (short), big-endian int16.
Run-module parameters are the XML document in tag RMdX (elemtype 2, char);
InSc / InVt (elemtype 5, long) repeat the injection time (s) and voltage (V).
"""
import argparse
import array
import collections
import hashlib
import json
import os
import struct
import sys
import xml.etree.ElementTree as ET

DATASET_ID = "dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16"
EXPECTED_FILES = 4416
EXPECTED_BYTES = 286404972
SERIES = (
    # (series_id, ABIF DATA tag number)
    ("abi3730xl_fsa_sample_dye_data1_i16", 1),
    ("abi3730xl_fsa_rox_ladder_data4_i16", 4),
)
# Regime-defining run metadata; any other value is a different regime -> fatal.
REQUIRED_META = {
    ("MODL", 1): "3730",
    ("HCFG", 3): "3730xl",
    ("StdF", 1): "GS500(-250)ROX",
    ("DySN", 1): "Any4Dye-HDR",
    ("Dye#", 1): 4,
    ("DyeW", 1): 540,
    ("DyeW", 4): 615,
    ("LNTD", 1): 50,
    ("GTyp", 1): "POP7",
}
# Run-module (RMdX XML) acquisition parameters that must be identical in every
# run (compared numerically); measured constant across all 4,416 files.
REQUIRED_RUN_PARAMS = {
    "Injection_Voltage": 2.0,       # kV
    "Run_Voltage": 15.0,            # kV
    "DC_Scale_Divisor": 2.0,
    "DC_Down_Sample": 1,
    "DC_Laser_Power_Setting": 25.0,
    "Oven_Temperature": 63,         # deg C
    "First_ReadOut_Time": 200,      # ms
    "Second_ReadOut_Time": 200,     # ms
    "DC_Data_Delay": 650,
}
# The only run-module parameters allowed to vary (integer seconds).
ALLOWED_INJECTION_TIME_S = {8, 10, 12}
ALLOWED_RUN_TIME_S = {1350, 1450}
INJECTION_VOLTAGE_V = 2000          # InVt tag
DIR_ENTRY = struct.Struct(">4sihhiiii")


class AbifError(ValueError):
    pass


def parse_abif(buf: bytes) -> dict:
    """Return {(name, number): (elemtype, elemsize, count, payload_bytes)}."""
    if len(buf) < 128:
        raise AbifError("file shorter than the 128-byte ABIF header")
    if buf[:4] != b"ABIF":
        raise AbifError("missing ABIF magic")
    version = struct.unpack(">h", buf[4:6])[0]
    if version // 100 != 1:
        raise AbifError(f"unsupported ABIF major version {version}")
    name, number, etype, esize, count, dsize, doff, _h = DIR_ENTRY.unpack(buf[6:34])
    if (name, number, etype, esize) != (b"tdir", 1, 1023, 28):
        raise AbifError("bad root directory entry")
    # datasize is the space reserved for the directory (3730 files reserve
    # more than 28*N, e.g. 2688 for 91 entries); only the N used entries count.
    if count <= 0 or dsize < 28 * count or doff < 34 or doff + 28 * count > len(buf):
        raise AbifError("root directory out of bounds")
    tags = {}
    for i in range(count):
        o = doff + 28 * i
        n, num, et, es, cnt, ds, off, _hd = DIR_ENTRY.unpack(buf[o:o + 28])
        if cnt < 0 or ds < 0:
            raise AbifError(f"negative size in entry {n!r}{num}")
        if ds <= 4:
            payload = buf[o + 20:o + 20 + ds]
        else:
            if off < 0 or off + ds > len(buf):
                raise AbifError(f"entry {n!r}{num} data out of bounds")
            payload = buf[off:off + ds]
        key = (n.decode("latin-1"), num)
        if key in tags:
            raise AbifError(f"duplicate directory entry {key}")
        tags[key] = (et, es, cnt, payload)
    return {"version": version, "tags": tags}


def tag_value(tags: dict, key):
    """Decode a scalar/string tag (char, short, long, pString, cString)."""
    if key not in tags:
        raise AbifError(f"missing tag {key}")
    et, es, cnt, p = tags[key]
    if et == 2:
        return p[:cnt].decode("latin-1").rstrip("\x00")
    if et == 18:
        return p[1:1 + p[0]].decode("latin-1").rstrip("\x00 ")
    if et == 19:
        return p.split(b"\x00", 1)[0].decode("latin-1")
    if et == 4 and cnt == 1 and len(p) >= 2:
        return struct.unpack(">h", p[:2])[0]
    if et == 5 and cnt == 1 and len(p) >= 4:
        return struct.unpack(">i", p[:4])[0]
    raise AbifError(f"tag {key} has unsupported elemtype {et}/count {cnt}")


def run_module_params(tags: dict) -> dict:
    """Parse the RMdX run-module XML into {Token: Value-string}."""
    if ("RMdX", 1) not in tags:
        raise AbifError("missing RMdX run-module XML")
    et, _es, cnt, p = tags[("RMdX", 1)]
    if et != 2:
        raise AbifError(f"RMdX elemtype {et}, expected char (2)")
    try:
        root = ET.fromstring(p[:cnt].rstrip(b"\x00"))
    except ET.ParseError as exc:
        raise AbifError(f"RMdX XML does not parse: {exc}")
    params = {}
    for e in root.iter("Parameter"):
        tok = e.findtext("Token")
        if tok in params:
            raise AbifError(f"RMdX duplicate parameter {tok}")
        params[tok] = (e.findtext("Value") or "").strip()
    params["__name__"] = (root.findtext("Name") or "").strip()
    return params


def check_run_params(tags: dict) -> tuple:
    """Enforce constant acquisition parameters; return (injection_s, run_s)."""
    params = run_module_params(tags)
    for tok, want in REQUIRED_RUN_PARAMS.items():
        if tok not in params:
            raise AbifError(f"RMdX lacks {tok}")
        try:
            got = float(params[tok])
        except ValueError:
            raise AbifError(f"RMdX {tok} = {params[tok]!r} is not numeric")
        if got != float(want):
            raise AbifError(f"RMdX {tok} = {params[tok]!r}, expected {want}")
    out = []
    for tok, allowed in (("DC_Injection_Time", ALLOWED_INJECTION_TIME_S),
                         ("DC_Run_Time", ALLOWED_RUN_TIME_S)):
        v = params.get(tok, "")
        if not v.isdigit() or int(v) not in allowed:
            raise AbifError(f"RMdX {tok} = {v!r}, allowed {sorted(allowed)}")
        out.append(int(v))
    insc = tag_value(tags, ("InSc", 1))
    if tags[("InSc", 1)][0] != 5 or insc != out[0]:
        raise AbifError(f"InSc {insc} disagrees with RMdX DC_Injection_Time {out[0]}")
    invt = tag_value(tags, ("InVt", 1))
    if tags[("InVt", 1)][0] != 5 or invt != INJECTION_VOLTAGE_V:
        raise AbifError(f"InVt {invt} V, expected {INJECTION_VOLTAGE_V}")
    return out[0], out[1]


def channel_le_bytes(tags: dict, number: int) -> bytes:
    """Big-endian ABIF short array DATA<number> -> little-endian int16 bytes."""
    key = ("DATA", number)
    if key not in tags:
        raise AbifError(f"missing DATA{number}")
    et, es, cnt, p = tags[key]
    if et != 4 or es != 2:
        raise AbifError(f"DATA{number} elemtype {et}/elemsize {es}, expected short (4/2)")
    if len(p) != 2 * cnt:
        raise AbifError(f"DATA{number} datasize {len(p)} != 2*{cnt}")
    a = array.array("h")
    a.frombytes(p)
    if sys.byteorder == "little":
        a.byteswap()  # now native == little-endian values
        return a.tobytes()
    b = array.array("h", a)  # native big-endian host: values already right
    b.byteswap()
    return b.tobytes()


def decode_run(buf: bytes) -> dict:
    """Validate one .fsa run and return channels + run metadata."""
    parsed = parse_abif(buf)
    tags = parsed["tags"]
    for key, want in REQUIRED_META.items():
        got = tag_value(tags, key)
        if isinstance(want, str) and key == ("GTyp", 1):
            got = str(got).strip()
        if got != want:
            raise AbifError(f"regime tag {key[0]}{key[1]} = {got!r}, expected {want!r}")
    injection_s, run_s = check_run_params(tags)
    lengths = {}
    for n in (1, 2, 3, 4):
        et, es, cnt, _p = tags.get(("DATA", n), (None, None, None, None))
        if et != 4 or es != 2:
            raise AbifError(f"DATA{n} missing or not short")
        lengths[n] = cnt
    if len(set(lengths.values())) != 1:
        raise AbifError(f"unequal raw channel lengths {lengths}")
    scan = tag_value(tags, ("Scan", 1))
    if scan != lengths[1]:
        raise AbifError(f"Scan tag {scan} != DATA1 length {lengths[1]}")
    return {
        "abif_version": parsed["version"],
        "scan_count": lengths[1],
        "instrument_serial": str(tag_value(tags, ("MCHN", 1))),
        "run_module": str(tag_value(tags, ("RMdN", 1))),
        "injection_time_s": injection_s,
        "run_time_s": run_s,
        "channels": {n: channel_le_bytes(tags, n) for _sid, n in SERIES},
    }


def read_sources(path: str) -> list:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["filename", "datafile_id", "size_bytes", "md5"]:
            raise SystemExit("bad sources.tsv header")
        for line in fh:
            name, fid, size, md5 = line.rstrip("\n").split("\t")
            rows.append({"filename": name, "datafile_id": int(fid), "size": int(size), "md5": md5})
    if len(rows) != EXPECTED_FILES or sum(r["size"] for r in rows) != EXPECTED_BYTES:
        raise SystemExit(f"sources.tsv has {len(rows)} files / {sum(r['size'] for r in rows)} bytes")
    if len({r["filename"] for r in rows}) != len(rows):
        raise SystemExit("duplicate filename in sources.tsv")
    return rows


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


# ---------------------------------------------------------------- selftest

def synth_abif(channels: dict, meta: dict, bad: str = "") -> bytes:
    """Build a minimal valid ABIF file (optionally corrupted by `bad`)."""
    entries = []  # (name, num, etype, esize, count, payload)
    for n, vals in channels.items():
        et = 5 if (bad == "elemtype" and n == 1) else 4
        entries.append(("DATA", n, et, 2, len(vals), struct.pack(">%dh" % len(vals), *vals)))
    for (name, num), v in meta.items():
        if name in ("InSc", "InVt"):
            entries.append((name, num, 5, 4, 1, struct.pack(">i", v)))
        elif name == "RMdX":
            entries.append((name, num, 2, 1, len(v), v.encode()))
        elif isinstance(v, int):
            entries.append((name, num, 4, 2, 1, struct.pack(">h", v)))
        elif name == "MODL":
            entries.append((name, num, 2, 1, len(v), v.encode()))
        elif name == "HCFG":
            entries.append((name, num, 19, 1, len(v) + 1, v.encode() + b"\x00"))
        else:
            entries.append((name, num, 18, 1, len(v) + 1, bytes([len(v)]) + v.encode()))
    body = bytearray(b"\x00" * 128)
    dir_entries = []
    for name, num, et, es, cnt, payload in entries:
        if len(payload) <= 4:
            off = int.from_bytes(payload.ljust(4, b"\x00"), "big", signed=True)
        else:
            off = len(body)
            body += payload
        if bad == "oob" and name == "DATA" and num == 4:
            off = 10 ** 8
        dir_entries.append(DIR_ENTRY.pack(name.encode(), num, et, es, cnt, len(payload), off, 0))
    doff = len(body)
    for e in dir_entries:
        body += e
    magic = b"ABIX" if bad == "magic" else b"ABIF"
    body[0:4] = magic
    body[4:6] = struct.pack(">h", 101)
    body[6:34] = DIR_ENTRY.pack(b"tdir", 1, 1023, 28, len(dir_entries), 28 * len(dir_entries), doff, 0)
    return bytes(body)


def synth_rmdx(overrides: dict = None) -> str:
    params = {k: str(v) for k, v in REQUIRED_RUN_PARAMS.items()}
    params.update({"DC_Injection_Time": "10", "DC_Run_Time": "1450", "Buffer_Temperature": "35"})
    params.update(overrides or {})
    body = "".join(f"<Parameter><Token>{k}</Token><Value>{v}</Value></Parameter>" for k, v in params.items())
    return ('<?xml version="1.0"?>\n<Run-Module-Instance><Name>TestModule</Name>'
            f"<Parameters>{body}</Parameters></Run-Module-Instance>")


def selftest() -> None:
    meta = {k: v for k, v in REQUIRED_META.items()}
    meta[("MCHN", 1)] = "MOJO9-0000-000"
    meta[("RMdN", 1)] = "TestModule"
    meta[("RMdX", 1)] = synth_rmdx()
    meta[("InSc", 1)] = 10
    meta[("InVt", 1)] = 2000
    n = 257
    d1 = [(-1) ** i * (i * 131 % 32768) for i in range(n)]
    d1[3], d1[4], d1[5] = -32768, 32767, 0
    d4 = [i - 128 for i in range(n)]
    chans = {1: d1, 2: [1] * n, 3: [2] * n, 4: d4}
    meta[("Scan", 1)] = n
    run = decode_run(synth_abif(chans, meta))
    assert run["scan_count"] == n and run["instrument_serial"] == "MOJO9-0000-000"
    assert run["run_module"] == "TestModule"
    assert (run["injection_time_s"], run["run_time_s"]) == (10, 1450)
    assert run["channels"][1] == struct.pack("<%dh" % n, *d1)
    assert run["channels"][4] == struct.pack("<%dh" % n, *d4)
    for bad in ("magic", "elemtype", "oob"):
        try:
            decode_run(synth_abif(chans, meta, bad))
        except AbifError:
            pass
        else:
            raise AssertionError(f"corruption {bad} not rejected")
    chans_bad = dict(chans)
    chans_bad[2] = [1] * (n - 1)
    try:
        decode_run(synth_abif(chans_bad, meta))
    except AbifError:
        pass
    else:
        raise AssertionError("unequal channel lengths not rejected")
    meta_bad = dict(meta)
    meta_bad[("StdF", 1)] = "GS500LIZ"
    try:
        decode_run(synth_abif(chans, meta_bad))
    except AbifError:
        pass
    else:
        raise AssertionError("foreign size standard not rejected")
    run_bad_cases = (
        ({("RMdX", 1): synth_rmdx({"DC_Injection_Time": "9"}), ("InSc", 1): 9}, "injection time 9 s"),
        ({("RMdX", 1): synth_rmdx({"DC_Run_Time": "1500"})}, "run time 1500 s"),
        ({("RMdX", 1): synth_rmdx({"Run_Voltage": "12.0"})}, "run voltage 12 kV"),
        ({("RMdX", 1): synth_rmdx({"DC_Laser_Power_Setting": "50.0"})}, "laser power 50"),
        ({("RMdX", 1): synth_rmdx({"DC_Injection_Time": "12"})}, "InSc/RMdX disagreement"),
        ({("InVt", 1): 3000}, "injection voltage 3 kV"),
        ({("RMdX", 1): "<Run-Module-Instance><Parameters>"}, "malformed RMdX XML"),
    )
    for override, what in run_bad_cases:
        m = dict(meta)
        m.update(override)
        try:
            decode_run(synth_abif(chans, m))
        except AbifError:
            pass
        else:
            raise AssertionError(f"{what} not rejected")
    m = dict(meta)
    m.update({("RMdX", 1): synth_rmdx({"DC_Injection_Time": "8", "DC_Run_Time": "1350",
                                         "Injection_Voltage": "2", "DC_Down_Sample": "1.0"}),
              ("InSc", 1): 8})
    r8 = decode_run(synth_abif(chans, m))
    assert (r8["injection_time_s"], r8["run_time_s"]) == (8, 1350)
    # zero-length run: structurally valid, reported as zero scans
    meta0 = dict(meta)
    meta0[("Scan", 1)] = 0
    run0 = decode_run(synth_abif({1: [], 2: [], 3: [], 4: []}, meta0))
    assert run0["scan_count"] == 0 and run0["channels"][1] == b""
    print("selftest ok")


# ---------------------------------------------------------------- commands

def check_metadata(json_path: str, sources_path: str) -> None:
    data = json.load(open(json_path, encoding="utf-8"))["data"]
    if (data.get("versionNumber"), data.get("versionMinorNumber"), data.get("versionState")) != (1, 0, "RELEASED"):
        raise SystemExit("dataset version is not the pinned 1.0 RELEASED")
    lic = data.get("license") or {}
    if lic.get("rightsIdentifier") != "CC0-1.0" or lic.get("name") != "CC0 1.0":
        raise SystemExit(f"unexpected license {lic}")
    byname = {}
    for f in data["files"]:
        byname[f["dataFile"]["filename"]] = f
    for r in read_sources(sources_path):
        f = byname.get(r["filename"])
        if f is None:
            raise SystemExit(f"{r['filename']} missing from dataset JSON")
        df = f["dataFile"]
        if f.get("restricted") or int(df["id"]) != r["datafile_id"] or int(df["filesize"]) != r["size"] \
                or df.get("checksum", {}).get("value") != r["md5"]:
            raise SystemExit(f"{r['filename']} id/size/MD5/access changed upstream")
    print(f"metadata ok version=1.0 license=CC0-1.0 files={EXPECTED_FILES} bytes={EXPECTED_BYTES}")


def check_downloads(fsa_dir: str, sources_path: str) -> None:
    bad = []
    for r in read_sources(sources_path):
        p = os.path.join(fsa_dir, r["filename"])
        try:
            if os.path.getsize(p) != r["size"]:
                raise AbifError("size mismatch")
            buf = open(p, "rb").read()
            if hashlib.md5(buf).hexdigest() != r["md5"]:
                raise AbifError("MD5 mismatch")
            decode_run(buf)
        except (OSError, AbifError) as exc:
            bad.append(f"{r['filename']}: {exc}")
    if bad:
        for b in bad[:50]:
            print("BAD", b, file=sys.stderr)
        raise SystemExit(f"{len(bad)} downloaded files failed validation")
    print(f"downloads ok files={EXPECTED_FILES} (size, MD5, ABIF structure, regime tags, run-module params)")


def build(data_root: str, sources_path: str) -> None:
    rows = read_sources(sources_path)
    fsa_dir = os.path.join(data_root, "downloads", DATASET_ID, "fsa")
    sample_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for sid, _n in SERIES:
        sdir = os.path.join(sample_root, sid)
        os.makedirs(sdir, exist_ok=True)
        for f in os.listdir(sdir):
            os.remove(os.path.join(sdir, f))
    index_rows = []
    excluded = []
    seen_hash = {}
    stats = {sid: {"samples": 0, "values": 0, "bytes": 0, "min": None, "max": None,
                   "saturated_32767": 0, "constant_samples": 0} for sid, _ in SERIES}
    instruments = collections.Counter()
    modules = collections.Counter()
    scan_counts = collections.Counter()
    injection_times = collections.Counter()
    run_times = collections.Counter()
    unit_regimes = collections.Counter()
    for r in rows:
        p = os.path.join(fsa_dir, r["filename"])
        buf = open(p, "rb").read()
        if len(buf) != r["size"] or hashlib.md5(buf).hexdigest() != r["md5"]:
            raise SystemExit(f"{r['filename']}: local file does not match pinned size/MD5")
        try:
            run = decode_run(buf)
        except AbifError as exc:
            raise SystemExit(f"{r['filename']}: {exc}")
        stem = r["filename"][:-4]
        if run["scan_count"] == 0:
            excluded.append({"filename": r["filename"], "reason": "zero-length run (no scans)"})
            continue
        key = hashlib.sha256(b"".join(run["channels"][n] for _s, n in SERIES)).hexdigest()
        if key in seen_hash:
            excluded.append({"filename": r["filename"], "reason": f"DATA1+DATA4 identical to {seen_hash[key]}"})
            continue
        seen_hash[key] = r["filename"]
        instruments[run["instrument_serial"]] += 1
        modules[run["run_module"]] += 1
        scan_counts[run["scan_count"]] += 1
        injection_times[run["injection_time_s"]] += 1
        run_times[run["run_time_s"]] += 1
        unit_regimes[(run["instrument_serial"], run["run_module"], run["injection_time_s"],
                      run["run_time_s"], run["scan_count"])] += 1
        for sid, n in SERIES:
            data = run["channels"][n]
            vals = array.array("h")
            vals.frombytes(data)
            if sys.byteorder != "little":
                vals.byteswap()
            vmin, vmax = min(vals), max(vals)
            rel = os.path.join("samples", DATASET_ID, sid, stem + ".bin")
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(data)
            st = stats[sid]
            st["samples"] += 1
            st["values"] += len(vals)
            st["bytes"] += len(data)
            st["min"] = vmin if st["min"] is None else min(st["min"], vmin)
            st["max"] = vmax if st["max"] is None else max(st["max"], vmax)
            sat = vals.count(32767)
            st["saturated_32767"] += sat
            if vmin == vmax:
                st["constant_samples"] += 1
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(data),
                "value_count": len(vals),
                "source_file": r["filename"],
                "source_datafile_id": r["datafile_id"],
                "source_md5": r["md5"],
                "source_field": f"ABIF DATA{n}",
                "instrument_serial": run["instrument_serial"],
                "run_module": run["run_module"],
                "scan_count": run["scan_count"],
                "injection_time_s": run["injection_time_s"],
                "run_time_s": run["run_time_s"],
                "min": vmin,
                "max": vmax,
                "saturated_32767_count": sat,
                "sha256": hashlib.sha256(data).hexdigest(),
            })
    index_rows.sort(key=lambda x: (x["series_id"], x["sample_path"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "source_files": len(rows),
        "kept_runs": len(seen_hash),
        "excluded": excluded,
        "instrument_serials": dict(sorted(instruments.items())),
        "run_modules": dict(sorted(modules.items())),
        "scan_count_histogram": {str(k): v for k, v in sorted(scan_counts.items())},
        "injection_time_histogram": {str(k): v for k, v in sorted(injection_times.items())},
        "run_time_histogram": {str(k): v for k, v in sorted(run_times.items())},
        "unit_module_injection_run_scans": [list(k) + [v] for k, v in sorted(unit_regimes.items())],
        "constant_run_params": REQUIRED_RUN_PARAMS,
        "series": stats,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))
    for sid, st in stats.items():
        if st["samples"] == 0 or st["min"] == st["max"]:
            raise SystemExit(f"series {sid} is empty or constant")
    print(f"build ok kept_runs={len(seen_hash)} excluded={len(excluded)} index_rows={len(index_rows)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    m = sub.add_parser("check-metadata")
    m.add_argument("json")
    m.add_argument("sources")
    c = sub.add_parser("check-downloads")
    c.add_argument("fsa_dir")
    c.add_argument("sources")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--sources", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-metadata":
        check_metadata(a.json, a.sources)
    elif a.cmd == "check-downloads":
        check_downloads(a.fsa_dir, a.sources)
    else:
        build(a.data_root, a.sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
