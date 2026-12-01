"""Shared constants and helpers for darpa_ih_bbswir_ingaas_frames_u16.

Pure standard library. Used by download.sh (header/payload validation) and
build.sh. verify.sh deliberately re-implements its checks without this file.
"""
from __future__ import annotations

import array
import collections
import re
import sys
from pathlib import Path

DATASET_ID = "darpa_ih_bbswir_ingaas_frames_u16"
SERIES_ID = "bbswir_dn_u16"
NATURAL_RECORD_KIND = "bbswir_camera_frame"
BUCKET_URL = "https://ihdataset-01.s3.us-east-2.amazonaws.com/"
CAMPAIGN_PREFIX = "IHTest_202104_DistStA/"
WIDTH = 1280          # ENVI samples
HEIGHT = 1024         # ENVI lines
NPIX = WIDTH * HEIGHT
FRAME_BYTES = 2 * NPIX  # 2,621,440
FULL_SCALE = 4095     # 12-bit ADC full scale observed on every collect

# Degenerate / regime filters (build skips and lists; verify re-derives).
MAX_SATURATED_FRACTION = 0.02   # pixels == 4095
MAX_ZERO_FRACTION = 0.01        # pixels == 0
MAX_MODE_FRACTION = 0.20
MIN_P1_P99_SPAN = 20
MIN_DENSE_OCCUPANCY = 0.90      # distinct codes / (p95 - p5 + 1)
MIN_FRAMES_TOTAL = 120

HDR_REQUIRED = {
    "samples": str(WIDTH),
    "lines": str(HEIGHT),
    "header offset": "0",
    "data type": "12",
    "interleave": "bsq",
    "byte order": "0",
}

KEY_RE = re.compile(
    r"^IHTest_202104_DistStA/Path(\d+)_DistStA/(?:[^/]+/)?"
    r"IHTest_202104_Path(\d+)(?:_Step(\d+))?(?:_Collect(\d+))?_BBSWIR_DistStA\.raw$"
)

SELECTION_COLUMNS = [
    "path", "step", "collect", "raw_key", "raw_size", "raw_etag",
    "bands", "frame_index", "hdr_size", "hdr_etag",
]


def load_selection(scripts_dir: Path) -> list[dict]:
    lines = (scripts_dir / "selection.tsv").read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != SELECTION_COLUMNS:
        raise SystemExit("selection.tsv: unexpected header")
    rows, seen = [], set()
    for ln in lines[1:]:
        if not ln.strip():
            continue
        f = dict(zip(SELECTION_COLUMNS, ln.split("\t")))
        m = KEY_RE.match(f["raw_key"])
        if not m or m.group(1) != m.group(2) or m.group(1) != f["path"]:
            raise SystemExit(f"selection.tsv: key outside the 202104 BBSWIR set: {f['raw_key']}")
        if (m.group(3) or "") != f["step"] or int(m.group(4) or 1) != int(f["collect"]):
            raise SystemExit(f"selection.tsv: path/step/collect disagree with key {f['raw_key']}")
        r = {
            "path": int(f["path"]),
            "step": int(f["step"]) if f["step"] else None,
            "collect": int(f["collect"]),
            "raw_key": f["raw_key"],
            "raw_size": int(f["raw_size"]),
            "raw_etag": f["raw_etag"],
            "bands": int(f["bands"]),
            "frame_index": int(f["frame_index"]),
            "hdr_size": int(f["hdr_size"]),
            "hdr_etag": f["hdr_etag"],
        }
        if r["raw_size"] != r["bands"] * FRAME_BYTES:
            raise SystemExit(f"selection.tsv: size != bands*frame for {r['raw_key']}")
        if r["frame_index"] != r["bands"] // 2:
            raise SystemExit(f"selection.tsv: frame index is not the mid-sequence frame for {r['raw_key']}")
        scene = (r["path"], r["step"])
        if scene in seen:
            raise SystemExit(f"selection.tsv: two collects of the same scene {scene}")
        seen.add(scene)
        r["stem"] = r["raw_key"].rsplit("/", 1)[1][:-4]
        rows.append(r)
    return rows


def frame_filename(r: dict) -> str:
    return f"{r['stem']}_f{r['frame_index']:04d}.u16le"


def hdr_filename(r: dict) -> str:
    return f"{r['stem']}.hdr"


def sample_name(r: dict) -> str:
    scene = f"Path{r['path']}" + (f"_Step{r['step']}" if r["step"] is not None else "")
    return f"IHTest_202104_{scene}_BBSWIR_f{r['frame_index']:04d}_{HEIGHT}x{WIDTH}.u16le"


def parse_envi_header(text: str) -> dict:
    if not text.startswith("ENVI"):
        raise ValueError("not an ENVI header (missing ENVI magic)")
    kv = {}
    # collapse {...} blocks onto one line
    flat = re.sub(r"\{[^}]*\}", lambda m: m.group(0).replace("\n", " "), text)
    for line in flat.splitlines()[1:]:
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        kv[k.strip().lower()] = v.strip()
    return kv


def check_header(text: str, r: dict) -> dict:
    kv = parse_envi_header(text)
    for k, want in HDR_REQUIRED.items():
        got = kv.get(k, "").lower()
        if got != want:
            raise ValueError(f"header {k}={kv.get(k)!r}, expected {want!r}")
    if int(kv.get("bands", "-1")) != r["bands"]:
        raise ValueError(f"header bands={kv.get('bands')!r}, pinned {r['bands']}")
    # NOTE: the free-text 'description' field is NOT checked: upstream copied
    # it between files (107 of the 388 BBSWIR headers name another collect's
    # .raw). File identity is enforced by the pinned key + S3 ETag instead.
    return kv


def last_http_block(header_dump: str) -> tuple[int, dict]:
    """Return (status, headers) of the final HTTP response in a curl -D dump
    (the proxy may prepend a CONNECT block)."""
    blocks = [b for b in re.split(r"\r?\n\r?\n", header_dump) if b.strip().startswith("HTTP/")]
    if not blocks:
        raise ValueError("no HTTP response block in header dump")
    lines = blocks[-1].splitlines()
    status = int(lines[0].split()[1])
    hdrs = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs


def frame_values(raw: bytes) -> array.array:
    if len(raw) != FRAME_BYTES:
        raise ValueError(f"frame has {len(raw)} bytes, expected {FRAME_BYTES}")
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def frame_stats(a: array.array) -> dict:
    c = collections.Counter(a)
    n = len(a)
    keys = sorted(c)

    def pct(q: float) -> int:
        target = q * (n - 1)
        acc = 0
        for v in keys:
            acc += c[v]
            if acc > target:
                return v
        return keys[-1]

    p1, p5, p50, p95, p99 = (pct(q) for q in (0.01, 0.05, 0.50, 0.95, 0.99))
    mode_value, mode_count = max(c.items(), key=lambda t: (t[1], -t[0]))
    in_band = sum(1 for v in keys if p5 <= v <= p95)
    return {
        "min": keys[0], "max": keys[-1], "p1": p1, "p5": p5, "median": p50,
        "p95": p95, "p99": p99, "distinct_values": len(keys),
        "mode_value": mode_value, "mode_fraction": round(mode_count / n, 6),
        "saturated_count": c.get(FULL_SCALE, 0), "zero_count": c.get(0, 0),
        "dense_occupancy": round(in_band / (p95 - p5 + 1), 6),
        "mean": round(sum(v * k for v, k in c.items()) / n, 4),
    }


def degenerate_reason(st: dict) -> str | None:
    if st["max"] > FULL_SCALE:
        return "above_12bit_full_scale"
    if st["distinct_values"] <= 1:
        return "constant"
    if st["saturated_count"] / NPIX > MAX_SATURATED_FRACTION:
        return "saturated"
    if st["zero_count"] / NPIX > MAX_ZERO_FRACTION:
        return "zero_dominated"
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        return "mode_dominated"
    if st["p99"] - st["p1"] < MIN_P1_P99_SPAN:
        return "flat"
    if st["dense_occupancy"] < MIN_DENSE_OCCUPANCY:
        return "sparse_code_lattice_digital_gain"
    return None
