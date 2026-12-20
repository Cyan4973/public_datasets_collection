"""Validation helpers called by download.sh (no network I/O here).

Subcommands:
  study <S-BIAD3605.json>
  filelist <File_list.json> <selection.tsv>
  curlcfg <selection.tsv> <file_name> <base_url> <user_agent> <out_dir>   (prints a curl -K config)
  headers <selection.tsv> <file_name> <file_dir>
  range <dumped_headers> <start> <end> <total_size> <etag>
  bulk <selection.tsv> <file_name> <file_dir>
"""
import hashlib
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mat5  # noqa: E402
import schema  # noqa: E402

EXPECTED_FILES = 44
TREATMENTS = {"DMSO": 8, "dTAG": 15, "Ctrl": 10, "RanT24N": 11}


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_selection(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = None
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            rows.append(dict(zip(header, parts)))
    for r in rows:
        for key in ("file_size", "n", "k", "hdr_bytes", "itr_last_offset", "dcr_last_offset", "vld_offset"):
            r[key] = int(r[key])
        r["frags"] = [tuple(int(x) for x in item.split(":")) for item in r["hdr_spec"].split(",")]
    return rows


def row_for(sel, name):
    for r in load_selection(sel):
        if r["file_name"] == name:
            return r
    die(f"{name} not in selection")


def stem(name):
    return name[:-4] if name.endswith(".mat") else name


def bulk_ranges(r):
    return {"itr_last.i32le": (r["itr_last_offset"], r["n"] * 4),
            "dcr_last.f64le": (r["dcr_last_offset"], r["n"] * 8),
            "vld.u8": (r["vld_offset"], r["n"])}


def cmd_study(path):
    d = json.load(open(path, encoding="utf-8"))
    attrs = {}

    def walk(x):
        if isinstance(x, dict):
            if "name" in x and "value" in x:
                attrs.setdefault(x["name"], []).append(str(x["value"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(d)
    if d.get("accno") != "S-BIAD3605":
        die("study accession is not S-BIAD3605")
    if "CC BY 4.0" not in attrs.get("License", []):
        die(f"license attribute changed: {attrs.get('License')}")
    if "10.6019/S-BIAD3605" not in attrs.get("DOI", []):
        die("study DOI missing")
    if not any("MINFLUX" in v for v in attrs.get("Imaging instrument", [])):
        die("imaging instrument no longer names MINFLUX")
    if not any("avalanche photodiodes" in v for v in attrs.get("Image acquisition parameters", [])):
        die("acquisition parameters no longer describe the two-APD detection")
    print("study_ok accno=S-BIAD3605 license='CC BY 4.0' doi=10.6019/S-BIAD3605")


def cmd_filelist(path, sel):
    entries = json.load(open(path, encoding="utf-8"))
    listed = {e["path"]: e for e in entries if e["path"].endswith(".mat")}
    rows = load_selection(sel)
    if len(listed) != EXPECTED_FILES or len(rows) != EXPECTED_FILES:
        die(f"expected {EXPECTED_FILES} .mat files, listing has {len(listed)}, selection {len(rows)}")
    counts = {}
    for r in rows:
        e = listed.get(r["rel_path"])
        if e is None:
            die(f"{r['rel_path']} missing from File_list.json")
        attrs = {a["name"]: a["value"] for a in e.get("attributes", [])}
        if int(e["size"]) != r["file_size"] or attrs.get("Treatment") != r["treatment"] or attrs.get("Type") != "raw_data":
            die(f"file list entry changed for {r['rel_path']}")
        if not r["rel_path"].startswith(f"MINFLUX/{r['treatment']}/raw/"):
            die(f"unexpected path {r['rel_path']}")
        counts[r["treatment"]] = counts.get(r["treatment"], 0) + 1
    if counts != TREATMENTS:
        die(f"treatment counts {counts} != {TREATMENTS}")
    print(f"filelist_ok files={len(rows)} treatments={counts}")


def cmd_curlcfg(sel, name, base, ua, out_dir):
    r = row_for(sel, name)
    url = base.rstrip("/") + "/" + r["rel_path"]
    lines = []
    for i, (o, ln) in enumerate(r["frags"]):
        if i:
            lines.append("next")
        lines += ["fail", "silent", "show-error", "location", f'user-agent = "{ua}"',
                  "retry = 6", "retry-delay = 5", "retry-all-errors", "max-time = 120",
                  f'range = "{o}-{o + ln - 1}"', f'output = "{out_dir}/frag{i:03d}.part"', f'url = "{url}"']
    print("\n".join(lines))


def cmd_headers(sel, name, fdir):
    r = row_for(sel, name)
    blob = b""
    pieces = []
    for i, (o, ln) in enumerate(r["frags"]):
        p = os.path.join(fdir, f"frag{i:03d}.part")
        if not os.path.exists(p) or os.path.getsize(p) != ln:
            die(f"{name}: header fragment {i} ({o}+{ln}) missing or wrong length")
        pieces.append(p)
        blob += open(p, "rb").read()
    if len(blob) != r["hdr_bytes"] or hashlib.sha256(blob).hexdigest() != r["hdr_sha256"]:
        die(f"{name}: header fragments SHA-256 mismatch")
    check_structure(r, blob)
    with open(os.path.join(fdir, "headers.bin.part"), "wb") as f:
        f.write(blob)
    os.replace(os.path.join(fdir, "headers.bin.part"), os.path.join(fdir, "headers.bin"))
    for p in pieces:
        os.remove(p)
    print(f"headers_ok {stem(name)} fragments={len(r['frags'])} bytes={len(blob)}")


def fragments_from_blob(r, blob):
    frags, pos = {}, 0
    for o, ln in r["frags"]:
        frags[o] = blob[pos:pos + ln]
        pos += ln
    return frags


def check_structure(r, blob):
    sr = mat5.SparseReader(fragments_from_blob(r, blob), r["file_size"])
    try:
        w = schema.walk(sr, r["file_size"])
    except mat5.MatError as e:
        die(f"{r['file_name']}: MAT structure refused: {e}")
    got = (w["n"], w["k"], w["itr_last"][0], w["dcr_last"][0], w["vld"][0], w["frags"])
    want = (r["n"], r["k"], r["itr_last_offset"], r["dcr_last_offset"], r["vld_offset"], r["frags"])
    if got != want:
        die(f"{r['file_name']}: walked structure differs from selection pin")
    return w


def cmd_range(hdr_path, start, end, total, etag):
    text = open(hdr_path, encoding="latin-1").read()
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    last = blocks[-1] if blocks else ""
    status = re.match(r"HTTP/\S+\s+(\d+)", last)
    if not status or status.group(1) != "206":
        die(f"range {start}-{end}: final HTTP status is not 206")
    cr = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not cr or (int(cr.group(1)), int(cr.group(2)), int(cr.group(3))) != (int(start), int(end), int(total)):
        die(f"range {start}-{end}: Content-Range mismatch ({cr.group(0) if cr else 'missing'})")
    et = re.search(r'(?im)^etag:\s*"?([^"\r\n]*)"?\s*$', last)
    if not et or et.group(1) != etag:
        die(f"range {start}-{end}: ETag {et.group(1) if et else 'missing'} != pinned {etag}")


def cmd_bulk(sel, name, fdir):
    r = row_for(sel, name)
    for fn, (_o, ln) in bulk_ranges(r).items():
        p = os.path.join(fdir, fn)
        if not os.path.exists(p) or os.path.getsize(p) != ln:
            die(f"{name}: {fn} missing or wrong length")
    itr = schema.unpack_le("i", open(os.path.join(fdir, "itr_last.i32le"), "rb").read())
    if set(itr) != {9}:
        die(f"{name}: final-iteration itr column is not all 9: {sorted(set(itr))[:5]}")
    vld = open(os.path.join(fdir, "vld.u8"), "rb").read()
    if set(vld) - {0, 1}:
        die(f"{name}: vld has values other than 0/1")
    dcr = schema.unpack_le("d", open(os.path.join(fdir, "dcr_last.f64le"), "rb").read())
    good = [x for x, v in zip(dcr, vld) if v]
    bad = [x for x in good if not (math.isfinite(x) and 0.0 <= x <= 1.0)]
    if bad:
        die(f"{name}: {len(bad)} valid localizations with non-finite or out-of-range dcr (e.g. {bad[:3]})")
    if len(good) < 1000 or len(set(good)) < 50:
        die(f"{name}: degenerate final-iteration dcr ({len(good)} valid, {len(set(good))} distinct)")
    print(f"bulk_ok {stem(name)} n={r['n']} valid={len(good)} dcr_min={min(good):.6f} dcr_max={max(good):.6f}")


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "study":
        cmd_study(*args)
    elif cmd == "filelist":
        cmd_filelist(*args)
    elif cmd == "curlcfg":
        cmd_curlcfg(*args)
    elif cmd == "headers":
        cmd_headers(*args)
    elif cmd == "range":
        cmd_range(*args)
    elif cmd == "bulk":
        cmd_bulk(*args)
    else:
        die(f"unknown subcommand {cmd}")


if __name__ == "__main__":
    main()
