# OOI Cabled Array VEL3D-B (Nobska MAVS-4) raw acoustic path velocity counts, int16

These are the native raw path words of the Nobska MAVS-4 3-D acoustic
travel-time current meters (OOI instrument class VEL3D-B) on the seafloor of
the OOI Regional Cabled Array:

| unit | site | setting | depth |
|---|---|---|---|
| `VEL3DB101` | RS01SLBS-MJ01A | Oregon Slope Base | ~2,900 m |
| `VEL3DB301` | RS03AXBS-MJ03A | Axial Seamount, base | ~2,600 m |
| `VEL3DB304` | RS03INT2-MJ03D | Axial Seamount International District hydrothermal vent field | ~1,500 m |

A MAVS-4 measures the differential travel time of acoustic pulses sent in
both directions along four paths (A–D) between transducer pairs. Once per
second it prints one ASCII record:

```
05 31 2018 23 52 24.25 014E 0050 FF04 0121   -2.0    1.7   -0.4   1.98 -0.26  0.97   5.0   8.7
MM DD YYYY hh mm ss.ss VPA  VPB  VPC  VPD    vx     vy     vz    (compass / tilt fields)
```

`VPA`..`VPD` are the raw signed 16-bit path velocity words, printed as four
hex digits. The instrument then turns them into its own decimal cm/s
velocities (`vx vy vz`). The recipe emits raw path words A, B and D. Each
path is a separate homogeneous int16 series, with one sample per (unit,
complete UTC day): about 86,400 values in record order. Path C is decoded
and health-screened (it counts toward the day screen) but not emitted,
because the realized Strict v2 check clusters it with path D as a sibling
clone (see "Homogeneity, siblings and novelty").

| series | record field |
|---|---|
| `mavs4_path_a_velocity_counts_i16` | `VPA` (field 7) |
| `mavs4_path_b_velocity_counts_i16` | `VPB` (field 8) |
| `mavs4_path_d_velocity_counts_i16` | `VPD` (field 10) |

The following are not emitted: the instrument's cm/s velocities, the
compass/tilt fields, the instrument clock (which reads 1970 on several
deployments) and the port-agent NTP timestamps.

- Source: <https://rawdata.oceanobservatories.org/files/> (OOI raw archive,
  directories `RS01SLBS/MJ01A/VEL3DB101/`, `RS03AXBS/MJ03A/VEL3DB301/`,
  `RS03INT2/MJ03D/VEL3DB304/`, one port-agent file per UTC day; anonymous
  HTTPS).
- License: OOI Data Use Policy 1102-00010, section 4.1. It is a broad written
  grant to use, copy, redistribute and create derivative works, plus NSF/OOI
  attribution under 1102-00020. These are the same terms and the same archive
  as the seven accepted `ooi_*` recipes. The policy PDF (sha256
  `52dc5db1…990d2`, 155,027 bytes) was re-fetched on 2026-12-20 and is
  unchanged since 2026-10-09.

## Values and width

On healthy days the words stay within about ±2,000 counts. Flow at these
sites (tides, plus the hydrothermal plume at the vent field) typically gives
±1,100. Every path sits on an **8-count lattice** with a constant residue
mod 8. The residue differs between paths, units and deployments, for example
6/0/4/1 for VEL3DB301 and 2/5/7/3 for VEL3DB101 in 2017–2023. The words are
native 16-bit two's complement, so int16 is the native width, not a widening.
Healthy paths also show rare **corrupt-word excursions**, mostly bit-14 flips
near ±16,000…17,000 and an occasional `0x8000`. These are part of the
instrument output and are kept, not despiked.

## Format and decoding (`scripts/vel3d.py`)

The port-agent frame (binary era) is: sync `a3 9d 7a`, a type byte, a
big-endian uint16 length that includes the 16-byte header, a big-endian
uint16 XOR checksum (over every byte except the checksum field), and an
8-byte NTP timestamp. On every probed file from 2015 to 2026, each record is
one type-1 frame of 112 bytes: a 96-byte line including CR LF.

The decoder does not rely on that. It walks the frames in order, resyncs on
any sync, length or XOR failure and counts the skipped bytes, concatenates
the type-1 payloads, and splits them on CR LF. A line is a record only if it
**fully** matches

```
\d\d \d\d \d{4} \d\d \d\d \d\d\.\d\d ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4})( +-?\d+\.\d+){8}
```

Other non-empty lines (prompts, fragments, lower case, truncated lines) are
counted as non-conforming. Conversion: `v = int(h, 16)`, then `v -= 65536`
when `v >= 32768`, written as little-endian int16. The record time is the
port-agent NTP time of the frame that holds the first byte of the line.

The selftest builds synthetic frames covering an XOR-broken frame, junk
between frames, a non-data frame, a record split across two frames, a prompt,
a lower-case line and a truncated line. It also decodes a real 112-byte frame
copied from `VEL3DB301_10.31.2.12_2101_20180601T0000_UTC.dat` and checks the
health screen on synthetic healthy, stuck, noisy and long-run paths. The
build decoder and the verifier's independent scanner were also
cross-checked: on 1.2 MB range slices of six real VEL3DB101 days they give
identical values.

### Era

Only binary-framed files that carry the hex path words are in scope:

- VEL3DB101 from 2015-07
- VEL3DB304 from 2015-08
- VEL3DB301 from 2016-07 (the archive has no VEL3DB301 files for
  2015-06 … 2016-06)

Older files (2014-08 … mid-2015) carry the path velocities as **decimal
cm/s**, either as unframed text (e.g. `VEL3DB301 20141015`) or as framed text
with 120-byte frames (e.g. `VEL3DB304 20150805`). That is a different
quantity, and these files fail the pre-screen (`prescreen.tsv`: five
VEL3DB304 2015-08 candidates `fail_records`).

## Day selection (`discover.sh` → `sources.tsv`, `prescreen.tsv`)

`discover.sh` was run on 2026-12-20, using metadata and about 67 KB range
probes per candidate.

1. It lists every month directory of the three units: 421 unit-months.
2. It keeps complete day files: modified on their own date at or after
   23:30, with a listed size of at least 99 % of 82,080 × 112 bytes.
3. It groups them per unit into **45-day slots from 2015-07-01** and tries up
   to six days per slot, nearest to the slot middle first.
4. One multipart range GET per candidate fetches 12 windows of 5,600 bytes
   (50 records each) at 01:00, 03:00, …, 23:00 UTC, which also returns size,
   ETag and Last-Modified.
5. A candidate passes if all 12 windows arrive, the file holds at least
   82,080 × 112 bytes, there are at least 540 conforming records and at most
   2 non-conforming lines, and at least 3 of 4 paths look healthy (at most
   1 % words beyond |4096|, at least 20 distinct values).

Result: 267 unit-slots, 257 filled (VEL3DB101 79, VEL3DB301 86, VEL3DB304 92),
2015-07-22 … 2026-12-19, 2,486,185,856 pinned bytes. Of the 322 candidates
tried, 257 passed, 59 failed on paths (53 of them VEL3DB101, whose paths B
and C are degraded for long periods), 5 failed on records (the decimal era)
and 1 failed on windows.

## Screens

**Day screen**, applied by `download.sh` (check-file), build and verify:

- at least 82,080 records (95 % of 86,400)
- non-conforming lines at most 0.2 % of records
- resync-skipped bytes at most 0.1 % of the file
- first record (port-agent time) within 600 s after 00:00 UTC, and last
  record within 600 s before 24:00 UTC (5 s tolerance)
- at least 2 healthy paths

A failing day is recorded as `rejected: …` in `download_plan.tsv` and its
file is deleted. The download fails if fewer than 85 % of the pinned days
pass.

**Per-path health screen.** A failing path is not emitted for that day; the
day's other paths are. It catches dead or degraded transducers, which are a
different generating process from a working path:

- corrupt words (|v| > 4096) at most 1 % of records
- at least 48 distinct values (six 8-count lattice steps)
- mode share at most 10 %
- longest identical run at most 600 records
- at least 99 % of words on the path's dominant residue mod 8

Probes found real failure cases. On VEL3DB101 2015-10-15, path B is stuck at
`0x8009` for the whole slice. On VEL3DB101 2017-06-15 and 2015-07-15, path A
and path C respectively are full-range noise, with 43 % and 85 % of words
beyond |2000|. On VEL3DB101 2025-09-10, path C has 10 % bit-14 flips. On
VEL3DB301 2020-03-20, path B has 17 %. Healthy paths with sparse excursions
(e.g. VEL3DB304 2023-06-15 path D, about 1 %) are kept unchanged.

The distinct-value floor was first set at 200 (screen version 1). The first
download run rejected 94 of 257 days that way, 56 of them with all paths
"unhealthy". Slices of two of those days (VEL3DB304 2024-04-21 and
2025-05-31, three 10,000-record windows each) are ordinary quiet-flow days.
Every path is on its 8-count lattice (100 %), the mode share is 2–5 %, the
longest identical run is 3–6, and the span is about 400–1,000 counts. That
gives 50–150 distinct values, so the floor was rejecting low current, not
broken transducers. Dead or stuck paths are still caught by the corrupt
fraction, mode share, run and lattice checks. Screen version 2 uses a floor
of 48. The day screen and the time-coverage checks are unchanged. Two days
whose first port-agent timestamp is garbage (VEL3DB304 2023-09-09,
VEL3DB301 2025-04-16) still fail the day screen.

## Realized output (build of 2026-12-20)

255 of 257 pinned days passed the day screen. The two rejected days have a
garbage first port-agent timestamp: VEL3DB304 2023-09-09 and
VEL3DB301 2025-04-16.

| series | samples (101 / 301 / 304) | values | bytes |
|---|---|---|---|
| `mavs4_path_a_velocity_counts_i16` | 254 (78 / 85 / 91) | 21,938,903 | 43,877,806 |
| `mavs4_path_b_velocity_counts_i16` | 232 (68 / 77 / 87) | 20,039,259 | 40,078,518 |
| `mavs4_path_d_velocity_counts_i16` | 254 (79 / 85 / 90) | 21,938,903 | 43,877,806 |

In total: 740 samples, 63.9 M values and 127,834,130 bytes. Each sample holds
85,095–86,397 values, median 86,395. A and D have identical totals by
coincidence. Their day sets differ by one day each: A has VEL3DB304
2021-12-18, D has VEL3DB101 2016-05-30, and both of those days have the same
record count. Verify requires the manifest totals to equal the realized
output.

Per (path, unit), after the health screen, the median per-day standard
deviation is 213–292 counts. The corrupt-word share (|v| > 4096) is
0.0004–0.06 %, highest on VEL3DB101 path B. The healthy VEL3DB101 paths
(RS01SLBS) are therefore not a separate regime from the Axial units.

## Homogeneity, siblings and novelty

- **One quantity.** Every series holds the same instrument word type (MAVS-4
  raw path velocity count), the same 8-count lattice and the same scale on all
  three units. The sites differ in flow regime (slope base, caldera base,
  vent-field plume), but the magnitudes overlap (about ±1,000 counts). Corrupt
  transducers are screened out per path rather than mixed in.
- **Three paths, three series.** The paths are de-interleaved rather than
  stored as tuples. A Strict v2 run on small probe slices flagged no
  siblings. On the realized four-path output,
  `tools/autocollect/strict_v2.py gate` clustered **C with D** as sibling
  clones (fdist 0.072, d_bf 0.003, c_top3 0.027). A and B did not cluster
  with each other or with C or D. Path C was therefore dropped from the
  output. The tool's medoid pick was a name tie-break (C), but D was kept
  because it passes the health screen on more days (254 vs 240; VEL3DB101
  path C is often degraded). The rerun on the three-series output reports
  no sibling clones, no redundant series, no fill or interleave warnings,
  and verdict STRONG. Per path, best bruteforce ratio / production gap /
  nearest fdist:
  - A: 3.00 / −1.73 % / 0.415
  - B: 3.00 / −0.49 % / 0.179
  - D: 3.19 / −1.70 % / 0.181

  The nearest neighbour of all three is
  `itslive_landsat8_greenland_velocity_pair_vxvy_i16:itslive_l8_pair_vy_i16`,
  with d_bf 0.23–0.29, far from clone thresholds. A and B are still
  geometrically related projections of the same flow, but by the gate's
  metrics they are not clones.
- **Novelty.** This is a new quantity and a new instrument line: raw
  acoustic travel-time path counts. The 8-bit
  `ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8` is a Nortek Vector ADV
  (Doppler) at another site and in other files. The 16-bit ADCP families
  (`zenodo_adcp_pd0_i16` and similar) carry Doppler earth-frame velocity in
  mm/s. No accepted recipe uses the `VEL3DB10x/30x` files.

## Questionable points

- The extraction ratio is low: about 128 MB of primary data from about
  2.49 GB of raw text. Each file is a 96-byte ASCII line per second, and no
  leaner source of the raw path words exists (OOI's processed products carry
  only the converted velocities).
- Mixing the three units in each path series is a judgment call. They share
  the instrument model, record format, lattice and scale, but differ in flow
  regime and, notably for VEL3DB101, in corrupt-word incidence.

## Files

- `discover.sh`: resolves `sources.tsv` / `prescreen.tsv` (metadata and range
  probes only).
- `download.sh`: HEAD ETag check, resumable curl (`-C -`, stall-based
  `--speed-limit/--speed-time`), size check, full day screen, SHA-256 into
  `download_plan.tsv`.
- `build.sh` → `scripts/vel3d.py build`: samples, `index/<id>/samples.jsonl`,
  and `filtered/<id>/ingest_stats.json` (per-day decode statistics, per-path
  health, byte-lane entropies).
- `verify.sh` → `scripts/verify_vel3d.py`: an independent regex frame scan
  with its own line splitter and hex unpacking. It re-applies both screens and
  checks the bytes, the index rows and the manifest totals, and that no
  unhealthy path or rejected day was emitted. It also checks that only the
  A/B/D series directories exist. It requires at least 20 samples per
  series. The day screen in both scripts counts healthy paths over all four
  paths, C included.
