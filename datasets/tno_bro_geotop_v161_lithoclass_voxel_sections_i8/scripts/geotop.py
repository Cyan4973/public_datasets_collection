#!/usr/bin/env python3
"""GeoTOP v1.6.1 lithoclass / fine-sand probability vertical sections (int8).

Subcommands
  planes                      print the pinned x-plane indices (one per line)
  check-meta <dl_dir>         validate atom.xml, csw.xml, geotop.nc.das, geotop.nc.dds
  check-plane <file> <var> <xi>
                              validate one DAP4 plane response (exit 3 = fatal
                              semantic violation, exit 1 = malformed / retry)
  build --data-root <dir>     decode planes, crop, trim, emit int8 samples + index
"""
import argparse
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dap4  # noqa: E402

DATASET_ID = "tno_bro_geotop_v161_lithoclass_voxel_sections_i8"
NX, NY, NZ = 2646, 2811, 313
X_STRIDE = 25
X_INDICES = list(range(0, NX, X_STRIDE))  # 0, 25, ..., 2625 -> 106 planes
Z_KEEP = 300  # dataset-wide z crop: indices 0..299 (-50.0 .. +99.5 m NAP)
X0_RD, Y0_RD, DXY = 13600, 338500, 100
FILL = -127
VARS = {
    # var: (series_id, allowed non-fill domain)
    "lithok": ("geotop_lithok_most_probable_lithoclass_i8", set(range(0, 10))),
    "kans_5": ("geotop_kans5_fine_sand_probability_pct_i8", set(range(0, 101))),
}
TITLE_PREFIX = "geotop v01r6s1"
COMMENT_PREFIX = "GeoTOP 1.6.1"
CC0 = "creativecommons.org/publicdomain/zero/1.0"


class Fatal(Exception):
    pass


def plane_name(var, xi):
    return f"{var}_x{xi:04d}.dap"


def decode_plane(path, var, xi):
    """Return the plane as a tuple of NY*NZ Int16 values (y-major, z fastest).
    Raises ValueError for malformed responses and Fatal for semantic violations."""
    raw = open(path, "rb").read()
    dmr, name, dims, vb, n = dap4.decode(raw)
    if name != var:
        raise Fatal(f"{path}: variable {name!r} != {var!r}")
    if dims != [1, NY, NZ] or n != NY * NZ:
        raise Fatal(f"{path}: dims {dims} != [1,{NY},{NZ}]")
    title = dap4.dmr_attr(dmr, "title") or ""
    comment = dap4.dmr_attr(dmr, "comment") or ""
    if not title.startswith(TITLE_PREFIX) or not comment.startswith(COMMENT_PREFIX):
        raise Fatal(f"{path}: model version changed: title={title!r} comment={comment!r}")
    m = re.search(r'<Attribute name="_FillValue" type="Int16">\s*<Value>(-?\d+)</Value>', dmr)
    if not m or int(m.group(1)) != FILL:
        raise Fatal(f"{path}: _FillValue is not {FILL}")
    vals = struct.unpack("<%dh" % n, vb)
    allowed = VARS[var][1] | {FILL}
    bad = set(vals) - allowed
    if bad:
        raise Fatal(f"{path}: values outside {var} domain: {sorted(bad)[:20]}")
    return vals


def cmd_check_plane(a):
    try:
        vals = decode_plane(a.file, a.var, a.xi)
    except Fatal as e:
        print(f"FATAL {e}")
        return 3
    except (ValueError, struct.error, OSError) as e:
        print(f"invalid {e}")
        return 1
    nonfill = sum(1 for v in vals if v != FILL)
    print(f"ok values={len(vals)} nonfill={nonfill}")
    return 0


def cmd_check_meta(a):
    d = a.dl_dir
    atom = open(os.path.join(d, "atom.xml"), encoding="utf-8", errors="replace").read()
    m = re.search(r"<rights>([^<]*)</rights>", atom)
    if not m or CC0 not in m.group(1) or "GeoTop" not in atom and "GeoTOP" not in atom:
        raise SystemExit("FATAL atom.xml: <rights> is not CC0 or feed is not BRO GeoTOP")
    if "7D35598D-DFBF-C64D-0F1A-92A80A45EB14" not in atom:
        raise SystemExit("FATAL atom.xml: no link to NGR record 7D35598D-...")
    csw = open(os.path.join(d, "csw.xml"), encoding="utf-8", errors="replace").read()
    if not re.search(r'xlink:href="https?://creativecommons\.org/publicdomain/zero/1\.0/deed\.nl">Geen beperkingen<', csw):
        raise SystemExit("FATAL csw.xml: CC0 'Geen beperkingen' licence anchor missing")
    if "GeoTOP" not in csw:
        raise SystemExit("FATAL csw.xml: not the GeoTOP record")
    das = open(os.path.join(d, "geotop.nc.das"), encoding="latin-1").read()
    for pat in (r'String title "geotop v01r6s1', r'String comment "GeoTOP 1\.6\.1',
                r'String institution "TNO / Geologische Dienst Nederland"'):
        if not re.search(pat, das):
            raise SystemExit(f"FATAL geotop.nc.das: missing {pat!r} (model version changed?)")
    for var in VARS:
        blk = re.search(r"\n    %s \{(.*?)\n    \}" % re.escape(var), das, re.S)
        if not blk or "Int16 _FillValue -127;" not in blk.group(1) or "Int16 valid_max 127;" not in blk.group(1):
            raise SystemExit(f"FATAL geotop.nc.das: {var} fill/valid range changed")
    dds = open(os.path.join(d, "geotop.nc.dds"), encoding="latin-1").read()
    for var in VARS:
        if f"Int16 {var}[x = {NX}][y = {NY}][z = {NZ}];" not in dds:
            raise SystemExit(f"FATAL geotop.nc.dds: {var} shape changed")
    print("meta ok: CC0 (atom+csw), geotop v01r6s1 / GeoTOP 1.6.1, shapes", NX, NY, NZ)
    return 0


def cmd_planes(a):
    for xi in X_INDICES:
        print(xi)
    return 0


def cmd_build(a):
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "planes")
    sroot = os.path.join(root, "samples", DATASET_ID)
    iroot = os.path.join(root, "index", DATASET_ID)
    froot = os.path.join(root, "filtered", DATASET_ID)
    for p in (iroot, froot):
        os.makedirs(p, exist_ok=True)
    for var, (sid, _) in VARS.items():
        od = os.path.join(sroot, sid)
        os.makedirs(od, exist_ok=True)
        for f in os.listdir(od):
            if f.endswith(".bin"):
                os.remove(os.path.join(od, f))
    rows = []
    stats = {"x_indices_requested": len(X_INDICES), "z_keep": Z_KEEP, "planes": [], "skipped_no_data": []}
    tot = {v: [0, 0] for v in VARS}  # values, fill
    global_ztop = -1
    for xi in X_INDICES:
        planes = {var: decode_plane(os.path.join(dl, plane_name(var, xi)), var, xi) for var in VARS}
        lk, k5 = planes["lithok"], planes["kans_5"]
        for i in range(NY * NZ):
            if (lk[i] == FILL) != (k5[i] == FILL):
                raise SystemExit(f"FATAL x={xi}: lithok and kans_5 fill masks differ at flat index {i}")
        ydata = []
        for y in range(NY):
            col = lk[y * NZ:(y + 1) * NZ]
            top = -1
            for z in range(NZ - 1, -1, -1):
                if col[z] != FILL:
                    top = z
                    break
            if top >= 0:
                ydata.append(y)
                global_ztop = max(global_ztop, top)
                if top >= Z_KEEP:
                    raise SystemExit(f"FATAL x={xi} y={y}: modelled voxel at z index {top} above pinned crop {Z_KEEP - 1}")
        if not ydata:
            stats["skipped_no_data"].append(xi)
            continue
        y0, y1 = ydata[0], ydata[-1]
        ny = y1 - y0 + 1
        pinfo = {"x_index": xi, "x_rd_m": X0_RD + DXY * xi, "y_index_start": y0, "y_count": ny,
                 "data_columns": len(ydata)}
        for var, (sid, _) in VARS.items():
            v = planes[var]
            out = bytearray(ny * Z_KEEP)
            o = 0
            for y in range(y0, y1 + 1):
                seg = v[y * NZ:y * NZ + Z_KEEP]
                out[o:o + Z_KEEP] = struct.pack("%db" % Z_KEEP, *seg)
                o += Z_KEEP
            vals = struct.unpack("%db" % len(out), bytes(out))
            nfill = vals.count(FILL)
            if len(set(vals)) < 2:
                raise SystemExit(f"FATAL x={xi} {var}: constant sample")
            rel = f"samples/{DATASET_ID}/{sid}/x{xi:04d}_rd{X0_RD + DXY * xi:06d}.bin"
            with open(os.path.join(root, rel), "wb") as fh:
                fh.write(out)
            tot[var][0] += len(vals)
            tot[var][1] += nfill
            pinfo[f"{var}_fill_fraction"] = round(nfill / len(vals), 6)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(out), "value_count": len(vals),
                "source_variable": var, "x_index": xi, "x_rd_m": X0_RD + DXY * xi,
                "y_index_start": y0, "y_count": ny, "z_index_start": 0, "z_count": Z_KEEP,
                "shape": [ny, Z_KEEP], "axes": ["y_rd_north", "z_nap_up"],
                "fill_value": FILL, "fill_fraction": round(nfill / len(vals), 6),
                "min": min(vals), "max": max(vals),
            })
        stats["planes"].append(pinfo)
        print(f"x={xi:4d} y={y0}..{y1} ({ny}) data_cols={len(ydata)} "
              f"fill lithok={pinfo['lithok_fill_fraction']:.3f} kans_5={pinfo['kans_5_fill_fraction']:.3f}", flush=True)
    rows.sort(key=lambda r: (r["series_id"], r["x_index"]))
    with open(os.path.join(iroot, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["planes_emitted"] = len(stats["planes"])
    stats["max_modelled_z_index"] = global_ztop
    stats["series"] = {}
    for var, (sid, _) in VARS.items():
        rs = [r for r in rows if r["series_id"] == sid]
        stats["series"][sid] = {"samples": len(rs), "values": tot[var][0], "bytes": sum(r["sample_size_bytes"] for r in rs),
                                "fill_fraction": round(tot[var][1] / max(1, tot[var][0]), 6)}
    with open(os.path.join(froot, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({k: stats[k] for k in ("planes_emitted", "skipped_no_data", "max_modelled_z_index", "series")}, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("planes")
    p = sp.add_parser("check-meta")
    p.add_argument("dl_dir")
    p = sp.add_parser("check-plane")
    p.add_argument("file")
    p.add_argument("var", choices=sorted(VARS))
    p.add_argument("xi", type=int)
    p = sp.add_parser("build")
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    return {"planes": cmd_planes, "check-meta": cmd_check_meta, "check-plane": cmd_check_plane,
            "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
