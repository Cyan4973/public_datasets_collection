#!/usr/bin/env python3
"""Build S-BIAD2088 JPK QI vDeflection samples from the local AFM.tar.gz prefix.

usage: build_samples.py RECIPE_DIR DATA_ROOT

For each complete .jpk-qi-data member of the tar prefix (archive order), the
member is extracted to a temporary file under extracted/<id>/, opened with
zipfile (central directory, CRC-checked reads), and its vDeflection channel
is emitted as one little-endian int32 sample: pixel index 0..N-1, and per
pixel segment 0 (extend, as stored: up to the map's nominal point count, shorter
when the QI setpoint trigger ended the approach early) then segment 1 (retract,
exactly the nominal point count). The nominal count is the map's
force-settings extend/retract num-points (300, 400 or 500 in this deposit).
The temporary file is deleted right after use.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tarstream import GzipPrefixReader, iter_members  # noqa: E402

DATASET_ID = "bia_sbiad2088_jpk_qi_afm_vdeflection_i32"
SERIES_ID = "jpk_qi_vdeflection_i32"
PREFIX_NAME = "AFM.tar.gz.prefix"
SEGMENTS = (0, 1)
LCD_TYPE = "integer-data"
ENCODER_TYPE = "signedinteger"
MAX_SKIPPED_PIXEL_FRACTION = 0.01
MIN_DISTINCT_VALUES = 1000
MAX_MAPS = int(os.environ.get("JPKQI_SELFTEST_MAX_MAPS", "40"))
MAX_PRIMARY_BYTES = 950_000_000
MIN_MAPS = int(os.environ.get("JPKQI_SELFTEST_MIN_MAPS", "5"))

PIXEL_HEADER_RE = re.compile(r"^index/(\d+)/header\.properties$")


def parse_properties(raw: bytes) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line[0] in "#!":
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        props[key.strip().replace("\\:", ":")] = value.strip().replace("\\:", ":").replace("\\=", "=")
    return props


def safe_stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    if base.endswith(".jpk-qi-data"):
        base = base[: -len(".jpk-qi-data")]
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_")


def grid_value(props: dict[str, str], suffix: str) -> int | None:
    for key, value in props.items():
        if key.endswith(suffix):
            try:
                return int(value)
            except ValueError:
                return None
    return None


class MapRejected(Exception):
    pass


def read_map(path: Path) -> dict:
    """Decode one .jpk-qi-data ZIP; return values (array 'i', native order) and metadata."""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        for required in ("header.properties", "shared-data/header.properties"):
            if required not in names:
                raise MapRejected(f"missing_{required.replace('/', '_')}")
        top = parse_properties(zf.read("header.properties"))
        shared = parse_properties(zf.read("shared-data/header.properties"))
        if not top.get("type", "").startswith("quantitative-imaging-map"):
            raise MapRejected(f"top_type_{top.get('type', 'none')}")
        try:
            nominal = int(top.get("quantitative-imaging-map.settings.force-settings.extend.num-points", ""))
            nominal_r = int(top.get("quantitative-imaging-map.settings.force-settings.retract.num-points", ""))
        except ValueError:
            raise MapRejected("nominal_points_missing")
        if nominal != nominal_r or nominal <= 0:
            raise MapRejected("nominal_extend_retract_differ")
        pixel_ids = sorted(int(m.group(1)) for n in names if (m := PIXEL_HEADER_RE.match(n)))
        if not pixel_ids:
            raise MapRejected("no_pixels")
        n_pixels = pixel_ids[-1] + 1
        present = set(pixel_ids)
        lcd_index: str | None = None
        values = array("i")
        skipped = collections.Counter()
        kept_pixels = 0
        setpoints = collections.Counter()
        extend_points_total = 0
        extend_short = 0
        for pixel in range(n_pixels):
            if pixel not in present:
                skipped["pixel_header_missing"] += 1
                continue
            pix = parse_properties(zf.read(f"index/{pixel}/header.properties"))
            if pix.get("quantitative-imaging-series.force-segments.count") != str(len(SEGMENTS)):
                skipped["segment_count_not_2"] += 1
                continue
            curve = array("i")
            reason = None
            for seg in SEGMENTS:
                base = f"index/{pixel}/segments/{seg}/"
                if base + "segment-header.properties" not in names:
                    reason = "segment_header_missing"
                    break
                sh = parse_properties(zf.read(base + "segment-header.properties"))
                lcd = sh.get("channel.vDeflection.lcd-info.*")
                if lcd is None or "vDeflection" not in sh.get("channels.list", "").split():
                    reason = "vdeflection_channel_missing"
                    break
                if lcd_index is None:
                    lcd_index = lcd
                if lcd != lcd_index:
                    raise MapRejected("vdeflection_lcd_index_inconsistent")
                n_seg = sh.get("force-segment-header.num-points")
                if n_seg is None or n_seg != sh.get("channel.vDeflection.data.num-points") or not n_seg.isdigit():
                    reason = "num_points_inconsistent"
                    break
                n_seg = int(n_seg)
                if seg == 1 and n_seg != nominal:
                    reason = "retract_points_not_nominal"
                    break
                if seg == 0 and not 1 <= n_seg <= nominal:
                    reason = "extend_points_out_of_range"
                    break
                if sh.get("channel.vDeflection.data.file.format") != "raw":
                    raise MapRejected("vdeflection_format_not_raw")
                rel = sh.get("channel.vDeflection.data.file.name", "")
                if base + rel not in names:
                    reason = "vdeflection_data_missing"
                    break
                data = zf.read(base + rel)
                if len(data) != 4 * n_seg:
                    reason = "vdeflection_data_size"
                    break
                seg_values = array("i")
                seg_values.frombytes(data)
                if sys.byteorder == "little":
                    seg_values.byteswap()  # source is big-endian int32
                curve.extend(seg_values)
                if seg == 0:
                    ext_n = n_seg
            if reason:
                skipped[reason] += 1
                continue
            values.extend(curve)
            kept_pixels += 1
            extend_points_total += ext_n
            extend_short += ext_n < nominal
            sp = pix.get("quantitative-imaging-series.header.quantitative-imaging-settings.extend.setpoint")
            if sp is not None:
                setpoints[sp] += 1
        if lcd_index is None:
            raise MapRejected("no_vdeflection_segments")
        prefix = f"lcd-info.{lcd_index}."
        lcd = {k[len(prefix):]: v for k, v in shared.items() if k.startswith(prefix)}
        if lcd.get("channel.name") != "vDeflection":
            raise MapRejected(f"lcd_channel_{lcd.get('channel.name')}")
        if lcd.get("type") != LCD_TYPE:
            raise MapRejected(f"lcd_type_{lcd.get('type')}")
        if lcd.get("encoder.type") != ENCODER_TYPE:
            raise MapRejected(f"encoder_type_{lcd.get('encoder.type')}")
        encoder = {k: v for k, v in sorted(lcd.items()) if k.startswith("encoder.")}
        return {
            "values": values,
            "nominal_points_per_segment": nominal,
            "extend_points_total": extend_points_total,
            "retract_points_total": kept_pixels * nominal,
            "extend_segments_short": extend_short,
            "pixels_total": n_pixels,
            "pixels_kept": kept_pixels,
            "pixels_skipped": sum(skipped.values()),
            "skip_reasons": dict(skipped),
            "lcd_index": lcd_index,
            "encoder": encoder,
            "grid_ilength": grid_value(top, "grid.ilength"),
            "grid_jlength": grid_value(top, "grid.jlength"),
            "extend_setpoints": dict(setpoints.most_common(3)),
            "zip_entries": len(names),
        }


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    del recipe_dir
    prefix = data_root / "downloads" / DATASET_ID / PREFIX_NAME
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    tmp_dir = data_root / "extracted" / DATASET_ID
    if not prefix.is_file():
        print(f"FATAL: missing {prefix}; run download.sh first", file=sys.stderr)
        return 1
    if sys.byteorder != "little":
        print("FATAL: build assumes a little-endian host for array.tofile output", file=sys.stderr)
        return 1
    shutil.rmtree(sample_dir.parent, ignore_errors=True)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    for d in (sample_dir, index_dir, filtered_dir, tmp_dir):
        d.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / "current_member.jpk-qi-data"

    rows: list[dict] = []
    decisions: list[dict] = []
    reference_encoder: dict | None = None
    primary_bytes = 0
    with prefix.open("rb") as handle:
        reader = GzipPrefixReader(handle)
        for ordinal, member in enumerate(iter_members(reader)):
            decision = {"ordinal": ordinal, "name": member.name, "typeflag": member.typeflag, "size": member.size,
                        "tar_data_offset": member.data_offset}
            decisions.append(decision)
            if member.typeflag not in ("0", "7") or not member.name.endswith(".jpk-qi-data"):
                decision["action"] = "skip_not_jpk_qi_data"
                continue
            if len(rows) >= MAX_MAPS:
                decision["action"] = "skip_map_cap_reached"
                break
            try:
                with tmp_path.open("wb") as out:
                    copied = member.copy_to(out)
                if copied < member.size:
                    decision["action"] = "drop_truncated_by_prefix"
                    break
                try:
                    info = read_map(tmp_path)
                except MapRejected as exc:
                    decision["action"] = f"drop_{exc}"
                    print(f"drop ordinal={ordinal} reason={exc} name={member.name}")
                    continue
                except zipfile.BadZipFile as exc:
                    decision["action"] = "drop_bad_zip"
                    print(f"drop ordinal={ordinal} bad_zip={exc} name={member.name}")
                    continue
            finally:
                tmp_path.unlink(missing_ok=True)
            values = info.pop("values")
            if info["pixels_skipped"] > MAX_SKIPPED_PIXEL_FRACTION * info["pixels_total"]:
                decision["action"] = "drop_too_many_incomplete_pixels"
                decision["skip_reasons"] = info["skip_reasons"]
                print(f"drop ordinal={ordinal} incomplete_pixels={info['skip_reasons']} name={member.name}")
                continue
            if reference_encoder is None:
                reference_encoder = info["encoder"]
            if info["encoder"] != reference_encoder:
                decision["action"] = "drop_encoder_differs_from_first_map"
                decision["encoder"] = info["encoder"]
                print(f"drop ordinal={ordinal} encoder={info['encoder']} name={member.name}")
                continue
            distinct = len(set(values))
            if distinct < MIN_DISTINCT_VALUES:
                decision["action"] = "drop_degenerate"
                continue
            size_bytes = 4 * len(values)
            if primary_bytes + size_bytes > MAX_PRIMARY_BYTES:
                decision["action"] = "skip_primary_byte_cap"
                break
            sample_rel = Path("samples") / DATASET_ID / SERIES_ID / f"{len(rows):02d}_{safe_stem(member.name)}.i32"
            with (data_root / sample_rel).open("wb") as out:
                values.tofile(out)
            digest = hashlib.sha256(values.tobytes()).hexdigest()
            primary_bytes += size_bytes
            decision["action"] = "keep"
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": sample_rel.as_posix(),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": size_bytes,
                "value_count": len(values),
                "source_member": member.name,
                "source_member_size": member.size,
                "tar_data_offset": member.data_offset,
                "segments": ["extend", "retract"],
                "distinct_values": distinct,
                "min": min(values),
                "max": max(values),
                "sha256": digest,
            }
            row.update(info)
            rows.append(row)
            print(f"keep ordinal={ordinal} pixels={info['pixels_kept']}/{info['pixels_total']} values={len(values)} "
                  f"min={row['min']} max={row['max']} distinct={distinct} name={member.name}")

    with (filtered_dir / "member_decisions.jsonl").open("w", encoding="utf-8") as out:
        for d in decisions:
            out.write(json.dumps(d, sort_keys=True) + "\n")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": primary_bytes,
        "reference_encoder": reference_encoder,
        "decisions": collections.Counter(d.get("action", "unseen") for d in decisions),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))
    shutil.rmtree(tmp_dir, ignore_errors=True)
    if len(rows) < MIN_MAPS:
        print(f"FATAL: only {len(rows)} qualifying maps (< {MIN_MAPS})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
