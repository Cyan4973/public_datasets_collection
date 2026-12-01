# Jammertest 2025 GPS L1 C/N0 Pass Tracks (NMEA GSV SNR) UInt8

Per-satellite GPS L1 C/A carrier-to-noise density (C/N0, integer dB-Hz) as
reported in NMEA 0183 GSV sentences by two Sierra Wireless AirPrime 7455 GNSS
modules on one OpenWrt measurement node (node 3102). The data was recorded
during the Jammertest 2025 campaign on Andøya, Norway, 15–18 Sep 2025, daytime
only. Each sample is one satellite pass as tracked by one module, at about one
report per second, stored as raw `uint8`.

- Source: <https://huggingface.co/datasets/SimulaMet/gnss-nmea-jammertest25>,
  pinned at commit `5d85e0416cb661c27dd931ea84f094a8dcb6b6f4`
- File: `constellation.csv` (111,329,822 bytes, LFS sha256
  `bbcdc275…49781435`). The companion `gps.csv` (RMC/GGA fixes) is not
  downloaded.
- License: CC BY 4.0. The source is the dataset card front matter
  (`license: cc-by-4.0`), which `download.sh` re-checks in the pinned README.
- Citation: Mekrache, Evang, Gomola, Cicic, *GNSS Jamming and Spoofing
  Detection Using NMEA Data*, ICL-GNSS 2026. Code:
  <https://github.com/simula/icl-gnss26>.

## Output

`samples/hf_simulamet_jammertest25_gsv_cn0_u8/gps_l1_cn0_dbhz_u8/n3102_m<module>_prn<NN>_<start>.bin`.
One file per (module, PRN, pass), one byte per GSV report, values in dB-Hz
(12–62 in the emitted tracks). Index rows carry `module_id`, `prn`, `start_ts`,
`end_ts`, `max_internal_gap_ms`, min/max, distinct values and sha256.

## Selection and missing values

- Keep `system == "GP"` and PRN 1–32 (GPS space vehicles). Drop GLONASS rows
  (about 0.2%) and GP-talker SBAS PRNs 33–64: geostationary signals have no
  rise/set pass.
- A blank `snr` means "in view, not tracked". These rows are dropped and
  counted, never filled.
- `snr` must be an integral decimal in 1..99. A 0, a fraction or an
  out-of-range value fails the build.
- At most one report per (module, PRN, UTC second). The modules, mostly
  module 2 on 2025-09-16, emit extra partial GSV groups (for example only
  PRNs 07/30/33) a few ms before or after the full cycle. These repeat the
  same SNR, and without this rule a track would carry 2–3 reports per second.
  Within a second, the row from the largest exact-timestamp GSV group wins,
  with ties going to the earliest file row. 122,592 rows are dropped: 121,070
  with the same SNR as the kept row, 1,522 different (mostly by 1 dB). There
  are no exact-key duplicates. A rare side effect: when one genuine epoch is
  stamped late into the next second, one of the two epochs is lost.
- Track boundaries: each (module, PRN) report stream is sorted by timestamp
  and cut wherever two consecutive retained reports are **more than 600 s**
  apart. This cuts at satellite set/rise, at overnight recording stops and at
  long receiver outages. Shorter outages stay inside one pass without fill.
  Segments under 1,000 values, or constant ones, are dropped and counted.
  All counts go to `filtered/<id>/ingest_stats.json`.
- Modules 1 and 2 (two antenna configurations, same receiver model) are always
  separate tracks.

## Realized output

403 samples (201 module 1, 202 module 2) over 15–18 Sep 2025, 1,866,487
values (bytes). Median 3,848 values per pass, min 1,032, max 16,077. Values
range 12–62 dB-Hz. Report coverage is 0.53–0.82 reports/s (10th–90th
percentile) because of jamming outages and receiver dropouts. The median
largest internal gap is about 5 min. Dropped: 3,607 GLONASS rows, 20,733 SBAS
rows, 2,511 blank-SNR rows, 122,592 same-second repeats, and 376 segments
under 1,000 values (103,920 values).

## Jamming and spoofing content

The campaign ran scheduled jamming and spoofing tests
(<https://github.com/NPRA/jammertest-plan>). During jamming the module loses
lock. Satellites leave GSV together, so a pass shows C/N0 sagging and then a
reporting gap. When the gap is under 600 s the pass continues afterwards in
the same file. Spoofing intervals can bring phantom PRNs or abnormal C/N0
levels. These come from the same receiver and are the same quantity, so they
are kept rather than filtered out. Tracks are not labelled by attack type.

## Scripts

- `download.sh`: curl, resumable (`-C -`, stall-bounded with `--speed-limit`,
  no `--max-time`). Pins size and sha256, checks the CC BY 4.0 front matter
  and the CSV header. Takes a best-effort Hub API snapshot (anonymous calls
  are rate limited).
- `build.sh` → `scripts/build.py`: stdlib `csv`, writes samples, index and
  stats.
- `verify.sh` → `scripts/verify.py`: an independent parser (`csv.DictReader`,
  `strptime`) re-derives every track. It compares bytes, sha256, min/max,
  counts and manifest totals, and rejects constant or >90%-single-value
  samples.
