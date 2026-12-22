#!/usr/bin/env python3
"""Author-time AID selection for the NCGC qHTS recipe (used by discover.sh).

Stages: big (SIDCountAll >= 300k) -> columns (project category mlpcn, >= 6
exact 'Activity at <conc> uM' float percent dose-response columns, no
prefixed variants) -> members (central-directory lookup) -> select (400 KB
member prefix: >= 3 values per row, >= 80% 4-decimal share in [1,10), drop
byte-identical depositions) -> every second qualifying AID in ascending order.
"""
import argparse, glob, json, os, re, struct, sys, zlib, csv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qhts  # noqa: E402

ACT = qhts.ACT_RE


def summaries(d):
    out = {}
    for f in sorted(glob.glob(os.path.join(d, "chunk_*.json"))):
        for s in json.load(open(f))["AssaySummaries"]["AssaySummary"]:
            out[s["AID"]] = s
    return out


def stage_big(a):
    s = summaries(a.summ_dir)
    big = sorted(aid for aid, v in s.items() if v.get("SourceName") == "NCGC" and v.get("SIDCountAll", 0) >= 300000)
    open(a.out, "w").write("\n".join(map(str, big)) + "\n")
    print(f"ncgc_aids={len(s)} sid>=300k={len(big)}")


def stage_columns(a):
    s = summaries(a.summ_dir)
    rows = []
    for f in sorted(glob.glob(os.path.join(a.desc_dir, "b*.json"))):
        for c in json.load(open(f))["PC_AssayContainer"]:
            d = c["assay"]["descr"]
            aid = d["aid"]["id"]
            acts = [r for r in d["results"] if "activity at" in r["name"].lower()]
            exact = [r for r in acts if ACT.match(r["name"])]
            if d.get("project_category") != 2 or len(exact) < 6 or len(exact) != len(acts):
                continue
            if any(r.get("unit") != 15 or r.get("type") != 1 or not (r.get("tc") or {}).get("dr_id") for r in exact):
                continue
            lo = ((aid - 1) // 1000) * 1000 + 1
            rows.append((aid, "%07d_%07d.zip" % (lo, lo + 999), len(exact), s[aid]["SIDCountAll"],
                         s[aid]["LastDataChange"]["Year"], s[aid]["Name"].strip()))
    rows.sort()
    with open(a.out, "w") as fh:
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"column_qualified={len(rows)}")


def stage_members(a):
    out = open(a.out, "w")
    cols = [l.rstrip("\n").split("\t") for l in open(a.cols)]
    for z in sorted({c[1] for c in cols}):
        hdr = open(os.path.join(a.tails, z + ".hdr"), encoding="latin1").read()
        total = int(re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", hdr)[-1])
        ents = qhts.parse_central_directory(open(os.path.join(a.tails, z + ".tail"), "rb").read(), total)
        for c in cols:
            if c[1] != z:
                continue
            name = z[:-4] + "/" + c[0] + ".csv.gz"
            e = ents[name]
            out.write(f"{c[0]}\t{z}\t{name}\t{e['lho']}\t{e['csize']}\t{e['usize']}\t{e['crc']:08x}\n")


def prefix_stats(path):
    raw = open(path, "rb").read()
    f = struct.unpack("<IHHHHHIIIHH", raw[:30])
    data = raw[30 + f[9] + f[10]:]
    txt = zlib.decompressobj(31).decompress(zlib.decompressobj(-15).decompress(data)).decode("utf-8", "replace")
    rows = list(csv.reader(txt[:txt.rfind("\n")].split("\n")))
    hdr = rows[0]
    cols = [i for i, h in enumerate(hdr) if ACT.match(h)]
    n = v = n110 = n4 = 0
    first = []
    for r in rows[1:]:
        if not r or not r[0].isdigit():
            continue
        n += 1
        for i in cols:
            t = r[i] if i < len(r) else ""
            if not t:
                continue
            v += 1
            if len(first) < 200:
                first.append(t)
            if 1 <= abs(float(t)) < 10:
                n110 += 1
                n4 += qhts.decimals(t) == 4
    return v / max(n, 1), n4 / max(n110, 1), tuple(first)


def stage_select(a):
    cols = {l.split("\t")[0]: l.rstrip("\n").split("\t") for l in open(a.cols)}
    mem = {l.split("\t")[0]: l.rstrip("\n").split("\t") for l in open(a.members)}
    q, seen = [], {}
    for aid in sorted(cols, key=int):
        vpr, f4, first = prefix_stats(os.path.join(a.pre, aid + ".bin"))
        why = []
        if vpr < 3:
            why.append(f"vpr={vpr:.2f}")
        if f4 < 0.8:
            why.append(f"f4={f4:.3f}")
        if first in seen:
            why.append(f"duplicate of {seen[first]}")
        seen.setdefault(first, aid)
        print(f"{aid}\t{'drop ' + ','.join(why) if why else 'ok'}\tvpr={vpr:.2f}\tf4={f4:.3f}")
        if not why:
            q.append(aid)
    sel = q[::2]
    print(f"qualified={len(q)} pinned_every_second={len(sel)}")
    print("aid\trange_zip\tmember_crc32\tmember_size_bytes\tactivity_columns\tsid_count_all\tlast_data_change_year\tname")
    for aid in sel:
        c, m = cols[aid], mem[aid]
        print(f"{aid}\t{c[1]}\t{m[6]}\t{m[5]}\t{c[2]}\t{c[3]}\t{c[4]}\t{c[5][:90]}")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("big"); p.add_argument("--summ-dir"); p.add_argument("--out")
    p = sp.add_parser("columns"); p.add_argument("--summ-dir"); p.add_argument("--desc-dir"); p.add_argument("--big"); p.add_argument("--out")
    p = sp.add_parser("members"); p.add_argument("--cols"); p.add_argument("--tails"); p.add_argument("--out")
    p = sp.add_parser("select"); p.add_argument("--cols"); p.add_argument("--members"); p.add_argument("--pre")
    a = ap.parse_args()
    {"big": stage_big, "columns": stage_columns, "members": stage_members, "select": stage_select}[a.cmd](a)


if __name__ == "__main__":
    main()
