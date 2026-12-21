#!/usr/bin/env python3
"""Pure-stdlib C3D reader and recipe helper for
hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8.

C3D layout used here (Intel processor, float format only):
  header block (512 B): byte 0 = parameter block (1-based), byte 1 = 0x50,
    int16 words: [1] point count, [2] analog words per point frame,
    [3] first frame, [4] last frame, [5] max interp gap, float32 at byte 12 =
    POINT:SCALE (negative => float data), int16 at byte 16 = DATA_START block,
    int16 at byte 18 = analog samples per point frame, float32 at byte 20 =
    point frame rate.
  parameter section: 4-byte header (byte 2 = block count, byte 3 = processor
    type, 84 = Intel), then group / parameter records.
  data section: per frame, POINT:USED x (x, y, z, w) float32 followed by
    the analog words (channels x samples-per-frame) float32.
  w (4th word) holds int(cameraMask << 8 | residual); w < 0 => invalid point.

Residual byte emitted: int(w) & 0xFF when w >= 0, 255 when w < 0. The camera
mask byte must be 0 (asserted, never emitted).

Subcommands:
  list-walk <tree_dir>                 -> TSV of plain Walk trials from HF tree JSON
  header-probe <walk_all.tsv> <hdrdir> -> TSV with header facts per trial
  select <walk_probe.tsv>              -> sources.tsv (deterministic subset)
  check-all <download_dir> <sources>   -> download-time semantic validation
"""
import hashlib
import json
import math
import os
import re
import struct
import sys

WALK_RE = re.compile(r"^[Ww]alk\d+\.c3d$")
UNLABELLED_RE = re.compile(r"^\*\d+$")
EXPECTED_SCALE = -0.01
EXPECTED_RATE = 200.0


class C3DError(Exception):
    pass


def parse_header_and_params(buf):
    """Parse header + parameter section from the leading bytes of a C3D file.

    Returns dict with header words and params {GROUP: {PARAM: value}}.
    Raises C3DError if the buffer is too short or the file is not an Intel C3D.
    """
    if len(buf) < 512:
        raise C3DError("short header")
    pblock = buf[0]
    if buf[1] != 0x50:
        raise C3DError(f"bad C3D key byte 0x{buf[1]:02x}")
    poff = (pblock - 1) * 512
    if len(buf) < poff + 4:
        raise C3DError("short parameter header")
    nblocks = buf[poff + 2]
    proc = buf[poff + 3]
    if proc != 84:
        raise C3DError(f"processor type {proc} is not Intel (84)")
    pend = poff + nblocks * 512
    if len(buf) < pend:
        raise C3DError(f"parameter section needs {pend} bytes, have {len(buf)}")
    h = {}
    (h["npoints"], h["analog_words"], h["first_frame"], h["last_frame"],
     h["max_gap"]) = struct.unpack_from("<5H", buf, 2)
    h["scale"] = struct.unpack_from("<f", buf, 12)[0]
    h["data_start"] = struct.unpack_from("<H", buf, 16)[0]
    h["analog_spf"] = struct.unpack_from("<H", buf, 18)[0]
    h["rate"] = struct.unpack_from("<f", buf, 20)[0]
    h["param_block"] = pblock
    h["param_nblocks"] = nblocks

    groups = {}
    params = {}
    i = poff + 4
    while i < pend:
        nlen = struct.unpack_from("<b", buf, i)[0]
        gid = struct.unpack_from("<b", buf, i + 1)[0]
        if nlen == 0:
            break
        nlen = abs(nlen)
        name = buf[i + 2:i + 2 + nlen].decode("latin-1").upper()
        j = i + 2 + nlen
        nxt = struct.unpack_from("<h", buf, j)[0]
        body = j + 2
        if gid < 0:
            groups[-gid] = name
        else:
            dtype = struct.unpack_from("<b", buf, body)[0]
            ndim = buf[body + 1]
            dims = list(buf[body + 2:body + 2 + ndim])
            d0 = body + 2 + ndim
            count = 1
            for d in dims:
                count *= d
            esz = abs(dtype)
            raw = buf[d0:d0 + esz * count]
            if dtype == -1:
                if ndim <= 1:
                    val = raw.decode("latin-1").rstrip(" \x00")
                else:
                    w = dims[0]
                    val = [raw[k * w:(k + 1) * w].decode("latin-1").rstrip(" \x00")
                           for k in range(count // w)]
            elif dtype == 1:
                val = list(raw)
            elif dtype == 2:
                val = list(struct.unpack_from(f"<{count}h", raw, 0))
            elif dtype == 4:
                val = list(struct.unpack_from(f"<{count}f", raw, 0))
            else:
                raise C3DError(f"bad parameter type {dtype} for {name}")
            if dtype != -1 and ndim == 0:
                val = val[0]
            params.setdefault(gid, {})[name] = val
        if nxt == 0:
            break
        i = j + nxt
    named = {}
    for gid, pd in params.items():
        named[groups.get(gid, f"G{gid}")] = pd
    h["params"] = named
    return h


def _scalar(v):
    return v[0] if isinstance(v, list) else v


def layout(h, file_size=None):
    """Derive and cross-check the frame layout. Returns dict or raises."""
    P = h["params"]
    pt = P.get("POINT", {})
    an = P.get("ANALOG", {})
    if "USED" not in pt or "SCALE" not in pt:
        raise C3DError("missing POINT:USED / POINT:SCALE")
    used = int(_scalar(pt["USED"])) & 0xFFFF
    pscale = float(_scalar(pt["SCALE"]))
    if used != h["npoints"]:
        raise C3DError(f"POINT:USED {used} != header {h['npoints']}")
    if not math.isclose(pscale, h["scale"], rel_tol=1e-6):
        raise C3DError(f"POINT:SCALE {pscale} != header {h['scale']}")
    if not math.isclose(pscale, EXPECTED_SCALE, rel_tol=1e-6):
        raise C3DError(f"POINT:SCALE {pscale} != -0.01 (float format, 0.01 mm)")
    prate = float(_scalar(pt.get("RATE", h["rate"])))
    if not math.isclose(prate, EXPECTED_RATE, rel_tol=1e-6):
        raise C3DError(f"POINT:RATE {prate} != 200")
    aused = int(_scalar(an.get("USED", 0))) & 0xFFFF
    if aused:
        arate = float(_scalar(an["RATE"]))
        spf_f = arate / prate
        spf = int(round(spf_f))
        if abs(spf - spf_f) > 1e-6:
            raise C3DError(f"ANALOG:RATE/POINT:RATE not integral: {spf_f}")
    else:
        spf = 0
    analog_words = aused * spf
    if analog_words != h["analog_words"]:
        raise C3DError(f"analog words {aused}x{spf} != header {h['analog_words']}")
    ds = int(_scalar(pt.get("DATA_START", h["data_start"])))
    if ds != h["data_start"]:
        raise C3DError(f"POINT:DATA_START {ds} != header {h['data_start']}")
    if ds <= h["param_block"] - 1 + h["param_nblocks"]:
        raise C3DError("DATA_START overlaps parameter section")
    nframes = h["last_frame"] - h["first_frame"] + 1
    pf = pt.get("FRAMES")
    if pf is not None and (int(_scalar(pf)) & 0xFFFF) != nframes:
        raise C3DError(f"POINT:FRAMES {pf} != last-first+1 {nframes}")
    if nframes <= 0:
        raise C3DError("no frames")
    stride = 4 * (4 * used + analog_words)
    off = (ds - 1) * 512
    need = off + nframes * stride
    if file_size is not None and file_size < need:
        raise C3DError(f"file {file_size} B shorter than data end {need}")
    labels = pt.get("LABELS", [])
    if isinstance(labels, str):
        labels = [labels]
    labels = list(labels) + list(pt.get("LABELS2", []) or [])
    labels = labels[:used]
    return {"used": used, "analog_used": aused, "analog_spf": spf,
            "analog_words": analog_words, "nframes": nframes,
            "stride": stride, "data_offset": off, "data_end": need,
            "labels": labels}


def residual_bytes(buf, lay):
    """Return (bytearray residuals frame-major x slot, n_invalid,
    max valid residual, n_valid_255)."""
    used = lay["used"]
    stride = lay["stride"]
    off = lay["data_offset"]
    out = bytearray(used * lay["nframes"])
    k = 0
    n_inv = 0
    vmax = -1
    n255 = 0
    fmt = "<" + "12xf" * used
    for f in range(lay["nframes"]):
        ws = struct.unpack_from(fmt, buf, off + f * stride)
        for w in ws:
            if w != w:
                raise C3DError("NaN 4th word")
            if w < 0:
                out[k] = 255
                n_inv += 1
            else:
                wi = int(w)
                if wi != w:
                    raise C3DError(f"non-integral 4th word {w}")
                if wi >> 8:
                    raise C3DError(f"camera mask byte non-zero (w={wi})")
                out[k] = wi & 0xFF
                if wi > vmax:
                    vmax = wi
                if wi == 255:
                    n255 += 1
            k += 1
    return out, n_inv, vmax, n255


# ---------------------------------------------------------------- discovery

def cmd_list_walk(tree_dir):
    rows = []
    for fn in sorted(os.listdir(tree_dir)):
        if not fn.endswith(".json") or fn.startswith("_"):
            continue
        with open(os.path.join(tree_dir, fn)) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                for e in json.loads(line):
                    if e.get("type") != "file":
                        continue
                    p = e["path"]
                    if not WALK_RE.match(p.rsplit("/", 1)[-1]):
                        continue
                    lfs = e.get("lfs") or {}
                    rows.append((p, e["size"], lfs.get("oid", "")))
    rows.sort()
    print("path\tsize_bytes\tsha256")
    for r in rows:
        print("%s\t%d\t%s" % r)


def cmd_header_probe(walk_tsv, hdr_dir):
    print("path\tsize_bytes\tsha256\tstatus\tnpoints\tnframes\tanalog_words\t"
          "stride\tdata_offset\tlabelled\tnexus_version\tmarker_set\tlabels")
    with open(walk_tsv) as fh:
        next(fh)
        for line in fh:
            p, size, sha = line.rstrip("\n").split("\t")
            key = p.replace("/", "_").replace(" ", "_")
            hp = os.path.join(hdr_dir, key)
            try:
                with open(hp, "rb") as hf:
                    buf = hf.read()
                h = parse_header_and_params(buf)
                lay = layout(h, int(size))
                lab = lay["labels"]
                unl = bool(lab) and all(UNLABELLED_RE.match(x) for x in lab)
                status = "ok"
                man = h["params"].get("MANUFACTURER", {})
                sub = h["params"].get("SUBJECTS", {})
                ms = sub.get("MARKER_SETS", "")
                ms = ",".join(ms) if isinstance(ms, list) else ms
                row = (lay["used"], lay["nframes"], lay["analog_words"],
                       lay["stride"], lay["data_offset"], "no" if unl else "yes",
                       man.get("VERSION_LABEL", ""), ms, ",".join(lab)[:200])
            except (C3DError, OSError, struct.error, IndexError) as e:
                status = "err:" + str(e).replace("\t", " ")[:120]
                row = ("",) * 9
            print("\t".join([p, size, sha, status] + [str(x) for x in row]))


# ---------------------------------------------------------- download checks

def check_file(path, size, sha):
    """Return None if valid, else an error string."""
    try:
        st = os.stat(path).st_size
    except OSError as e:
        return f"missing: {e}"
    if st != int(size):
        return f"size {st} != {size}"
    with open(path, "rb") as fh:
        buf = fh.read()
    if hashlib.sha256(buf).hexdigest() != sha:
        return "sha256 mismatch"
    try:
        h = parse_header_and_params(buf)
        lay = layout(h, len(buf))
        lab = lay["labels"]
        if not lab or not all(UNLABELLED_RE.match(x) for x in lab):
            return "labelled POINT:LABELS (expected unlabelled '*N')"
    except (C3DError, struct.error, IndexError) as e:
        return f"C3D structure: {e}"
    return None


def cmd_check_all(download_dir, sources):
    bad = 0
    n = 0
    with open(sources) as fh:
        next(fh)
        for line in fh:
            if not line.strip():
                continue
            p, size, sha = line.rstrip("\n").split("\t")[:3]
            n += 1
            lp = os.path.join(download_dir, p)
            err = check_file(lp, size, sha)
            if err:
                bad += 1
                print(f"INVALID {p}: {err} (removed)")
                try:
                    os.remove(lp)
                except OSError:
                    pass
    if bad:
        raise SystemExit(f"FATAL {bad} of {n} files failed validation; re-run download.sh")
    print(f"semantic_check_ok files={n}")


SELECT_VERSION = "2.12.0.131369h"
SELECT_MARKER_SET = "Rat_Model_Bilateral"
SELECT_PER_SESSION = 3


def cmd_select(probe_tsv):
    """Deterministic subset: header-probe ok, unlabelled, MANUFACTURER
    VERSION_LABEL == 2.12.0.131369h, SUBJECTS:MARKER_SETS == Rat_Model_Bilateral;
    within each session directory rank trials by sha256(path) and keep the
    first SELECT_PER_SESSION."""
    by = {}
    with open(probe_tsv) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(hdr, line.rstrip("\n").split("\t")))
            if (r["status"] != "ok" or r["labelled"] != "no"
                    or r["nexus_version"] != SELECT_VERSION
                    or r["marker_set"] != SELECT_MARKER_SET):
                continue
            by.setdefault(r["path"].rsplit("/", 1)[0], []).append(r)
    out = []
    for sess in sorted(by):
        lst = sorted(by[sess], key=lambda r: hashlib.sha256(r["path"].encode()).hexdigest())
        out.extend(lst[:SELECT_PER_SESSION])
    out.sort(key=lambda r: r["path"])
    print("path\tsize_bytes\tsha256\tpoint_slots\tframes\tframe_stride_bytes\tnexus_version")
    for r in out:
        print("\t".join([r["path"], r["size_bytes"], r["sha256"], r["npoints"],
                         r["nframes"], r["stride"], r["nexus_version"]]))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "list-walk":
        cmd_list_walk(sys.argv[2])
    elif cmd == "header-probe":
        cmd_header_probe(sys.argv[2], sys.argv[3])
    elif cmd == "select":
        cmd_select(sys.argv[2])
    elif cmd == "check-all":
        cmd_check_all(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown subcommand {cmd}")
