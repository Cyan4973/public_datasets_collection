"""Independent verification of the departure-delay samples.

Usage: python3 -I verify_delay.py <DATA_ROOT> <manifest.toml>

Re-derives every monthly sample with a separate decode path (raw zlib
streaming with multi-member support, own line splitter, columns located by
header name) and the same row policy as build (drop replacement service
types containing 'bus' or 'ipv trein', completely cancelled services,
cancelled departures, empty departure delays; count and drop delays outside
0..255; then drop (company, type) groups with >= 1,000 rows and >= 99.9%
zeros, then drop scheduled-departure hours with >= 300 rows and >= 95%
zeros; fatal on malformed rows). Compares bytes
with the sample files and checks the index rows, the manifest totals,
and non-degeneracy. Reports per-month zero fraction, mean and lag-1
autocorrelation.
"""
import csv
from collections import Counter
import hashlib
import json
import multiprocessing
import re
import sys
import tomllib
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "rijdendetreinen_nl_train_departure_delay_minutes_u8"
SERIES_ID = "departure_delay_minutes_u8"
EXPECTED_MONTHS = [f"{y}-{m:02d}" for y in range(2023, 2027) for m in range(1, 13)][:47]  # 2023-01..2026-11
INT_RE = re.compile(r"^-?\d+$")
MIN_KEPT = 500_000
MAX_OUT_OF_RANGE_FRACTION = 1e-3
NO_RT_MIN_ROWS, NO_RT_ZERO = 1000, 0.999
OUTAGE_MIN_ROWS, OUTAGE_ZERO = 300, 0.95


def iter_lines(path: Path):
    """Yield decoded text lines (with line endings) from a possibly multi-member gzip."""
    pending = b""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            while chunk:
                out = d.decompress(chunk)
                pending += out
                if d.eof:
                    chunk = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    chunk = b""
                cut = pending.rfind(b"\n")
                if cut >= 0:
                    text = pending[:cut + 1].decode("utf-8")
                    for line in text[:-1].split("\n"):
                        yield line + "\n"
                    pending = pending[cut + 1:]
    pending += d.flush()
    if pending:
        for line in pending.decode("utf-8").split("\n"):
            if line:
                yield line + "\n"


def rederive(src: Path):
    reader = csv.reader(iter_lines(src))
    header = next(reader)
    col = {name: i for i, name in enumerate(header)}
    i_type = col["Service:Type"]
    i_comp = col["Service:Company"]
    i_svc = col["Service:Completely cancelled"]
    i_canc = col["Stop:Departure cancelled"]
    i_delay = col["Stop:Departure delay"]
    i_time = col["Stop:Departure time"]
    cand = []  # (value, (company, type), hour) after the per-row rules
    oor = 0
    rows = 0
    repl = 0
    for row in reader:
        rows += 1
        if len(row) != len(header):
            raise SystemExit(f"{src.name}: malformed row {rows}")
        if row[i_svc] not in ("true", "false", "") or row[i_canc] not in ("true", "false", ""):
            raise SystemExit(f"{src.name}: bad cancel flag in row {rows}")
        t = row[i_type].casefold().replace(".", "")
        if "bus" in t or "ipv trein" in t:
            repl += 1
            continue
        if row[i_svc] == "true" or row[i_canc] == "true" or row[i_delay] == "":
            continue
        s = row[i_delay]
        if not INT_RE.match(s):
            raise SystemExit(f"{src.name}: non-integer delay {s!r}")
        v = int(s)
        if not 0 <= v <= 255:
            oor += 1
            continue
        hour = row[i_time].partition(":")[0]
        if len(hour) != 13 or hour[10] != "T":
            raise SystemExit(f"{src.name}: bad departure time {row[i_time]!r}")
        cand.append((v, (row[i_comp], row[i_type]), hour))
    grp_all = Counter(g for _, g, _ in cand)
    grp_zero = Counter(g for v, g, _ in cand if v == 0)
    bad_groups = {g for g, c in grp_all.items() if c >= NO_RT_MIN_ROWS and grp_zero[g] / c >= NO_RT_ZERO}
    stage2 = [(v, h) for v, g, h in cand if g not in bad_groups]
    no_rt = len(cand) - len(stage2)
    hr_all = Counter(h for _, h in stage2)
    hr_zero = Counter(h for v, h in stage2 if v == 0)
    bad_hours = {h for h, c in hr_all.items() if c >= OUTAGE_MIN_ROWS and hr_zero[h] / c >= OUTAGE_ZERO}
    out = bytes(v for v, h in stage2 if h not in bad_hours)
    outage = len(stage2) - len(out)
    info = {
        "repl": repl, "no_rt": no_rt, "outage": outage,
        "groups": sorted((g[0], g[1], grp_all[g]) for g in bad_groups),
        "hours": sorted(bad_hours),
    }
    return out, oor, rows, info


def check_month(args):
    src, sample = args
    expect, oor, rows, info = rederive(src)
    got = sample.read_bytes()
    if got != expect:
        raise SystemExit(f"{sample.name}: bytes differ from independent re-derivation ({len(got)} vs {len(expect)})")
    n = len(got)
    hist = [0] * 256
    for b in got:
        hist[b] += 1
    mean = sum(i * c for i, c in enumerate(hist)) / n
    var = sum(c * (i - mean) ** 2 for i, c in enumerate(hist)) / n
    cov = 0.0
    prev = got[0]
    for b in got[1:]:
        cov += (prev - mean) * (b - mean)
        prev = b
    lag1 = cov / ((n - 1) * var) if var > 0 else 0.0
    return {
        "name": sample.name, "n": n, "rows": rows, "oor": oor, **info,
        "sha256": hashlib.sha256(got).hexdigest(), "hist": hist,
        "zero_fraction": hist[0] / n, "mean": mean, "lag1": lag1,
        "distinct": sum(1 for c in hist if c), "top": max(hist) / n,
        "min": min(i for i in range(256) if hist[i]), "max": max(i for i in range(256) if hist[i]),
    }


def main() -> None:
    root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    months = [r["month"] for r in rows]
    if months != EXPECTED_MONTHS:
        raise SystemExit(f"index months {months} != expected 2023-01..2026-11")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"services-{m}.bin" for m in EXPECTED_MONTHS):
        raise SystemExit(f"unexpected sample files on disk: {on_disk}")
    jobs = []
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r[k] != v:
                raise SystemExit(f"index {r['month']}: {k}={r[k]!r} expected {v!r}")
        src = root / "downloads" / DATASET_ID / "services" / f"services-{r['month']}.csv.gz"
        jobs.append((src, root / r["sample_path"]))
    stats = {s["month"]: s for s in json.loads(
        (root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())}
    with ProcessPoolExecutor(max_workers=12, mp_context=multiprocessing.get_context("fork")) as ex:
        results = list(ex.map(check_month, jobs))
    total = 0
    agg = [0] * 256
    for r, res in zip(rows, results):
        if r["value_count"] != res["n"] or r["sample_size_bytes"] != res["n"]:
            raise SystemExit(f"{res['name']}: index count mismatch")
        if r["sha256"] != res["sha256"] or r["min"] != res["min"] or r["max"] != res["max"]:
            raise SystemExit(f"{res['name']}: index sha256/min/max mismatch")
        if r["rows_out_of_range_dropped"] != res["oor"] or r["rows_total"] != res["rows"]:
            raise SystemExit(f"{res['name']}: index drop counts mismatch")
        if (r["rows_replacement_dropped"], r["rows_no_realtime_group_dropped"], r["rows_feed_outage_dropped"]) \
                != (res["repl"], res["no_rt"], res["outage"]):
            raise SystemExit(f"{res['name']}: replacement/no-real-time/outage counts mismatch "
                             f"(index {r['rows_replacement_dropped']}/{r['rows_no_realtime_group_dropped']}/"
                             f"{r['rows_feed_outage_dropped']} vs {res['repl']}/{res['no_rt']}/{res['outage']})")
        st = stats[r["month"]]
        if sorted((g["company"], g["type"], g["rows"]) for g in st["dropped_no_realtime_groups"]) != res["groups"] \
                or sorted(h["hour"] for h in st["dropped_feed_outage_hours"]) != res["hours"]:
            raise SystemExit(f"{res['name']}: dropped group/hour lists differ from ingest_stats.json")
        grp_s = "; ".join(f"{c}/{t}={k}" for c, t, k in res["groups"]) or "-"
        hrs = res["hours"]
        print(f"{res['name']}: no_realtime_groups=[{grp_s}] rows={res['no_rt']}  "
              f"outage_hours={len(hrs)} {hrs} rows={res['outage']}  replacement_rows={res['repl']}", flush=True)
        if res["n"] < MIN_KEPT or res["distinct"] < 20 or res["top"] >= 0.95:
            raise SystemExit(f"{res['name']}: degenerate sample (n={res['n']}, distinct={res['distinct']}, top={res['top']:.3f})")
        if res["oor"] > MAX_OUT_OF_RANGE_FRACTION * res["n"]:
            raise SystemExit(f"{res['name']}: too many out-of-range delays ({res['oor']})")
        warn = "  WARNING zero fraction >= 0.80" if res["zero_fraction"] >= 0.80 else ""
        print(f"{res['name']}: n={res['n']} zero={res['zero_fraction']:.4f} mean={res['mean']:.3f} "
              f"lag1={res['lag1']:.3f} distinct={res['distinct']} max={res['max']} oor={res['oor']}{warn}", flush=True)
        total += res["n"]
        for i, c in enumerate(res["hist"]):
            agg[i] += c
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total}")
    print(f"aggregate: samples={len(rows)} values={total} zero_fraction={agg[0] / total:.4f} "
          f"top_values={sorted(((c, i) for i, c in enumerate(agg)), reverse=True)[:8]}")
    print("verify=ok")


if __name__ == "__main__":
    main()
