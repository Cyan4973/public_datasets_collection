#!/usr/bin/env python3
"""Antmicro KiCad boards -> copper-zone filled-polygon vertex X (int32 nm).

Pure standard library. Two independent decoders:

* build  : streaming tokenizer + state machine over the whole board file
           (``StreamDecoder``); X converted with string/integer arithmetic.
* verify : paren/string scanner that cuts the file into top-level items,
           then a recursive S-expression parse of each top-level ``zone``
           (``SpanDecoder``); X converted with ``decimal.Decimal``.

Sub-commands: selftest | build | verify (see build.sh / verify.sh).
"""
from __future__ import annotations

import argparse
import array
import collections
import decimal
import hashlib
import json
import os
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "antmicro_kicad_pcb_zone_fill_vertex_x_nm_i32"
SERIES_ID = "zone_fill_vertex_x_nm_i32"
MIN_VERSION = 20211014          # KiCad 6.0 release file format
MIN_VALUES = 1000               # boards with fewer fill vertices are dropped
NEAR_DUP_CONTAINMENT = 0.50     # drop when >= 50 % of X multiset is inside a kept board
FILL_LIMIT = 0.80               # verify: top value share must stay below this
MIN_DISTINCT = 64
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


class DecodeError(Exception):
    pass


# --------------------------------------------------------------------------
# build decoder: streaming tokenizer
# --------------------------------------------------------------------------
TOKEN_RE = re.compile(rb'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')
NUM_RE = re.compile(rb'^(-?)(\d+)(?:\.(\d{1,6}))?$')


def mm_to_nm_str(tok: bytes) -> int:
    """Exact mm string (<= 6 decimals) -> integer nm, no floats."""
    m = NUM_RE.match(tok)
    if not m:
        raise DecodeError(f"bad coordinate token {tok[:40]!r}")
    sign, ip, fp = m.group(1), m.group(2), m.group(3) or b""
    v = int(ip) * 1_000_000 + int(fp.ljust(6, b"0") or b"0")
    if sign:
        v = -v
    if not INT32_MIN <= v <= INT32_MAX:
        raise DecodeError(f"coordinate out of int32 range: {tok!r}")
    return v


class StreamDecoder:
    """Walks every token; collects X of (kicad_pcb (zone (filled_polygon (pts (xy X Y)))))."""

    def decode(self, data: bytes) -> dict:
        stack: list[bytes] = []
        expect_head = False
        xs = array.array("i")
        version = None
        stats = collections.Counter()
        zone_is_teardrop = False
        fp_layer_counts = collections.Counter()
        cur_fp_layer = None
        cur_fp_layer_children = 0
        cur_poly_xs: list[int] = []      # X of the current filled_polygon (buffered)
        seen_polys: set[tuple] = set()   # emitted copper polygons' X sequences
        # xy state inside pts: 0 = none, 1 = want X, 2 = want Y, 3 = want ')'
        xy_state = 0
        cur_x = 0
        cur_poly_count = 0
        toks = TOKEN_RE.findall(data)
        n = len(toks)
        i = 0
        # fast path variables
        LP, RP = b"(", b")"
        while i < n:
            t = toks[i]
            i += 1
            if xy_state:
                if xy_state == 1:
                    if t in (LP, RP):
                        raise DecodeError("xy without X")
                    cur_x = mm_to_nm_str(t)
                    xy_state = 2
                    continue
                if xy_state == 2:
                    if t in (LP, RP):
                        raise DecodeError("xy without Y")
                    mm_to_nm_str(t)  # Y must be a valid coordinate too
                    xy_state = 3
                    continue
                if t != RP:
                    raise DecodeError("xy with more than two values")
                cur_poly_xs.append(cur_x)
                cur_poly_count += 1
                stack.pop()
                xy_state = 0
                continue
            if expect_head:
                expect_head = False
                if t in (LP, RP) or t.startswith(b'"'):
                    raise DecodeError(f"list without atom head at depth {len(stack)}")
                stack.append(t)
                d = len(stack)
                if d == 2 and t == b"zone":
                    stats["top_zones"] += 1
                    zone_is_teardrop = False
                elif d >= 3 and t == b"zone" and b"footprint" in stack[:-1]:
                    stats["footprint_zones_ignored"] += 1
                elif d == 3 and stack[1] == b"zone":
                    if t == b"filled_polygon":
                        stats["filled_polygons_all_layers"] += 1
                        cur_poly_count = 0
                        cur_poly_xs = []
                        cur_fp_layer = None
                        cur_fp_layer_children = 0
                    elif t == b"fill_segments":
                        raise DecodeError("legacy fill_segments in KiCad 6+ board")
                    elif t == b"keepout":
                        stats["keepout_zones"] += 1
                elif d == 4 and stack[1] == b"zone":
                    if stack[2] == b"attr" and t == b"teardrop":
                        zone_is_teardrop = True
                        stats["teardrop_zones"] += 1
                    elif stack[2] == b"filled_polygon" and t == b"layer":
                        cur_fp_layer_children += 1
                        lt = toks[i] if i < n else b""
                        if lt in (LP, RP) or i + 1 >= n or toks[i + 1] != RP:
                            raise DecodeError("filled_polygon layer must hold exactly one name")
                        cur_fp_layer = lt.strip(b'"').decode("utf-8", "replace")
                elif d == 5 and stack[1] == b"zone" and stack[2] == b"filled_polygon" and stack[3] == b"pts":
                    if t != b"xy":
                        raise DecodeError(f"non-xy item {t[:20]!r} inside filled_polygon pts")
                    xy_state = 1
                elif d == 2 and t == b"version" and version is None:
                    version = int(toks[i])
                elif d == 4 and t == b"filled_polygon" and stack[1] == b"footprint":
                    pass
                continue
            if t == LP:
                expect_head = True
                continue
            if t == RP:
                if not stack:
                    raise DecodeError("unbalanced ')'")
                closed = stack.pop()
                if closed == b"filled_polygon" and len(stack) == 2 and stack[1] == b"zone":
                    if cur_fp_layer_children != 1 or cur_fp_layer is None:
                        raise DecodeError(f"filled_polygon with {cur_fp_layer_children} layer children")
                    if cur_poly_count == 0:
                        stats["empty_filled_polygons"] += 1
                    if cur_fp_layer.endswith(".Cu"):
                        stats["filled_polygons"] += 1
                        if zone_is_teardrop:
                            stats["teardrop_filled_polygons"] += 1
                        fp_layer_counts[cur_fp_layer] += cur_poly_count
                        key = tuple(cur_poly_xs)
                        if cur_poly_xs and key in seen_polys:
                            stats["repeated_polygon_vertices"] += cur_poly_count
                        seen_polys.add(key)
                        xs.extend(cur_poly_xs)
                    else:
                        stats["noncopper_filled_polygons_ignored"] += 1
                        stats["noncopper_fill_vertices_ignored"] += cur_poly_count
                    cur_poly_xs = []
                if not stack and i != n:
                    raise DecodeError("tokens after the closing kicad_pcb paren")
                continue
            # plain atom
            if len(stack) == 4 and stack[1] == b"zone" and stack[2] == b"filled_polygon" and stack[3] == b"pts":
                raise DecodeError("bare atom inside filled_polygon pts")
        if stack or expect_head or xy_state:
            raise DecodeError("truncated S-expression")
        if not toks or toks[0] != LP or toks[1] != b"kicad_pcb":
            raise DecodeError("not a kicad_pcb file")
        return {"version": version, "xs": xs, "stats": dict(stats),
                "layer_vertex_counts": dict(sorted(fp_layer_counts.items()))}


# --------------------------------------------------------------------------
# verify decoder: span scan + recursive parse of each top-level zone
# --------------------------------------------------------------------------
SPAN_RE = re.compile(rb'[()"]')


def top_level_spans(data: bytes):
    """Yield (start, end) byte spans of the direct children of (kicad_pcb ...)."""
    depth = 0
    pos = 0
    start = None
    seen_root = False
    L = len(data)
    while True:
        m = SPAN_RE.search(data, pos)
        if not m:
            break
        c = data[m.start()]
        if c == 0x22:  # string: skip to the unescaped closing quote
            j = m.start() + 1
            while True:
                k = data.find(b'"', j)
                if k < 0:
                    raise DecodeError("unterminated string")
                bs = 0
                q = k - 1
                while data[q] == 0x5C:
                    bs += 1
                    q -= 1
                if bs % 2 == 0:
                    break
                j = k + 1
            pos = k + 1
            continue
        if c == 0x28:
            depth += 1
            if depth == 1:
                if seen_root:
                    raise DecodeError("second root list")
                seen_root = True
            elif depth == 2:
                start = m.start()
        else:
            depth -= 1
            if depth < 0:
                raise DecodeError("unbalanced ')'")
            if depth == 1:
                yield start, m.end()
            elif depth == 0:
                rest = data[m.end():].strip()
                if rest:
                    raise DecodeError("trailing bytes after root list")
        pos = m.end()
    if depth != 0 or not seen_root:
        raise DecodeError("truncated or empty S-expression")


ATOM_RE = re.compile(rb'\s*(?:(\()|(\))|("(?:[^"\\]|\\.)*")|([^\s()"]+))')


def parse_sexpr(buf: bytes):
    """Recursive-descent parse of one complete list into nested Python lists."""
    pos = 0

    def parse_list(p):
        out = []
        while True:
            m = ATOM_RE.match(buf, p)
            if not m or m.end() == p and not m.group(0):
                raise DecodeError("unterminated list")
            p = m.end()
            if m.group(1):
                sub, p = parse_list(p)
                out.append(sub)
            elif m.group(2):
                return out, p
            elif m.group(3) is not None:
                out.append(("str", m.group(3)))
            else:
                out.append(m.group(4))

    m = ATOM_RE.match(buf, pos)
    if not m or not m.group(1):
        raise DecodeError("item does not start with '('")
    res, p = parse_list(m.end())
    if buf[p:].strip():
        raise DecodeError("junk after item")
    return res


def mm_to_nm_decimal(tok: bytes) -> int:
    if not isinstance(tok, bytes) or b"e" in tok.lower():
        raise DecodeError(f"bad coordinate {tok!r}")
    try:
        d = decimal.Decimal(tok.decode("ascii"))
    except decimal.InvalidOperation as exc:
        raise DecodeError(f"bad coordinate {tok!r}") from exc
    if not d.is_finite():
        raise DecodeError(f"non-finite coordinate {tok!r}")
    nm = d.scaleb(6)
    if nm != nm.to_integral_value():
        raise DecodeError(f"coordinate finer than 1 nm: {tok!r}")
    v = int(nm)
    if not INT32_MIN <= v <= INT32_MAX:
        raise DecodeError(f"coordinate out of int32 range: {tok!r}")
    return v


class SpanDecoder:
    def decode(self, data: bytes) -> dict:
        if not data.lstrip().startswith(b"(kicad_pcb"):
            raise DecodeError("not a kicad_pcb file")
        mver = re.match(rb'\s*\(kicad_pcb\s+\(version\s+(\d+)\)', data)
        version = int(mver.group(1)) if mver else None
        xs = array.array("i")
        nzones = 0
        npoly = 0
        nc_poly = nc_vert = 0
        rep_vert = 0
        seen = set()
        for s, e in top_level_spans(data):
            if not re.match(rb'\(\s*zone[\s()]', data[s:s + 16]):
                continue
            nzones += 1
            zone = parse_sexpr(data[s:e])
            for child in zone[1:]:
                if not isinstance(child, list) or not child or child[0] != b"filled_polygon":
                    continue
                layers = [c for c in child[1:] if isinstance(c, list) and c and c[0] == b"layer"]
                if len(layers) != 1 or len(layers[0]) != 2 or isinstance(layers[0][1], list):
                    raise DecodeError("filled_polygon without exactly one (layer NAME) child")
                lname = layers[0][1]
                lname = lname[1][1:-1] if isinstance(lname, tuple) else lname
                copper = lname.endswith(b".Cu")
                pts = [c for c in child[1:] if isinstance(c, list) and c and c[0] == b"pts"]
                if len(pts) != 1:
                    raise DecodeError("filled_polygon without exactly one pts")
                poly = []
                for item in pts[0][1:]:
                    if not isinstance(item, list) or len(item) != 3 or item[0] != b"xy":
                        raise DecodeError(f"non-xy element in filled_polygon pts: {str(item)[:60]}")
                    poly.append(mm_to_nm_decimal(item[1]))
                    mm_to_nm_decimal(item[2])
                if copper:
                    npoly += 1
                    key = tuple(poly)
                    if poly and key in seen:
                        rep_vert += len(poly)
                    seen.add(key)
                    xs.extend(poly)
                else:
                    nc_poly += 1
                    nc_vert += len(poly)
        return {"version": version, "xs": xs, "zones": nzones, "filled_polygons": npoly,
                "noncopper_filled_polygons_ignored": nc_poly,
                "noncopper_fill_vertices_ignored": nc_vert,
                "repeated_polygon_vertices": rep_vert}


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------
SYNTH = b'''(kicad_pcb (version 20221018) (generator pcbnew)
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
  (footprint "Lib:Fp (with) parens" (layer "F.Cu")
    (property "Ref" "a \\"quoted\\" (zone) string")
    (zone (net 0) (net_name "") (layer "F.Cu") (hatch edge 0.5)
      (polygon (pts (xy 1 1) (xy 2 2) (xy 3 3)))
      (filled_polygon (layer "F.Cu") (pts (xy 777.000001 1) (xy 778 2) (xy 779 3))))
  )
  (segment (start 1 2) (end 3 4) (width 0.2) (layer "F.Cu") (net 1))
  (zone (net 1) (net_name "GND") (layer "F.Cu") (hatch edge 0.508)
    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts (xy 0 0) (xy 200 0) (arc (start 200 0) (mid 210 5) (end 200 10)) (xy 0 10)))
    (filled_polygon (layer "F.Cu") (island)
      (pts (xy 100.5 1) (xy -0.000001 2) (xy 2147.483647 3) (xy -2147.483648 4) (xy 74.123456 5)
           (xy 12 6) (xy 0.1 7)))
    (filled_polygon (layer "B.Cu") (pts (xy 3.25 0.5) (xy 3.25 0.75)))
  )
  (zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (hatch edge 0.5)
    (keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed))
    (polygon (pts (xy 5 5) (xy 6 6) (xy 7 7))))
  (zone (net 2) (net_name "") (layer "F.Cu") (attr (teardrop (type padvia))) (hatch edge 0.5)
    (polygon (pts (xy 5 5) (xy 6 6) (xy 7 7)))
    (filled_polygon (layer "F.Cu") (pts (xy 9.9 1) (xy 9.8 1))))
  (zone (net 0) (net_name "") (layer "F.Mask") (hatch edge 0.5)
    (polygon (pts (xy 5 5) (xy 6 6) (xy 7 7)))
    (filled_polygon (layer "F.Mask") (pts (xy 50 1) (xy 51 2))))
  (zone (net 0) (net_name "") (layer "F.SilkS") (hatch edge 0.5)
    (polygon (pts (xy 5 5) (xy 6 6) (xy 7 7)))
    (filled_polygon (layer "F.SilkS") (pts (xy 60 1))))
  (zone (net 1) (net_name "GND") (layers "In1.Cu" "B.Mask") (hatch edge 0.5)
    (polygon (pts (xy 5 5) (xy 6 6) (xy 7 7)))
    (filled_polygon (pts (xy 33.3 0) (xy 33.4 0)) (layer "In1.Cu"))
    (filled_polygon (layer "In1.Cu") (pts (xy 3.25 9) (xy 3.25 8)))
    (filled_polygon (layer "B.Mask") (pts (xy 70 1))))
  (generated (uuid "x") (type tuning_pattern) (base_line (pts (xy 55 55) (xy 56 56))))
  (gr_poly (pts (xy 1 1) (xy 1 2) (xy 2 2)) (layer "Edge.Cuts"))
)
'''
SYNTH_X = [100500000, -1, 2147483647, -2147483648, 74123456, 12000000, 100000,
           3250000, 3250000, 9900000, 9800000, 33300000, 33400000, 3250000, 3250000]


def selftest() -> None:
    for dec in (StreamDecoder(), SpanDecoder()):
        r = dec.decode(SYNTH)
        assert list(r["xs"]) == SYNTH_X, (type(dec).__name__, list(r["xs"]))
        assert r["version"] == 20221018
    sp = SpanDecoder().decode(SYNTH)
    assert sp["filled_polygons"] == 5 and sp["noncopper_filled_polygons_ignored"] == 3, sp
    assert sp["noncopper_fill_vertices_ignored"] == 4, sp
    sr = StreamDecoder().decode(SYNTH)
    st = sr["stats"]
    assert st["top_zones"] == 6 and st["filled_polygons"] == 5, st
    assert st["noncopper_filled_polygons_ignored"] == 3, st
    assert st["noncopper_fill_vertices_ignored"] == 4, st
    assert st["repeated_polygon_vertices"] == 2, st
    assert st["footprint_zones_ignored"] == 1 and st["teardrop_filled_polygons"] == 1, st
    assert st["keepout_zones"] == 1, st
    assert sr["layer_vertex_counts"] == {"B.Cu": 2, "F.Cu": 9, "In1.Cu": 4}, sr["layer_vertex_counts"]
    bad_cases = {
        "arc_in_fill": SYNTH.replace(b"(xy 12 6)", b"(arc (start 1 1) (mid 2 2) (end 3 3))"),
        "seven_decimals": SYNTH.replace(b"(xy 12 6)", b"(xy 12.0000001 6)"),
        "exponent": SYNTH.replace(b"(xy 12 6)", b"(xy 1.2e1 6)"),
        "three_values": SYNTH.replace(b"(xy 12 6)", b"(xy 12 6 7)"),
        "overflow": SYNTH.replace(b"(xy 12 6)", b"(xy 2147.483648 6)"),
        "truncated": SYNTH[:-40],
        "trailing": SYNTH + b"(x)",
        "fill_without_layer": SYNTH.replace(b'(filled_polygon (layer "B.Mask") (pts (xy 70 1)))',
                                            b'(filled_polygon (pts (xy 70 1)))'),
        "fill_two_layers": SYNTH.replace(b'(filled_polygon (layer "F.SilkS") (pts',
                                         b'(filled_polygon (layer "F.SilkS") (layer "F.Cu") (pts'),
        "layer_two_names": SYNTH.replace(b'(filled_polygon (layer "F.SilkS") (pts',
                                         b'(filled_polygon (layer "F.SilkS" "F.Cu") (pts'),
    }
    assert all(v != SYNTH for v in bad_cases.values())
    for name, blob in bad_cases.items():
        for dec in (StreamDecoder(), SpanDecoder()):
            try:
                dec.decode(blob)
            except DecodeError:
                continue
            raise AssertionError(f"{type(dec).__name__} accepted bad case {name}")
    for s, v in [(b"0", 0), (b"-0.5", -500000), (b"192.000001", 192000001), (b"7.05", 7050000)]:
        assert mm_to_nm_str(s) == v == mm_to_nm_decimal(s), s
    print(f"selftest ok: both decoders agree on synthetic board; {len(bad_cases)} malformed cases rejected; "
          "mask/silk fills excluded, In1.Cu fills included")


# --------------------------------------------------------------------------
# shared policy
# --------------------------------------------------------------------------
def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def containment(a: collections.Counter, a_len: int, b: collections.Counter) -> float:
    if a_len == 0:
        return 0.0
    hit = 0
    get = b.get
    for v, c in a.items():
        bc = get(v)
        if bc:
            hit += c if c < bc else bc
    return hit / a_len


def apply_policy(decoded: list[tuple[dict, dict]], log) -> list[dict]:
    """decoded: list of (source_row, result) in sources order. Returns decisions."""
    decisions = []
    survivors = []
    seen_hash = {}
    for row, res in decoded:
        d = {"repo": row["repo"], "path": row["path"], "version": res["version"],
             "values": len(res["xs"])}
        if res["version"] is None or res["version"] < MIN_VERSION:
            d["decision"] = "old_format"
        elif len(res["xs"]) == 0:
            d["decision"] = "no_fill"
        elif len(res["xs"]) < MIN_VALUES:
            d["decision"] = "too_few_values"
        else:
            h = hashlib.sha256(res["xs"].tobytes()).hexdigest()
            d["sha256"] = h
            if h in seen_hash:
                d["decision"] = "identical"
                d["matched"] = seen_hash[h]
            else:
                seen_hash[h] = row["repo"]
                d["decision"] = "pending"
                survivors.append((row, res, d))
        decisions.append(d)
    # near-duplicate pass: largest boards first, then repo name
    survivors.sort(key=lambda t: (-len(t[1]["xs"]), t[0]["repo"]))
    kept: list[tuple[str, collections.Counter]] = []
    for row, res, d in survivors:
        ca = collections.Counter(res["xs"])
        best, best_repo = 0.0, None
        for repo, cb in kept:
            c = containment(ca, len(res["xs"]), cb)
            if c > best:
                best, best_repo = c, repo
        d["max_containment"] = round(best, 6)
        d["containment_match"] = best_repo
        if best >= NEAR_DUP_CONTAINMENT:
            d["decision"] = "near_duplicate"
        else:
            d["decision"] = "keep"
            kept.append((row["repo"], ca))
        log(f"policy repo={row['repo']} values={len(res['xs'])} max_containment={best:.4f} "
            f"match={best_repo} -> {d['decision']}")
    return decisions


def sample_stats(xs: array.array) -> dict:
    c = collections.Counter(xs)
    top_v, top_n = c.most_common(1)[0]
    zero_steps = sum(1 for i in range(1, len(xs)) if xs[i] == xs[i - 1])
    return {"min": min(xs), "max": max(xs), "distinct": len(c),
            "top_value": top_v, "top_share": round(top_n / len(xs), 6),
            "zero_step_share": round(zero_steps / max(1, len(xs) - 1), 6)}


def paths(args):
    repo_root = Path(args.repo_root)
    data_root = repo_root / args.data_dir
    return {
        "data": data_root,
        "src": data_root / "downloads" / DATASET_ID / "repos",
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def load_board(src: Path, row: dict) -> bytes:
    f = src / row["repo"] / row["path"]
    data = f.read_bytes()
    if len(data) != int(row["size_bytes"]):
        raise DecodeError(f"size mismatch for {f}")
    return data


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def cmd_build(args) -> int:
    p = paths(args)
    rows = [r for r in read_sources(Path(args.sources)) if r["kind"] == "board"]
    dec = StreamDecoder()
    decoded = []
    for row in rows:
        data = load_board(p["src"], row)
        res = dec.decode(data)
        print(f"decoded repo={row['repo']} version={res['version']} values={len(res['xs'])} "
              f"stats={json.dumps(res['stats'], sort_keys=True)}", flush=True)
        decoded.append((row, res))
    decisions = apply_policy(decoded, lambda m: print(m, flush=True))
    by_repo = {row["repo"]: (row, res) for row, res in decoded}
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].parent.mkdir(parents=True, exist_ok=True)
    total_vals = total_bytes = 0
    with p["index"].open("w", encoding="utf-8") as fh:
        for d in decisions:
            if d["decision"] != "keep":
                continue
            row, res = by_repo[d["repo"]]
            xs = res["xs"]
            out = p["samples"] / f"{row['repo']}.bin"
            buf = array.array("i", xs)
            if sys.byteorder != "little":
                buf.byteswap()
            out.write_bytes(buf.tobytes())
            st = sample_stats(xs)
            rec = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(p["data"])),
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": 4 * len(xs),
                "value_count": len(xs), "sha256": hashlib.sha256(buf.tobytes()).hexdigest(),
                "source_repo": f"antmicro/{row['repo']}", "source_commit": row["commit"],
                "source_path": row["path"], "source_git_blob_sha1": row["git_blob_sha1"],
                "kicad_file_version": res["version"],
                "zones": res["stats"].get("top_zones", 0),
                "filled_polygons": res["stats"].get("filled_polygons", 0),
                "teardrop_filled_polygons": res["stats"].get("teardrop_filled_polygons", 0),
                "noncopper_filled_polygons_ignored": res["stats"].get("noncopper_filled_polygons_ignored", 0),
                "noncopper_fill_vertices_ignored": res["stats"].get("noncopper_fill_vertices_ignored", 0),
                "repeated_polygon_vertex_share": round(
                    res["stats"].get("repeated_polygon_vertices", 0) / len(xs), 6),
                **st,
            }
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
            total_vals += len(xs)
            total_bytes += 4 * len(xs)
    for d in decisions:
        if d["repo"] in by_repo:
            res = by_repo[d["repo"]][1]
            d["stats"] = res["stats"]
            d["layer_vertex_counts"] = res["layer_vertex_counts"]
    p["filtered"].write_text(json.dumps({"dataset_id": DATASET_ID, "decisions": decisions},
                                        indent=1, sort_keys=True) + "\n")
    kept = sum(1 for d in decisions if d["decision"] == "keep")
    ncv = sum(r["stats"].get("noncopper_fill_vertices_ignored", 0) for _, r in decoded)
    rpv = sum(r["stats"].get("repeated_polygon_vertices", 0) for _, r in decoded)
    print(f"noncopper_fill_vertices_ignored_total={ncv} repeated_polygon_vertices_total={rpv}")
    tally = collections.Counter(d["decision"] for d in decisions)
    print(f"build summary boards={len(rows)} kept={kept} values={total_vals} bytes={total_bytes} "
          f"decisions={dict(tally)}")
    if kept == 0:
        raise SystemExit("no board kept")
    return 0


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------
def cmd_verify(args) -> int:
    p = paths(args)
    rows = [r for r in read_sources(Path(args.sources)) if r["kind"] == "board"]
    dec = SpanDecoder()
    decoded = []
    for row in rows:
        data = load_board(p["src"], row)
        res = dec.decode(data)
        print(f"re-decoded repo={row['repo']} version={res['version']} values={len(res['xs'])} "
              f"zones={res['zones']} filled_polygons={res['filled_polygons']} "
              f"noncopper_vertices_ignored={res['noncopper_fill_vertices_ignored']}", flush=True)
        decoded.append((row, res))
    decisions = apply_policy(decoded, lambda m: print(m, flush=True))
    expected = {d["repo"]: d for d in decisions if d["decision"] == "keep"}
    by_repo = {row["repo"]: res["xs"] for row, res in decoded}
    span_res = {row["repo"]: res for row, res in decoded}

    index =[json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    errors = []
    if {Path(r["sample_path"]).stem for r in index} != set(expected):
        errors.append(f"index boards {sorted(Path(r['sample_path']).stem for r in index)} "
                      f"!= expected {sorted(expected)}")
    on_disk = {f.stem for f in p["samples"].glob("*.bin")}
    if on_disk != set(expected):
        errors.append(f"sample files {sorted(on_disk)} != expected {sorted(expected)}")
    total_vals = total_bytes = 0
    counts = []
    for r in index:
        repo = Path(r["sample_path"]).stem
        if repo not in by_repo:
            continue
        want = array.array("i", by_repo[repo])
        if sys.byteorder != "little":
            want.byteswap()
        f = p["data"] / r["sample_path"]
        got = f.read_bytes()
        if got != want.tobytes():
            errors.append(f"{repo}: sample bytes differ from independent re-decode")
            continue
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                errors.append(f"{repo}: index {k}={r.get(k)!r} expected {v!r}")
        n = len(want)
        if r.get("value_count") != n or r.get("sample_size_bytes") != 4 * n or len(got) != 4 * n:
            errors.append(f"{repo}: value_count/sample_size mismatch")
        if r.get("sha256") != hashlib.sha256(got).hexdigest():
            errors.append(f"{repo}: sha256 mismatch")
        xs = by_repo[repo]
        sres = span_res[repo]
        for k in ("noncopper_filled_polygons_ignored", "noncopper_fill_vertices_ignored"):
            if r.get(k) != sres[k]:
                errors.append(f"{repo}: index {k}={r.get(k)} independent recount {sres[k]}")
        if r.get("filled_polygons") != sres["filled_polygons"]:
            errors.append(f"{repo}: index filled_polygons={r.get('filled_polygons')} "
                          f"independent copper recount {sres['filled_polygons']}")
        rshare = round(sres["repeated_polygon_vertices"] / len(xs), 6)
        if r.get("repeated_polygon_vertex_share") != rshare:
            errors.append(f"{repo}: repeated_polygon_vertex_share {r.get('repeated_polygon_vertex_share')} "
                          f"!= recount {rshare}")
        st = sample_stats(xs)
        for k in ("min", "max", "distinct", "top_share"):
            if r.get(k) != st[k]:
                errors.append(f"{repo}: index {k}={r.get(k)} recomputed {st[k]}")
        if st["distinct"] < MIN_DISTINCT:
            errors.append(f"{repo}: degenerate ({st['distinct']} distinct values)")
        if st["top_share"] >= FILL_LIMIT:
            errors.append(f"{repo}: one value fills {st['top_share']:.2%}")
        if st["min"] == st["max"]:
            errors.append(f"{repo}: constant sample")
        total_vals += n
        total_bytes += len(got)
        counts.append(n)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        errors.append(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                      f"!= realized {len(index)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2] if counts else 0
    if not (total_vals >= 10_000 or total_bytes >= 100_000) or median < 1000:
        errors.append(f"below floor: values={total_vals} bytes={total_bytes} median={median}")
    if errors:
        for e in errors:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} error(s)")
    print(f"verify ok samples={len(index)} values={total_vals} bytes={total_bytes} median_values={median}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("build", "verify", "decode"):
        sp = sub.add_parser(name)
        if name == "decode":
            sp.add_argument("files", nargs="+")
            sp.add_argument("--decoder", choices=["stream", "span"], default="stream")
            sp.add_argument("--out-dir")
            continue
        sp.add_argument("--repo-root", required=True)
        sp.add_argument("--data-dir", required=True)
        sp.add_argument("--sources", required=True)
        if name == "verify":
            sp.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
        return 0
    if args.cmd == "decode":  # debugging helper: decode loose files
        dec = StreamDecoder() if args.decoder == "stream" else SpanDecoder()
        for f in args.files:
            res = dec.decode(Path(f).read_bytes())
            xs = res["xs"]
            extra = {k: v for k, v in res.items() if k != "xs"}
            print(f, len(xs), json.dumps(extra, sort_keys=True, default=str),
                  json.dumps(sample_stats(xs)) if xs else "")
            if args.out_dir:
                Path(args.out_dir).mkdir(parents=True, exist_ok=True)
                (Path(args.out_dir) / (Path(f).stem + ".bin")).write_bytes(xs.tobytes())
        return 0
    return cmd_build(args) if args.cmd == "build" else cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main())
