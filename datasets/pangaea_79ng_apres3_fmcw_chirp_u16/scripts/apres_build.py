#!/usr/bin/env python3
"""Build pangaea_79ng_apres3_fmcw_chirp_u16 samples from the fetched ZIP member ranges.

Usage: apres_build.py selftest
       apres_build.py build DATA_ROOT RECIPE_DIR

Every pinned member range is inflated (raw DEFLATE, CRC32 checked), split into
ApRES bursts ('*** Burst Header ***' ... '*** End Header ***' + body whose
length NSubBursts * nAttenuators * N_ADC_SAMPLES * 2 comes from the header),
and each burst whose header matches the pinned configuration is emitted as one
raw little-endian uint16 sample (the ADC codes copied unchanged, chirp-major).
Deviating, truncated or degenerate bursts are skipped and counted.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apres_zip  # noqa: E402

DATASET_ID = "pangaea_79ng_apres3_fmcw_chirp_u16"
SERIES_ID = "apres3_deramped_chirp_adc_u16"
START = b"*** Burst Header ***"
END = b"*** End Header ***\r\n"
# Pinned radar configuration (exact header strings). Housekeeping fields
# (Time stamp, Temp1, Temp2, BatteryVoltage, Latitude, ...) are metadata only.
PINNED = {
    "SW_Issue": "102.7",
    "NSubBursts": "20",
    "Average": "0",
    "N_ADC_SAMPLES": "40000",
    "nAttenuators": "1",
    "Attenuator1": "27,0,0,0",
    "AFGain": "-14,-4,-4,-4",
    "TxAnt": "1,0,0,0,0,0,0,0",
    "RxAnt": "1,0,0,0,0,0,0,0",
    "Triples": "100,20,240,240,10,340,340,20,400,0,0,0",
    "InterChirpDelay": "50",
    "SamplingFreqMode": "0",
    "Ramp": "1",
    "NoDwell": "1",
    "StartFreq": "200000000",
    "StopFreq": "400000000",
    "FreqStepUp": "5000",
    "FreqStepDn": "5000",
    "TStepUp": "2.50000e-05",
    "TStepDn": "2.50000e-05",
    "Reg00": '"00000008"',
    "Reg01": '"000C0820"',
    "Reg02": '"0D1F41C8"',
    "Reg0B": '"6666666633333333"',
    "Reg0C": '"000053E3000053E3"',
    "Reg0D": '"186A186A"',
    "Reg0E": '"08B5000000000000"',
}
N_CHIRPS = 20
N_ADC = 40000
MIN_DISTINCT = 1000
MIN_CHIRP_DISTINCT = 100
MAX_RAIL_FRACTION = 0.01


class LayoutError(Exception):
    pass


def parse_header(text: str) -> dict:
    kv = {}
    for line in text.split("\r\n"):
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    return kv


def split_bursts(raw: bytes):
    """Yield (burst_index, header_dict, body_bytes_or_None, status)."""
    pos = 0
    k = 0
    while True:
        # each burst starts with CRLF + '*** Burst Header ***'
        if raw[pos:pos + 2] != b"\r\n" or raw[pos + 2:pos + 2 + len(START)] != START:
            raise LayoutError(f"no burst header at offset {pos}")
        hstart = pos + 2 + len(START)
        hend = raw.find(END, hstart)
        if hend < 0:
            yield k, {}, None, "truncated_header"
            return
        hdr = parse_header(raw[hstart:hend].decode("latin-1"))
        try:
            n_bytes = int(hdr["NSubBursts"]) * int(hdr["nAttenuators"]) * int(hdr["N_ADC_SAMPLES"]) * 2
            average = int(hdr["Average"])
        except (KeyError, ValueError) as exc:
            raise LayoutError(f"burst {k}: header lacks body-size fields ({exc})")
        if average != 0:
            # averaged/stacked bursts have a different body layout; never emitted
            raise LayoutError(f"burst {k}: Average={average} body layout not handled")
        ds = hend + len(END)
        de = ds + n_bytes
        if de > len(raw):
            yield k, hdr, None, "truncated_body"
            return
        yield k, hdr, raw[ds:de], "ok"
        rest = raw[de:]
        if rest in (b"", b"\r\n"):
            return
        if not rest.startswith(b"\r\n" + START):
            raise LayoutError(f"burst {k}: {len(rest)} unexpected bytes after the body ({rest[:16]!r})")
        pos = de
        k += 1


def config_deviation(hdr: dict) -> str | None:
    for key, want in PINNED.items():
        if hdr.get(key) != want:
            return f"{key}={hdr.get(key)!r}"
    return None


def codes(body: bytes) -> array:
    a = array("H")
    a.frombytes(body)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def degeneracy(a: array) -> str | None:
    if len(set(a)) < MIN_DISTINCT:
        return "few_distinct_values"
    rail = a.count(0) + a.count(65535)
    if rail > MAX_RAIL_FRACTION * len(a):
        return "adc_rail_clipping"
    for c in range(N_CHIRPS):
        if len(set(a[c * N_ADC:(c + 1) * N_ADC])) < MIN_CHIRP_DISTINCT:
            return f"dead_chirp_{c}"
    return None


def build(data_root: Path, recipe_dir: Path) -> None:
    rows = apres_zip.read_tsv(recipe_dir / "members.tsv")
    rdir = data_root / "downloads" / DATASET_ID / "ranges"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index = []
    skipped: dict[str, list[str]] = {}
    bursts_per_member: dict[int, int] = {}
    for row in rows:
        stem = apres_zip.member_stem(row["member"])
        raw = apres_zip.inflate_member((rdir / f"{stem}.zipmember").read_bytes(), row)
        n = 0
        for k, hdr, body, status in split_bursts(raw):
            n += 1
            tag = f"{stem}#b{k}"
            if status != "ok":
                skipped.setdefault(status, []).append(tag)
                continue
            dev = config_deviation(hdr)
            if dev:
                skipped.setdefault("config:" + dev.split("=", 1)[0], []).append(f"{tag} {dev}")
                continue
            a = codes(body)
            deg = degeneracy(a)
            if deg:
                skipped.setdefault("degenerate:" + deg, []).append(tag)
                continue
            name = f"{stem}_b{k}.bin"
            (out_dir / name).write_bytes(body)  # source bytes are already little-endian uint16
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(body),
                "value_count": len(a),
                "shape": [N_CHIRPS, N_ADC],
                "source_member": row["member"],
                "burst_index": k,
                "time_stamp": hdr.get("Time stamp"),
                "attenuator1_db": hdr.get("Attenuator1"),
                "af_gain_db": hdr.get("AFGain"),
                "temp1": hdr.get("Temp1"),
                "temp2": hdr.get("Temp2"),
                "battery_voltage": hdr.get("BatteryVoltage"),
                "min": min(a),
                "max": max(a),
                "distinct_values": len(set(a)),
                "sha256": hashlib.sha256(body).hexdigest(),
            })
        bursts_per_member[n] = bursts_per_member.get(n, 0) + 1
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "members": len(rows),
        "bursts_per_member_histogram": {str(k): v for k, v in sorted(bursts_per_member.items())},
        "bursts_total": sum(k * v for k, v in bursts_per_member.items()),
        "samples": len(index),
        "values": sum(r["value_count"] for r in index),
        "bytes": sum(r["sample_size_bytes"] for r in index),
        "skipped_counts": {k: len(v) for k, v in sorted(skipped.items())},
        "skipped": skipped,
    }
    (flt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "skipped"}, sort_keys=True))
    if not index:
        raise SystemExit("FATAL: no burst passed validation")


def selftest() -> None:
    def burst(cfg: dict, n_sub: int, n_adc: int, seed: int, body_len: int | None = None) -> bytes:
        hdr = "\r\n".join(f"{k}={v}" for k, v in cfg.items())
        h = f"\r\n*** Burst Header ***\r\nTime stamp=2019-03-15 09:37:1{seed}\r\n{hdr}\r\n*** End Header ***\r\n".encode()
        vals = [(20000 + (i * 37 + seed) % 26000) for i in range(n_sub * n_adc)]
        body = struct.pack(f"<{len(vals)}H", *vals)
        return h + (body if body_len is None else body[:body_len])
    cfg = dict(PINNED, NSubBursts="2", N_ADC_SAMPLES="1500")
    two = burst(cfg, 2, 1500, 1) + burst(dict(cfg, Attenuator1="16,0,0,0"), 2, 1500, 2) + b"\r\n"
    out = list(split_bursts(two))
    assert [(k, s) for k, _h, _b, s in out] == [(0, "ok"), (1, "ok")], out
    assert config_deviation(out[0][1]) == "NSubBursts='2'"  # pinned 20 chirps
    assert out[1][1]["Attenuator1"] == "16,0,0,0"
    assert len(out[0][2]) == 2 * 1500 * 2 and codes(out[0][2])[0] == 20001
    trunc = burst(cfg, 2, 1500, 3, body_len=100)
    assert [s for *_x, s in split_bursts(trunc)] == ["truncated_body"]
    try:
        list(split_bursts(burst(cfg, 2, 1500, 4) + b"\r\nXX"))
    except LayoutError:
        pass
    else:
        raise AssertionError("trailing garbage not rejected")
    full = burst(PINNED, N_CHIRPS, N_ADC, 5) + b"\r\n"
    (_k, h, b, s), = list(split_bursts(full))
    assert s == "ok" and config_deviation(h) is None and degeneracy(codes(b)) is None and len(b) == 1600000
    flat = array("H", [33000] * (N_CHIRPS * N_ADC))
    assert degeneracy(flat) == "few_distinct_values"
    print("selftest=ok (synthetic bursts: multi-burst split, header-derived body length, truncation, config pin)")


if __name__ == "__main__":
    if sys.argv[1:2] == ["selftest"]:
        selftest()
    elif sys.argv[1:2] == ["build"] and len(sys.argv) == 4:
        build(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(__doc__)
