"""Deterministic mesh selection from the pinned central directory + licenses.txt files.

A member is selected iff
  * its name ends in ``.spm`` and its top-level directory is ``tracks`` or
    ``library`` (karts/ = animated SPMA karts, models/ = power-up items: out);
  * its uncompressed size is >= MIN_USIZE = 16,000 bytes.  Each UV-bearing
    vertex takes at least 16 bytes (12 B position + 4 B UV), so no mesh with
    >= 1,000 UV vertices (the build's per-sample floor) is skipped by this
    prefilter;
  * its own directory holds a DEP-5 ``licenses.txt`` (free-form License.txt /
    license.txt files are not machine-readable and are not used);
  * the LAST ``Files:`` paragraph of that licenses.txt matching the file's
    basename names a permitted license (dep5.classify: CC BY-SA, CC BY, CC0,
    public domain).  A file matched by no ``Files:`` paragraph is governed by
    the header paragraph's package-level ``License:`` (the explicit package
    grant, e.g. the original track meshes of mines/xr591/sandtrack/fortmagma/
    lighthouse whose Files: paragraphs only carve out later additions); it is
    selected iff that header synopsis passes dep5.classify.  Such rows get
    license_source = ``header`` and their attribution credit is
    Upstream-Name + Upstream-Contact (the header has no Copyright field);
    Files:-governed rows get license_source = ``files``.

Usage: mesh_selection.py ENTRIES_JSON MEMBERS_ROOT OUT_TSV
Writes TSV: name, offset, csize, usize, crc32, method, licenses_txt,
license, upstream_name, copyright, license_source.  Prints a summary.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dep5  # noqa: E402

MIN_USIZE = 16000
TOP_DIRS = ("tracks", "library")
HEADER = ["name", "offset", "csize", "usize", "crc32", "method", "licenses_txt",
          "license", "upstream_name", "copyright", "license_source"]


def _clean(s):
    return " ".join(s.replace("\t", " ").split())


def select(ents, members_root):
    lic_paths = sorted(n for n in ents if n.rsplit("/", 1)[-1] == "licenses.txt")
    parsed = {}
    for n in lic_paths:
        with open(os.path.join(members_root, n), encoding="utf-8", errors="replace") as f:
            parsed[os.path.dirname(n)] = dep5.parse(f.read())
    rows, stats = [], {"spm_in_scope": 0, "below_min_usize": 0, "no_licenses_txt": 0,
                       "unmatched": 0, "not_permitted": 0, "selected": 0,
                       "selected_files": 0, "selected_header": 0}
    rejected = []
    for n in sorted(ents):
        e = ents[n]
        if not n.endswith(".spm") or n.split("/", 1)[0] not in TOP_DIRS:
            continue
        stats["spm_in_scope"] += 1
        if e["usize"] < MIN_USIZE:
            stats["below_min_usize"] += 1
            continue
        d = os.path.dirname(n)
        if d not in parsed:
            stats["no_licenses_txt"] += 1
            rejected.append((n, "no_licenses_txt"))
            continue
        lic, src, para = dep5.governing(parsed[d], os.path.basename(n))
        if src not in ("files", "header"):
            stats["unmatched"] += 1
            rejected.append((n, "unmatched"))
            continue
        if not dep5.classify(lic):
            stats["not_permitted"] += 1
            rejected.append((n, "not_permitted:%s:%s" % (src, lic)))
            continue
        head = parsed[d][0]
        upstream = _clean(" ".join(head.get("upstream-name", [""])))
        if src == "files":
            copyright_ = _clean(" / ".join(x for x in para.get("copyright", []) if x))
        else:
            contact = _clean(" / ".join(x for x in head.get("upstream-contact", []) if x))
            copyright_ = _clean("%s; Upstream-Contact: %s" % (upstream, contact)) if contact else upstream
        if not copyright_:
            raise SystemExit("no attribution credit for %s" % n)
        rows.append([n, e["offset"], e["csize"], e["usize"], e["crc"], e["method"],
                     d + "/licenses.txt", _clean(lic), upstream, copyright_, src])
        stats["selected"] += 1
        stats["selected_" + src] += 1
    return rows, stats, rejected


def main():
    ents = {e["name"]: e for e in json.load(open(sys.argv[1]))}
    rows, stats, rejected = select(ents, sys.argv[2])
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        f.write("\t".join(HEADER) + "\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    print("selection: " + " ".join("%s=%d" % kv for kv in stats.items()))
    print("selected compressed bytes=%d uncompressed bytes=%d"
          % (sum(r[2] for r in rows), sum(r[3] for r in rows)))
    if len(sys.argv) > 4:
        with open(sys.argv[4], "w", encoding="utf-8") as f:
            for n, why in rejected:
                f.write("%s\t%s\n" % (n, why))


if __name__ == "__main__":
    main()
