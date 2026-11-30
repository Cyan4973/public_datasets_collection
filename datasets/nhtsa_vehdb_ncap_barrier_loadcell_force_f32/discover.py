#!/usr/bin/env python3
"""Discovery record: how sources.tsv was resolved (run once by the author).

Not part of the download/build path. Uses curl (subprocess) for all network
I/O; writes everything under the directory given by --work.

1. by-search over test numbers 5000-13000 (sharded) -> keep testType
   'NEW CAR ASSESSMENT TEST', testConfiguration 'VEHICLE INTO BARRIER',
   impactAngle 0.
2. get-barrier-info/<test> -> keep barrierShape 'LOAD CELL BARRIER',
   barrierCommentary 'ADVANCED RESEARCH LOAD CELL BARRIER', angle '0'.
3. vehicle-documents/test-no/<test> -> udsFiles URL (the naive
   v<test>/v<test> path is 403; directories are v<NN000>/v<NNN00>).
4. HEAD the UDS zip -> size, ETag (= MD5 for single-part S3 objects),
   Last-Modified.
5. Range-read the zip central directory plus three mid-archive .uds members
   and decode their UDS curve headers -> number format, window
   (first..last), increment, sensor, comment. This pins which tests use the
   kept regime without downloading whole archives.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import uds1992  # noqa: E402

API = "https://nrd.api.nhtsa.dot.gov/nhtsa/vehicle/api/v1"
# by-search pages are capped near 2,500 rows, so the test-number axis is sharded
RANGES = ((5000, 6999), (7000, 8999), (9000, 11000), (11001, 13000))


def curl(args: list[str]) -> bytes:
    return subprocess.run(
        ["curl", "-sS", "--fail", "--retry", "3", "--max-time", "120", *args],
        check=True, capture_output=True).stdout


def get_json(url: str, cache: Path) -> dict:
    if not cache.exists():
        cache.write_bytes(curl([url]))
    return json.loads(cache.read_text())


def head(url: str) -> dict:
    raw = curl(["-I", url]).decode("latin-1").replace("\r", "")
    out = {}
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def range_get(url: str, spec: str) -> bytes:
    return curl(["-r", spec, url])


def central_directory(url: str, size: int) -> list[tuple[str, int, int, int, int]]:
    tail_len = min(size, 131072)
    tail = range_get(url, f"{size - tail_len}-{size - 1}")
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise RuntimeError("no EOCD")
    _, _, _, _, n, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", tail[eocd:eocd + 22])
    if cd_off >= size - tail_len:
        cd = tail[cd_off - (size - tail_len):cd_off - (size - tail_len) + cd_size]
    else:
        cd = range_get(url, f"{cd_off}-{cd_off + cd_size - 1}")
    entries = []
    p = 0
    for _ in range(n):
        (sig, _, _, _, method, _, _, _, csize, usize, nlen, xlen, clen,
         _, _, _, lho) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if sig != 0x02014B50:
            raise RuntimeError("bad central directory")
        name = cd[p + 46:p + 46 + nlen].decode("latin-1")
        entries.append((name, method, csize, usize, lho))
        p += 46 + nlen + xlen + clen
    return entries


def read_member(url: str, entry: tuple[str, int, int, int, int]) -> bytes:
    name, method, csize, usize, lho = entry
    blob = range_get(url, f"{lho}-{lho + 30 + 512 + csize - 1}")
    nlen, xlen = struct.unpack("<HH", blob[26:30])
    comp = blob[30 + nlen + xlen:30 + nlen + xlen + csize]
    if method == 8:
        data = zlib.decompress(comp, -15)
    elif method == 0:
        data = comp
    else:
        raise RuntimeError(f"method {method}")
    if len(data) != usize:
        raise RuntimeError("size mismatch")
    return data


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    work = Path(args.work)
    (work / "api").mkdir(parents=True, exist_ok=True)
    tests = []
    for lo, hi in RANGES:
        search = get_json(f"{API}/vehicle-database-test-results/by-search?testNoFrom={lo}&testNoTo={hi}&count=2500",
                          work / "api" / f"search_{lo}_{hi}.json")
        if search["meta"]["pagination"]["total"] != len(search["results"]):
            raise RuntimeError(f"listing {lo}-{hi} truncated")
        tests += [r for r in search["results"]
                  if r["testType"] == "NEW CAR ASSESSMENT TEST"
                  and r["testConfiguration"] == "VEHICLE INTO BARRIER"
                  and r["impactAngle"] == 0]
    tests = list({r["testNo"]: r for r in tests}.values())
    rows = []
    for r in sorted(tests, key=lambda x: x["testNo"]):
        t = r["testNo"]
        try:
            b = get_json(f"{API}/vehicle-database-test-results/get-barrier-info/{t}", work / "api" / f"barrier_{t}.json")["results"]
        except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            print(json.dumps({"test_no": t, "error": f"barrier-info: {exc}"}), flush=True)
            continue
        if not b:
            continue
        b = b[0]
        if not (b["barrierShape"] == "LOAD CELL BARRIER"
                and b["barrierCommentary"] == "ADVANCED RESEARCH LOAD CELL BARRIER"
                and b["angleofFixedBarrier"] == "0"):
            continue
        d = get_json(f"{API}/vehicle-documents/test-no/{t}", work / "api" / f"docs_{t}.json")["results"][0]
        url = d["udsFiles"]
        h = head(url)
        size = int(h["content-length"])
        etag = h.get("etag", "").strip('"')
        cd = central_directory(url, size)
        uds = [e for e in cd if e[0].lower().endswith(".uds")]
        picks = sorted({len(uds) // 2, len(uds) // 2 + 1, (3 * len(uds)) // 4})
        probes = []
        for i in picks:
            try:
                p = uds1992.parse(read_member(url, uds[i]), decode_values=False)
            except uds1992.UdsError as exc:
                probes.append(f"ERROR|{exc}")
                continue
            probes.append(f"{p['number_format']}|{p['sensor']}|{p['comment'][:16]}|{p['status']}|{p['first']}..{p['last']}|{p['incr_bits']}")
        row = {
            "test_no": t, "model_year": r["modelYear"], "make": r["vehicleMake"],
            "model": r["vehicleModel"], "lab": r["testPerformer"], "url": url,
            "size_bytes": size, "etag": etag, "last_modified": h.get("last-modified", ""),
            "members": len(uds), "probes": probes,
        }
        rows.append(row)
        print(json.dumps(row), flush=True)
    (work / "discovery.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
