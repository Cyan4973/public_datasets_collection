#!/usr/bin/env python3
"""Authoring-time discovery for mutopia_lilypond_midi_event_delta_ticks_u16.

Not run by download/build/verify.  Documents how sources.tsv was resolved:

1. Page through the Mutopia catalogue with an empty search
   (cgibin/make-table.cgi?startat=N, 10 pieces per page) until a page lists no
   piece.  Each result table gives the Mutopia piece id, title, composer,
   licence and the download links (.mid file, or .mid files zipped).
2. Keep pieces whose catalogue licence is in the allow-list below and that
   offer a MIDI download.  Selection per piece is deterministic: the
   "-mids.zip" (one .mid per movement) when the piece links one, otherwise the
   single ".mid".  Never both.
3. GET each piece's .rdf (licence, maintainer, LilyPond version, mp:id) and
   check that its <mp:licence> equals the catalogue licence; record its size
   and SHA-256.
4. HEAD each selected MIDI resource and record its exact Content-Length.  When
   the catalogue link is stale (404), try the other MIDI form in the same FTP
   directory (<stem>.mid <-> <stem>-mids.zip); pieces with neither are skipped.

Network I/O is done with curl (multi-URL invocations so the connection is
reused), paced with sleeps between batches.  Usage:

    python3 discover.py WORKDIR OUT_SOURCES_TSV
"""
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time

BASE = "https://www.mutopiaproject.org"
PAGE_URL = (BASE + "/cgibin/make-table.cgi?startat={start}&searchingfor=&Composer="
            "&Instrument=&Style=&collection=&id=&solo=&recent=&timelength="
            "&timeunit=&lilyversion=&preview=")
UA = "openzl-public-datasets-mutopia-discover/1.0"

# Catalogue / RDF licence string -> SPDX id.  Anything else is skipped.
LICENCES = {
    "Public Domain": "LicenseRef-PublicDomain",
    "Creative Commons Attribution 2.5": "CC-BY-2.5",
    "Creative Commons Attribution 3.0": "CC-BY-3.0",
    "Creative Commons Attribution 4.0": "CC-BY-4.0",
    "Creative Commons Attribution-ShareAlike 1.0": "CC-BY-SA-1.0",
    "Creative Commons Attribution-ShareAlike 2.0": "CC-BY-SA-2.0",
    "Creative Commons Attribution-ShareAlike 2.5": "CC-BY-SA-2.5",
    "Creative Commons Attribution-ShareAlike 3.0": "CC-BY-SA-3.0",
    "Creative Commons Attribution-ShareAlike 4.0": "CC-BY-SA-4.0",
}


def curl_batch(pairs, head=False):
    """pairs: list of (url, out_path or None). Returns {url: (code, headers)}."""
    args = ["curl", "--globoff", "-s", "--retry", "5", "--retry-delay", "3",
            "--retry-all-errors", "--max-time", "60", "-A", UA]
    for url, out in pairs:
        if head:
            args += ["-I", url, "-w", "##END %{http_code} %{url_effective}\\n"]
        else:
            args += ["-o", out, url, "-w", "##END %{http_code} %{url_effective}\\n"]
    p = subprocess.run(args, capture_output=True, text=True, errors="replace")
    res = {}
    cur = []
    for line in p.stdout.splitlines():
        if line.startswith("##END "):
            _, code, url = line.split(" ", 2)
            res[url] = (int(code), cur)
            cur = []
        else:
            cur.append(line.strip())
    return res


def fetch_pages(work):
    pages_dir = os.path.join(work, "pages")
    os.makedirs(pages_dir, exist_ok=True)
    start = 0
    paths = []
    while True:
        path = os.path.join(pages_dir, "page_%05d.html" % start)
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            for attempt in range(5):
                r = curl_batch([(PAGE_URL.format(start=start), path + ".tmp")])
                code = list(r.values())[0][0] if r else 0
                if code == 200:
                    os.replace(path + ".tmp", path)
                    break
                time.sleep(5)
            else:
                raise SystemExit("page fetch failed at startat=%d" % start)
            time.sleep(0.5)
        with open(path, encoding="utf-8", errors="replace") as f:
            n = f.read().count("piece-info.cgi?id=")
        if n == 0:
            break
        paths.append(path)
        start += 10
    return paths


EMAIL_RE = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[A-Za-z]{2,}")


def strip_email(s):
    """Remove e-mail addresses (and their <...> wrapper) from a credit string."""
    s = re.sub(r"<\s*[^\s<>@]+@[^\s<>@]+\.[A-Za-z]{2,}\s*>", "", s)
    s = EMAIL_RE.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def clean(s):
    s = re.sub(r"<[^>]*>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse_page(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        s = f.read()
    out = []
    for block in s.split('class="table-bordered result-table"')[1:]:
        block = block.split("</table>")[0]
        tds = re.findall(r"<td[^>]*>(.*?)</td>", block, re.S)
        m = re.search(r"piece-info\.cgi\?id=(\d+)", block)
        lic = re.search(r'legal\.html#[a-z]*">([^<]*)</a>', block)
        hrefs = re.findall(r'href="(https://www\.mutopiaproject\.org/ftp/[^"]*)"', block)
        out.append({
            "mutopia_id": int(m.group(1)),
            "title": clean(tds[0]) if tds else "",
            "composer": clean(tds[1])[3:] if len(tds) > 1 and clean(tds[1]).startswith("by ") else (clean(tds[1]) if len(tds) > 1 else ""),
            "licence": clean(lic.group(1)) if lic else "",
            "hrefs": hrefs,
        })
    return out


def main():
    work, out_tsv = sys.argv[1], sys.argv[2]
    os.makedirs(work, exist_ok=True)
    pages = fetch_pages(work)
    pieces = {}
    for p in pages:
        for rec in parse_page(p):
            pieces[rec["mutopia_id"]] = rec
    stats = {"catalogue_pages": len(pages), "catalogue_pieces": len(pieces),
             "licence_counts": {}, "skipped_licence": [], "skipped_no_midi": [],
             "skipped_rdf": []}
    selected = []
    for pid in sorted(pieces):
        rec = pieces[pid]
        stats["licence_counts"][rec["licence"]] = stats["licence_counts"].get(rec["licence"], 0) + 1
        if rec["licence"] not in LICENCES:
            stats["skipped_licence"].append([pid, rec["licence"]])
            continue
        zips = [h for h in rec["hrefs"] if h.endswith("-mids.zip")]
        mids = [h for h in rec["hrefs"] if h.endswith(".mid")]
        if zips:
            kind, url = "zip", zips[0]
            stem = url.rsplit("/", 1)[1][:-len("-mids.zip")]
        elif mids:
            kind, url = "mid", mids[0]
            stem = url.rsplit("/", 1)[1][:-len(".mid")]
        else:
            stats["skipped_no_midi"].append(pid)
            continue
        rdf = url.rsplit("/", 1)[0] + "/" + stem + ".rdf"
        selected.append(dict(rec, kind=kind, url=url, rdf_url=rdf))

    # RDFs
    rdf_dir = os.path.join(work, "rdf")
    os.makedirs(rdf_dir, exist_ok=True)
    todo = [s for s in selected if not os.path.exists(os.path.join(rdf_dir, "%d.rdf" % s["mutopia_id"]))]
    for i in range(0, len(todo), 25):
        batch = todo[i:i + 25]
        curl_batch([(s["rdf_url"], os.path.join(rdf_dir, "%d.rdf" % s["mutopia_id"])) for s in batch])
        time.sleep(0.5)
        if i % 500 == 0:
            print("rdf", i, len(todo), file=sys.stderr, flush=True)
    kept = []
    for s in selected:
        path = os.path.join(rdf_dir, "%d.rdf" % s["mutopia_id"])
        try:
            data = open(path, "rb").read()
        except OSError:
            stats["skipped_rdf"].append([s["mutopia_id"], "missing"])
            continue
        txt = data.decode("utf-8", "replace")
        lic = re.search(r"<mp:licence>([^<]*)</mp:licence>", txt)
        if not lic or html.unescape(lic.group(1)).strip() != s["licence"]:
            stats["skipped_rdf"].append([s["mutopia_id"], "licence mismatch: %r" % (lic.group(1) if lic else None)])
            continue
        def tag(name):
            m = re.search(r"<mp:%s>([^<]*)</mp:%s>" % (name, name), txt)
            return clean(m.group(1)) if m else ""
        s["rdf_size"] = len(data)
        s["rdf_sha256"] = hashlib.sha256(data).hexdigest()
        # Never copy personal e-mail addresses (same rule as mutopia_midi.strip_email).
        s["maintainer"] = strip_email(tag("maintainer"))
        s["mp_id"] = tag("id")
        s["lilypond_version"] = tag("lilypondVersion")
        kept.append(s)

    # HEAD MIDI resources
    head_cache = os.path.join(work, "heads.json")
    heads = json.load(open(head_cache)) if os.path.exists(head_cache) else {}
    todo = [s["url"] for s in kept if s["url"] not in heads]
    for i in range(0, len(todo), 25):
        r = curl_batch([(u, None) for u in todo[i:i + 25]], head=True)
        for u, (code, hdrs) in r.items():
            cl = [h.split(":", 1)[1].strip() for h in hdrs if h.lower().startswith("content-length:")]
            if code == 200 and cl:
                heads[u] = int(cl[-1])
        json.dump(heads, open(head_cache, "w"))
        time.sleep(0.5)
        if i % 500 == 0:
            print("head", i, len(todo), file=sys.stderr, flush=True)
    # A few catalogue links are stale (HEAD 404).  Fallback: the other MIDI form
    # in the same FTP directory (stem-mids.zip <-> stem.mid), still one only.
    def alternate(s):
        d = s["url"].rsplit("/", 1)[0] + "/"
        stem = s["rdf_url"].rsplit("/", 1)[1][:-len(".rdf")]
        return ("mid", d + stem + ".mid") if s["kind"] == "zip" else ("zip", d + stem + "-mids.zip")
    missing = [s for s in kept if s["url"] not in heads]
    if missing:
        alts = [alternate(s)[1] for s in missing if alternate(s)[1] not in heads]
        if alts:
            r = curl_batch([(u, None) for u in alts], head=True)
            for u, (code, hdrs) in r.items():
                cl = [h.split(":", 1)[1].strip() for h in hdrs if h.lower().startswith("content-length:")]
                if code == 200 and cl:
                    heads[u] = int(cl[-1])
            json.dump(heads, open(head_cache, "w"))
    rows = []
    stats["skipped_head"] = []
    stats["fallback_alternate"] = []
    for s in kept:
        if s["url"] not in heads:
            kind, alt = alternate(s)
            if alt in heads:
                stats["fallback_alternate"].append([s["mutopia_id"], s["url"], alt])
                s["kind"], s["url"] = kind, alt
            else:
                stats["skipped_head"].append(s["mutopia_id"])
                continue
        rows.append(s)

    def t(x):
        return str(x).replace("\t", " ").replace("\n", " ")
    cols = ["mutopia_id", "licence_spdx", "kind", "size_bytes", "url", "rdf_size",
            "rdf_sha256", "rdf_url", "mp_id", "lilypond_version", "composer",
            "maintainer", "title"]
    with open(out_tsv, "w", encoding="utf-8") as f:
        f.write("\t".join(cols) + "\n")
        for s in rows:
            f.write("\t".join(t(v) for v in [
                s["mutopia_id"], LICENCES[s["licence"]], s["kind"], heads[s["url"]], s["url"],
                s["rdf_size"], s["rdf_sha256"], s["rdf_url"], s["mp_id"],
                s["lilypond_version"], s["composer"], s["maintainer"], s["title"]]) + "\n")
    stats["selected_rows"] = len(rows)
    stats["selected_bytes_midi"] = sum(heads[s["url"]] for s in rows)
    stats["selected_bytes_rdf"] = sum(s["rdf_size"] for s in rows)
    stats["kind_counts"] = {k: sum(1 for s in rows if s["kind"] == k) for k in ("mid", "zip")}
    json.dump(stats, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
