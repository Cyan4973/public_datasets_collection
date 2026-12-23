# IMAP HIT L1A sectored energetic-proton counts (uint16)

Native uint16 per-minute angular-sector counts of energetic protons (H) from
the High-energy Ion Telescope (HIT) on NASA's IMAP spacecraft at Sun-Earth L1.
One sample is one released UTC day of the Level-1A product
`imap_hit_l1a_counts-sectored`. The recipe takes **all 166 released days**
(2026-05-19..2026-10-31, highest version per day as of 2026-12-23), quiet days
and solar-energetic-particle (SEP) days together.

This retries `imap_hit_l1a_sectored_proton_counts_u8`, which was rejected on
2026-12-23 because SEP days overflow uint8. Its retry condition reads "uint16,
all released days unchanged, explicit policy for dynamic-threshold state 1".
This recipe meets that condition.

## Source

- Query API: `https://api.imap-mission.com/query?instrument=hit&data_level=l1a&descriptor=counts-sectored`.
  On 2026-12-23 it listed 240 released rows over 166 days.
  `discover.sh` / `scripts/discover.py` keeps the highest `(major, minor)`
  version per `start_date` and pins `file_path`, size, S3 ETag (MD5) and
  Last-Modified in `sources.tsv` (SHA-256 pinned in `download.sh`).
- Download: `https://api.imap-mission.com/download/<file_path>` answers 302 to
  a presigned S3 URL that is valid for 24 h. `curl -L` follows a fresh redirect
  on every run, and the transfer is resumable (`-C -`, `--speed-limit 1024
  --speed-time 120`, `.part` then rename).
- Total download: 63,760,481 bytes (daily files of 0.21-1.27 MB; file size
  tracks particle intensity).

## License

NASA Science Data license: data from NASA-led missions are CC0 unless a file
carries a restrictive notice (https://science.data.nasa.gov/about/license).
`download.sh` fetches the page and checks the CC0 sentence. It also fetches a
SPASE record of an IMAP product (MAG L2) that lists CC0-1.0. There is no HIT
SPASE record yet.

The in-file `Rules_of_use` ("All IMAP data products are publicly released and
citable ...") is pinned. It is not a restrictive notice. `Acknowledgement` asks
for attribution of the IMAP PI and contract, which is recorded in the manifest
citation. This is the same basis as the accepted IMAP recipes.

## What is extracted

HIT telemeters one 15 (spin azimuth) x 8 (zenith) block of onboard sectored
rates per minute. It rotates the species / energy range in a 10-minute cycle,
and `hdr_minute_cnt` counts minutes modulo 240.

The SDC L1A file has, per minute record:

- `h_sectored_counts`: CDF_INT8 [3, 15, 8]. The block sits in energy-range
  slot `hdr_minute_cnt % 10` when that value is 0, 1 or 2 (H energies 2.5,
  4.9, 7.7 MeV/n). The two other slots, and all three slots on the 7 non-H
  minutes of every 10, hold FILLVAL `-2**63`.
- `sectorates`: CDF_INT8 [15, 8], the raw block of the same minute. The kept
  H block must equal it.

Per day the recipe keeps every complete H block in stored minute order: 432
on a gap-free day (144 per energy range, cycling
0,1,2) in stored minute order. Each block is written row-major (azimuth major,
zenith fastest), giving 51,840 uint16 values on a gap-free day.

Telemetry gaps stay gaps: minutes absent from the file are not filled. For
example, 2026-06-06 has a 20-minute gap (`hdr_minute_cnt` 129 -> 150, epoch
step 21 min), so it has 1,420 records, 426 H blocks and 51,120 values. Blocks
on both sides of a gap keep their true energy range because the slot is always
`hdr_minute_cnt % 10` of their own record. Sample length therefore varies a
little from day to day. In the realized build (2026-12-23), 165 days are
gap-free and 2026-06-06 is the only day with a gap: 71,706 H blocks,
8,604,720 values, 17,209,440 primary bytes and 71,706 auxiliary bytes.

- Primary: `samples/<id>/h_sectored_counts_u16/<YYYYMMDD>.u16`, 103,680 bytes
  on a gap-free day (166 samples; the realized total is in the manifest).
- Auxiliary: `samples/<id>/dynamic_threshold_state_u8/<YYYYMMDD>.u8`, one
  byte per kept block (432 on a gap-free day): `hdr_dynamic_threshold_state` of each kept block's minute.

### Width honesty

The sectored rates are 16-bit telemetry words (imap_processing `hit/l0`:
`sectorates HITPacking(16, 1920, (8, 15))`). `decompress_rates_16_to_32`
(12-bit mantissa, 4-bit exponent) is the identity for words < 8192; any value
≥ 8192 can only come from the exponent branch. The recipe therefore asserts
`0 <= v <= 8191` and **fails loudly** instead of clipping. The largest file,
2026-07-31, peaks at 7,841 (probed), so the whole released population fits.
The int64 container is the SDC's storage choice and does not change the
measurement.

### Dynamic-threshold policy

State 1 means raised onboard trigger thresholds during high rates. It covers
177 of 432 H blocks on 2026-07-31 and 381 of 432 on 2026-08-01. Those minutes
are **kept unchanged**, because the counts are the telemetered onboard rates.
They are flagged per block in the auxiliary uint8 series, so downstream users
can separate or weight them. The flag is not part of the compression target.

### Missing values and fatal checks

There is no day-drop policy: every pinned day must decode. The following
checks are fatal and identical in `build.sh` and `verify.sh`:

- the H slot is fully non-fill and every foreign slot is fully fill;
- each kept block equals `sectorates`;
- between consecutive records the epoch step is a whole number n >= 1 of
  minutes (± 5 s; the observed jitter is ± 0.5 s), and `hdr_minute_cnt`
  advances by n modulo 240, so a gap must show up in both clocks consistently;
- a day holds 1..432 H blocks;
- values lie in 0..8191;
- epochs strictly increase within the UTC day ± 600 s;
- the dynamic-threshold state is never its fill (255) on kept minutes.

Zeros are genuine zero-count sectors.

## Expected statistics and known warnings

Measured on 15 probe days:

- Quiet days have maxima of 2-11 and are 64-99% zeros. About half the days
  have one value ≥ 80% of the sample, so the Strict v2 gate raises a **fill
  warning**. This is expected and accepted by the retry condition.
- SEP days reach 752, 4,543, 5,462 and 7,841, with 545-3,684 distinct values
  per day.

Quiet and SEP days are the two intensity regimes of one Poisson counting
process on one instrument and geometry, and they are kept together. Dropping
either would game the fill metric or censor the high-intensity regime.

Strict v2 precheck on the 12 evenly spaced days the gate would sample (run at
authoring time on /tmp copies):

- verdict OK, not redundant, production gap −0.09%;
- nearest family `gleif_other_validation_authority_count_u16`: fdist 0.203,
  d_bf 0.10, c_top3 0.35, so not a clone;
- next nearest: azure invocations-per-minute u16, fdist 0.209, d_bf 0.26.

## Verification

`verify.sh` re-derives every primary and auxiliary sample with an independent
CDF walker (`scripts/verify_samples.py`, no shared code) and checks:

- byte equality with the emitted samples;
- index fields (min, max, zero_count and distinct from the stored uint16);
- family-level non-degeneracy: ≤ 10% constant days, ≥ 500 distinct values,
  at least one day with max ≥ 256, and not every day dominated by one value;
- floors and manifest totals.

`scripts/selftest.py` builds synthetic little-endian CDFs whose records span
four GZIP CVVRs under a nested VXR and a VXRnext chain. It checks byte-exact
decoding on both paths, three valid gap layouts and 18 rejection cases. Every script runs it first.

## Files

- `discover.sh`, `scripts/discover.py`: authoring-time pinning, metadata only.
- `download.sh`: license evidence, liveness check, 166 daily files with
  size, MD5 and full decode validation.
- `build.sh` → `scripts/hit_sectored.py build`; `scripts/cdf3.py` is the
  repository's pure-stdlib CDF v3 reader, copied from
  `datasets/imap_codice_hi_direct_event_ssd_energy_u16`.
- `verify.sh` → `scripts/verify_samples.py`.
- Logs: `$DATA_DIR/logs/imap_hit_l1a_sectored_proton_counts_u16/`.
- Build stats: `filtered/<id>/ingest_stats.json`, with per-day max,
  zero share and number of dynamic-threshold state-1 blocks.
