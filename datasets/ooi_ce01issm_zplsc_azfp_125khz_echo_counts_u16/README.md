# ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16

Raw per-ping echo counts of the 125 kHz channel of the upward-looking
ASL Environmental Sciences AZFP bio-acoustic sonar (OOI instrument class
ZPLSC-C, reference designator `CE01ISSM-MFD37-07-ZPLSCC000`) on the seafloor
multi-function node of the OOI Coastal Endurance Oregon Inshore Surface
Mooring (CE01ISSM, 44.66 N 124.10 W, ~25 m water depth). One uint16 sample per
hourly instrument data file: 240 pings x 2,650 range bins (1.17 cm each,
transducer to beyond the sea surface) = 636,000 values. The recipe takes 109
files spread over 14 recovered deployments (2016-2025) that share the same
acquisition settings.

## Source and license

- Archive: <https://rawdata.oceanobservatories.org/files/CE01ISSM/> with paths
  `<deployment>/instrmts/dcl37/ZPLSC_sn<serial>/DATA/<YYYYMM>/<YYMMDDHH>.01A`
  (anonymous HTTPS, directory listings; every complete file is exactly
  5,117,760 bytes).
- License: OOI Data Use Policy 1102-00010. Section 4.1 grants use, derivative
  works and redistribution; User Terms 1102-00020 require NSF/OOI
  acknowledgement. These are the same terms as the six accepted OOI raw-data
  recipes, e.g. `ooi_ce04osps_optaa_acs_spectral_counts_u16`.
- Deployment windows: OOI asset-management sheet
  `deployment/CE01ISSM_Deploy.csv`, transcribed into `deployments.tsv`
  (CSV sha256 `f25da519…cf87` on 2026-12-19).

## File format (validated on every record)

Each hourly `.01A` file holds 240 ping records of 21,324 bytes. Every record
has a 124-byte big-endian header
(`>HHHHIHHHHHHH4H4H4H4HHHHHHH4BHBBB4BB4H4H4HH5H2H`). The field names follow
the OOI mi-dataset `zplsc_c` parser and echopype's `parse_azfp.py`. The header
is followed by 4 channel blocks of 2,650 big-endian uint16 raw counts, in
board order. The probed header values agree with that layout:
`profile_flag` 0xFD02, `serial_number` = the deployment serial,
`burst_int` 900, timestamps at indices 5-11 that match the file name,
`dig_rate` 64000 x4, `lockout` 0, `num_bins` 2650 x4,
`range_samples_per_bin` 1, `ping_per_profile` 60, `avg_pings` 0,
`ping_period` 3, `data_type` 0 x4 (raw, unaveraged u16), `num_chan` 4,
`pulse_length` 1000 us x4, `board_num` (0,1,2,3) and
`frequency` (38,125,200,455) kHz. Board/channel index 1 is therefore 125 kHz
in every eligible deployment, and download/build/verify assert this on all
240 records of every file. Each hour is 4 bursts of 60 pings, 3 s apart, one
burst every 15 min.

The header's 4 `gain` bytes differ between deployments (e.g. (0,0,0,0),
(64,36,51,36), (255,255,255,255)) but are constant within a deployment.
echopype does not use them for calibration. They are recorded here and not
used for eligibility. Different serials do have different calibration
constants. The emitted values are raw counts of the same log-amplifier
lattice, not calibrated Sv.

## Deployment eligibility (one setting key)

Header range probes covered 3-4 files per deployment (`deployments.tsv`).

- **Eligible (14):** R00005, R00006, R00007, R00009, R00010, R00011, R00012,
  R00013, R00014, R00015, R00016, R00017, R00020 and R00022. Serials:
  55075, 55076, 55078, 55096, 55097 and 55132.
- **Excluded:**
  - R00003, R00004 and R00019: ping period 2 s;
  - R00008: 250 bins on the 200 kHz channel (3.8 MB files);
  - R00021: 2,640 bins;
  - R00018 (serial 55079, its only deployment): matches the setting key, but
    its 125 kHz channel sits at or near the ~9k-count noise floor for the
    whole deployment. Over all 11 grid-selected files, p01 is 8,900-9,356 and
    the midwater (bins 400-1599) p10 is 8,985-11,271 counts. Every other
    eligible deployment has p01 >= 13,783 and midwater p10 >= 23,353. The
    38 kHz channel is normal (medians 37-47k), so the unit was submerged;
    fouling or a sensitivity fault is likely but not confirmed. It is marked
    `grid_only` in `deployments.tsv` (see Selection) and contributes no
    samples.
- Some instruments stopped early: R00011 after 2019-06-07, R00012 after
  2020-01-11 and R00013 after 2020-08-17. R00015 kept logging in air after
  recovery, in April 2022. The selection window handles both cases.

## Selection (`discover.sh` → `scripts/select_files.py` → `sources.tsv`)

- Only complete files: listed as 4.9M, and HEAD returns 5,117,760 bytes for
  all 109. Each file's SHA-256 is pinned in `sources.tsv`.
- Eligible days per deployment run from max(deployment start, first file) + 2
  days to min(deployment stop, last file) - 2 days. This drops on-deck and
  in-air logging around deployment and recovery. A probe confirmed the risk:
  R00015's 2021-09-17 13h and 2022-04-10 12h files have a median of about
  9,100 counts (noise only), against 36-48k in the water.
- 120 grid slots are evenly spaced over the 2,251 (day, deployment) pairs of
  the `yes` and `grid_only` deployments. Slot k gets hour (7k+2) mod 24. If
  that hour's file is missing, the nearest hour is used. The 11 slots that
  fall in R00018 (`grid_only`) are dropped, so the other 109 selections are
  exactly the ones pinned on 2026-12-19. Running `select_files.py` on the
  cached 2026-12-19 listings reproduces the 109 rows of `sources.tsv`. Those
  rows are the original 120-file selection with the 11 R00018 rows deleted;
  the size, ETag, Last-Modified, SHA-256 and URL of every other row are
  unchanged.
- Realized: 4-5 files per instrument-clock hour (all 24 hours covered), and
  every calendar month covered (4-15 files per month).
- Files per deployment: R00005 7, R00006 11, R00007 9, R00009 9, R00010 11,
  R00011 3, R00012 4, R00013 2, R00014 9, R00015 10, R00016 9, R00017 9,
  R00020 10, R00022 6.
- Clock caveat: the server's Last-Modified time is about file hour + 1 h in
  some deployments and about + 8 h in others (R00005, R00006, R00007, R00009,
  R00015, R00022). Those instruments ran on a ~UTC-8 clock. Day/night coverage
  is therefore uniform per deployment in instrument-clock hours. The 2-day
  edge margin absorbs the offset.

## Quality rule (build and verify)

A file is excluded whole, and listed in
`filtered/<id>/build_stats.json`, if any of these holds:

- more than 30% of its 125 kHz values are 65535 (saturation);
- its median is below 16,000 counts (a noise-only or in-air water column sits
  at ~9,000-9,500);
- it has fewer than 1,000 distinct values.

Probed in-water files show 2-10% saturation. The manifest `sample_count` and
`total_size_bytes` describe the realized output.

The rule is kept as a guard. **Realized:** 0 exclusions; all 109
downloaded files are kept. Saturation in the kept files is 2.8-11.1% (mean
6.4%), medians run from 32,089 to 45,800, and each file has 37-53k distinct
values.

## Output

- `samples/<id>/azfp_125khz_echo_counts_u16/<deployment>_<YYMMDDHH>.bin`:
  little-endian uint16 array of shape [240, 2650], pings in file order.
- `index/<id>/samples.jsonl` holds the standard fields plus shape, deployment,
  serial, source file/URL/sha256, min/max/median, saturation fraction and
  sample sha256.
- Realized size: 109 x 1,272,000 = 138,648,000 bytes, from a 557,835,840-byte
  download of 109 files. Only one of the four interleaved channels is kept, so 25% of each
  file is used. Files cannot be range-fetched per channel.

## Scripts

- `discover.sh` (metadata only) produces `sources.tsv` (sha256 column empty;
  filled from the verified 2026-12-19 download). Set `LISTING_CACHE` to reuse
  listings.
- `download.sh`:
  - checks each file's ETag by HEAD, then fetches it with resumable curl
    (`-C -`, speed-limit/speed-time, no `--max-time`);
  - checks the size and validates every record (`scripts/azfp.py check-file`);
  - hashes each file into `download_plan.tsv` and checks it against the
    per-file SHA-256 pinned in `sources.tsv` (filled from the first full
    download on 2026-12-19; build and verify enforce it too).
- `build.sh` re-checks the hashes, decodes the files, applies the quality
  rule, and writes the samples, the index and `build_stats.json`.
- `verify.sh` (`scripts/verify_azfp.py`) is an independent re-derivation. It
  reads header fields at fixed offsets and byte-slice swaps the samples. It
  then checks:
  - byte equality with the samples, and the same quality rule;
  - index fields and manifest totals;
  - that no sample is constant or a duplicate.

## Novelty

ZPLSC, AZFP and ASL appear in no accepted recipe, registry entry or ledger
line. The nearest accepted 16-bit family in the same modality is
`zenodo_polarfront_ek60_power_i16`: calibrated Simrad EK60 power on a
different instrument, scale and archive. This recipe is new content in a
known modality (water-column backscatter) from a new instrument line and
archive collection.
