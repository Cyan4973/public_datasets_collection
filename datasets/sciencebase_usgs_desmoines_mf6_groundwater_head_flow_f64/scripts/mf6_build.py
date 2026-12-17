#!/usr/bin/env python3
"""Build float64 samples from the Des Moines River MODFLOW 6 data release.

Pure standard library. Reads, without extracting to disk (except a nested zip
member when one is present), these MODFLOW 6 binary files:

* ``dmww_tr6.dis.grb`` (model.zip): binary grid file -> NLAY/NROW/NCOL, NJA,
  IA/JA connectivity (user-node numbering) and IDOMAIN.
* ``output_dmww_tr6.hds`` (output.zip): head file, one 52-byte header
  ``<2i2d16s3i`` (kstp, kper, pertim, totim, text, ncol, nrow, ilay) plus
  ``nrow*ncol`` float64 values per layer per saved time.
* ``output_dmww_tr6.cbb`` (output.zip): budget file, 36-byte header
  ``<2i16s3i`` (kstp, kper, text, ndim1, ndim2, ndim3) then, when ndim3 < 0,
  ``<i3d`` (imeth, delt, pertim, totim) and the method payload.

Outputs one sample per saved model time:

* ``groundwater_head_f64``: HEAD of every active cell (IDOMAIN > 0) in MODFLOW
  6 reduced-node order (layer, row, column), native float64. Inactive cells are
  exactly HNOFLO = 1e30 in the source and are dropped; dry cells (HDRY =
  -1e30) are kept as stored.
* ``flow_ja_face_f64``: the native FLOW-JA-FACE array (imeth 1, length NJA,
  m3/d) exactly as stored, including the CSR diagonal positions.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

DATASET_ID = "sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64"
HEAD_SERIES = "groundwater_head_f64"
FLOW_SERIES = "flow_ja_face_f64"
HNOFLO = 1.0e30
HDRY = -1.0e30
HNOFLO_BYTES = struct.pack("<d", HNOFLO)
HDR_HDS = struct.Struct("<2i2d16s3i")
HDR_CBB = struct.Struct("<2i16s3i")
HDR_CBB2 = struct.Struct("<i3d")
CHUNK = 8 * 1024 * 1024

if sys.byteorder != "little":
    raise SystemExit("this script assumes a little-endian host for array('d')")


def log(msg: str) -> None:
    print(msg, flush=True)


# ----------------------------------------------------------------- archives
class MemberStream:
    """Readable binary stream for a zip member (zipfile or `unzip -p`)."""

    def __init__(self, archive: Path, member: str):
        self.archive = archive
        self.member = member
        self.proc = None
        with zipfile.ZipFile(archive) as zf:
            info = zf.getinfo(member)
            self.size = info.file_size
            method = info.compress_type
        if method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            self.zf = zipfile.ZipFile(archive)
            self.fh = self.zf.open(member)
        else:
            # e.g. Deflate64 (method 9) written by Windows; Info-ZIP decodes it.
            self.zf = None
            self.proc = subprocess.Popen(
                ["unzip", "-p", str(archive), member], stdout=subprocess.PIPE, bufsize=CHUNK
            )
            self.fh = self.proc.stdout
        self.pos = 0

    def read(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            chunk = self.fh.read(n - len(out))
            if not chunk:
                break
            out += chunk
        self.pos += len(out)
        return bytes(out)

    def read_exact(self, n: int) -> bytes:
        data = self.read(n)
        if len(data) != n:
            raise SystemExit(f"truncated member {self.member}: wanted {n} bytes at {self.pos - len(data)}")
        return data

    def skip(self, n: int) -> None:
        while n > 0:
            got = len(self.read(min(n, CHUNK)))
            if got == 0:
                raise SystemExit(f"truncated member {self.member} while skipping")
            n -= got

    def close(self) -> None:
        self.fh.close()
        if self.zf is not None:
            self.zf.close()
        if self.proc is not None:
            rc = self.proc.wait()
            if rc != 0:
                raise SystemExit(f"unzip -p failed rc={rc} for {self.member}")


def materialize(archive: Path, member: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    stream = MemberStream(archive, member)
    with tmp.open("wb") as out:
        while True:
            block = stream.read(CHUNK)
            if not block:
                break
            out.write(block)
    stream.close()
    if tmp.stat().st_size != stream.size:
        raise SystemExit(f"materialized size mismatch for {member}")
    tmp.replace(dest)


def resolve_member(archive: Path, basename: str, extract_dir: Path, depth: int = 0) -> tuple[Path, str]:
    """Find `basename` inside `archive`, descending into nested zip members."""
    with zipfile.ZipFile(archive) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
    hits = [n for n in names if n.replace("\\", "/").rsplit("/", 1)[-1] == basename]
    if len(hits) == 1:
        return archive, hits[0]
    if len(hits) > 1:
        raise SystemExit(f"ambiguous {basename} in {archive}: {hits}")
    if depth >= 2:
        raise SystemExit(f"{basename} not found in {archive}")
    nested = sorted(n for n in names if n.lower().endswith(".zip"))
    # Prefer nested archives that look like the MF6 simulation directory.
    nested.sort(key=lambda n: (0 if "mf6" in n.lower() or "output" in n.lower() or "model" in n.lower() else 1, n))
    for name in nested:
        safe = name.replace("\\", "/").replace("/", "__")
        dest = extract_dir / safe
        with zipfile.ZipFile(archive) as zf:
            want = zf.getinfo(name).file_size
        if not (dest.is_file() and dest.stat().st_size == want and zipfile.is_zipfile(dest)):
            log(f"materialize nested zip {archive.name}:{name} -> {dest}")
            materialize(archive, name, dest)
        try:
            return resolve_member(dest, basename, extract_dir, depth + 1)
        except SystemExit:
            continue
    raise SystemExit(f"{basename} not found in {archive} or nested archives")


# ---------------------------------------------------------------------- grb
def parse_grb(raw: bytes) -> dict:
    pos = 0

    def line(n: int) -> str:
        nonlocal pos
        txt = raw[pos : pos + n].decode("ascii").strip()
        pos += n
        return txt

    hdr = [line(50) for _ in range(4)]
    if not hdr[0].startswith("GRID DIS"):
        raise SystemExit(f"grb is not a DIS grid: {hdr[0]!r}")
    ntxt = int(hdr[2].split()[1])
    lentxt = int(hdr[3].split()[1])
    if not hdr[2].startswith("NTXT") or not hdr[3].startswith("LENTXT"):
        raise SystemExit(f"unexpected grb header {hdr}")
    defs = []
    for _ in range(ntxt):
        tok = line(lentxt).split()
        name, typ, ndim_kw, ndim = tok[0], tok[1], tok[2], int(tok[3])
        if ndim_kw != "NDIM":
            raise SystemExit(f"bad grb definition {tok}")
        shape = [int(t) for t in tok[4 : 4 + ndim]] if ndim > 0 else []
        defs.append((name, typ, shape))
    out: dict = {"header": hdr}
    for name, typ, shape in defs:
        count = math.prod(shape) if shape else 1
        code, size = {"INTEGER": ("i", 4), "DOUBLE": ("d", 8)}[typ]
        arr = array.array(code)
        arr.frombytes(raw[pos : pos + count * size])
        if len(arr) != count:
            raise SystemExit(f"grb truncated at {name}")
        pos += count * size
        out[name] = arr[0] if not shape else arr
    if pos != len(raw):
        raise SystemExit(f"grb trailing bytes: parsed {pos} of {len(raw)}")
    return out


def grid_from_grb(grb: dict, expected_active: int) -> dict:
    nlay, nrow, ncol = int(grb["NLAY"]), int(grb["NROW"]), int(grb["NCOL"])
    ncells = int(grb["NCELLS"])
    nja = int(grb["NJA"])
    ia, ja, idomain = grb["IA"], grb["JA"], grb["IDOMAIN"]
    if ncells != nlay * nrow * ncol or len(idomain) != ncells or len(ia) != ncells + 1 or len(ja) != nja:
        raise SystemExit("grb dimension mismatch")
    if ia[0] != 1 or ia[-1] - 1 != nja:
        raise SystemExit("grb IA does not span NJA")
    active = [d > 0 for d in idomain]
    n_active = sum(active)
    if n_active != expected_active:
        raise SystemExit(f"active cell count {n_active} != expected {expected_active}")
    for n in range(ncells):
        rowlen = ia[n + 1] - ia[n]
        if active[n] != (rowlen > 0):
            raise SystemExit(f"IA row length {rowlen} inconsistent with IDOMAIN at node {n + 1}")
        if rowlen and ja[ia[n] - 1] != n + 1:
            raise SystemExit(f"CSR diagonal is not first at node {n + 1}")
    runs = []  # (start, end) half-open runs of active cells in full-grid order
    n = 0
    while n < ncells:
        if active[n]:
            s = n
            while n < ncells and active[n]:
                n += 1
            runs.append((s, n))
        else:
            n += 1
    return {
        "nlay": nlay, "nrow": nrow, "ncol": ncol, "ncells": ncells, "nja": nja,
        "n_active": n_active, "runs": runs, "ia": ia, "ja": ja,
    }


# --------------------------------------------------------------- hds / cbb
def iter_hds(stream: MemberStream, grid: dict, want=None):
    """Yield (time_key, header_dict, full_grid_bytes_or_None) per saved time."""
    layer_bytes = grid["nrow"] * grid["ncol"] * 8
    nlay = grid["nlay"]
    while True:
        first = stream.read(HDR_HDS.size)
        if not first:
            return
        if len(first) != HDR_HDS.size:
            raise SystemExit("truncated head header")
        parts = []
        hdr0 = None
        for k in range(nlay):
            raw = first if k == 0 else stream.read_exact(HDR_HDS.size)
            kstp, kper, pertim, totim, text, ncol, nrow, ilay = HDR_HDS.unpack(raw)
            text = text.decode("ascii").strip()
            if text != "HEAD" or ncol != grid["ncol"] or nrow != grid["nrow"] or ilay != k + 1:
                raise SystemExit(f"unexpected head record {text!r} ncol={ncol} nrow={nrow} ilay={ilay} (want layer {k + 1})")
            if hdr0 is None:
                hdr0 = {"kstp": kstp, "kper": kper, "pertim": pertim, "totim": totim}
            elif (kstp, kper, totim) != (hdr0["kstp"], hdr0["kper"], hdr0["totim"]):
                raise SystemExit("layer records of one saved time disagree on kstp/kper/totim")
            key = (kper, kstp)
            if want is not None and key in want:
                parts.append(stream.read_exact(layer_bytes))
            else:
                stream.skip(layer_bytes)
        yield (hdr0["kper"], hdr0["kstp"]), hdr0, (b"".join(parts) if parts else None)


def iter_cbb(stream: MemberStream, want_text: str, want=None):
    """Yield (time_key, header_dict, payload_or_None) for records named want_text."""
    while True:
        raw = stream.read(HDR_CBB.size)
        if not raw:
            return
        if len(raw) != HDR_CBB.size:
            raise SystemExit("truncated budget header")
        kstp, kper, text, ndim1, ndim2, ndim3 = HDR_CBB.unpack(raw)
        text = text.decode("ascii").strip()
        imeth, delt, pertim, totim = 0, 0.0, 0.0, 0.0
        if ndim3 < 0:
            imeth, delt, pertim, totim = HDR_CBB2.unpack(stream.read_exact(HDR_CBB2.size))
        hdr = {"kstp": kstp, "kper": kper, "text": text, "ndim1": ndim1, "ndim2": ndim2,
               "ndim3": ndim3, "imeth": imeth, "delt": delt, "pertim": pertim, "totim": totim}
        if imeth in (0, 1):
            nbytes = ndim1 * ndim2 * abs(ndim3) * 8
            if text == want_text and (want is None or (kper, kstp) in want):
                yield (kper, kstp), hdr, stream.read_exact(nbytes)
                continue
            stream.skip(nbytes)
        elif imeth == 6:
            stream.skip(64)
            (ndat,) = struct.unpack("<i", stream.read_exact(4))
            stream.skip(16 * (ndat - 1))
            (nlist,) = struct.unpack("<i", stream.read_exact(4))
            stream.skip(nlist * (8 + 8 * ndat))
        else:
            raise SystemExit(f"unsupported budget imeth={imeth} for {text}")
        if text == want_text:
            if imeth != 1:
                raise SystemExit(f"{want_text} stored with imeth={imeth}, expected 1")
            yield (kper, kstp), hdr, None


def even_pick(n: int, k: int) -> list[int]:
    if k >= n:
        return list(range(n))
    if k <= 0:
        return []
    if k == 1:
        return [0]
    return [(i * (n - 1) + (k - 1) // 2) // (k - 1) for i in range(k)]


# -------------------------------------------------------------------- build
def stats_of(values: array.array, sentinel: float | None) -> dict:
    n_bad = sum(1 for v in values if not math.isfinite(v))
    if n_bad:
        raise SystemExit(f"{n_bad} non-finite values")
    n_sent = values.count(sentinel) if sentinel is not None else 0
    valid = [v for v in values if v != sentinel] if n_sent else values
    if not valid:
        raise SystemExit("sample has no valid values")
    return {
        "min": min(values), "max": max(values),
        "valid_min": min(valid), "valid_max": max(valid),
        "sentinel_count": n_sent,
        "distinct_ge_2": any(v != valid[0] for v in valid),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-zip", required=True, type=Path)
    ap.add_argument("--model-zip", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--extract-dir", required=True, type=Path)
    ap.add_argument("--samples-dir", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--hds-name", default="output_dmww_tr6.hds")
    ap.add_argument("--cbb-name", default="output_dmww_tr6.cbb")
    ap.add_argument("--grb-name", default="dmww_tr6.dis.grb")
    ap.add_argument("--expected-active", type=int, default=207847)
    ap.add_argument("--flow-snapshots", type=int, default=24)
    ap.add_argument("--primary-budget", type=int, default=800_000_000)
    args = ap.parse_args()

    grb_archive, grb_member = resolve_member(args.model_zip, args.grb_name, args.extract_dir)
    with zipfile.ZipFile(grb_archive) as zf:
        grb = parse_grb(zf.read(grb_member))
    grid = grid_from_grb(grb, args.expected_active)
    log(f"grid nlay={grid['nlay']} nrow={grid['nrow']} ncol={grid['ncol']} ncells={grid['ncells']} "
        f"active={grid['n_active']} nja={grid['nja']} runs={len(grid['runs'])}")

    hds_archive, hds_member = resolve_member(args.output_zip, args.hds_name, args.extract_dir)
    cbb_archive, cbb_member = resolve_member(args.output_zip, args.cbb_name, args.extract_dir)
    log(f"hds={hds_archive}:{hds_member} cbb={cbb_archive}:{cbb_member}")

    # Pass 1: inventory of saved times.
    s = MemberStream(hds_archive, hds_member)
    head_times = [(key, hdr) for key, hdr, _ in iter_hds(s, grid)]
    if s.pos != s.size:
        raise SystemExit(f"head file not fully consumed: {s.pos} of {s.size}")
    s.close()
    s = MemberStream(cbb_archive, cbb_member)
    flow_times = []
    for key, hdr, _ in iter_cbb(s, "FLOW-JA-FACE", set()):
        if hdr["imeth"] != 1 or hdr["ndim1"] * hdr["ndim2"] * abs(hdr["ndim3"]) != grid["nja"]:
            raise SystemExit(f"FLOW-JA-FACE shape mismatch {hdr}")
        flow_times.append((key, hdr))
    if s.pos != s.size:
        raise SystemExit(f"budget file not fully consumed: {s.pos} of {s.size}")
    s.close()
    for name, times in (("head", head_times), ("flow", flow_times)):
        keys = [k for k, _ in times]
        if len(set(keys)) != len(keys) or keys != sorted(keys):
            raise SystemExit(f"{name} saved times are duplicated or unordered")
    log(f"saved head times={len(head_times)} FLOW-JA-FACE times={len(flow_times)}")
    if not head_times or not flow_times:
        raise SystemExit("no saved head or flow records")

    head_bytes = grid["n_active"] * 8
    flow_bytes = grid["nja"] * 8
    flow_pick = even_pick(len(flow_times), args.flow_snapshots)
    head_k = min(len(head_times), (args.primary_budget - len(flow_pick) * flow_bytes) // head_bytes)
    if head_k < 1:
        raise SystemExit("primary budget leaves no room for head samples")
    head_pick = even_pick(len(head_times), head_k)
    log(f"selected head times={len(head_pick)} flow snapshots={len(flow_pick)}")
    head_want = {head_times[i][0]: i for i in head_pick}
    flow_want = {flow_times[i][0]: i for i in flow_pick}

    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    (args.samples_dir / HEAD_SERIES).mkdir(parents=True)
    (args.samples_dir / FLOW_SERIES).mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    rows = []

    def emit(series: str, key, hdr, ordinal: int, payload: bytes, st: dict) -> None:
        kper, kstp = key
        name = f"t{ordinal:04d}_kper{kper:04d}_kstp{kstp:04d}.bin"
        path = args.samples_dir / series / name
        path.write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": series,
            "sample_path": str(path.relative_to(args.data_root)),
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 8,
            "sample_size_bytes": len(payload), "value_count": len(payload) // 8,
            "kper": kper, "kstp": kstp, "pertim": hdr["pertim"], "totim": hdr["totim"],
            "saved_time_ordinal": ordinal,
            "min": st["min"], "max": st["max"], "valid_min": st["valid_min"], "valid_max": st["valid_max"],
            "sentinel_count": st["sentinel_count"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    # Pass 2: heads.
    total_dry = 0
    s = MemberStream(hds_archive, hds_member)
    for key, hdr, full in iter_hds(s, grid, head_want):
        if full is None:
            continue
        inactive_ok = True
        prev = 0
        for a, b in grid["runs"]:
            if full[prev * 8 : a * 8] != HNOFLO_BYTES * (a - prev):
                inactive_ok = False
                break
            prev = b
        if inactive_ok and full[prev * 8 :] != HNOFLO_BYTES * (grid["ncells"] - prev):
            inactive_ok = False
        if not inactive_ok:
            raise SystemExit(f"inactive cell not exactly HNOFLO at {key}")
        payload = b"".join(full[a * 8 : b * 8] for a, b in grid["runs"])
        vals = array.array("d")
        vals.frombytes(payload)
        if vals.count(HNOFLO):
            raise SystemExit(f"active cell carries HNOFLO at {key}")
        st = stats_of(vals, HDRY)
        if not st["distinct_ge_2"]:
            raise SystemExit(f"constant head sample at {key}")
        if st["sentinel_count"] >= 0.8 * len(vals):
            raise SystemExit(f"head sample {key} is >=80% HDRY")
        total_dry += st["sentinel_count"]
        emit(HEAD_SERIES, key, hdr, head_want[key], payload, st)
    s.close()
    if sum(r["series_id"] == HEAD_SERIES for r in rows) != len(head_pick):
        raise SystemExit("not all selected head times were emitted")

    # Pass 2: flows.
    diag_zero = 0
    diag_total = 0
    ia = grid["ia"]
    diag_pos = [ia[n] - 1 for n in range(grid["ncells"]) if ia[n + 1] > ia[n]]
    s = MemberStream(cbb_archive, cbb_member)
    for key, hdr, payload in iter_cbb(s, "FLOW-JA-FACE", flow_want):
        if payload is None:
            continue
        vals = array.array("d")
        vals.frombytes(payload)
        st = stats_of(vals, None)
        if not st["distinct_ge_2"]:
            raise SystemExit(f"constant FLOW-JA-FACE at {key}")
        diag_total += len(diag_pos)
        diag_zero += sum(1 for p in diag_pos if vals[p] == 0.0)
        emit(FLOW_SERIES, key, hdr, flow_want[key], payload, st)
    s.close()
    if sum(r["series_id"] == FLOW_SERIES for r in rows) != len(flow_pick):
        raise SystemExit("not all selected flow snapshots were emitted")

    with args.index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "grid": {k: grid[k] for k in ("nlay", "nrow", "ncol", "ncells", "nja", "n_active")},
        "grb_header": grb["header"],
        "hds": f"{hds_archive}:{hds_member}", "cbb": f"{cbb_archive}:{cbb_member}",
        "hds_archive": str(hds_archive), "hds_member": hds_member,
        "cbb_archive": str(cbb_archive), "cbb_member": cbb_member,
        "saved_head_times": len(head_times), "saved_flow_times": len(flow_times),
        "head_time_keys": [list(k) for k, _ in head_times],
        "flow_time_keys": [list(k) for k, _ in flow_times],
        "flow_snapshots_param": args.flow_snapshots, "primary_budget_param": args.primary_budget,
        "selected_head": len(head_pick), "selected_flow": len(flow_pick),
        "head_dry_values": total_dry,
        "flow_diag_positions": diag_total, "flow_diag_zero": diag_zero,
        "series_bytes": {
            HEAD_SERIES: sum(r["sample_size_bytes"] for r in rows if r["series_id"] == HEAD_SERIES),
            FLOW_SERIES: sum(r["sample_size_bytes"] for r in rows if r["series_id"] == FLOW_SERIES),
        },
    }
    args.stats.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    log(json.dumps({k: v for k, v in summary.items() if not k.endswith("_keys")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
