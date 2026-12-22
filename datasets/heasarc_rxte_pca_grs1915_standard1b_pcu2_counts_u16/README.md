# RXTE PCA Standard-1b light curves of GRS 1915+105: PCU2 counts per 1/8 s (uint16)

**Material.** The RXTE Proportional Counter Array Standard-1 mode
(DATAMODE `Standard1b`) writes, every 128 s, one row with 1024 bins of
0.125 s for each of the five Proportional Counter Units (PCUs). Each bin
holds the number of good xenon-layer events (all anode chains, channels
0-255, about 2-60 keV) counted in that PCU. This recipe keeps the
**PCU2** histogram (`XTE_SA/XeCntPcu2`, FITS `1024I` + `TZERO 32768`, so
native unsigned 16-bit) from every Standard-1b data file of every archived
RXTE observation of the microquasar **GRS 1915+105** (1996-2011).

GRS 1915+105 is the most variable bright X-ray binary that RXTE observed.
Its light curves move through steady states, ρ "heartbeat" oscillations
(about 50 s), large-amplitude limit cycles, dips and flares, on top of
Poisson noise. Typical bins hold 150-700 counts and bright states exceed
900. Samples are integer count streams that are bursty, quasi-periodic and
non-stationary.

**Sample** = one `FS46_<METstart>-<METstop>.gz` file, which is one contiguous
Standard-1b data segment (typically one orbit; 1-205 rows of 128 s,
median 17 rows = 17,408 values). Rows are kept in stored time order
and bins in time order, written as little-endian `uint16`.

## Scope (pinned by `discover.sh` → `sources.tsv`)

- HEASARC TAP `xtemaster`: `target_name LIKE 'GRS%1915%'` with status
  `archived` returns 1,783 obsids in 47 proposals (cycles 1-15).
- 1,758 obsid `pca/` directories exist. The other 25 are absent from the
  archive even though TAP lists them (`discovery_outcomes.tsv`).
- 2,197 `FS46_*.gz` files totalling 439,264,381 gzip bytes and 52,801 rows.
  All 2,197 pass the pinned Standard-1b regime check: one range request per
  header, exact 41-column layout, the XeCntPcu2 TZERO/TDDES pin, OBJECT and
  OBS_ID.
- Dedupe: a file overlapping an already kept file by more than one 128 s
  row would be dropped as a duplicate copy, and none do. Four pairs of
  consecutive obsids overlap by exactly one row at the hand-off. Both
  files of each pair are kept, and the overlaps are logged in
  `discover.log`.
- PCA gain epochs 2/3/4/5 hold 5/577/258/1,357 files. The epoch is recorded
  per file in `sources.tsv` and per sample in the index (`pca_gain_epoch`).
  The unit (events per bin) does not change.

## Row and missing-value policy

There is no null value. A 128 s row whose 1024 PCU2 bins are **all 0 or 1**
(max <= 1) means PCU2 was off for that row. A live PCU2 records about 2-4
background counts per bin even when the source is Earth-occulted, so a
live row essentially never stays at or below 1 for 1024 bins. Such rows
are dropped: 1,442 of 52,801 rows, 157 of which hold a few stray 1-counts
(high voltage off or ramping). Zeros inside partially live rows (PCU2
switched off or on mid-row) are kept as recorded. A file with no live row
is skipped (`pcu2_off`), and so is a sample byte-identical to an earlier
one (`duplicate_content`). No GTI, occultation or SAA screening is done,
and there is no background subtraction or dead-time correction. Each
sample's index row records the zero fraction, the dominant-value fraction,
row gaps and dropped rows, and `file_stats.json` summarizes them.

## Realized output

2,188 samples from 1,756 obsids and 47 proposals. Nine files had no live
PCU2 row and were skipped (`pcu2_off`); none were duplicate content.
52,591,616 values in 105,183,232 bytes. Samples hold a median of 16,384
values (min 1,024, max 209,920), and the largest count is 1,765 per bin.
Zeros make up 1.33% of values. Most are Poisson zeros in the about 19%
of kept rows that are background only (source Earth-occulted or
off-source, 2-4 counts per bin); the rest are partial rows where PCU2
switched on or off mid-row. Samples per gain epoch 2/3/4/5: 5/573/258/1,352.

## Homogeneity choices

- One source, one mode (Standard-1b, 0.125 s), one detector unit, one unit
  of measure (counts per bin, all layers). Other sources are excluded,
  since their count scales would form separate regimes.
- PCU0, PCU1, PCU3 and PCU4 measure the same quantity in sibling detectors,
  and are often off. They would be clone series, so only PCU2 is kept,
  being the unit most often on. Background/veto histograms (RemainingCnt,
  VpCnt, VLECnt) and the 30 calibration spectra are excluded.

## Scripts

- `discover.sh` (author phase only) runs `scripts/discover.py`: TAP, listings
  and header range requests, all through curl. It writes `sources.tsv`,
  `discovery_outcomes.tsv` and `discover.log`.
- `download.sh` fetches the NASA SMD license page (and checks the CC0
  sentence), then each pinned file with resumable curl, an exact size
  check and gzip magic. `scripts/check_payload.py` then validates gzip CRC,
  every HDU's FITS CHECKSUM, the XTE_SA DATASUM, pinned header values, the
  regime and non-overlapping rows. It deletes invalid files and writes
  `download_plan.tsv` (SHA-256).
  Five archived files have header CHECKSUM cards that no longer match in
  every HDU: 90024-02-42-00 and 91701-01-14-01, -44-00, -44-01 and -45-00.
  All five were last modified on 2008-12-23 and carry TIMEZERO 3.37842941.
  Their headers were evidently edited after creation without the checksums
  being refreshed. Every HDU's DATASUM still verifies, and repeated fetches
  are byte-identical. For exactly these files `check_payload.py` tolerates
  the stale header CHECKSUM only if every HDU's DATASUM verifies and the
  whole gzip payload matches a SHA-256 pinned in the script.
- `build.sh` runs `scripts/selftest.py`, which builds a synthetic gzip FITS
  file with valid checksums, CONTINUE cards and a dead row, then
  `scripts/build.py`.
- `verify.sh` uses its own FITS reader to re-decode every file and
  recompute each sample byte-for-byte. It also checks the index, stats,
  floors and manifest totals. Constant samples are fatal.

## License

The data are CC0 under the NASA SMD data license for NASA-led missions
(https://science.data.nasa.gov/about/license), and the HEASARC data policy
says "HEASARC materials are all available freely for your use." RXTE was a
NASA GSFC-led mission and its data have no proprietary period.

## Known caveats

- Width use: most bins lie in 100-700, so roughly 8-10 significant bits.
  The native storage is still unsigned 16-bit, and bright states reach
  about 1000.
- Steady-state segments look like Poisson noise around a slowly varying
  baseline, so the nearest corpus families are other count series (EPA
  RadNet cpm, BATSE/GBM counts).
- The extraction ratio is about 4:1 (439 MB of gzip for roughly 108 MB of
  samples), because XeCntPcu2 is 2 KB of each 31.7 KB row.
