#!/usr/bin/env python3
"""Author-time resolver for sources.tsv (run via ../discover.sh; metadata only).

Network I/O goes through the curl CLI (never urllib). Steps:
  1. list qr2/level2/ week groups; keep the 2025 groups whose pipeline runs are all l2b-v20
     (2025W51/W52 were processed with l2b-v21/v22 and are excluded);
  2. keep the lexicographically first such group of each ISO week (one group per week);
  3. in each group, list every run's detector directories and gather the detector-1 objects of
     all runs (paginated; detector-1 directories hold > 1,000 keys);
  4. sort the group's observations and take five ranked candidates at observation positions
     floor(f*n), f = 1/2, 1/4, 3/4, 1/8, 7/8 (rank 0..4; distant positions in the week, hence
     different parts of the sky), preferring exposure 1 of the observation; a candidate whose
     headers fail the regime is replaced by the next unused observation;
  5. range-probe only the PRIMARY+IMAGE headers (<= 115,200 bytes) and the FLAGS header
     (<= 57,600 bytes), with If-Match on the listed ETag, and pin offsets and header SHA-256s.

download.sh fetches rank 0 and falls back to the next rank only when a file fails the content rule
(modal word share >= 0.80; see README).

  discover.py <scratch_dir> <sources.tsv>
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spherex_flags as sf  # noqa: E402

BUCKET = "https://nasa-irsa-spherex.s3.us-east-1.amazonaws.com"
UA = "openzl-public-datasets-spherex-qr2-flags/1.0"
RANK_POSITIONS = (0.5, 0.25, 0.75, 0.125, 0.875)  # fraction of the group's sorted observation list
RANKS = len(RANK_POSITIONS)
EXPECTED_GROUPS = 34
COLUMNS = ["week_group", "rank", "name", "key", "url", "etag", "object_size", "last_modified",
           "image_data_offset", "flags_hdr_offset", "flags_hdr_len", "flags_hdu_bytes", "headers_sha256",
           "flags_header_sha256", "pipeline_run", "obsid", "expidn", "date_obs", "crval1", "crval2",
           "gal_l", "gal_b", "xposure", "n_outlier", "n_transient"]


def curl(args: list[str], out: Path | None = None) -> bytes:
    cmd = ["curl", "--fail", "--silent", "--show-error", "--max-time", "120", "--retry", "5",
           "--retry-delay", "3", "--user-agent", UA] + args
    if out is not None:
        cmd += ["--output", str(out)]
        subprocess.run(cmd, check=True)
        return out.read_bytes()
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def list_prefix(prefix: str, delimiter: bool) -> tuple[list[str], list[dict]]:
    prefixes, objects, token = [], [], ""
    while True:
        url = f"{BUCKET}/?list-type=2&max-keys=1000&prefix={urllib.parse.quote(prefix, safe='/')}"
        if delimiter:
            url += "&delimiter=/"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token, safe="")
        text = curl([url]).decode("utf-8")
        prefixes += [html.unescape(p) for p in re.findall(r"<CommonPrefixes><Prefix>(.*?)</Prefix>", text)]
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, flags=re.S):
            get = lambda tag: html.unescape(re.search(f"<{tag}>(.*?)</{tag}>", block).group(1))  # noqa: E731
            objects.append({"key": get("Key"), "size": int(get("Size")), "etag": get("ETag").strip('"'),
                            "last_modified": get("LastModified")})
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
        if not m:
            return prefixes, objects
        token = html.unescape(m.group(1))


def probe(obj: dict, scratch: Path) -> tuple[dict | None, list[str]]:
    name = obj["key"].rsplit("/", 1)[1]
    url = f"{BUCKET}/{obj['key']}"
    etag = f'If-Match: "{obj["etag"]}"'
    info = None
    for size in (57600, 115200):
        buf = curl(["--range", f"0-{size - 1}", "--header", etag, url], scratch / f"{name}.hdr")
        try:
            info = sf.walk_headers(buf)
            break
        except sf.FitsError as exc:
            if "truncated" in str(exc) and size == 57600:
                continue
            return None, [str(exc)]
    if info is None:
        return None, ["PRIMARY+IMAGE headers longer than 115,200 bytes"]
    bad = sf.check_exposure(info, name)
    if bad:
        return None, bad
    fo = info["flags_hdr_offset"]
    fbuf = curl(["--range", f"{fo}-{fo + 57599}", "--header", etag, url], scratch / f"{name}.flagshdr")
    try:
        fl = sf.walk_flags(fbuf)
    except (sf.FitsError, UnicodeDecodeError) as exc:
        return None, [f"FLAGS header walk failed: {exc}"]
    bad = sf.check_flags_header(fl, info["image"])
    if bad:
        return None, bad
    hdu_bytes = fl["header_len"] + sf.DATA_BYTES
    if fo + hdu_bytes > obj["size"]:
        return None, ["object shorter than the FLAGS HDU"]
    info.update({"flags_hdr_len": fl["header_len"], "flags_hdu_bytes": hdu_bytes,
                 "headers_sha256": sf.sha256_bytes(buf[:info["image_data_offset"]]),
                 "flags_header_sha256": sf.sha256_bytes(fbuf[:fl["header_len"]]), "flags": fl["cards"]})
    return info, []


def main() -> None:
    scratch, sources = Path(sys.argv[1]), Path(sys.argv[2])
    scratch.mkdir(parents=True, exist_ok=True)
    top, _ = list_prefix("qr2/level2/", True)
    groups_2025 = sorted(p.split("/")[2] for p in top if re.fullmatch(r"qr2/level2/2025W\d\d_\d[A-Z]/", p))
    eligible: dict[str, list[str]] = {}
    for g in groups_2025:
        runs, _ = list_prefix(f"qr2/level2/{g}/", True)
        names = sorted(r.split("/")[3] for r in runs)
        if names and all(re.fullmatch(r"l2b-v20-2025-\d{3}", r) for r in names):
            eligible[g] = names
        else:
            print(f"exclude group {g}: runs {names}", file=sys.stderr)
    per_week: dict[str, str] = {}
    for g in sorted(eligible):
        per_week.setdefault(g[:7], g)
    chosen_groups = [per_week[w] for w in sorted(per_week)]
    if len(chosen_groups) != EXPECTED_GROUPS:
        raise SystemExit(f"FATAL expected {EXPECTED_GROUPS} week groups, got {chosen_groups}")
    rows, summary = [], {}
    for group in chosen_groups:
        objs = []
        for run in eligible[group]:
            dets, _ = list_prefix(f"qr2/level2/{group}/{run}/", True)
            if f"qr2/level2/{group}/{run}/1/" in dets:
                objs += list_prefix(f"qr2/level2/{group}/{run}/1/", False)[1]
        by_obs: dict[str, list[dict]] = {}
        seen_exp = set()
        for o in objs:
            name = o["key"].rsplit("/", 1)[1]
            m = sf.NAME_RE.match(name)
            if not m or m["group"] != group or m["det"] != "1" or f"/{m['ver']}/1/" not in o["key"]:
                raise SystemExit(f"FATAL unexpected object in detector-1 listing: {o['key']}")
            if (m["obs"], m["exp"]) in seen_exp:
                raise SystemExit(f"FATAL exposure listed by two runs: {o['key']}")
            seen_exp.add((m["obs"], m["exp"]))
            by_obs.setdefault(m["obs"], []).append(o)
        obs_sorted = sorted(by_obs)
        summary[group] = {"runs": eligible[group], "d1_objects": len(objs), "observations": len(obs_sorted)}
        used: set[str] = set()
        for rank, frac in enumerate(RANK_POSITIONS):
            start = int(frac * len(obs_sorted))
            for step in range(len(obs_sorted)):
                obs = obs_sorted[(start + step) % len(obs_sorted)]
                if obs in used:
                    continue
                exps = sorted(by_obs[obs], key=lambda o: o["key"])
                pref = [o for o in exps if f"_{obs}_1D1_" in o["key"]]
                obj = (pref or exps)[0]
                info, bad = probe(obj, scratch)
                if bad:
                    print(f"skip {obj['key']}: {bad}", file=sys.stderr)
                    used.add(obs)
                    continue
                used.add(obs)
                break
            else:
                raise SystemExit(f"FATAL {group}: fewer than {RANKS} exposures in regime")
            h, f = info["image"], info["flags"]
            name = obj["key"].rsplit("/", 1)[1]
            gl, gb = sf.galactic(float(h["CRVAL1"]), float(h["CRVAL2"]))
            rows.append({
                "week_group": group, "rank": rank, "name": name, "key": obj["key"],
                "url": f"{BUCKET}/{obj['key']}", "etag": obj["etag"], "object_size": obj["size"],
                "last_modified": obj["last_modified"], "image_data_offset": info["image_data_offset"],
                "flags_hdr_offset": info["flags_hdr_offset"], "flags_hdr_len": info["flags_hdr_len"],
                "flags_hdu_bytes": info["flags_hdu_bytes"], "headers_sha256": info["headers_sha256"],
                "flags_header_sha256": info["flags_header_sha256"], "pipeline_run": name.rsplit("_spx_", 1)[1][:-5],
                "obsid": h["OBSID"], "expidn": h["EXPIDN"], "date_obs": h["DATE-OBS"], "crval1": h["CRVAL1"],
                "crval2": h["CRVAL2"], "gal_l": f"{gl:.3f}", "gal_b": f"{gb:.3f}", "xposure": h["XPOSURE"],
                "n_outlier": f["HIERARCH L2 N_OUTLIER"], "n_transient": f["HIERARCH L2 N_TRANSIENT"],
            })
            print(f"pick {group} rank={rank} {name} img_off={info['image_data_offset']} "
                  f"flags_hdr={info['flags_hdr_len']} b={gb:.1f}", file=sys.stderr)
    with sources.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in COLUMNS) + "\n")
    (scratch / "population.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))
    r0 = [r for r in rows if r["rank"] == 0]
    print(f"rows={len(rows)} groups={len(r0)} rank0_flags_bytes={sum(r['flags_hdu_bytes'] for r in r0)} "
          f"rank0_header_bytes={sum(r['image_data_offset'] for r in r0)}")


if __name__ == "__main__":
    main()
