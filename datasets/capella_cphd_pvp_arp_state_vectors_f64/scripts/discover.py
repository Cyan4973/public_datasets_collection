"""Metadata-only discovery for capella_cphd_pvp_arp_state_vectors_f64.

Network I/O is done with the curl binary (subprocess), never urllib.

1. Fetch the Capella Open Data STAC CPHD collection (collection.json).
2. Keep item names matching CAPELLA_Cnn_SP_CPHD_HH_<2021|2022|2023>...
3. For each item: fetch the STAC item JSON (asset href, platform,
   collection_type), then a 0..32767 range of the .cphd (KVL header + XML
   block; never the PVP or signal blocks), plus the object size / ETag /
   Last-Modified from the response headers.
4. Apply the regime filter (cphd.regime_problems) to the header and XML.
5. Select deterministically: group eligible files by (year, satellite);
   inside a group order by sha256(item name); take one file per group per
   round, groups in (year, satellite) order, until TARGET files are chosen
   or the next file would push primary output over MAX_PRIMARY_BYTES.
6. Write probes.tsv (every probed item) and sources.tsv (the selection).
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cphd  # noqa: E402

COLLECTION_URL = ("https://capella-open-data.s3.us-west-2.amazonaws.com/stac/"
                  "capella-open-data-by-product-type/capella-open-data-cphd/collection.json")
NAME_RE = re.compile(r"^CAPELLA_(C\d\d)_SP_CPHD_HH_(2021|2022|2023)(\d{10})_(\d{14})$")
HEAD_BYTES = 32768
PRIMARY_BYTES_PER_PULSE = 2 * 6 * 8  # two series, 6 float64 per pulse each

SOURCES_COLUMNS = [
    "ordinal", "name", "satellite", "year", "collection_type", "software_version",
    "num_vectors", "pvp_offset", "pvp_size", "xml_offset", "xml_size", "object_size",
    "etag", "last_modified", "head_sha256", "pvp_sha256", "url",
]


def curl(args, out_path=None):
    cmd = ["curl", "--fail", "--silent", "--show-error", "--location",
           "--retry", "5", "--retry-delay", "3", "--max-time", "120"] + args
    if out_path:
        cmd += ["--output", out_path]
    r = subprocess.run(cmd, capture_output=True, check=True)
    return r.stdout


def fetch_json(url, path):
    if not os.path.exists(path):
        tmp = path + ".part"
        curl([url], tmp)
        os.replace(tmp, path)
    with open(path) as f:
        return json.load(f)


def fetch_head(url, path):
    hdr_path = path + ".headers"
    if not (os.path.exists(path) and os.path.exists(hdr_path)):
        tmp = path + ".part"
        curl(["--range", f"0-{HEAD_BYTES - 1}", "--dump-header", hdr_path + ".part", url], tmp)
        os.replace(hdr_path + ".part", hdr_path)
        os.replace(tmp, path)
    with open(path, "rb") as f:
        data = f.read()
    with open(hdr_path, encoding="latin-1") as f:
        headers = f.read()
    # Keep the last response's headers (proxy CONNECT responses come first).
    lines = [ln.rstrip("\r") for ln in headers.split("\n")]
    starts = [i for i, ln in enumerate(lines) if ln.startswith("HTTP/")]
    block = "\n".join(lines[starts[-1]:]) if starts else headers
    h = {}
    for line in lines[starts[-1] + 1:] if starts else []:
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    m = re.fullmatch(r"bytes 0-\d+/(\d+)", h.get("content-range", ""))
    if not m:
        raise RuntimeError(f"no content-range for {url}: {block[:200]}")
    return data, int(m.group(1)), h.get("etag", "").strip('"'), h.get("last-modified", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--target", type=int, default=30)
    ap.add_argument("--max-primary-bytes", type=int, default=800_000_000)
    a = ap.parse_args()
    os.makedirs(os.path.join(a.work, "items"), exist_ok=True)
    os.makedirs(os.path.join(a.work, "heads"), exist_ok=True)

    coll = fetch_json(COLLECTION_URL, os.path.join(a.work, "collection.json"))
    lic = [l for l in coll["links"] if l.get("rel") == "license"]
    print(f"collection items={sum(1 for l in coll['links'] if l['rel'] == 'item')} license_links={lic}")
    items = []
    for l in coll["links"]:
        if l.get("rel") != "item":
            continue
        name = l["href"].rsplit("/", 1)[1][:-len(".json")]
        if NAME_RE.match(name):
            items.append((name, urllib.parse.urljoin(COLLECTION_URL, l["href"])))
    items.sort()
    print(f"SP/HH/2021-2023 items: {len(items)}")

    probes = []
    for i, (name, item_url) in enumerate(items):
        sat, year = NAME_RE.match(name).group(1, 2)
        rec = {"name": name, "satellite": sat, "year": year, "problems": []}
        try:
            item = fetch_json(item_url, os.path.join(a.work, "items", name + ".json"))
            asset = item["assets"]["HH"]
            url = asset["href"]
            if not url.endswith(f"/{name}/{name}.cphd"):
                raise RuntimeError(f"unexpected asset href {url}")
            rec["url"] = url
            rec["collection_type"] = item["properties"].get("capella:collection_type", "")
            head, size, etag, lastmod = fetch_head(url, os.path.join(a.work, "heads", name + ".head"))
            kvl = cphd.parse_kvl(head)
            xo, xs = kvl["XML_BLOCK_BYTE_OFFSET"], kvl["XML_BLOCK_SIZE"]
            if xo + xs > len(head):
                raise RuntimeError(f"XML block ends at {xo + xs} > {len(head)} fetched bytes")
            if kvl["_version"] != cphd.CPHD_VERSION:
                rec["problems"].append(f"version {kvl['_version']}")
                meta = None
            else:
                meta = cphd.parse_xml(head[xo:xo + xs])
                rec["problems"] += cphd.regime_problems(kvl, meta)
            po, ps = kvl["PVP_BLOCK_BYTE_OFFSET"], kvl["PVP_BLOCK_SIZE"]
            if po > len(head):
                rec["problems"].append("pvp offset beyond probe")
            rec.update({
                "version": kvl["_version"], "pvp_offset": po, "pvp_size": ps,
                "xml_offset": xo, "xml_size": xs, "object_size": size, "etag": etag,
                "last_modified": lastmod,
                "head_sha256": hashlib.sha256(head[:po]).hexdigest(),
                "num_vectors": meta["num_vectors"] if meta else ps // 280,
                "software_version": meta["software_version"] if meta else "",
                "collector": meta["collector"] if meta else "",
                "signal_format": meta["signal_format"] if meta else "",
            })
        except Exception as e:  # recorded, never silently selected
            rec["problems"].append(f"probe_error {e}")
        probes.append(rec)
        print(f"[{i + 1}/{len(items)}] {name} {rec.get('version', '?')} "
              f"pvp={rec.get('pvp_size', '?')} {';'.join(rec['problems']) or 'ok'}", flush=True)

    with open(os.path.join(a.work, "probes.tsv"), "w") as f:
        cols = ["name", "satellite", "year", "collection_type", "version", "software_version",
                "collector", "signal_format", "num_vectors", "pvp_offset", "pvp_size",
                "object_size", "problems"]
        f.write("\t".join(cols) + "\n")
        for r in probes:
            f.write("\t".join((";".join(r["problems"]) or "eligible") if c == "problems" else str(r.get(c, ""))
                              for c in cols) + "\n")

    eligible = [r for r in probes if not r["problems"]]
    groups = {}
    for r in eligible:
        groups.setdefault((r["year"], r["satellite"]), []).append(r)
    for g in groups.values():
        g.sort(key=lambda r: hashlib.sha256(r["name"].encode()).hexdigest())
    print(f"eligible={len(eligible)} groups={ {k: len(v) for k, v in sorted(groups.items())} }")

    chosen, primary = [], 0
    rnd = 0
    while len(chosen) < a.target and any(len(g) > rnd for g in groups.values()):
        for key in sorted(groups):
            g = groups[key]
            if len(g) <= rnd or len(chosen) >= a.target:
                continue
            r = g[rnd]
            nb = r["num_vectors"] * PRIMARY_BYTES_PER_PULSE
            if primary + nb > a.max_primary_bytes:
                continue
            chosen.append(r)
            primary += nb
        rnd += 1
    chosen.sort(key=lambda r: r["name"])
    with open(a.out, "w") as f:
        f.write("\t".join(SOURCES_COLUMNS) + "\n")
        for i, r in enumerate(chosen, 1):
            r = dict(r, ordinal=i, pvp_sha256="")
            f.write("\t".join(str(r[c]) for c in SOURCES_COLUMNS) + "\n")
    print(f"selected={len(chosen)} primary_bytes={primary} "
          f"pvp_download_bytes={sum(r['pvp_size'] for r in chosen)}")


if __name__ == "__main__":
    main()
