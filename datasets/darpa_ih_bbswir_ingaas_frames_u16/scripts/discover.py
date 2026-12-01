#!/usr/bin/env python3
"""Documentation of how scripts/selection.tsv was resolved (2026-11-30).

NOT run by download.sh/build.sh. Re-running it makes ~1,600 small anonymous
requests (46 S3 list pages, 388 .hdr files, 4 x 4-row strips = 40 KB from the
mid frame of each of the 388 BBSWIR .raw files, about 16 MB in total) through
curl, then writes a selection table to the path given as argv[1].

Rule:
  1. List s3://ihdataset-01/IHTest_202104_DistStA/ (ListObjectsV2, anonymous)
     and keep keys matching *_BBSWIR_DistStA.raw with a sibling .hdr
     (388 files, 29 Path folders, 369 distinct Path/Step scenes).
  2. Require every header to say samples 1280, lines 1024, data type 12,
     BSQ, byte order 0, header offset 0, and object size == bands*2,621,440.
  3. Sample rows 100-103, 350-353, 600-603 and 850-853 of the mid frame
     k = bands//2 and keep the file if the sampled pixels are
     (a) on the native dense 12-bit code lattice (most common gap between
         consecutive distinct codes below 4095 is 1; digital-gain files show
         gaps of 2/3 (x~2.07), 3/4 (x~3.4) or ~25-30),
     (b) at most 1% == 4095 (saturated), p99-p1 >= 20 and mode < 20%.
  4. Per (Path, Step) scene keep only the lowest Collect number that passes
     (repeat collects of the same scene are excluded).
  -> 169 scenes in 20 Path folders. build.sh re-applies stricter full-frame
     tests (ih_lib.degenerate_reason) and would skip and list any failures.
"""
from __future__ import annotations

import array
import collections
import re
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

BUCKET = "https://ihdataset-01.s3.us-east-2.amazonaws.com/"
PREFIX = "IHTest_202104_DistStA/"
FB = 2 * 1280 * 1024
RB = 2 * 1280
NAME_RE = re.compile(r"IHTest_202104_Path(\d+)(?:_Step(\d+))?(?:_Collect(\d+))?_BBSWIR_DistStA\.raw$")


def curl(url: str, rng: str | None = None) -> bytes:
    cmd = ["curl", "-fsS", "--retry", "3", "--max-time", "120"]
    if rng:
        cmd += ["-r", rng]
    return subprocess.run(cmd + [url], check=True, capture_output=True).stdout


def list_keys() -> dict:
    out, token = {}, None
    while True:
        q = {"list-type": "2", "prefix": PREFIX}
        if token:
            q["continuation-token"] = token
        x = curl(BUCKET + "?" + urllib.parse.urlencode(q)).decode()
        for m in re.finditer(r"<Key>(.*?)</Key>.*?<ETag>(.*?)</ETag><Size>(\d+)</Size>", x):
            out[m.group(1)] = (m.group(2).replace("&quot;", "").strip('"'), int(m.group(3)))
        t = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", x)
        if not t:
            return out
        token = t.group(1).replace("&amp;", "&")


def survey(key: str, bands: int) -> dict:
    k = bands // 2
    v = array.array("H")
    for row in (100, 350, 600, 850):
        off = k * FB + row * RB
        v.frombytes(curl(BUCKET + key, f"{off}-{off + 4 * RB - 1}"))
    c = collections.Counter(v)
    s = sorted(v)
    n = len(s)
    d = sorted(x for x in c if x < 4095)
    gaps = collections.Counter(b - a for a, b in zip(d, d[1:]))
    return {
        "k": k, "sat": c[4095] / n, "p1": s[n // 100], "p99": s[99 * n // 100],
        "mode": c.most_common(1)[0][1] / n,
        "dense": bool(gaps) and gaps.most_common(1)[0][0] == 1,
    }


def main() -> None:
    keys = list_keys()
    raws = sorted(k for k in keys if k.endswith("_BBSWIR_DistStA.raw") and k[:-4] + ".hdr" in keys)
    hdrs = {}
    for k in raws:
        t = curl(BUCKET + k[:-4] + ".hdr").decode()
        kv = {m.group(1).strip(): m.group(2).strip() for m in re.finditer(r"^([a-z ]+?)\s*=\s*(.*)$", t, re.M)}
        assert (kv["samples"], kv["lines"], kv["data type"], kv["interleave"], kv["byte order"], kv["header offset"]) == ("1280", "1024", "12", "BSQ", "0", "0"), k
        assert keys[k][1] == int(kv["bands"]) * FB, k
        hdrs[k] = int(kv["bands"])
    with ThreadPoolExecutor(16) as ex:
        res = dict(zip(raws, ex.map(lambda k: survey(k, hdrs[k]), raws)))
    scenes = collections.defaultdict(list)
    for k, s in res.items():
        if s["dense"] and s["sat"] <= 0.01 and s["p99"] - s["p1"] >= 20 and s["mode"] < 0.2:
            m = NAME_RE.search(k)
            scenes[(int(m.group(1)), int(m.group(2)) if m.group(2) else -1)].append((int(m.group(3) or 1), k))
    with open(sys.argv[1], "w", encoding="utf-8") as fh:
        fh.write("path\tstep\tcollect\traw_key\traw_size\traw_etag\tbands\tframe_index\thdr_size\thdr_etag\n")
        for (p, st), v in sorted(scenes.items()):
            c, k = min(v)
            h = k[:-4] + ".hdr"
            fh.write("\t".join(map(str, [p, st if st >= 0 else "", c, k, keys[k][1], keys[k][0],
                                         hdrs[k], res[k]["k"], keys[h][1], keys[h][0]])) + "\n")
    print(f"bbswir_raw={len(raws)} selected_scenes={len(scenes)}")


if __name__ == "__main__":
    main()
