# comma2k19 Toyota RAV4 raw CAN: accelerator-pedal position codes (uint8)

This recipe decodes one native 8-bit CAN signal from the raw CAN logs of the
2017 Toyota RAV4 in [comma2k19](https://huggingface.co/datasets/commaai/comma2k19).
That is chunks 1-2, dongle `b0c9d2329ad1606b`, and it is the whole RAV4 part
of the dataset. A comma panda logged every frame on the car's buses. comma2k19
publishes them per one-minute segment as four NumPy arrays under
`processed_log/CAN/raw_can/`: `src` (bus, `<i8`), `address` (CAN id, `<i8`),
`data` (8-byte payload, `|S8`) and `t` (log time in seconds, `<f8`).

| series | CAN frame | DBC signal | byte | type | physical value |
|---|---|---|---|---|---|
| `rav4_gas_pedal_u8` | 0x2C1 (705) GAS_PEDAL | `GAS_PEDAL : 55\|8@0+ (0.005,0)` | 6 | uint8 | 0.005 x code (200 = full pedal) |

One sample holds one segment's sequence of pedal codes, about 1,890 values
(31.5 Hz x 60 s), written as raw bytes:
`samples/<id>/rav4_gas_pedal_u8/<dongle>_<route-start>_seg<NN>.bin`. The
codes are the frame's byte 6, unchanged.

## Layout source

GAS_PEDAL (0x2C1) is no longer in current opendbc master. The layout is
therefore pinned to openpilot tag v0.5.13 (commit
`e47a2e6e308ffbd4b7e552d6b81e5dedf9b818d4`, 2018, the era of the
recordings), file `opendbc/toyota_rav4_2017_pt_generated.dbc`:

```
BO_ 705 GAS_PEDAL: 8 XXX
 SG_ GAS_RELEASED : 3|1@0+ (1,0) [0|1] "" XXX
 SG_ GAS_PEDAL : 55|8@0+ (0.005,0) [0|1] "" XXX
```

Motorola start bit 55, length 8 means the MSB is bit 7 of byte 6, so the
signal is the whole of byte 6. In that openpilot release,
`selfdrive/car/toyota/carstate.py` reads `GAS_PEDAL.GAS_PEDAL` as the car's
pedal position (`self.pedal_gas`, used when no gas interceptor is fitted) and
checks the message at 33 Hz. Both files are pinned and their exact lines are
re-checked.

## Why this signal, and why 8-bit

The pedal-position sensor reports an 8-bit field on the wire. uint8 is its
native width, not a narrowing. The material is a driver-input stream at about
31.5 Hz with a specific shape: long runs of exactly 0 while the foot is off
the pedal (most of these drives use openpilot / adaptive cruise), and smooth
press and release ramps, typically up to about 100-150 codes. Most deltas are
0 or ±1-3.

No other RAV4 signal is bundled. The DBC's other 8-bit fields are checksums,
constants (`SET_ME_*`), HUD/sign codes, or a cruise set-speed (a step-wise
setting, not a measurement). The screener asked not to inflate the recipe
with unrelated signals.

## Scope

- Source: `commaai/comma2k19` on Hugging Face, pinned to commit
  `4bff77c7254c654c28d4c2726186b4e825adccee`, `raw_data/Chunk_1.zip`
  (8,731,252,405 B) and `Chunk_2.zip` (9,054,474,112 B), both ZIP64.
- The upstream README states: "Chunks 1-2 of the dataset are of the RAV4 and
  the rest is the civic. The dongle_id of the RAV4 is `b0c9d2329ad1606b`".
  The planner and verify reject any segment directory in chunks 1-2 that does
  not belong to that dongle. The central directories show 21 routes per chunk,
  all RAV4: 188 + 194 = 382 segments, each with all four raw_can members.
- All 382 segments are planned and decoded.
- **Realized scope.** All 382 planned segments decoded: 720,753 0x2C1
  frames, 0 checksum failures, 0 other-bus copies, 0 t-reorders, 0 gaps over
  100 ms. 173 segments were dropped: 172 constant 0 for the whole minute
  (foot off the pedal under adaptive cruise) and 1 with only 645 frames
  (`2018-07-29--12-02-42/31`, a short final segment). Kept: **209 samples
  from all 42 routes**, 1,888-1,891 values each (median 1,890), 395,018
  values = 395,018 bytes. Value range 0-200 (200 = full pedal); 61.1% of the
  kept values are 0. GAS_RELEASED = 1 on 128,108 frames, all of them with
  pedal code 0 (0 violations). This is the whole natural population of
  non-constant RAV4 minutes in comma2k19, not a sub-sample.

## Decode and integrity

1. Bus: only `src == 0` frames are used. In 7 fully decoded probe segments
   0x2C1 appeared only on src 0 (the other logged buses are 1, 128 and 129).
   Frames at 0x2C1 on other buses are counted (`other_src_frames`) and
   ignored.
2. Checksum: Toyota frames carry a checksum in byte 7. openpilot v0.5.13
   `toyotacan.fix()` computes it as `addr_hi + addr_lo + len + sum(payload)`
   mod 256 (for 0x2C1: `0x02 + 0xC1 + 8 + sum(bytes 0..6)`). The DBC does not
   list a CHECKSUM signal for 0x2C1, but every probed frame passed (13,231 of
   13,231 across 7 segments). Failing frames are excluded and counted. A
   segment with more than 1% failures is dropped. This also guards against
   mis-addressed or zero-padded frames.
3. Order: frames are sorted stably by `raw_can/t`. In the probes `t` was
   non-decreasing (median period 32.1 ms, max 45 ms), so the sort was a
   no-op. Any reorder is flagged per sample (`reordered_by_t`).
4. GAS_RELEASED cross-check (byte 0 bit 3). In the probes it holds only as an
   implication: every frame with GAS_RELEASED = 1 has pedal code 0 (0
   violations in 13,231 frames), but many pedal-0 frames have
   GAS_RELEASED = 0, including whole all-zero segments. openpilot reads its
   own "gas released" from PCM_CRUISE (0x1D1), not from this bit. Build and
   verify count frames where GAS_RELEASED = 1 with a nonzero pedal, and fail
   if they exceed 1% of all frames. Per-sample counts are in the index.
5. Gaps over 100 ms are recorded per sample, never filled.

**Degenerate-series rule.** Build and verify apply the same rule per
segment. The segment is dropped, and listed with its reason in
`filtered/<id>/ingest_stats.json`, when:

- more than 1% of its selected frames fail the checksum,
- fewer than 1,000 valid frames remain,
- every value is equal (in practice, a whole minute of 0), or
- its payload duplicates an earlier kept sample.

## How the download works

The two archives total ~17.8 GB, but the recipe needs ~0.42 GB of them.
`download.sh` does all network I/O with curl:

1. Fetch seven small evidence files, listed in `small_files.tsv`: the HF
   card, the comma2k19 GitHub LICENSE and README, the openpilot v0.5.13
   LICENSE, the RAV4 DBC, `toyotacan.py` and `carstate.py`. Check their
   SHA-256, the MIT grants, the RAV4 statement, and the exact lines the
   decode relies on.
2. For each chunk, check the resolve `HEAD` (`x-repo-commit`,
   `x-linked-size`, and `x-linked-etag`, which is the LFS SHA-256). Fetch the
   4 KiB ZIP64 tail and check the EOCD. Fetch the central directory (SHA-256
   pinned; same pins as the accepted `comma2k19_global_pose_ecef_positions_f64`).
   Derive the segment plan, whose SHA-256 is also pinned. The four raw_can
   members of a segment are adjacent in the archive, so each segment needs
   one byte range.
3. Fetch the 382 ranges (~1.1 MB each, 418,871,452 B in total) with
   `curl --range`, 6 in parallel, with retries, `--max-filesize`, and a
   stall-based speed limit. Files already at the exact length are kept, so
   re-runs resume.
4. Validate every range:
   - local headers against the central directory,
   - raw inflate ending at the member boundary,
   - CRC32,
   - NPY descr/order/shape (`<i8` src/address, `|S8` data, `<f8` t),
   - equal length of the four arrays.

   Transport-corrupt ranges are deleted and refetched, for up to 6 rounds. A
   contract violation in a CRC-valid member is fatal.

Expected download: 418,871,452 B of ranges, 3,531,740 B of central
directories, plus about 0.2 MB of tails, headers, plans and small files.
Total: about 422.6 MB.

The `src` and `t` members (about 42% of the range bytes) are fetched
deliberately. They establish the bus and the frame order instead of assuming
them.

**Extraction ratio.** The kept output (395,018 B) is about 1/1,070 of the
download. That is the cost of a single 31.5 Hz signal inside a ~2,250-frame/s
CAN log. comma2k19 is the only public source of these RAV4 frames, and no
leaner per-signal file exists.

## Build and verify

- `build.sh` (local only) decodes every range, applies the rules above, and
  writes the samples, `index/<id>/samples.jsonl`, and
  `filtered/<id>/ingest_stats.json`. The stats include per-reason rejection
  lists, the global zero fraction and the GAS_RELEASED totals.
- `verify.sh` works independently. It re-derives the segment set from the
  downloaded central directories, without using the plan files. It then
  re-inflates every member and re-parses the NPY headers with a separate
  parser. It re-decodes every frame with a separate checksum form and a
  separate Motorola bit extraction. Finally it re-applies the rules, compares
  every sample byte, and reconciles the index fields, the build stats
  (aggregate SHA-256, rejection count, GAS_RELEASED totals) and the manifest
  `sample_count` / `total_size_bytes`. It rejects constant samples.
- `scripts/rav4_gas_pedal.py selftest` runs at the start of `download.sh`.
  It covers real probe frames (checksum and decode), a synthetic ZIP/ZIP64
  archive with deflated and stored members, injected checksum failures,
  other-bus copies, t-reordering, the degenerate rules, rejection of a non-RAV4
  dongle, and bad NPY headers.

## Known limitations

- The family is small (395,018 B, 209 samples), because the RAV4 part of
  comma2k19 is only 382 minutes and 172 of them are constant 0. It is the
  whole population.
- The value distribution is zero-heavy even after constant segments are
  dropped (61.1% zeros in the realized output). The gate's fill warning on this
  series reflects real driving (foot off the pedal), not padding.
- The 0x2C1 layout is from a 2018 openpilot DBC, not from current opendbc.
  Byte 6 tracks pedal motion as expected: zero runs, smooth ramps, and
  GAS_RELEASED = 1 only at 0. Still, the scale of 0.005 per code is the DBC's
  claim and was not checked independently.

## License

comma2k19 is MIT licensed: the HF card front matter has `license: mit`, and
the GitHub LICENSE reads "MIT License Copyright (c) 2018 comma.ai". The
openpilot files used as layout evidence are MIT ("Copyright (c) 2018,
Comma.ai, Inc."). Cite: Schafer et al., *A Commute in Data: The comma2k19
Dataset*, arXiv:1812.05752, 2018.
