# OOI RS01SBPS shallow-profiler SBE 16plus V2 CTD raw counts, uint32

Native raw sensor numbers of the Sea-Bird SBE 16plus V2 CTD `CTDPFA102` on the
OOI Cabled Array Oregon Slope Base shallow profiler (RS01SBPS-SF01A). The
profiler climbs from its ~200 m park depth to ~5 m about nine times a day, and
the CTD streams one output-format-0 (raw hex) record per second around the
clock. Each record holds three 24-bit sensor words. Each word becomes its own
homogeneous series, one little-endian uint32 sample per complete UTC day
(~86,400 values), in record order:

| series | SBE 16plus V2 format-0 field | meaning |
|---|---|---|
| `ctdpf_temperature_adc_counts_u32` | `tttttt` (chars 1-6) | thermistor A/D counts |
| `ctdpf_conductivity_freq_x256_u32` | `cccccc` (chars 7-12) | conductivity cell frequency × 256 |
| `ctdpf_pressure_adc_counts_u32` | `pppppp` (chars 13-18) | strain-gauge pressure A/D counts |

The 16-bit pressure-temperature compensation word `vvvv` and the 16-bit
external voltage word `wwww` (chars 19-26), as well as the port-agent NTP
timestamps, are not emitted.

- Source: <https://rawdata.oceanobservatories.org/files/RS01SBPS/SF01A/CTDPFA102/>
  (OOI raw archive, one port-agent file per UTC day, anonymous HTTPS).
- License: OOI Data Use Policy 1102-00010 (section 4.1, a broad written grant
  to use, copy, redistribute and create derivative works, plus NSF/OOI
  attribution under 1102-00020). These are the same terms and the same archive
  as the five accepted `ooi_*` recipes. Policy PDF sha256 `52dc5db1…990d2`,
  re-fetched 2026-12-15, unchanged.

## Width honesty

All three fields are 24-bit instrument words: six hex characters, so every
value is below 2^24 and the top byte of each little-endian uint32 is always
0x00. This is the native 24-bit ADC/counter output in a 32-bit word, comparable
to 24-bit seismic samples stored as int32. The values are not widened from a
smaller type. On probed days the magnitudes are T ≈ 2.9–4.6 × 10^5,
C ≈ 1.34–1.55 × 10^6 and P ≈ 5.4–7.2 × 10^5, so the upper two used bytes
carry real variation.

## Format and decoding

Port-agent frame (binary era, 2015-07 onward): sync `a3 9d 7a`, type byte,
big-endian uint16 length including the 16-byte header, big-endian uint16
checksum (XOR of every frame byte except the checksum field, the same scheme
as the accepted SPKIR recipe), and an 8-byte NTP timestamp. Every record of
this instrument is one type-1 frame of length 44: 26 upper-case hex characters
plus CR LF, for example `06B95014FE950AD30F60EA44D9` → T = 0x06B950 = 440,656,
C = 0x14FE95 = 1,375,893, P = 0x0AD30F = 709,391.

`scripts/ctd.py` walks the frames in file order. A frame becomes a record only
if it is XOR-valid, type 1, and its payload stripped of CR/LF matches
`^[0-9A-F]{26}$`. Other type-1 payloads are counted: pure hex longer than
26 characters is another output layout and **rejects the whole day**. This
guards against, for example, the 36-character records of the 200 m platform
CTD `CTDPFA103`, which is never mixed in. Fragments, prompts and lower-case
lines are counted as non-conforming. A frame that fails sync, length or XOR
triggers a resync to the next sync sequence, and the skipped bytes are
counted.

Files from 2014-10 to 2015-07 (6.6 MB/day) carry the same 26-hex records
inside ASCII `<OOI-TS …>` text framing. They are out of scope: the binary
framing is pinned, and the one such candidate tried (20150709) was rejected by
the pre-screen.

## Day selection (`discover.sh`, run 2026-12-15)

The year/month listings have gaps: 2017-02..06, 2018-04..05, 2019-10..2020-07
and 2023-03..07 are absent, and some months are thin. Discovery therefore
reads every month listing rather than assuming a calendar.

1. Complete day files: `..._YYYYMMDDT0000_UTC.dat` whose listing time is on
   their own date at or after 23:30, from 2015-07-01 onward.
2. 24-day slots counted from 2015-07-01 (143 slots up to 2026-08). In each
   slot, days are tried by distance to the slot middle, at most 6.
3. Remote pre-screen: one multipart range GET of 12 windows × 4,400 bytes
   (100 records each) at 01:00, 03:00, …, 23:00 UTC. It returns size, ETag and
   Last-Modified. A candidate passes with ≥ 900 conforming records, no other
   layout, ≤ 2 non-conforming frames, plausible ranges, a pressure span
   ≥ 60,000 counts (the profiler was profiling, not parked all day) and
   ≥ 3,608,000 bytes.

Result: 134 slots filled, 207 candidates tried (`prescreen.tsv`): 134 pass,
72 parked, 1 ASCII-framed. The 9 empty slots are 2015-07-01..24 and
2015-09-11..10-04 (commissioning, parked), 2022-06-18..08-28 and
2024-05-14..08-17 (profiler parked on every tried day). Selected days per year:
2015 6, 2016 15, 2017 9, 2018 12, 2019 12, 2020 7, 2021 15, 2022 12, 2023 9,
2024 12, 2025 15, 2026 10. Pinned download: 134 files, 509,225,613 bytes.

The parked regime is not lost: every selected day contains the long flat
park segments at ~200 m between profiles. Only days with no profile at all are
skipped.

## Full-day screen (download, build and verify)

- no type-1 frame with another hex layout;
- ≥ 82,000 records (a complete day has 86,399–86,400);
- non-conforming type-1 frames ≤ 0.2 % of records; resync-skipped bytes
  ≤ 0.1 % of the file;
- first record within 600 s after 00:00 UTC, last within 600 s before
  24:00 UTC (5 s tolerance for the port agent's day roll);
- every value < 2^24 and inside T 150,000–700,000, C 1,100,000–1,800,000,
  P 450,000–850,000;
- per series ≥ 1,000 distinct values, mode share ≤ 5 %, longest identical
  run ≤ 1,800 records;
- pressure span ≥ 60,000 counts.

`download.sh` records a correctly downloaded day that fails the screen as
`rejected: <reason>` in `download_plan.tsv` and deletes it. At least 85 % of
the pinned days must pass.

## Homogeneity notes

- One instrument position, one sensor model and one output format. The physical
  CTD unit is swapped at the annual Cabled Array turnarounds. Each unit has
  its own calibration, so the raw-count level for the same water differs
  somewhat between deployments (for example, park-depth conductivity
  counts sit near 1.375 M in some years and 1.47 M in others). The semantics,
  bit layout and scale are identical. The raw stream does not carry the
  serial number, so units are not separated.
- T and C both follow the thermocline, so they are correlated (C rises as T
  counts fall). They come from different sensors with different noise and
  magnitude, but if the Strict v2 gate flags them as sibling clones, the
  intended repair is to keep P and T and drop C.

## Scripts

- `discover.sh`: selection documentation (listings, one multipart range GET
  per candidate).
- `download.sh`: ETag check, resumable curl, full-day screen, SHA-256 into
  `download_plan.tsv`.
- `build.sh`: `scripts/ctd.py selftest` (synthetic frames with broken XOR,
  junk, non-data frames, split records, prompts, lower case, a 36-hex layout,
  plus one real frame), then `build`. Writes
  `samples/<id>/<series>/<YYYYMMDD>.bin`, the index and
  `filtered/<id>/ingest_stats.json` (per-day decode counters, per-series
  min/p01/median/p99/max, distinct values, mode share, longest run, and
  per-series byte-lane histograms).
- `verify.sh`: `scripts/verify_ctd.py`, an independent regex pattern-scan
  re-derivation. It compares every sample byte for byte, re-applies the day
  screen with its own constants, and checks the index fields, the download
  hashes, stray files and the manifest totals.

## Realized output (build 2026-12-16)

All 134 pinned days passed the download, build and verify screens. Each of the
3 series has 134 samples, 11,573,309 values and 46,293,236 bytes; the
primary total is 402 samples and 138,879,708 bytes. Records per day range
from 86,396 to 86,399, and no non-conforming frames were seen. The Strict v2
gate passed with no sibling-clone flag, so T, C and P are all kept. T and C
are strongly anti-correlated (Pearson r ≈ −0.94 to −0.99 on spot-checked
days, and −0.5 to −0.86 on first differences). Their magnitudes,
distributions and noise differ, so they are correlated sensors, not clones.

## Known caveats

- 24-bit values in 32-bit words (constant zero top byte), stated above.
- Pressure counts are not pressure-temperature compensated (the compensation
  word is dropped). They are the raw strain-gauge bridge output.
- Sampling is 1 Hz (86,399 records on the probed full day 2023-09-10); any
  dropped records stay gaps, record order is file order.
