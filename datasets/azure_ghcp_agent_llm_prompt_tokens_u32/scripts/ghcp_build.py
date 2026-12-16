#!/usr/bin/env python3
"""Build per-shard uint32 token-count samples from the GHCP agent trace archives.

Streams each pinned date.YYYY-MM-DD.tar.gz sequentially (tarfile 'r|gz', no
extraction to disk), gunzips every shard-NNNN.jsonl.gz member in memory, and
walks sessions (file line order) -> turns -> llm_calls (array order). For every
call with recorded token accounting it emits tokens.prompt to the prompt series
and tokens.cached to the cached series, as little-endian uint32. One sample per
upstream shard file per series.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import shutil
import struct
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ghcp_common import (  # noqa: E402
    ARCHIVES,
    DATASET_ID,
    DIR_RE,
    MANIFEST_RE,
    SERIES_CACHED,
    SERIES_PROMPT,
    SHARD_RE,
    U32_LIMIT,
    TraceError,
    archive_name,
    sample_name,
)


def token_pair(call: object, where: str) -> tuple[int, int] | str | None:
    """Return (prompt, cached), None when the call has no token accounting, or
    "cached_null" when prompt is recorded but cached is null (dropped from both
    series to keep them call-aligned)."""
    if not isinstance(call, dict):
        raise TraceError(f"{where}: llm_call is not an object")
    tokens = call.get("tokens")
    if tokens is None:
        return None
    if not isinstance(tokens, dict):
        raise TraceError(f"{where}: tokens is not an object: {type(tokens).__name__}")
    prompt = tokens.get("prompt")
    cached = tokens.get("cached")
    if prompt is None and cached is None:
        return None
    if prompt is None:
        raise TraceError(f"{where}: tokens.prompt is null but tokens.cached is not ({cached!r})")
    if type(prompt) is not int:
        raise TraceError(f"{where}: tokens.prompt is not a JSON integer: {prompt!r}")
    if cached is None:
        if prompt < 0 or prompt >= U32_LIMIT:
            raise TraceError(f"{where}: tokens.prompt out of uint32 range: {prompt}")
        return "cached_null"
    for label, value in (("prompt", prompt), ("cached", cached)):
        if type(value) is not int:  # rejects bool, float, str
            raise TraceError(f"{where}: tokens.{label} is not a JSON integer: {value!r}")
        if value < 0 or value >= U32_LIMIT:
            raise TraceError(f"{where}: tokens.{label} out of uint32 range: {value}")
    return prompt, cached


def decode_shard(raw: bytes, date: str, label: str) -> dict:
    prompts: list[int] = []
    cached: list[int] = []
    sessions = 0
    calls_total = 0
    calls_null = 0
    calls_cached_null = 0
    cached_gt_prompt = 0
    date_mismatch = 0
    for line_no, line in enumerate(raw.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TraceError(f"{label}:{line_no}: invalid JSON: {exc}") from exc
        if not isinstance(record, dict) or not isinstance(record.get("turns"), list):
            raise TraceError(f"{label}:{line_no}: session record lacks a turns array")
        if record.get("date") != date:
            date_mismatch += 1
        sessions += 1
        for t_index, turn in enumerate(record["turns"]):
            if not isinstance(turn, dict):
                raise TraceError(f"{label}:{line_no}: turn {t_index} is not an object")
            calls = turn.get("llm_calls", [])
            if calls is None:
                calls = []
            if not isinstance(calls, list):
                raise TraceError(f"{label}:{line_no}: turn {t_index} llm_calls is not an array")
            for c_index, call in enumerate(calls):
                calls_total += 1
                pair = token_pair(call, f"{label}:{line_no}:turn{t_index}:call{c_index}")
                if pair is None:
                    calls_null += 1
                    continue
                if pair == "cached_null":
                    calls_cached_null += 1
                    continue
                prompts.append(pair[0])
                cached.append(pair[1])
                if pair[1] > pair[0]:
                    cached_gt_prompt += 1
    return {
        "prompts": prompts,
        "cached": cached,
        "sessions": sessions,
        "calls_total": calls_total,
        "calls_null_tokens": calls_null,
        "calls_cached_null_only": calls_cached_null,
        "cached_gt_prompt": cached_gt_prompt,
        "session_date_mismatch": date_mismatch,
    }


def check_upstream_manifest(obj: object, date: str, shard_stats: list[dict]) -> list[str]:
    """Strictly cross-check date=<day>/manifest.json against the decoded tar.

    Observed schema: {"complete": true, "date": day, "n_sessions": int, "n_shards": int,
    "shards": [{"shard_idx": int, "n_sessions": int, "size_bytes": int}, ...], ...}.
    """
    if not isinstance(obj, dict) or not isinstance(obj.get("shards"), list):
        raise TraceError(f"manifest.json for {date} lacks a shards array")
    if obj.get("date") != date:
        raise TraceError(f"manifest.json date {obj.get('date')!r} != partition {date}")
    if obj.get("complete") is not True:
        raise TraceError(f"manifest.json for {date} is not marked complete")
    actual = {int(s["member"].rsplit("shard-", 1)[1][:4]): s for s in shard_stats}
    claimed = {}
    for entry in obj["shards"]:
        if not isinstance(entry, dict) or type(entry.get("shard_idx")) is not int:
            raise TraceError(f"manifest.json for {date}: malformed shard entry {entry!r}")
        claimed[entry["shard_idx"]] = entry
    if set(claimed) != set(actual) or obj.get("n_shards") != len(actual):
        raise TraceError(f"manifest.json for {date}: shard set differs from tar members ({len(claimed)}/{obj.get('n_shards')} vs {len(actual)})")
    for idx, entry in claimed.items():
        if entry.get("n_sessions") != actual[idx]["sessions"]:
            raise TraceError(f"manifest.json for {date}: shard {idx} n_sessions {entry.get('n_sessions')} != decoded {actual[idx]['sessions']}")
        if entry.get("size_bytes") != actual[idx]["member_bytes"]:
            raise TraceError(f"manifest.json for {date}: shard {idx} size_bytes {entry.get('size_bytes')} != member {actual[idx]['member_bytes']}")
    total_sessions = sum(s["sessions"] for s in shard_stats)
    if obj.get("n_sessions") != total_sessions:
        raise TraceError(f"manifest.json for {date}: n_sessions {obj.get('n_sessions')} != decoded {total_sessions}")
    return [f"shards_match={len(actual)}", "per_shard_n_sessions_match", "per_shard_size_bytes_match", f"n_sessions_match={total_sessions}"]


def process_archive(task: tuple[str, str, str, str]) -> dict:
    date, archive_path, samples_root, data_root = task
    samples_root_p = Path(samples_root)
    data_root_p = Path(data_root)
    rows: list[dict] = []
    shard_stats: list[dict] = []
    manifest_obj = None
    shard_names: list[str] = []
    with open(archive_path, "rb") as handle, tarfile.open(fileobj=handle, mode="r|gz") as tar:
        for member in tar:
            name = member.name
            if member.isdir():
                if not DIR_RE.match(name) or DIR_RE.match(name).group(1) != date:
                    raise TraceError(f"{archive_path}: unexpected directory member {name!r}")
                continue
            if not member.isfile():
                raise TraceError(f"{archive_path}: unexpected non-file member {name!r}")
            m_manifest = MANIFEST_RE.match(name)
            m_shard = SHARD_RE.match(name)
            if m_manifest:
                if m_manifest.group(1) != date or manifest_obj is not None:
                    raise TraceError(f"{archive_path}: unexpected manifest member {name!r}")
                manifest_obj = json.loads(tar.extractfile(member).read())
                continue
            if not m_shard or m_shard.group(1) != date:
                raise TraceError(f"{archive_path}: unexpected member {name!r}")
            shard = m_shard.group(2)
            if shard in shard_names:
                raise TraceError(f"{archive_path}: duplicate shard {name!r}")
            shard_names.append(shard)
            payload = tar.extractfile(member).read()
            if payload[:2] != b"\x1f\x8b":
                raise TraceError(f"{archive_path}: {name} is not gzip")
            raw = gzip.decompress(payload)
            result = decode_shard(raw, date, name)
            if result["sessions"] == 0 or not result["prompts"]:
                raise TraceError(f"{name}: shard holds no sessions or no token-bearing calls")
            n = len(result["prompts"])
            fname = sample_name(date, shard)
            for series_id, values in ((SERIES_PROMPT, result["prompts"]), (SERIES_CACHED, result["cached"])):
                out_dir = samples_root_p / series_id
                out_path = out_dir / fname
                out_path.write_bytes(struct.pack(f"<{n}I", *values))
                rows.append(
                    {
                        "dataset_id": DATASET_ID,
                        "series_id": series_id,
                        "sample_path": out_path.relative_to(data_root_p).as_posix(),
                        "numeric_kind": "uint",
                        "bit_width": 32,
                        "endianness": "little",
                        "element_size_bytes": 4,
                        "sample_size_bytes": 4 * n,
                        "value_count": n,
                        "source_member": name,
                        "source_archive": archive_name(date),
                        "sessions": result["sessions"],
                        "llm_calls_total": result["calls_total"],
                        "llm_calls_null_tokens": result["calls_null_tokens"],
                        "llm_calls_cached_null_only": result["calls_cached_null_only"],
                        "min": min(values),
                        "max": max(values),
                    }
                )
            shard_stats.append(
                {
                    "member": name,
                    "member_bytes": member.size,
                    "sessions": result["sessions"],
                    "llm_calls_total": result["calls_total"],
                    "llm_calls_null_tokens": result["calls_null_tokens"],
                    "llm_calls_cached_null_only": result["calls_cached_null_only"],
                    "values_per_series": n,
                    "cached_gt_prompt": result["cached_gt_prompt"],
                    "session_date_mismatch": result["session_date_mismatch"],
                    "prompt_over_65535": sum(1 for v in result["prompts"] if v > 65535),
                    "cached_zero": result["cached"].count(0),
                }
            )
    if not shard_names:
        raise TraceError(f"{archive_path}: no shard members")
    if manifest_obj is None:
        raise TraceError(f"{archive_path}: no manifest.json member")
    manifest_checks = check_upstream_manifest(manifest_obj, date, shard_stats)
    return {
        "date": date,
        "archive": archive_name(date),
        "rows": rows,
        "shards": shard_stats,
        "manifest_present": manifest_obj is not None,
        "manifest_checks": manifest_checks,
        "manifest_excerpt": json.dumps(manifest_obj, sort_keys=True)[:4000] if manifest_obj is not None else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--workers", type=int, default=7)
    args = parser.parse_args()
    data_root = Path(args.data_root).resolve()
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    tasks = []
    for date, size, _sha in ARCHIVES:
        path = downloads / archive_name(date)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-sized local archive {path}; run download.sh")
        tasks.append((date, str(path), str(samples_root), str(data_root)))

    if samples_root.exists():
        shutil.rmtree(samples_root)
    for series_id in (SERIES_PROMPT, SERIES_CACHED):
        (samples_root / series_id).mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for result in pool.map(process_archive, tasks):
            print(
                f"archive={result['archive']} shards={len(result['shards'])} "
                f"sessions={sum(s['sessions'] for s in result['shards'])} "
                f"values_per_series={sum(s['values_per_series'] for s in result['shards'])} "
                f"manifest={result['manifest_present']} checks={result['manifest_checks']}",
                flush=True,
            )
            results.append(result)

    rows = [row for result in results for row in result["rows"]]
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with index_path.open("w", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")

    totals: dict[str, dict] = {}
    for series_id in (SERIES_PROMPT, SERIES_CACHED):
        srows = [r for r in rows if r["series_id"] == series_id]
        counts = sorted(r["value_count"] for r in srows)
        totals[series_id] = {
            "sample_count": len(srows),
            "value_count": sum(counts),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in srows),
            "median_values": counts[len(counts) // 2] if counts else 0,
            "min_values": counts[0] if counts else 0,
            "min": min(r["min"] for r in srows),
            "max": max(r["max"] for r in srows),
        }
    all_shards = [s for result in results for s in result["shards"]]
    stats = {
        "dataset_id": DATASET_ID,
        "archives": [
            {
                "archive": r["archive"],
                "shards": len(r["shards"]),
                "sessions": sum(s["sessions"] for s in r["shards"]),
                "llm_calls_total": sum(s["llm_calls_total"] for s in r["shards"]),
                "llm_calls_null_tokens": sum(s["llm_calls_null_tokens"] for s in r["shards"]),
                "llm_calls_cached_null_only": sum(s["llm_calls_cached_null_only"] for s in r["shards"]),
                "manifest_present": r["manifest_present"],
                "manifest_checks": r["manifest_checks"],
                "manifest_excerpt": r["manifest_excerpt"],
            }
            for r in results
        ],
        "totals": {
            "shards": len(all_shards),
            "sessions": sum(s["sessions"] for s in all_shards),
            "llm_calls_total": sum(s["llm_calls_total"] for s in all_shards),
            "llm_calls_null_tokens": sum(s["llm_calls_null_tokens"] for s in all_shards),
            "llm_calls_cached_null_only": sum(s["llm_calls_cached_null_only"] for s in all_shards),
            "cached_gt_prompt": sum(s["cached_gt_prompt"] for s in all_shards),
            "session_date_mismatch": sum(s["session_date_mismatch"] for s in all_shards),
            "prompt_over_65535": sum(s["prompt_over_65535"] for s in all_shards),
            "cached_zero": sum(s["cached_zero"] for s in all_shards),
        },
        "series": totals,
        "shards": all_shards,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"totals": stats["totals"], "series": totals}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TraceError as exc:
        raise SystemExit(f"FATAL: {exc}")
