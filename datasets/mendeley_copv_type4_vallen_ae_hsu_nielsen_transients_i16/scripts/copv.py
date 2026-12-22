#!/usr/bin/env python3
"""Mendeley ndwr9vb53p v2 (COPV type-IV Hsu-Nielsen AE): download validation and build.

Pure standard library. Subcommands:

  validate-download  check the API JSON (identity + CC BY 4.0), the zip
                     central directory/EOCD and the 51.3 MB member span
                     against members.tsv (local headers, CRC32, sizes,
                     SHA-256 of the inflated .tradb, SQLite magic).
                     Exit 3 = span corrupt (caller deletes it), 2 = other.
  build              inflate the 40 .tradb members, read tr_data, decode each
                     DataFormat-2 FLAC BLOB and write one int16 LE sample per
                     AE hit (TRAI) plus samples.jsonl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import struct
import sys
import zlib
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flacfull  # noqa: E402

DATASET_ID = "mendeley_copv_type4_vallen_ae_hsu_nielsen_transients_i16"
SERIES_ID = "ae_hit_voltage_adc_i16"
ZIP_SIZE = 325735581
CD_OFFSET = 325697830
CD_ENTRIES = 285
SPAN_FIRST = 109693621
SPAN_LAST = 160972159  # inclusive
SPAN_NAME = "ndwr9vb53p-2_bytes_109693621-160972159.bin"
CD_NAME = "ndwr9vb53p-2_central_directory.bin"
API_NAME = "dataset_ndwr9vb53p_v2.json"
MEMBERS_TSV = HERE.parent / "members.tsv"

# acquisition constants that every tr_data row must carry (fatal otherwise)
EXPECT_DATAFORMAT = 2
EXPECT_SAMPLES = 4096
EXPECT_RATE = 2_000_000
EXPECT_PRETRIGGER = 500
EXPECT_THR = 11
EXPECT_STATUS = 32768
EXPECT_CHANNELS = {2, 4, 5, 6}
EXPECT_TR_MV = 0.003044528653845191
EXPECT_ADC_UV = 3.044528653845191
TIMEBASE = 10_000_000


class Bad(Exception):
    pass


def load_members() -> list[dict]:
    lines = MEMBERS_TSV.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    out = []
    for ln in lines[1:]:
        r = dict(zip(head, ln.split("\t")))
        for k in ("local_header_offset", "compressed_size", "uncompressed_size", "tr_rows"):
            r[k] = int(r[k])
        r["crc32"] = int(r["crc32"], 16)
        out.append(r)
    if len(out) != 40 or len({r["area"] for r in out}) != 40:
        raise Bad("members.tsv must list 40 distinct areas")
    return out


def parse_central_directory(cd: bytes) -> dict:
    if len(cd) != ZIP_SIZE - CD_OFFSET:
        raise Bad(f"central directory blob is {len(cd)} bytes, expected {ZIP_SIZE - CD_OFFSET}")
    e = cd.rfind(b"PK\x05\x06")
    if e < 0:
        raise Bad("EOCD missing")
    _, _, _, n_disk, n_tot, cd_size, cd_off, _ = struct.unpack_from("<IHHHHIIH", cd, e)
    if n_tot != CD_ENTRIES or n_disk != CD_ENTRIES or cd_off != CD_OFFSET or cd_off + cd_size != ZIP_SIZE - (len(cd) - e):
        raise Bad(f"EOCD mismatch entries={n_tot} cd_off={cd_off} cd_size={cd_size}")
    p = 0
    entries = {}
    while p < cd_size:
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        if f[0] != 0x02014B50:
            raise Bad(f"bad central header at {p}")
        name = cd[p + 46:p + 46 + f[10]].decode("utf-8")
        entries[name] = {"method": f[4], "crc32": f[7], "csize": f[8], "usize": f[9], "offset": f[16]}
        p += 46 + f[10] + f[11] + f[12]
    if len(entries) != CD_ENTRIES:
        raise Bad("central directory entry count mismatch")
    return entries


def inflate_member(span: bytes, m: dict) -> bytes:
    off = m["local_header_offset"] - SPAN_FIRST
    if off < 0 or off + 30 > len(span):
        raise Bad(f"{m['area']}: local header outside span")
    sig, _, flags, method, _, _, _, _, _, nlen, elen = struct.unpack_from("<IHHHHHIIIHH", span, off)
    if sig != 0x04034B50 or method != 8:
        raise Bad(f"{m['area']}: bad local header sig={sig:#x} method={method}")
    name = span[off + 30:off + 30 + nlen].decode("utf-8")
    if name != m["member_name"]:
        raise Bad(f"{m['area']}: local header name {name!r}")
    start = off + 30 + nlen + elen
    comp = span[start:start + m["compressed_size"]]
    if len(comp) != m["compressed_size"]:
        raise Bad(f"{m['area']}: member truncated")
    z = zlib.decompressobj(-15)
    raw = z.decompress(comp) + z.flush()
    if not z.eof:
        raise Bad(f"{m['area']}: deflate stream incomplete")
    if len(raw) != m["uncompressed_size"] or zlib.crc32(raw) != m["crc32"]:
        raise Bad(f"{m['area']}: size/CRC32 mismatch")
    if hashlib.sha256(raw).hexdigest() != m["sha256"]:
        raise Bad(f"{m['area']}: SHA-256 mismatch")
    if raw[:16] != b"SQLite format 3\x00":
        raise Bad(f"{m['area']}: not an SQLite 3 database")
    return raw


def cmd_validate(a) -> int:
    dl = Path(a.download_dir)
    try:
        api = json.loads((dl / API_NAME).read_text(encoding="utf-8"))
        if api.get("id") != "ndwr9vb53p" or api.get("version") != 2:
            raise Bad("API JSON is not ndwr9vb53p v2")
        lic = api.get("data_licence") or {}
        if lic.get("short_name") != "CC BY 4.0":
            raise Bad(f"licence changed: {lic.get('short_name')!r}")
        if (api.get("doi") or {}).get("id") != "10.17632/ndwr9vb53p.2":
            raise Bad("DOI mismatch")
        print(f"api ok: {api.get('name')!r} licence={lic.get('short_name')}")
        entries = parse_central_directory((dl / CD_NAME).read_bytes())
        members = load_members()
        for m in members:
            e = entries.get(m["member_name"])
            if not e or (e["method"], e["crc32"], e["csize"], e["usize"], e["offset"]) != (
                    8, m["crc32"], m["compressed_size"], m["uncompressed_size"], m["local_header_offset"]):
                raise Bad(f"{m['area']}: central directory entry differs from members.tsv")
        print(f"central directory ok: {len(entries)} entries, 40 pinned .tradb members match")
    except (Bad, OSError, ValueError, KeyError) as exc:
        print(f"validation error: {exc}")
        return 2
    try:
        span = (dl / SPAN_NAME).read_bytes()
        if len(span) != SPAN_LAST - SPAN_FIRST + 1:
            raise Bad(f"span is {len(span)} bytes")
        if hashlib.sha256(span).hexdigest() != a.span_sha256:
            raise Bad("span SHA-256 mismatch")
        for m in members:
            inflate_member(span, m)
        print(f"span ok: {len(span)} bytes, 40 members inflate with matching CRC32/SHA-256/SQLite magic")
    except (Bad, OSError, zlib.error) as exc:
        print(f"span validation error: {exc}")
        return 3
    return 0


def read_area(db_path: Path, m: dict):
    """Return (rows, params) for one .tradb after checking every acquisition constant."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
    try:
        gi = dict(con.execute("select Key, Value from tr_globalinfo"))
        if gi.get("BytesPerSample") != "2" or gi.get("TimeBase") != str(TIMEBASE):
            raise Bad(f"{m['area']}: tr_globalinfo {gi}")
        params = {}
        for pid, _setup, chan, adc_uv, tr_mv in con.execute('select ID, SetupID, Chan, "ADC_µV", TR_mV from tr_params'):
            if tr_mv != EXPECT_TR_MV or adc_uv != EXPECT_ADC_UV:
                raise Bad(f"{m['area']}: tr_params row {pid} TR_mV={tr_mv} ADC_uV={adc_uv}")
            params[pid] = chan
        rows = con.execute(
            "select SetID, Time, TRAI, Status, ParamID, Chan, Pretrigger, Thr, SampleRate, Samples, DataFormat, Data"
            " from tr_data order by SetID").fetchall()
    finally:
        con.close()
    if len(rows) != m["tr_rows"] or int(gi.get("ValidSets", -1)) != len(rows):
        raise Bad(f"{m['area']}: {len(rows)} tr_data rows, expected {m['tr_rows']} (ValidSets={gi.get('ValidSets')})")
    prev_trai = 0
    for r in rows:
        set_id, _t, trai, status, pid, chan, pre, thr, rate, ns, fmt, data = r
        if fmt != EXPECT_DATAFORMAT or ns != EXPECT_SAMPLES or rate != EXPECT_RATE:
            raise Bad(f"{m['area']} SetID {set_id}: DataFormat={fmt} Samples={ns} SampleRate={rate}")
        if pre != EXPECT_PRETRIGGER or thr != EXPECT_THR or status != EXPECT_STATUS:
            raise Bad(f"{m['area']} SetID {set_id}: Pretrigger={pre} Thr={thr} Status={status}")
        if chan not in EXPECT_CHANNELS or params.get(pid) != chan:
            raise Bad(f"{m['area']} SetID {set_id}: Chan={chan} ParamID={pid}")
        if trai <= prev_trai or not isinstance(data, bytes):
            raise Bad(f"{m['area']} SetID {set_id}: TRAI order or BLOB type")
        prev_trai = trai
    return rows


def decode_hit(data: bytes, label: str) -> array:
    try:
        info, _c, _o, st, pcm = flacfull.decode(data, want_pcm_md5=True, want_pcm=True)
    except (flacfull.DecodeError, IndexError, UnicodeDecodeError) as exc:
        raise Bad(f"{label}: FLAC decode failed: {exc}")
    if info["channels"] != 1 or info["bits_per_sample"] != 16 or info["total_samples"] != EXPECT_SAMPLES:
        raise Bad(f"{label}: STREAMINFO {info}")
    if len(pcm) != EXPECT_SAMPLES:
        raise Bad(f"{label}: decoded {len(pcm)} samples")
    return pcm


def cmd_build(a) -> int:
    dl = Path(a.download_dir)
    ext = Path(a.extracted_dir) / "tradb"
    samples_root = Path(a.samples_dir)
    series_dir = samples_root / SERIES_ID
    index_path = Path(a.index)
    stats_path = Path(a.stats)
    data_root = Path(a.data_root)
    members = sorted(load_members(), key=lambda m: m["area"])
    span = (dl / SPAN_NAME).read_bytes()
    if len(span) != SPAN_LAST - SPAN_FIRST + 1:
        raise Bad("span size mismatch; rerun download.sh")
    ext.mkdir(parents=True, exist_ok=True)
    for m in members:
        p = ext / f"{m['area']}.tradb"
        raw = inflate_member(span, m)
        if not p.exists() or p.stat().st_size != len(raw) or hashlib.sha256(p.read_bytes()).hexdigest() != m["sha256"]:
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, p)
    del span
    if series_dir.exists():
        for sub in sorted(series_dir.iterdir()):
            if sub.is_dir():
                for f in sub.iterdir():
                    f.unlink()
                sub.rmdir()
            else:
                sub.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    total_samples = total_bytes = 0
    gmin, gmax = 32767, -32768
    clipped_hits = 0
    per_area = {}
    chan_counts: dict[int, int] = {}
    with tmp_index.open("w", encoding="utf-8") as idx:
        for m in members:
            area = m["area"]
            rows = read_area(ext / f"{area}.tradb", m)
            adir = series_dir / area
            adir.mkdir(parents=True, exist_ok=True)
            amin, amax = 32767, -32768
            for set_id, t, trai, _st, _pid, chan, pre, thr, rate, ns, _fmt, data in rows:
                label = f"{area} TRAI {trai}"
                pcm = decode_hit(data, label)
                vmin, vmax = min(pcm), max(pcm)
                if vmin == vmax:
                    raise Bad(f"{label}: constant hit")
                nclip = pcm.count(32767) + pcm.count(-32768)
                if nclip:
                    clipped_hits += 1
                if sys.byteorder != "little":
                    pcm.byteswap()
                blob = pcm.tobytes()
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{area}/{area}_trai{trai:05d}.bin"
                (data_root / rel).write_bytes(blob)
                row = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                    "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": ns,
                    "min": vmin, "max": vmax, "sha256": hashlib.sha256(blob).hexdigest(),
                    "area": area, "set_id": set_id, "trai": trai, "chan": chan,
                    "time_s": t / TIMEBASE, "pretrigger_samples": pre, "thr_adc_codes": thr,
                    "sample_rate_hz": rate, "tr_mv_per_code": EXPECT_TR_MV, "rail_values": nclip,
                }
                idx.write(json.dumps(row, sort_keys=True) + "\n")
                total_samples += 1
                total_bytes += len(blob)
                amin, amax = min(amin, vmin), max(amax, vmax)
                chan_counts[chan] = chan_counts.get(chan, 0) + 1
            per_area[area] = {"hits": len(rows), "min": amin, "max": amax}
            gmin, gmax = min(gmin, amin), max(gmax, amax)
            print(f"{area}: {len(rows)} hits, range {amin}..{amax}", flush=True)
    os.replace(tmp_index, index_path)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "areas": len(per_area),
        "sample_count": total_samples, "total_size_bytes": total_bytes,
        "value_count": total_bytes // 2, "min": gmin, "max": gmax,
        "hits_touching_adc_rail": clipped_hits, "chan_counts": {str(k): v for k, v in sorted(chan_counts.items())},
        "per_area": per_area,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_area"}, sort_keys=True))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-download")
    v.add_argument("--download-dir", required=True)
    v.add_argument("--span-sha256", required=True)
    b = sub.add_parser("build")
    for k in ("--data-root", "--download-dir", "--extracted-dir", "--samples-dir", "--index", "--stats"):
        b.add_argument(k, required=True)
    a = ap.parse_args()
    try:
        return cmd_validate(a) if a.cmd == "validate-download" else cmd_build(a)
    except Bad as exc:
        print(f"FATAL: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
