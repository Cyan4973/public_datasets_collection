# Mars 2020 MEDA RDS — top-mount photodiode 1 raw accumulated counts (RDS_TOP_SE_1_ACCUM), uint32

Raw accumulated ADC counts of the zenith-looking top-mount photodiode 1 of
the MEDA Radiation and Dust Sensor (RDS) on NASA's Perseverance rover
(Jezero crater). Source: the NASA PDS Atmospheres Node bundle
`urn:nasa:pds:mars2020_meda`, collection `data_raw_env`. Each sol's RDS EDR
table `WE__<sol>___________ESD_RDS_________________J<nn>.CSV` is one natural
record. The kept column is `RDS_TOP_SE_1_ACCUM` (field 22), which the PDS4
label describes as "Accumulated value of the Top Mount Photodiode 1 in
nominal mode. Corresponds to flight software channel RDS_CHANNEL_9_ACCUM."

With `RDS_CUMULATE_NUMBER = 32`, each record is the sum of 1024 ADC
conversions (the label's equivalence table). The dark/offset level is near
2^23 (~8.35e6). Daytime sky values are ~8.4e6–9.5e6 and reach ~1.6e7–4e7
when the Sun crosses the photodiode's narrow field of view around midday.
The nominal-gain column is filled in daytime only. At night the instrument
logs the `*_HG_ACCUM` high-gain columns instead, and the nominal column is
empty.

## Scope

- 1,860 sols carry an ESD_RDS product, one version per sol (J01/J02/J03),
  about 34 GB in total.
- Selection is fixed in `discover.sh` and `scripts/select_files.py`, before
  any photodiode value was examined. The rule keeps the highest J<nn> per
  sol, sorts by sol and takes every 12th sol (positions 0, 12, 24, …).
  It then fetches only those labels and drops, without replacement, any
  label that lacks the 98-field schema, the 1937-byte header, the field-22
  description, the matching sol, or at least 1,000 records. None was
  dropped.
- This gives **155 files**, 3,069,264,475 bytes and 7,440,833 records,
  sols 1–1968, from all 17 sol-range folders. `files.tsv` pins the folder,
  file name, sol, label size, label MD5, record count and version of each
  file.
- The stride exists only to keep the download near 3 GB under the 5 GB
  driver cap. It is not a value-based choice.
- Range-read probes before pinning (sols 100, 330, 600, 950, 970, 1300,
  1800) showed `RDS_TOP_SE_1_ACCUM` filled on 40–60% of rows, with
  `RDS_CUMULATE_NUMBER = 32` on every probed row. That suggests about
  20–25k values per sol, or roughly 3.5M values (~15 MB) in total. The
  build realized 3.86M values (see below).

## Output

One series, `meda_rds_top_se1_accum_counts_u32`, written to
`samples/<id>/meda_rds_top_se1_accum_counts_u32/sol_<SOL>_J<nn>.u32`. Each
file holds one sol: raw little-endian uint32 values in stored SCLK row
order. The night-time hole and session gaps are left unfilled and nothing is
reordered.

Realized build (2026-12-24): **153 samples, 3,863,453 values,
15,453,812 bytes**. Per-sol value counts: min 3,450, median 25,220,
max 58,104. Global range 8,039,346–56,036,848.

- Two of the 155 sols were skipped. Sol 1 (1,679 records) was logged at
  `RDS_CUMULATE_NUMBER = 8`, so `cumulate_not_32`. Sol 431 had only 350
  filled values, so `fewer_than_1000_values`.
- 3,559,467 empty nominal cells (night rows) were dropped from the kept
  sols.
- 506 filled rows with an empty cumulate number were dropped. 496 of them
  are on sol 703; the rest are 1–2 per sol.
- No row had both the nominal and the high-gain top-1 column filled. No
  SCLK step went backwards. There are 2,259 SCLK gaps over 10 s, left
  unfilled.
- The early sols 28, 40, 52 and 64 have the nominal column filled on every
  record, night included. From sol 76 on, night rows switch to high gain.
  This is the same column at the same gain and accumulation, so those sols
  are kept as they are.

## Policy (same in build and verify)

- An empty `RDS_TOP_SE_1_ACCUM` is dropped and counted (`empty_top1_rows`).
- A filled `RDS_TOP_SE_1_ACCUM` with an empty `RDS_CUMULATE_NUMBER` is
  dropped and counted (`cum_missing_rows`). Its accumulation is not recorded,
  so the recipe never assumes 32.
- A whole sol is skipped, with its reason recorded in `ingest_stats.json`,
  if any of these holds:
  - any filled row has a cumulate number other than the exact string `32`.
    Other accumulations change the scale, so they are never mixed in.
  - fewer than 1,000 values remain.
  - one value fills 80% or more of the sample.
- The following are fatal: a wrong header, field count or record count, a
  non-CRLF record, a cumulate number that is not an unsigned integer, a
  `TOP_SE_1_ACCUM` that is not an unsigned decimal or exceeds 2^32−1, or a
  size or MD5 mismatch.
- Rows where both `TOP_SE_1_ACCUM` and `TOP_SE_1_HG_ACCUM` are filled are
  counted for information only (`top1_and_hg_rows`). None appeared in the
  probes.

## Exclusions (one series only)

- The other 15 nominal photodiodes (`LAT_SE_1..8`, `TOP_SE_2..8`) belong to
  the same regime. They would be sibling clones, so they are not collected.
- All 16 `*_HG_ACCUM` columns are a different gain, logged at night.
- The `*_PSTD` columns are small per-record pseudo standard deviations.
- Photodiode temperatures and internal housekeeping channels are excluded,
  and so are timestamps and `RDS_CUMULATE_NUMBER`.
- Other MEDA sensors are not collected here. PS and ATS already have their
  own accepted recipes.
- No calibration to irradiance is applied.

## Scripts

- `download.sh` runs a synthetic self-test and a liveness probe: a one-byte
  range GET must return `S`. It then fetches into resumable `.part` files
  (`curl -C -`, stall-based abort, 4 in parallel) and promotes each one at
  its pinned size. Last, it checks label MD5s and runs a full semantic
  parse.
- `build.sh` writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`. Each index row carries min, max and
  distinct counts taken from the stored uint32, plus the sample SHA-256.
- `verify.sh` is an independent csv-module parser with header-name lookup.
  It re-applies the policy, rebuilds the samples with `array('I')` and
  compares them byte for byte. It re-checks the index, the stats and the
  manifest totals, and rejects constant or degenerate samples.
- `discover.sh <scratch>` re-runs the resolution. It walks the listings,
  picks the stride, fetches the picked labels, and writes `files.tsv` to the
  scratch directory.

## License

The NASA science data license (https://science.data.nasa.gov/about/license)
puts data from NASA-led missions under CC0 unless a file is marked with a
restrictive notice, and the ESD_RDS labels carry none. MEDA is a contributed
instrument (CAB, INTA-CSIC) on the NASA/JPL Mars 2020 mission. This is the
same basis as the accepted MEDA PS and ATS recipes. Cite the PDS MEDA bundle,
Rodriguez-Manfredi et al. (2021), Space Sci Rev 217:48, and Apestigue et al.
(2022), Sensors 22:2907.
