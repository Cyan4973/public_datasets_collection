#!/usr/bin/env python3
"""Discovery for nasa_images_video_medium_h264_frame_size_bytes_u32 (author-time).

Documents how the committed sources.tsv was resolved. Network I/O is done
with curl subprocesses (the environment proxy is configured for curl).

1. Enumerate every video item of the NASA Image and Video Library search API
   (images-api.nasa.gov/search?media_type=video) sharded by calendar year
   (year_start=year_end=Y).  Unsharded deep paging was observed to return
   duplicates (8,903 hits paged -> 8,624 unique ids), and even a 942-hit
   year shard returned one duplicate.  Years with >100 hits are therefore
   split by centre (centre totals must add up to the year total) and every
   shard's pages are re-fetched and unioned until unique == total_hits; we
   assert sum(shards) == global total_hits.
2. Apply the rights policy (NASA civil-servant centres only, no third-party
   credit / copyright / courtesy marks in any text field).
3. HEAD the uniform '<nasa_id>~medium.mp4' rendition of each eligible item and
   pin Content-Length, ETag, x-amz-version-id and Last-Modified.

4. Bound the scope (`select` step): keep pinned files whose ~medium.mp4
   Content-Length is at most 400,000,000 bytes (about 22 min at the
   2.4 Mbit/s profile).  The moov is ~0.37 % of the file, so all 6,958
   pinned files (1.96 TB) would need ~7.2 GB of moov ranges and yield
   ~780 MB of output dominated by multi-hour live-broadcast recordings;
   the bound keeps edited features, clips, b-roll and briefings.

Usage: discover.py OUT_DIR              (writes OUT_DIR/sources_all.tsv, OUT_DIR/discovery_summary.json)
       discover.py select OUT_DIR       (writes OUT_DIR/sources.tsv from sources_all.tsv)
"""
import collections
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

API = "https://images-api.nasa.gov/search"
ASSET = "https://images-assets.nasa.gov/video"
UA = "openzl-public-datasets-nasa-video-discovery/1.0"

# NASA civil-servant centres / HQ. LRC is the API's alternate code for
# Langley (LaRC).  JPL (Caltech-operated FFRDC), MAF and WSTF are excluded.
CENTERS = {"JSC", "KSC", "GSFC", "MSFC", "AFRC", "LaRC", "LRC", "ARC", "GRC", "SSC", "HQ"}

MARK_RE = re.compile(r"\u00a9|copyright|\(c\)|all rights reserved|courtesy", re.I)
THIRD_PARTY_RE = re.compile(
    r"spacex|boeing|blue origin|firefly|lockheed|northrop|sierra|axiom|"
    r"intuitive machines|united launch|\bula\b|rocket lab|astrobotic|"
    r"jet propulsion|\bjpl\b|caltech|\besa\b|european space|jaxa|roscosmos|"
    r"isro|canadian space|\bcsa\b|agencia|universidad|televisi|reuters|"
    r"associated press|getty|nbc|cbs|abc news|cnn|bbc|youtube",
    re.I,
)
TEXT_FIELDS = ("title", "description", "description_508", "photographer",
               "secondary_creator", "keywords", "album", "location")


def curl_json(url):
    for attempt in range(6):
        p = subprocess.run(["curl", "-sS", "--fail", "--max-time", "120", "-A", UA, url],
                           capture_output=True)
        if p.returncode == 0:
            try:
                return json.loads(p.stdout)
            except ValueError:
                pass
        time.sleep(3 * (attempt + 1))
    raise SystemExit(f"API request failed: {url}")


def search(params):
    return curl_json(API + "?" + urllib.parse.urlencode(params))


ALL_CENTERS = ("JSC", "KSC", "GSFC", "HQ", "JPL", "MSFC", "GRC", "MAF", "AFRC",
               "SSC", "ARC", "LRC", "LaRC", "WSTF")


def page_all(params):
    """Fetch every page of one query; union repeated passes until stable."""
    first = search(dict(params, page=1))
    total = first["collection"]["metadata"]["total_hits"]
    got = {}
    for _pass in range(8):
        page = 1
        n = 0
        while n < total:
            res = first if (page == 1 and _pass == 0) else search(dict(params, page=page))
            its = res["collection"]["items"]
            if not its:
                break
            for i in its:
                d = i["data"][0]
                got[d["nasa_id"]] = d
            n += len(its)
            page += 1
        if len(got) == total:
            return total, list(got.values())
    raise SystemExit(f"unstable paging {params}: total_hits={total} unique={len(got)}")


def shard(year):
    base = {"media_type": "video", "year_start": year, "year_end": year, "page_size": 100}
    total = search(dict(base, page_size=1, page=1))["collection"]["metadata"]["total_hits"]
    if total <= 100:
        t, items = page_all(base)
        assert t == total
        return total, items
    # Split large years by centre; the centre totals must add up to the year.
    items, sub = [], 0
    for c in ALL_CENTERS:
        t, its = page_all(dict(base, center=c))
        sub += t
        items += its
    if sub != total or len({d["nasa_id"] for d in items}) != total:
        raise SystemExit(f"year {year}: centre shards {sub} != total_hits {total}")
    return total, items


def exclusion_reason(d):
    if d.get("center") not in CENTERS:
        return "center:" + str(d.get("center"))
    texts = []
    for f in TEXT_FIELDS:
        v = d.get(f)
        if isinstance(v, list):
            texts.extend(str(x) for x in v)
        elif v:
            texts.append(str(v))
    blob = "\n".join(texts)
    if MARK_RE.search(blob):
        return "credit_mark"
    credit = " ".join(str(d.get(f) or "") for f in ("photographer", "secondary_creator"))
    if THIRD_PARTY_RE.search(credit):
        return "third_party_credit"
    return None


def medium_url(nasa_id):
    q = urllib.parse.quote(nasa_id, safe="")
    return f"{ASSET}/{q}/{q}~medium.mp4"


def head(nasa_id):
    url = medium_url(nasa_id)
    for attempt in range(5):
        p = subprocess.run(["curl", "-sS", "-I", "--max-time", "60", "-A", UA, url],
                           capture_output=True)
        if p.returncode == 0:
            break
        time.sleep(2 * (attempt + 1))
    else:
        return nasa_id, None
    blocks = p.stdout.decode("latin-1").replace("\r", "").strip().split("\n\n")
    last = blocks[-1].split("\n")
    status = int(last[0].split()[1])
    hdr = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return nasa_id, (status, hdr)


MAX_CONTENT_LENGTH = 400_000_000


def select(out_dir):
    with open(os.path.join(out_dir, "sources_all.tsv")) as f:
        lines = f.read().rstrip("\n").split("\n")
    header, rows = lines[0], [ln.split("\t") for ln in lines[1:]]
    keep = [r for r in rows if int(r[4]) <= MAX_CONTENT_LENGTH]
    with open(os.path.join(out_dir, "sources.tsv"), "w") as f:
        f.write(header + "\n")
        for i, r in enumerate(keep):
            f.write(f"{i:05d}\t" + "\t".join(r[1:]) + "\n")
    path = os.path.join(out_dir, "discovery_summary.json")
    with open(path) as f:
        summary = json.load(f)
    summary["select_max_content_length"] = MAX_CONTENT_LENGTH
    summary["selected_medium_mp4"] = len(keep)
    summary["selected_total_content_length"] = sum(int(r[4]) for r in keep)
    summary["excluded_over_max_content_length"] = len(rows) - len(keep)
    with open(path, "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
        f.write("\n")
    print(json.dumps(summary, indent=1, sort_keys=True))


def main():
    if sys.argv[1] == "select":
        select(sys.argv[2])
        return
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    glob_total = search({"media_type": "video", "page_size": 1})["collection"]["metadata"]["total_hits"]
    items = {}
    shard_totals = {}
    for year in range(1900, 2036):
        total, its = shard(year)
        if total:
            shard_totals[year] = total
            for d in its:
                if d["nasa_id"] in items:
                    raise SystemExit(f"id in two year shards: {d['nasa_id']}")
                items[d["nasa_id"]] = d
    if sum(shard_totals.values()) != glob_total or len(items) != glob_total:
        raise SystemExit(f"enumeration incomplete: global={glob_total} shards={sum(shard_totals.values())} unique={len(items)}")
    reasons = collections.Counter()
    eligible = []
    for nid in sorted(items):
        r = exclusion_reason(items[nid])
        if r:
            reasons[r.split(":")[0] if not r.startswith("center") else r] += 1
        else:
            eligible.append(nid)
    print(f"enumerated={len(items)} eligible={len(eligible)} excluded={dict(reasons)}", flush=True)

    heads = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for n, (nid, res) in enumerate(ex.map(head, eligible), 1):
            heads[nid] = res
            if n % 500 == 0:
                print(f"head {n}/{len(eligible)}", flush=True)
    status_counts = collections.Counter()
    rows = []
    for nid in eligible:
        res = heads[nid]
        if res is None:
            status_counts["curl_error"] += 1
            continue
        status, hdr = res
        status_counts[str(status)] += 1
        if status != 200 or hdr.get("content-type") != "video/mp4":
            continue
        d = items[nid]
        rows.append((nid, d["center"], d["date_created"][:10], int(hdr["content-length"]),
                     hdr["etag"].strip('"'), hdr.get("x-amz-version-id", ""),
                     hdr.get("last-modified", "")))
    with open(os.path.join(out_dir, "sources_all.tsv"), "w") as f:
        f.write("seq\tnasa_id\tcenter\tdate_created\tcontent_length\tetag\tversion_id\tlast_modified\n")
        for i, r in enumerate(rows):
            f.write(f"{i:05d}\t" + "\t".join(str(x) for x in r) + "\n")
    summary = {
        "resolved_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "global_total_hits": glob_total,
        "year_shards": shard_totals,
        "enumerated_unique": len(items),
        "center_counts": dict(collections.Counter(d["center"] for d in items.values())),
        "excluded": dict(reasons),
        "eligible": len(eligible),
        "medium_head_status": dict(status_counts),
        "pinned_medium_mp4": len(rows),
        "pinned_total_content_length": sum(r[3] for r in rows),
    }
    with open(os.path.join(out_dir, "discovery_summary.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
        f.write("\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
