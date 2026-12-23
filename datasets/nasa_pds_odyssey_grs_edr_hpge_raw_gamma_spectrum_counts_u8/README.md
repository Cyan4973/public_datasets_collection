# Mars Odyssey GRS HPGe raw EDR gamma spectra (uint8)

Raw, uncalibrated 16384-channel pulse-height spectra from the gamma sensor
head of the 2001 Mars Odyssey Gamma Ray Spectrometer. The detector is a
boom-mounted, passively cooled high-purity germanium (HPGe) crystal. Source:
NASA PDS Geosciences Node collection **ODY-M-GRS-2-EDR-V1.0**
(`ody-m-grs-2-edr-v1/odge1_xxxx`). The daily product is
`gamma_spectra_YYYYMMDD.dat`, a PDS3 fixed-length TIME_SERIES with 33,075-byte
rows. The column layout is in `label/gamma_spectra_cols.fmt`.

- **One sample = one row = one ~19.75 s accumulation**, column `RAW_SPECTRUM`.
  It keeps channels 0..16382 in stored order, as 16,383 uint8 values.
- Channel 16383 is the integral overflow bin, a different quantity. It is
  dropped, and its value is kept per sample in the index (`overflow_ch16383`).
- Native type: `MSB_UNSIGNED_INTEGER`, 2 bytes. The counts are small Poisson
  numbers (probe rows peak at 15-55). The build fails if any kept value is
  above 255, and verify checks that every high byte is zero. Narrowing to
  uint8 is therefore lossless.

## Not the rejected CGS recipe

`nasa_pds_odyssey_grs_cgs_gamma_spectra_f32` was rejected for byte-level
breadth (it matched downstream `h1_E44`). It used a **different collection**,
`ody-m-grs-4-cgs-v1`: gain-, offset- and INL-corrected float32 spectra summed
into two-hour products. This recipe uses the raw integer EDR rows. The bytes
are sparse small integers, not big-endian float32. This answers that entry's
retry condition, "material whose bytes differ measurably". Whether the bytes
really differ is for the build-phase gate to show.

## Day and window selection (`sources.tsv`, `scripts/discover.py`, `discover.log`)

For each calendar month from 2002-07 to 2009-09, the discovery script lists
the gamma days in `collection_data_science_raw_inventory.csv`, which holds
2,651 days. The start month comes after boom deployment (2002-06-01..06-08)
and the end month is the last archived gamma day, 2009-09-30. Candidate days
are ordered by distance from the 15th, ties going to the earlier day. A day
is accepted only if:

- its label has RECORD_BYTES 33075 and FILE_RECORDS of at least 256;
- each of its three probe rows (window first, middle and last) comes back as
  HTTP 206 with the expected Content-Range total;
- each probe row has its UTC on that day, BAD_CODE 0, FIRST_CHAN/LAST_CHAN
  0/16383, and no channel above 255;
- the first-to-last probe span is at most 1.10 × 127 × 19.75 s, so the window
  has no gap.

The first accepting candidate is pinned, with at most 6 tries per month.

- **70 of 87 months pinned**, from 2002-07-15 to 2009-05-12 (per year
  2002:6, 2003:11, 2004:10, 2005:11, 2006:10, 2007:11, 2008:7, 2009:4).
- 17 months have no unflagged candidate. They are omitted, not filled from
  other months:
  - 2003-11: resolution check after safe mode 2 (BAD_RESOLUTION) / HV
    transition
  - 2004-09: SPE flag (32), or a time gap inside the window
  - 2004-11: SPE flag (32)
  - 2005-04: resolution check after safe mode 3 / HV transition
  - 2006-04: anneal 6 / temperature stabilisation
  - 2006-12, 2007-01, 2008-12 and 2009-01: BAD_RESOLUTION (131072) or HV
    flags
  - 2008-07, 2008-08 and 2008-09: no gamma products in the archive
  - 2008-10: only short files
  - 2009-06 to 2009-09: every row flagged BAD_VECTOR (2097152)
- A few pinned days are short files. In each case the middle window passes
  the probes:
  - 2002-11-05: 345 rows, just before safe mode 1
  - 2003-12-15: 2,443 rows
  - 2007-09-14: 1,781 rows
  - 2008-06-09: 2,063 rows
  - 2009-05-12: 1,357 rows
- **Window:** 128 contiguous whole rows starting at `FILE_RECORDS//2 - 64`.
  That is 4,233,600 bytes, about 42 min or a third of an orbit, so it crosses
  a wide latitude range.
- **Deviation from the screener's sketch** (about 60 days × 256 rows):
  monthly cadence gives a clean, documented rule and wider coverage in time,
  over gain drift, anneals and solar-cycle cosmic-ray modulation. 128 rows
  per day keeps primary output at about 147 MB, close to the scale the card
  planned (about 250 MB) and above the roughly 100 MB that downstream
  selection uses.

## Row filter (build)

Rows with `BAD_CODE != 0` are dropped, and so are rows with a channel range
other than 0..16383. Per-day kept and dropped counts, by reason, go to
`index/<id>/days.jsonl`. The probes only show that the window edges and middle
are clean, so a few rows inside a window may still be flagged. Whatever the
realized drop count is, it is reported, and no day is substituted silently.
Realized on the first build (2026-12-23): all 128 rows were kept on all 70 days
(0 dropped). That gives 8,960 samples and 146,791,680 bytes, which is the
upper bound and matches the manifest.

Realized values: the maximum kept count in any channel is 48, so the
uint8 narrowing has a wide margin. The zero fraction per sample is 85.0-92.1%
(median 88.1%). Over the whole output the value shares are 0 = 88.1%,
1 = 7.8%, 2 = 1.6% and 3 = 0.7%. Channels 0-4095 hold 34,106,073 counts and
channels 12288-16382 hold 839,299, a ratio of about 41x.

## Material and homogeneity

All samples come from one instrument and one detector, one product type (raw
EDR RAW_SPECTRUM) and one fixed 16,383-channel layout. The neutron
spectrometer, HEND, pulser and profile products are not used.

About 88% of values are zero (realized range 85-92% per sample). The order-0
entropy is about 0.73 bits. The gate passed without a fill warning, but this
sparsity is intended.
That sparsity is the nature of a 16k-channel spectrum with about 4,000 counts
per accumulation. Zeros are not dropped and channels are not reordered.

Each row has strong structure:

- **Density gradient:** on a probe row, about 65-70% of counts fall in
  channels 0-1023, and the count per 1024-channel block falls by 1-2 orders
  of magnitude toward the top.
- **Line structure:** 511 keV annihilation, K 1.46 MeV, Th, Fe, H 2.223 MeV,
  O, Si and cosmic-ray-induced lines.

Gain drift, temperature changes and post-anneal resolution changes between
2002 and 2009 shift line positions and widths. These are natural variation of
the same instrument, not separate regimes.

Nearest local sparse uint8 count families: LRO LEND
(`nasa_pds_lro_lend_stn1_he3_thermal_neutron_spectrum_counts_u8`, 16-channel
per-second spectra), NIST EDX counts, Swift BAT DPH, and K2 counting frames.
None is a 16k-channel germanium gamma spectrum. The only gamma family is
`nasa_pds_messenger_grs_hpge_gamma_spectra_u16`, which is 16-bit and from a
different mission.

## Scripts

- `download.sh` runs a liveness check: a one-byte range GET on the first
  pinned day must report the pinned total size. It then fetches:
  - the FMT, checked against its pinned size and SHA-256;
  - each day's label, checked against its pinned size and SHA-256, then
    parsed and checked;
  - each day's 128-row window. This must come back as HTTP 206 with the exact
    Content-Range, including the total, and exactly 4,233,600 bytes.
    `--max-filesize` aborts a full-file 200 response. Every row's UTC must be
    on the day and strictly increasing.

  The 73 MB volume MD5 list is not fetched, since it covers whole files only.
- `build.sh` (`scripts/grs_edr.py build`) uses local files only. It checks the
  FMT and labels, applies the row filter, refuses any value above 255, and
  writes `samples/<id>/raw_spectrum_counts_u8/<YYYYMMDD>_row<NNNNN>.u8`,
  `index/<id>/samples.jsonl` and `index/<id>/days.jsonl`.
- `verify.sh` (`scripts/verify_samples.py`) uses its own code path (no struct,
  plain byte slicing) and does not share code with the build. It re-derives
  every sample with the same row filter and checks:
  - bytes, the index fields, sha256, min/max/sum, days.jsonl, and the
    manifest totals;
  - per sample: at least 4 distinct values, at most 97% zeros, and counts in
    channels 0-2047;
  - in aggregate: a falling channel-density gradient.
- `scripts/grs_edr.py self-test` round-trips a synthetic 36-column FMT and a
  synthetic row, which checks the 1-based START_BYTE offsets. It also checks
  that the window and label checks reject bad input.

## License

NASA SMD Open Scientific Data Policy
(https://science.nasa.gov/researchers/science-data/science-information-policy/):
"information produced from SMD-funded scientific research activities be made
publicly available". The data come from the NASA PDS archive, with anonymous
HTTPS access and no stated restrictions.
