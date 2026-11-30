#!/usr/bin/env python3
"""Resolve the WA radiometric line-file population on NCI THREDDS (iv65).

Documentation/re-pinning tool, not run by download/build/verify. Uses curl
(the environment's proxy is configured for curl). Writes, under --out:
  catalogs/, das/, dds/  raw metadata responses
  inventory.tsv          one row per *-line-radiometric*.nc file with the
                         attributes used for the regime split
Then `select` applies the pinned selection rules and prints files.tsv rows.
"""
import argparse, os, re, subprocess, sys, xml.etree.ElementTree as ET

CAT = ("https://thredds.nci.org.au/thredds/catalog/iv65/"
       "Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line")
DODS = ("https://thredds.nci.org.au/thredds/dodsC/iv65/"
        "Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line")
NS = {"t": "http://www.unidata.ucar.edu/namespaces/thredds/InvCatalog/v1.0",
      "x": "http://www.w3.org/1999/xlink"}


def curl(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return open(dest, "rb").read()
    tmp = dest + ".part"
    subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "5",
                    "--max-time", "300", "-o", tmp, url], check=True)
    os.replace(tmp, dest)
    return open(dest, "rb").read()


def das_var(das, name):
    m = re.search(r"\n    %s \{\n(.*?)\n    \}" % re.escape(name), das, re.S)
    return m.group(1) if m else None


def das_global(das, key):
    m = re.search(r'\n        String %s "((?:[^"\\]|\\.)*)";' % re.escape(key), das, re.S)
    return m.group(1) if m else ""


def actual_range(block):
    if block is None:
        return None
    m = re.search(r"actual_range (\S+), (\S+);", block)
    return (float(m.group(1)), float(m.group(2))) if m else None


def dds_vars(dds):
    out = {}
    for m in re.finditer(r"^\s+(\w+) (\w+)\[(\w+) = (\d+)\];", dds, re.M):
        out[m.group(2)] = (m.group(1), m.group(3), int(m.group(4)))
    return out


def crawl(out):
    for d in ("catalogs", "das", "dds"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    top = ET.fromstring(curl(CAT + "/catalog.xml", os.path.join(out, "catalogs", "_top.xml")))
    surveys = sorted(r.get("name") for r in top.iter("{%s}catalogRef" % NS["t"]))
    rows = []
    for s in surveys:
        cat = ET.fromstring(curl("%s/%s/catalog.xml" % (CAT, s), os.path.join(out, "catalogs", s + ".xml")))
        for ds in cat.iter("{%s}dataset" % NS["t"]):
            name = ds.get("name")
            if not ds.get("urlPath") or "-line-radiometric" not in name or not name.endswith(".nc"):
                continue
            base = "%s/%s/%s" % (DODS, s, name)
            das = curl(base + ".das", os.path.join(out, "das", name + ".das")).decode("utf-8", "replace")
            dds = curl(base + ".dds", os.path.join(out, "dds", name + ".dds")).decode("utf-8", "replace")
            v = dds_vars(dds)
            row = {"survey": s, "file": name}
            src = das_global(das, "source")
            yrs = re.findall(r"\b(19[5-9]\d|20[0-2]\d)\b", src)
            row["year"] = yrs[-1] if yrs else ""
            row["nasvd"] = "NASVD" in das_global(das, "keywords")
            row["licence"] = das_global(das, "licence")
            row["title"] = das_global(das, "title")
            for var in ("potassium", "uranium", "thorium"):
                t = v.get(var)
                r = actual_range(das_var(das, var))
                row[var + "_type"] = t[0] if t else ""
                row[var + "_n"] = t[2] if t else ""
                row[var + "_min"] = r[0] if r else ""
                row[var + "_max"] = r[1] if r else ""
            rows.append(row)
            print(s, name, row["year"], row["potassium_type"], row["potassium_min"], row["potassium_max"],
                  row["uranium_type"], row["uranium_n"], file=sys.stderr)
    cols = list(rows[0].keys())
    with open(os.path.join(out, "inventory.tsv"), "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    crawl(ap.parse_args().out)
