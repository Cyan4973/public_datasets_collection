#!/usr/bin/env python3
"""Validation / selection helper for the FDM-gcodes X-axis recipe (stdlib only).

Subcommands
  derive        metadata prefix + tar member walk -> selection.tsv (discover.sh)
  check-meta    validate the metadata.jsonl prefix and re-derive the eligible
                model list; it must equal the pinned selection.tsv
  check-api     validate the HF tree listing (shard sizes) and README licence text
  check-range   validate a 206 response (status, Content-Range, length)
  check-header  validate the tar header(s) of a non-selected (over-cap) member
  extract       validate a fetched [header .. settings.json] range and write the
                G-code and its settings.json sidecar
  final-check   every selected member present, complete, size/sha256 as pinned
"""
import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fdm_tar  # noqa: E402
import gcode_x  # noqa: E402

LICENSES = ("Creative Commons \u2014 Attribution", "Creative Commons \u2014 Public Domain")
SIZE_CAP = 20_000_000
SIZE_FLOOR = 100_000
META_TOTAL = 191_606_821
README_QUOTE = "The `.gcode` files inherit the licenses of their parent 3D models."
SEL_COLS = ["shard", "model_id", "status", "license", "source_url", "member",
            "header_offset", "data_offset", "size", "settings_member",
            "settings_data_offset", "settings_size", "range_end", "gcode_sha256"]


def die(msg: str) -> None:
    sys.stderr.write(f"FATAL: {msg}\n")
    raise SystemExit(1)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_selection(path: str):
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    if lines[0].split("\t") != SEL_COLS:
        die(f"unexpected selection header in {path}")
    rows = []
    for ln in lines[1:]:
        if ln:
            r = dict(zip(SEL_COLS, ln.split("\t")))
            if r["gcode_sha256"] == "-":  # "-" = not fetched (excluded rows)
                r["gcode_sha256"] = ""
            rows.append(r)
    return rows


def shard_names(first: int, last: int):
    return [f"gcodes_{i:04d}.tar" for i in range(first, last + 1)]


def eligible_from_meta(meta_path: str, first: int, last: int):
    """Rows of the metadata prefix -> list of (shard, model_id, license, url, v0)."""
    with open(meta_path, "rb") as f:
        data = f.read()
    if not data.endswith(b"\n"):
        die("metadata prefix does not end at a row boundary")
    wanted = shard_names(first, last)
    seen_shards = []
    out = []
    lic_counts = {}
    for ln in data.split(b"\n")[:-1]:
        r = json.loads(ln)
        s = r["shard_file"]
        if not seen_shards or seen_shards[-1] != s:
            if s in seen_shards:
                die(f"metadata rows for {s} are not contiguous")
            seen_shards.append(s)
        lic_counts[r["license"]] = lic_counts.get(r["license"], 0) + 1
        if r["license"] not in LICENSES:
            continue
        mid = r["model_id"]
        if r["source"] != f"https://www.printables.com/model/{mid}":
            die(f"unexpected source URL for model {mid}: {r['source']}")
        v0 = [p for p in r["gcode_paths"] if p.endswith("__v0.gcode")]
        if len(v0) > 1:
            die(f"model {mid} lists several __v0.gcode paths")
        for p in r["gcode_paths"]:
            if not p.startswith(f"{mid}/gcode/"):
                die(f"model {mid} gcode path outside its folder: {p}")
        out.append((s, mid, r["license"], r["source"], v0[0] if v0 else ""))
    if seen_shards != wanted:
        die(f"metadata prefix covers {seen_shards[:3]}..{seen_shards[-3:]}, expected {wanted[0]}..{wanted[-1]}")
    return out, lic_counts


def cmd_derive(a):
    elig, lic = eligible_from_meta(a.meta, a.first, a.last)
    members = {}
    order = {}
    with open(a.members, encoding="utf-8") as f:
        next(f)
        rows = [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
    for i, (shard, name, doff, size, hoff) in enumerate(rows):
        members[(shard, name)] = (int(doff), int(size), int(hoff))
        order[(shard, name)] = i
    with open(a.out, "w", encoding="utf-8") as fo:
        fo.write("\t".join(SEL_COLS) + "\n")
        for shard, mid, licname, url, v0 in elig:
            base = {"shard": shard, "model_id": mid, "license": licname, "source_url": url,
                    "member": v0, "header_offset": "", "data_offset": "", "size": "",
                    "settings_member": "", "settings_data_offset": "", "settings_size": "",
                    "range_end": "", "gcode_sha256": ""}
            if not v0:
                base["status"] = "no_v0_variant"
            elif (shard, v0) not in members:
                base["status"] = "v0_missing_in_tar"
            else:
                doff, size, hoff = members[(shard, v0)]
                base.update(header_offset=hoff, data_offset=doff, size=size)
                nxt_i = order[(shard, v0)] + 1
                sname, sdoff, ssize, _ = rows[nxt_i][1], int(rows[nxt_i][2]), int(rows[nxt_i][3]), 0
                if sname != v0[:-len(".gcode")] + ".settings.json":
                    die(f"member after {v0} is {sname}, not its settings.json")
                base.update(settings_member=sname, settings_data_offset=sdoff, settings_size=ssize,
                            range_end=sdoff + ssize - 1)
                if size > SIZE_CAP:
                    base["status"] = "over_size_cap"
                elif size < SIZE_FLOOR:
                    base["status"] = "under_size_floor"
                else:
                    base["status"] = "selected"
            if base["status"] != "selected":
                base["gcode_sha256"] = "-"  # never fetched; avoids trailing tabs
            fo.write("\t".join(str(base[c]) for c in SEL_COLS) + "\n")
    sys.stderr.write(f"licence counts in prefix: {lic}\n")


def cmd_check_meta(a):
    size = os.path.getsize(a.meta)
    if size != a.size:
        die(f"metadata prefix size {size} != pinned {a.size}")
    got = sha256_file(a.meta)
    if got != a.sha256:
        die(f"metadata prefix sha256 {got} != pinned {a.sha256}")
    elig, lic = eligible_from_meta(a.meta, a.first, a.last)
    sel = read_selection(a.selection)
    pinned = [(r["shard"], r["model_id"], r["license"], r["source_url"], r["member"]) for r in sel]
    if pinned != elig:
        die("selection.tsv does not match the eligible models re-derived from metadata")
    for r in sel:
        if r["status"] == "selected" and not SIZE_FLOOR <= int(r["size"]) <= SIZE_CAP:
            die(f"selected member outside size window: {r['member']}")
        if r["status"] == "under_size_floor" and int(r["size"]) >= SIZE_FLOOR:
            die(f"under_size_floor member not under floor: {r['member']}")
        if r["status"] == "over_size_cap" and int(r["size"]) <= SIZE_CAP:
            die(f"over_size_cap member under cap: {r['member']}")
    n_sel = sum(r["status"] == "selected" for r in sel)
    print(f"metadata_ok rows_licence_counts={json.dumps(lic, ensure_ascii=False)} eligible={len(elig)} selected={n_sel}")


def cmd_check_api(a):
    with open(a.tree, encoding="utf-8") as f:
        tree = json.load(f)
    sizes = {e["path"].rsplit("/", 1)[-1]: e["size"] for e in tree if e.get("type") == "file"}
    with open(a.shards, encoding="utf-8") as f:
        next(f)
        for ln in f:
            if not ln.strip():
                continue
            name, size, lfs = ln.rstrip("\n").split("\t")
            e = [x for x in tree if x["path"] == f"data/{name}"]
            if not e or e[0]["size"] != int(size) or e[0].get("lfs", {}).get("oid") != lfs:
                die(f"HF tree entry for {name} does not match pinned size/sha256")
    with open(a.readme, encoding="utf-8") as f:
        txt = f.read()
    if README_QUOTE not in txt or "license` column" not in txt:
        die("README licence-inheritance statement not found")
    print(f"api_ok shards={len(sizes)} readme_ok")


def parse_range_headers(path: str):
    with open(path, encoding="latin-1") as f:
        blocks = [b for b in re.split(r"\r?\n\r?\n", f.read()) if b.strip()]
    last = blocks[-1].splitlines()
    status = last[0].split()
    hdr = {}
    for ln in last[1:]:
        k, _, v = ln.partition(":")
        hdr[k.strip().lower()] = v.strip()
    return int(status[1]), hdr


def cmd_check_range(a):
    code, hdr = parse_range_headers(a.headers)
    if code != 206:
        die(f"expected HTTP 206, got {code}")
    m = re.match(r"bytes (\d+)-(\d+)/(\d+)", hdr.get("content-range", ""))
    if not m or (int(m.group(1)), int(m.group(2)), int(m.group(3))) != (a.start, a.end, a.total):
        die(f"Content-Range {hdr.get('content-range')} != bytes {a.start}-{a.end}/{a.total}")
    if os.path.getsize(a.file) != a.end - a.start + 1:
        die("range body length mismatch")


def walk_local(data: bytes, base: int, count: int):
    """First `count` members of a fetched range starting at header offset base."""
    def rd(off, length):
        s = off - base
        if s < 0 or s + length > len(data):
            raise fdm_tar.TarError("read outside fetched range")
        return data[s:s + length]
    out = []
    for m in fdm_tar.walk(rd, base + len(data), start=base):
        out.append(m)
        if len(out) == count:
            break
    return out


def cmd_check_header(a):
    with open(a.file, "rb") as f:
        data = f.read()
    hoff = int(a.header_offset)
    got = walk_local(data, hoff, 1)
    if len(got) != 1 or got[0] != (a.member, int(a.data_offset), int(a.size), hoff):
        die(f"tar header mismatch for {a.member}: got {got}")
    print(f"header_ok {a.member} size={a.size}")


def cmd_extract(a):
    sel = {r["member"]: r for r in read_selection(a.selection)}
    r = sel.get(a.member)
    if not r or r["status"] != "selected":
        die(f"{a.member} is not a selected member")
    with open(a.range_file, "rb") as f:
        data = f.read()
    hoff = int(r["header_offset"])
    if len(data) != int(r["range_end"]) - hoff + 1:
        die("range length mismatch")
    ms = walk_local(data, hoff, 2)
    want = [(r["member"], int(r["data_offset"]), int(r["size"])),
            (r["settings_member"], int(r["settings_data_offset"]), int(r["settings_size"]))]
    if [(n, d, s) for n, d, s, _ in ms[:2]] != want:
        die(f"tar members in range {[(n, d, s) for n, d, s, _ in ms[:2]]} != pinned {want}")
    g0 = int(r["data_offset"]) - hoff
    gcode = data[g0:g0 + int(r["size"])]
    s0 = int(r["settings_data_offset"]) - hoff
    settings = data[s0:s0 + int(r["settings_size"])]
    try:
        js = json.loads(settings)
    except ValueError:
        die(f"settings.json for {a.member} is not JSON")
    if not isinstance(js, dict) or "printer_profile" not in js:
        die(f"settings.json for {a.member} lacks printer_profile")
    try:
        gcode_x.check_envelope(gcode)
    except gcode_x.GcodeError as exc:
        die(f"{a.member}: {exc}")
    digest = hashlib.sha256(gcode).hexdigest()
    if r["gcode_sha256"] and digest != r["gcode_sha256"]:
        die(f"{a.member}: sha256 {digest} != pinned {r['gcode_sha256']}")
    stem = f"{r['shard'][:-4]}__{r['model_id']}"
    os.makedirs(a.out_dir, exist_ok=True)
    for suffix, payload in ((".gcode", gcode), (".settings.json", settings)):
        tmp = os.path.join(a.out_dir, stem + suffix + ".part")
        with open(tmp, "wb") as f:
            f.write(payload)
        os.replace(tmp, os.path.join(a.out_dir, stem + suffix))
    print(f"extracted {stem} size={len(gcode)} sha256={digest}")


def cmd_final_check(a):
    sel = [r for r in read_selection(a.selection) if r["status"] == "selected"]
    expect = set()
    total = 0
    for r in sel:
        stem = f"{r['shard'][:-4]}__{r['model_id']}"
        g = os.path.join(a.out_dir, stem + ".gcode")
        s = os.path.join(a.out_dir, stem + ".settings.json")
        expect.update({stem + ".gcode", stem + ".settings.json"})
        if not (os.path.isfile(g) and os.path.isfile(s)):
            die(f"missing {stem}")
        if os.path.getsize(g) != int(r["size"]) or os.path.getsize(s) != int(r["settings_size"]):
            die(f"size mismatch for {stem}")
        if r["gcode_sha256"] and sha256_file(g) != r["gcode_sha256"]:
            die(f"sha256 mismatch for {stem}")
        with open(g, "rb") as f:
            gcode_x.check_envelope(f.read())
        total += int(r["size"])
    extra = sorted(set(os.listdir(a.out_dir)) - expect) if os.path.isdir(a.out_dir) else []
    if extra:
        if a.prune:
            for e in extra:
                os.remove(os.path.join(a.out_dir, e))
                print(f"pruned {e}")
        else:
            die(f"unexpected files in {a.out_dir}: {extra[:5]}")
    print(f"final_ok members={len(sel)} gcode_bytes={total}")


def cmd_prune(a):
    if not os.path.isdir(a.out_dir):
        return
    sel = [r for r in read_selection(a.selection) if r["status"] == "selected"]
    keep = set()
    for r in sel:
        stem = f"{r['shard'][:-4]}__{r['model_id']}"
        keep.update({stem + ".gcode", stem + ".settings.json"})
    for e in sorted(os.listdir(a.out_dir)):
        if e not in keep:
            os.remove(os.path.join(a.out_dir, e))
            print(f"pruned {e}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("derive")
    p.add_argument("--meta", required=True)
    p.add_argument("--members", required=True)
    p.add_argument("--first", type=int, required=True)
    p.add_argument("--last", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_derive)
    p = sub.add_parser("check-meta")
    for k in ("--meta", "--sha256", "--selection"):
        p.add_argument(k, required=True)
    for k in ("--size", "--first", "--last"):
        p.add_argument(k, type=int, required=True)
    p.set_defaults(fn=cmd_check_meta)
    p = sub.add_parser("check-api")
    for k in ("--tree", "--shards", "--readme"):
        p.add_argument(k, required=True)
    p.set_defaults(fn=cmd_check_api)
    p = sub.add_parser("check-range")
    p.add_argument("--headers", required=True)
    p.add_argument("--file", required=True)
    for k in ("--start", "--end", "--total"):
        p.add_argument(k, type=int, required=True)
    p.set_defaults(fn=cmd_check_range)
    p = sub.add_parser("check-header")
    for k in ("--file", "--member", "--header-offset", "--data-offset", "--size"):
        p.add_argument(k, required=True)
    p.set_defaults(fn=cmd_check_header)
    p = sub.add_parser("extract")
    for k in ("--selection", "--member", "--range-file", "--out-dir"):
        p.add_argument(k, required=True)
    p.set_defaults(fn=cmd_extract)
    p = sub.add_parser("final-check")
    p.add_argument("--selection", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--prune", action="store_true")
    p.set_defaults(fn=cmd_final_check)
    p = sub.add_parser("prune")
    p.add_argument("--selection", required=True)
    p.add_argument("--out-dir", required=True)
    p.set_defaults(fn=cmd_prune)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
