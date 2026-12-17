#!/usr/bin/env python3
"""IBL Brain-Wide Map Neuropixels 1.0 AP-band mtscomp chunk decoder (pure stdlib).

Subcommands:
  selftest                    synthetic mtscomp round-trip and gate checks
  validate-download --index i validate one downloaded insertion (download.sh)
  build                       decode every pinned chunk to int16 samples + index
  verify                      independent re-derivation and byte comparison

mtscomp format facts used here (mtscomp 1.0, as written in the .ch JSON):
  * the .cbin is a concatenation of independent zlib streams, one per chunk;
    chunk k occupies bytes [chunk_offsets[k], chunk_offsets[k+1]) and holds
    time samples [chunk_bounds[k], chunk_bounds[k+1]);
  * with chunk_order "F" the decompressed int16 buffer is channel-major:
    n_channels contiguous blocks of n_samples values each;
  * with do_time_diff true each block stores x[0], x[1]-x[0], x[2]-x[1], ...
    (numpy diff along time with the first sample kept absolute), so a running
    sum per channel reconstructs the SpikeGLX int16 samples exactly.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import random
import struct
import sys
import zlib
from array import array

DATASET_ID = "ibl_bwm_npx1_ap_raw_chunk_i16"
SERIES_ID = "ibl_npx1_ap_band_voltage_i16"
N_SAVED = 385
N_NEURAL = 384
CHUNK_SAMPLES = 30000
ADC_MIN, ADC_MAX = -512, 511
MAX_CONSTANT_CHANNELS = 38  # reject a chunk if more than 10% of sites are flat
SOURCE_COLUMNS = (
    "lab", "subject", "date", "number", "probe",
    "cbin_key", "cbin_size", "ch_key", "ch_size", "ch_sha256",
    "meta_key", "meta_size", "meta_sha256", "sha1_compressed",
    "n_chunks", "chunk_index", "byte_start", "byte_end",
    "sample_start", "sample_end", "probe_pn", "probe_sn",
)
INT_COLUMNS = {"cbin_size", "ch_size", "meta_size", "n_chunks", "chunk_index",
               "byte_start", "byte_end", "sample_start", "sample_end"}


class GateError(Exception):
    pass


# --------------------------------------------------------------------------
# gates on the small sidecar files

def parse_meta(meta_bytes: bytes) -> dict:
    out = {}
    for line in meta_bytes.decode("utf-8", "strict").splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def check_meta(meta_bytes: bytes) -> dict:
    m = parse_meta(meta_bytes)

    def need(key, expected):
        if m.get(key) != expected:
            raise GateError(f"meta {key}={m.get(key)!r} expected {expected!r}")

    need("typeThis", "imec")
    need("imDatPrb_type", "0")
    need("nSavedChans", str(N_SAVED))
    need("snsApLfSy", "384,0,1")
    try:
        rate = float(m.get("imSampRate", "nan"))
        rmax = float(m.get("imAiRangeMax", "nan"))
    except ValueError as exc:
        raise GateError(f"meta numeric parse: {exc}") from exc
    if abs(rate - 30000.0) > 1.0:
        raise GateError(f"meta imSampRate={rate}")
    if abs(rmax - 0.6) > 1e-9:
        raise GateError(f"meta imAiRangeMax={rmax}")
    imro = m.get("~imroTbl", "")
    if not imro.startswith("(") or not imro.endswith(")"):
        raise GateError("meta imroTbl missing")
    groups = imro[1:-1].split(")(")
    head = groups[0].split(",")
    if len(head) != 2 or head[0].strip() != "0" or head[1].strip() != str(N_NEURAL):
        raise GateError(f"meta imroTbl header {groups[0]!r}")
    rows = groups[1:]
    if len(rows) != N_NEURAL:
        raise GateError(f"meta imroTbl rows={len(rows)}")
    for i, r in enumerate(rows):
        f = r.split()
        if len(f) != 6 or f[0] != str(i) or f[3] != "500":
            raise GateError(f"meta imroTbl row {i} {r!r} is not AP gain 500")
    if "imDatPrb_pn" not in m or "imDatPrb_sn" not in m or "fileSizeBytes" not in m:
        raise GateError("meta lacks probe part/serial number or fileSizeBytes")
    return m


def check_ch(ch: dict, cbin_size: int, meta: dict) -> dict:
    expect = {"algorithm": "zlib", "dtype": "int16", "n_channels": N_SAVED,
              "do_time_diff": True, "do_spatial_diff": False, "chunk_order": "F",
              "version": "1.0"}
    for k, v in expect.items():
        if ch.get(k) != v:
            raise GateError(f"ch {k}={ch.get(k)!r} expected {v!r}")
    # IBL stores the calibrated rate (e.g. 30000.39 Hz); the nominal rate is 30 kHz.
    if abs(float(ch.get("sample_rate", 0)) - 30000.0) > 1.0:
        raise GateError(f"ch sample_rate={ch.get('sample_rate')!r}")
    bounds, offsets = ch["chunk_bounds"], ch["chunk_offsets"]
    if len(bounds) != len(offsets) or len(bounds) < 4:
        raise GateError("ch chunk table lengths")
    if bounds[0] != 0 or offsets[0] != 0:
        raise GateError("ch chunk tables must start at 0")
    if any(b2 <= b1 for b1, b2 in zip(bounds, bounds[1:])) or \
            any(o2 <= o1 for o1, o2 in zip(offsets, offsets[1:])):
        raise GateError("ch chunk tables not strictly increasing")
    if offsets[-1] != cbin_size:
        raise GateError(f"ch last offset {offsets[-1]} != cbin size {cbin_size}")
    if bounds[-1] * N_SAVED * 2 != int(meta["fileSizeBytes"]):
        raise GateError("ch sample count does not match meta fileSizeBytes")
    n_chunks = len(bounds) - 1
    k = n_chunks // 2
    if k >= n_chunks - 1:
        raise GateError("middle chunk would be the last chunk")
    if bounds[k + 1] - bounds[k] != CHUNK_SAMPLES:
        raise GateError(f"chunk {k} spans {bounds[k + 1] - bounds[k]} samples")
    # Older mtscomp writers omit the whole-file SHA-1; it is recorded when present.
    sha1 = ch.get("sha1_compressed") or "-"
    if sha1 != "-" and (not isinstance(sha1, str) or len(sha1) != 40):
        raise GateError("ch sha1_compressed malformed")
    return {"n_chunks": n_chunks, "chunk_index": k,
            "byte_start": offsets[k], "byte_end": offsets[k + 1],
            "sample_start": bounds[k], "sample_end": bounds[k + 1],
            "sha1_compressed": sha1}


# --------------------------------------------------------------------------
# chunk decoding (build path)

def decode_chunk(comp: bytes, n_samples: int) -> list:
    """Return 384 array('h') channel vectors of exact SpikeGLX samples."""
    raw = zlib.decompress(comp)
    if len(raw) != N_SAVED * n_samples * 2:
        raise GateError(f"decompressed {len(raw)} bytes, expected {N_SAVED * n_samples * 2}")
    diffs = array("h")
    diffs.frombytes(raw)
    if sys.byteorder != "little":
        diffs.byteswap()
    channels = []
    for c in range(N_NEURAL):
        vals = list(itertools.accumulate(diffs[c * n_samples:(c + 1) * n_samples]))
        lo, hi = min(vals), max(vals)
        if lo < ADC_MIN or hi > ADC_MAX:
            raise GateError(f"channel {c} range [{lo},{hi}] outside 10-bit ADC lattice")
        channels.append(array("h", vals))
    return channels


def channels_to_le_bytes(channels: list) -> bytes:
    out = array("h")
    for ch in channels:
        out.extend(ch)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def chunk_stats(channels: list) -> dict:
    lo = min(min(c) for c in channels)
    hi = max(max(c) for c in channels)
    flat = sum(1 for c in channels if min(c) == max(c))
    return {"min": lo, "max": hi, "constant_channels": flat}


# --------------------------------------------------------------------------
# sources / paths

def read_sources(path: str) -> list:
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if tuple(header) != SOURCE_COLUMNS:
            raise SystemExit(f"unexpected sources.tsv header {header}")
        for line in f:
            if not line.strip():
                continue
            vals = line.rstrip("\n").split("\t")
            r = dict(zip(header, vals))
            for k in INT_COLUMNS:
                r[k] = int(r[k])
            rows.append(r)
    return rows


def stem(r: dict) -> str:
    return f"{r['lab']}__{r['subject']}__{r['date']}__{r['number']}__{r['probe']}"


def local_files(download_dir: str, r: dict) -> dict:
    d = os.path.join(download_dir, stem(r))
    return {"dir": d, "ch": os.path.join(d, "ap.ch"), "meta": os.path.join(d, "ap.meta"),
            "chunk": os.path.join(d, f"ap.chunk{r['chunk_index']:05d}.zlib")}


def sample_name(r: dict) -> str:
    return f"{stem(r)}_chunk{r['chunk_index']:05d}.bin"


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def check_local_sidecars(files: dict, r: dict) -> tuple:
    for kind in ("ch", "meta"):
        p = files[kind]
        if os.path.getsize(p) != r[f"{kind}_size"]:
            raise GateError(f"{kind} size mismatch for {stem(r)}")
        if sha256_file(p) != r[f"{kind}_sha256"]:
            raise GateError(f"{kind} sha256 mismatch for {stem(r)}")
    meta = check_meta(open(files["meta"], "rb").read())
    plan = check_ch(json.load(open(files["ch"])), r["cbin_size"], meta)
    for k in ("n_chunks", "chunk_index", "byte_start", "byte_end", "sample_start",
              "sample_end", "sha1_compressed"):
        if plan[k] != r[k]:
            raise GateError(f"{k} {plan[k]} != pinned {r[k]} for {stem(r)}")
    if meta["imDatPrb_pn"] != r["probe_pn"] or meta["imDatPrb_sn"] != r["probe_sn"]:
        raise GateError(f"probe identity mismatch for {stem(r)}")
    return meta, plan


# --------------------------------------------------------------------------
# subcommands

def cmd_validate_download(args) -> int:
    rows = read_sources(args.sources)
    r = rows[args.index]
    files = local_files(args.download_dir, r)
    check_local_sidecars(files, r)
    size = os.path.getsize(files["chunk"])
    if size != r["byte_end"] - r["byte_start"]:
        raise GateError(f"chunk size {size} != {r['byte_end'] - r['byte_start']}")
    comp = open(files["chunk"], "rb").read()
    channels = decode_chunk(comp, r["sample_end"] - r["sample_start"])
    st = chunk_stats(channels)
    if st["constant_channels"] > MAX_CONSTANT_CHANNELS or st["min"] == st["max"]:
        raise GateError(f"degenerate chunk {st}")
    print(f"valid {stem(r)} chunk={r['chunk_index']} comp_bytes={size} "
          f"sha256={hashlib.sha256(comp).hexdigest()} range=[{st['min']},{st['max']}] "
          f"flat_channels={st['constant_channels']}")
    return 0


def cmd_build(args) -> int:
    rows = read_sources(args.sources)
    root = os.path.join(args.repo_root, args.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    expected = {sample_name(r) for r in rows}
    for name in os.listdir(out_dir):
        if name not in expected:
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    total = 0
    for r in rows:
        files = local_files(dl, r)
        check_local_sidecars(files, r)
        comp = open(files["chunk"], "rb").read()
        if len(comp) != r["byte_end"] - r["byte_start"]:
            raise SystemExit(f"chunk size mismatch for {stem(r)}")
        n = r["sample_end"] - r["sample_start"]
        channels = decode_chunk(comp, n)
        st = chunk_stats(channels)
        if st["constant_channels"] > MAX_CONSTANT_CHANNELS or st["min"] == st["max"]:
            raise SystemExit(f"degenerate chunk {stem(r)} {st}")
        data = channels_to_le_bytes(channels)
        name = sample_name(r)
        path = os.path.join(out_dir, name)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        total += len(data)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, root),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data),
            "value_count": len(data) // 2,
            "shape": [N_NEURAL, n], "axes": ["channel", "time_sample"], "order": "channel_major",
            "min": st["min"], "max": st["max"], "constant_channels": st["constant_channels"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "lab": r["lab"], "subject": r["subject"], "session_date": r["date"],
            "session_number": r["number"], "probe": r["probe"],
            "probe_pn": r["probe_pn"], "probe_sn": r["probe_sn"],
            "source_cbin_key": r["cbin_key"], "chunk_index": r["chunk_index"],
            "n_chunks": r["n_chunks"], "sample_start": r["sample_start"],
            "sample_end": r["sample_end"],
            "chunk_compressed_sha256": hashlib.sha256(comp).hexdigest(),
        })
        print(f"sample {name} bytes={len(data)} range=[{st['min']},{st['max']}] "
              f"flat_channels={st['constant_channels']}", flush=True)
    idx_path = os.path.join(idx_dir, "samples.jsonl")
    with open(idx_path + ".tmp", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx_path + ".tmp", idx_path)
    print(f"built samples={len(index_rows)} total_bytes={total}")
    return 0


def cmd_verify(args) -> int:
    """Independent check: re-inflate with a streaming decompressor, unpack with
    struct, and confirm that the per-channel first differences of every stored
    sample reproduce the source diff stream (the inverse of the build path)."""
    rows = read_sources(args.sources)
    root = os.path.join(args.repo_root, args.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path) if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index rows {len(index)} != sources {len(rows)}")
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(sample_name(r) for r in rows):
        raise SystemExit("sample directory does not match sources.tsv")
    total = 0
    labs = set()
    digests = set()
    for r, row in zip(rows, index):
        name = sample_name(r)
        path = os.path.join(out_dir, name)
        n = r["sample_end"] - r["sample_start"]
        want = N_NEURAL * n * 2
        size = os.path.getsize(path)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, root), "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": want, "value_count": want // 2,
            "chunk_index": r["chunk_index"], "source_cbin_key": r["cbin_key"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                raise SystemExit(f"index {name}: {k}={row.get(k)!r} expected {v!r}")
        if size != want:
            raise SystemExit(f"{name}: size {size} != {want}")
        files = local_files(dl, r)
        check_local_sidecars(files, r)
        d = zlib.decompressobj()
        raw = bytearray()
        with open(files["chunk"], "rb") as f:
            for blk in iter(lambda: f.read(1 << 18), b""):
                raw += d.decompress(blk)
        raw += d.flush()
        if not d.eof or d.unused_data or len(raw) != N_SAVED * n * 2:
            raise SystemExit(f"{name}: zlib stream not exactly one chunk")
        stored = open(path, "rb").read()
        if hashlib.sha256(stored).hexdigest() != row["sha256"]:
            raise SystemExit(f"{name}: sha256 differs from index")
        lo, hi, flat = 32767, -32768, 0
        for c in range(N_NEURAL):
            src = struct.unpack_from(f"<{n}h", raw, c * n * 2)
            x = struct.unpack_from(f"<{n}h", stored, c * n * 2)
            prev = 0
            for t in range(n):
                if x[t] - prev != src[t]:
                    raise SystemExit(f"{name}: channel {c} sample {t} does not match source diff")
                prev = x[t]
            clo, chi = min(x), max(x)
            lo, hi = min(lo, clo), max(hi, chi)
            flat += clo == chi
        if lo < ADC_MIN or hi > ADC_MAX:
            raise SystemExit(f"{name}: range [{lo},{hi}] outside 10-bit lattice")
        if lo == hi or flat > MAX_CONSTANT_CHANNELS:
            raise SystemExit(f"{name}: degenerate (range [{lo},{hi}], flat channels {flat})")
        if (row["min"], row["max"], row["constant_channels"]) != (lo, hi, flat):
            raise SystemExit(f"{name}: index stats mismatch")
        if len(set(stored[: 1 << 16])) < 16:
            raise SystemExit(f"{name}: suspiciously low byte diversity")
        digests.add(row["sha256"])
        labs.add(r["lab"])
        total += size
        print(f"ok {name} range=[{lo},{hi}] flat_channels={flat}", flush=True)
    if len(digests) != len(rows):
        raise SystemExit("duplicate sample payloads")
    if len({(r['lab'], r['subject']) for r in rows}) != len(rows):
        raise SystemExit("more than one insertion per subject")
    print(f"verified samples={len(rows)} labs={len(labs)} total_bytes={total}")
    if args.expect_samples is not None and len(rows) != args.expect_samples:
        raise SystemExit(f"expected {args.expect_samples} samples")
    if args.expect_bytes is not None and total != args.expect_bytes:
        raise SystemExit(f"expected {args.expect_bytes} bytes")
    return 0


def _synthetic_meta(gain="500", prb_type="0") -> bytes:
    rows = "".join(f"({i} 0 0 {gain if i != 7 else '500'} 250 1)" for i in range(N_NEURAL))
    return ("typeThis=imec\nimDatPrb_type=%s\nnSavedChans=385\nsnsApLfSy=384,0,1\n"
            "imSampRate=30000\nimAiRangeMax=0.6\nimDatPrb_pn=PRB_1_4_0480_1\n"
            "imDatPrb_sn=1\nfileSizeBytes=%d\n~imroTbl=(0,384)%s\n"
            % (prb_type, 5 * CHUNK_SAMPLES * N_SAVED * 2, rows)).encode()


def cmd_selftest(args) -> int:
    rng = random.Random(1234)
    n = 3000
    truth = [[rng.randint(ADC_MIN, ADC_MAX) if rng.random() < 0.05 else 0 for _ in range(n)]
             for _ in range(N_SAVED)]
    for c in range(N_SAVED):  # smooth random walk inside the lattice
        v = 0
        for t in range(n):
            v = max(ADC_MIN, min(ADC_MAX, v + rng.randint(-40, 40)))
            truth[c][t] = v
    truth[0][0], truth[1][5] = ADC_MIN, ADC_MAX
    # mtscomp: diff along time with first sample absolute, F order = channel-major
    enc = array("h")
    for c in range(N_SAVED):
        prev = 0
        for t in range(n):
            enc.append(truth[c][t] - prev)
            prev = truth[c][t]
    bad = array("h", enc)
    bad[0] = 600  # channel 0 first (absolute) sample outside the 10-bit lattice
    if sys.byteorder != "little":
        enc.byteswap()
        bad.byteswap()
    comp = zlib.compress(enc.tobytes())
    chans = decode_chunk(comp, n)
    assert len(chans) == N_NEURAL
    assert all(list(chans[c]) == truth[c] for c in range(N_NEURAL)), "decode mismatch"
    le = channels_to_le_bytes(chans)
    assert struct.unpack_from("<3h", le, 0) == tuple(truth[0][:3])
    assert struct.unpack_from("<h", le, (5 * n + 7) * 2)[0] == truth[5][7]
    # out-of-lattice must be rejected
    try:
        decode_chunk(zlib.compress(bad.tobytes()), n)
        raise AssertionError("out-of-range chunk accepted")
    except GateError:
        pass
    try:
        decode_chunk(comp[:-10] + zlib.compress(b"x")[:10], n)
        raise AssertionError("corrupt chunk accepted")
    except (GateError, zlib.error):
        pass
    # meta / ch gates
    meta = check_meta(_synthetic_meta())
    for bad_meta in (_synthetic_meta(prb_type="24"), _synthetic_meta(gain="250")):
        try:
            check_meta(bad_meta)
            raise AssertionError("bad meta accepted")
        except GateError:
            pass
    bounds = [i * CHUNK_SAMPLES for i in range(6)]
    offsets = [i * 1000 for i in range(6)]
    ch = {"algorithm": "zlib", "dtype": "int16", "n_channels": 385, "do_time_diff": True,
          "do_spatial_diff": False, "chunk_order": "F", "version": "1.0",
          "sample_rate": 30000.0, "chunk_bounds": bounds, "chunk_offsets": offsets,
          "sha1_compressed": "0" * 40}
    plan = check_ch(ch, 5000, meta)
    assert plan["chunk_index"] == 2 and plan["byte_start"] == 2000 and plan["byte_end"] == 3000
    try:
        check_ch(dict(ch, chunk_order="C"), 5000, meta)
        raise AssertionError("C order accepted")
    except GateError:
        pass
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("validate-download", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        if name == "validate-download":
            p.add_argument("--download-dir", required=True)
            p.add_argument("--index", type=int, required=True)
        else:
            p.add_argument("--repo-root", required=True)
            p.add_argument("--data-dir", required=True)
        if name == "verify":
            p.add_argument("--expect-samples", type=int)
            p.add_argument("--expect-bytes", type=int)
    args = ap.parse_args()
    try:
        return {"selftest": cmd_selftest, "validate-download": cmd_validate_download,
                "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except GateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
