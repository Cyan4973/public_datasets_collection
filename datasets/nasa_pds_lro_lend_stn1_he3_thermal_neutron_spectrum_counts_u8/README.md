# LRO LEND STN1 3He thermal-neutron spectra, per-second counts (uint8)

Per-second 16-channel pulse-height spectra from STN1, the uncollimated 3He
proportional counter of the Lunar Exploration Neutron Detector (LEND, IKI
Moscow). LEND flies on NASA's Lunar Reconnaissance Orbiter. The source is the
PDS science EDR collection `LRO-L-LEND-2-EDR-V1.0` at the NASA PDS
Geosciences Node.

## Source

- Collection: <https://pds-geosciences.wustl.edu/lro/lro-l-lend-2-edr-v1/lrolen_0xxx/>.
  It has one science EDR per UTC day:
  `data/YYYY/YYYYMMDD/lend_edr_sci_YYYYMMDD.dat`, 31,968,000 bytes, which is
  86,400 fixed 370-byte binary rows (one per second). Each file has a PDS3
  `.lbl` and a PDS4 `.xml` (not used).
- Structure: `label/lend_edr_sci.fmt`, 18 columns. These are a header (sync
  `7C6EA12C`, frame counter, LEND time, `LRO_TIME_SEC`, ...) followed by 11
  detector spectra of 16 x MSB uint16 each: STN1, SETN, STN2, STN3, SETN1-4,
  SC1-3. `STN1_SPECTRUM` is `START_BYTE 19`, `ITEMS 16`, `ITEM_BYTES 2`,
  `MSB_UNSIGNED_INTEGER`, at 0-based offset 18.
- Checksums: per-file MD5s come from the collection list
  `lro-l-lend-2-edr-v1/lrolen_0xxx_261214.md5` and are pinned in `sources.tsv`.
- License: NASA SMD open scientific information policy (public NASA PDS
  archive, no use restrictions stated in the volume, labels or format files).
  See `manifest.toml`.

## Selection (`sources.tsv`, resolved by `scripts/discover.py`)

The selection is one day per calendar month from 2009-07 to 2015-03, 69 pinned days
in all. For each month, the archived days (from the collection MD5 list, not
guessed names) are ordered by distance to the 15th. The first day that passes
all of these checks is kept:

- the HEAD size is the full 31,968,000 bytes. Short files such as 20100215,
  20110614/15 and 20140415 are rejected;
- a single multipart range GET of 144 rows (every 600th row) shows the sync on
  every row and a contiguous `LRO_TIME_SEC`, a non-zero STN1 spectrum on every
  probe row, and values <= 255. This rejected detector-off days such as
  2009-12-11..18 and 2011-06-16, plus days with partial off periods: 20090915,
  20120315, 20120815, 20121115 and 20140915;
- the mean probe rate is <= 60 counts/s. This rejects the solar-particle-event
  day 2012-03-14: 268 counts/s, probe values up to 214. It is a
  proton-dominated regime and could overflow uint8;
- the mean probe channel-1 count is <= 0.5 (added in the repair phase). This
  rejects the alternate STN1 instrument setting (see "Instrument-setting rule"
  below), which affects 20100114 (probe ch1 4.92) and 20100115 (3.60).

January 2010 was first pinned as 20100115. The acceptance judge found the
alternate setting on that day, so it was re-pinned: 20100115 and 20100114
fail the ch1 probe, and 20100116 passes every check. A 1,440-row dense probe
(every 60th row) gave hourly ch1 0-0.033, no PARAMETERS_CHANGED rows and no
all-zero rows. The other near-15th January days fail too: 20100113 has a zero
probe row, 20100112 is a short file, and 20100111 has a time gap.
`download.sh` removes the files of any day directory that is no longer
pinned, such as 20100115.

Where STN1 stops: it is live on 2015-03-15 (about 18 counts/s) and reads zero
on every probed row of 2015-04-15, 2015-05-15, 2015-06-15, 2015-09-15,
2015-12-15, 2016-06-15, 2017-06-15, 2019-06-15 and 2022-06-15. No later days
are used.

Probe rates on the selected days run from 15.8 to 47.4 counts/s. The median
is about 24 counts/s.

## Output

- `samples/<id>/stn1_spectrum_counts_u8/lend_stn1_YYYYMMDD.u8`: all 86,400
  rows of the day in stored order x the 16 STN1 channels, row-major
  `[86400, 16]`, uint8. That is 1,382,400 bytes per sample. One sample per day
  file, the natural record.
- `index/<id>/samples.jsonl`: one row per sample. Each row has min/max, zero
  share, distinct values, the count of all-zero rows, mean counts per second,
  the 16 per-channel means, the first and last `LRO_TIME_SEC`, the number of
  non-+1 time steps, the maximum hourly-rate ratio, the maximum hourly mean
  ch1, the count of rows with `PARAMETERS_CHANGED` (0-based byte 17) non-zero,
  the source MD5 and the sample SHA-256.
- `index/<id>/excluded_days.jsonl`: days excluded by the detector-off,
  instrument-setting or solar-particle-event rules (below), with the same
  stats and a reason string.

Realized scope: 69 pinned days are downloaded and 68 samples kept, 94,003,200
values (94.0 MB). 2013-05-15 is excluded by the SEP rule, so May 2013 has no
sample. The download is about 2,206 MB, an extraction ratio of about 23:1. The
rows interleave 11 detectors, and per-row range projection of a 32-byte field
would mean 86,400 ranges per day, so whole files are fetched.

Realized values (`build.latest.log`, `samples.jsonl`): the max is 132
(20110215), then 130 (20091115) and 127 (20090715, 20101115). The overall zero
share is 0.3226. The mean rate per day runs from 16.0 (20140414) to 37.0
(20100116) counts/s. Mean channel profile in counts/s, ch0..15: 0.000, 0.002,
0.290, 1.28, 1.45, 1.39, 1.46, 1.81, 2.14, 2.15, 1.98, 1.81, 1.74, 1.78, 1.89,
3.40. The maximum hourly mean ch1 over the 68 kept days is 0.0058 (0.0056 on
20100116, whose full-day build gave max 111, zero share 0.223, no all-zero
rows, no `PARAMETERS_CHANGED` rows and hourly rate ratio 1.04).

All-zero rows and `PARAMETERS_CHANGED`: exactly one kept day has all-zero
STN1 rows. 20110315 has 150 of them, in a single block in UTC hour 14 next to
its 11 `PARAMETERS_CHANGED` rows. The spectral shape before and after the
block is unchanged, so the day is kept with the zero rows in place under the
<= 300-row policy below. No other kept day has an all-zero row or a
`PARAMETERS_CHANGED` row, and no kept day has an `LRO_TIME_SEC` step anomaly.

High values: values of 20 or more are isolated spikes in one channel and one
second. Over the 68 kept days, 1,082 rows hold a value >= 20 (6-40 per day,
median 13.5); in all but 6 of them no other channel exceeds 10, and
the second-highest channel never exceeds 12. Example: the 132 on 20110215,
row 60781, sits in ch15 while the other 15 channels read 0-7. The other ten
LEND detectors keep their neighbor-row levels in that row (summed counts 13,
24, 50, 5, 4, 2, 2, 190, 3, 37, against 15, 29, 47, 2, 1, 0, 3, 189, 2, 21 one
second earlier). These spikes are most likely electronic artifacts (for
example noise or pile-up), not physical bursts. They are kept unfiltered, as stored
native EDR values.

### Layout and homogeneity

The output is seconds-major with the 16 channels inside each row. This is the
stored order and the order in which the instrument emits a spectrum. Channels
0-1 are almost always zero (per-day means <= 0.003) and are kept as part of the native
16-channel layout; no columns are stripped. A 21,600-row probe of four days
gave these per-channel means: ch2 ~0.3, ch3-14 ~1.0-2.6 (the wall-effect
continuum and the 764 keV capture peak), ch15 (overflow) ~3-4. About 30% of
the values are zero.

This is one detector, one field, one 1 s cadence and one file format. Count
rate varies naturally with LRO altitude: the 50 km circular mapping orbit
lasted until December 2011, then came the elliptical frozen orbit. It also
varies with solar-cycle modulation of galactic cosmic rays (about 24-41
counts/s in 2009-2010, about 18-25 in 2012-2015). The isolated single-channel
spikes described above are part of the native stream and are kept.

Excluded on purpose:
- the collimated SETN1-4 and STN2/STN3/SETN, which are different detectors
  and different regimes;
- the stilbene SC1-3 spectra, whose overflow channel exceeds the uint8 range.

## Conversion and missing values

- The build (`scripts/lend_edr.py`) checks the FMT layout by column name, the
  label (record size and count, columns, data set, product id, structure
  file), the file size, and the sync on every row.
- For each row it unpacks `>16H` at offset 18 and writes 16 bytes.
- Any value > 255 is fatal. Nothing is rescaled.
- There is no fill value. Isolated all-zero STN1 rows are kept in place. A day
  with more than 300 of them (detector off; at >= 15 counts/s a genuine
  all-zero second has probability ~3e-7) is excluded whole and recorded.
  None were realized (the maximum is 150, on 20110315).
- Instrument-setting rule, added in the repair phase: a day is excluded whole
  if any UTC hour's mean STN1 channel-1 count is above 0.5 counts/s. On
  20100115 from 00:00 to about 15:47 UTC, STN1 runs in a different setting:
  hourly ch1 4.6-5.9 and ch2 4.8-5.9 counts/s, ch15 about 1.4. The return to
  the normal profile coincides with the source's own `PARAMETERS_CHANGED` rows
  (non-zero at rows 56843-58847, 12 rows). On the other days the hourly ch1
  stays at or below 0.0058, so the 0.5 cut sits
  in a wide gap. 20100115 (hourly ch1 max 5.90) is no longer pinned,
  and 20100116 replaces it. Run against the old pin set, the rule excluded
  exactly 20100115.
- Solar-particle-event rule, added in the build phase: a day is excluded whole
  if any UTC hour's mean STN1 rate is above 1.5x the day's median hourly rate.
  On the kept days this ratio is at most 1.13, which is orbital-altitude
  modulation. On 2013-05-15 it is 2.37: the rate climbs from about 23 to
  80 counts/s from about 11 UTC on, after that day's X1.2 flare. The spectral
  shape also changes, with ch3/ch12 at 2.95 against 0.53-1.30 on the kept
  days, and the max reaches 216. That is the same proton-dominated regime
  that discovery rejected for 2012-03-14, whose whole-day mean was high
  enough to trip the 60 counts/s probe cut; this day's was not. The file
  stays pinned and downloaded, so the selection is reproducible, and the
  exclusion is recorded in `excluded_days.jsonl`. May 2013 has no sample.

## Verification

`verify.sh` (`scripts/verify_samples.py`) re-derives every sample by a
different route: byte slicing, where the 16 high bytes must be zero and the
low bytes are the values. It compares the result byte-for-byte and re-applies
all three exclusion rules from the re-derived bytes. It checks that
`excluded_days.jsonl` lists exactly the re-derived exclusions with matching
statistics, that the `PARAMETERS_CHANGED` count (byte 17) and the hourly ch1
maximum are correct in every index row, and every other index field (including the SHA-256
and source MD5), the manifest `sample_count`/`total_size_bytes` against the
realized output, at least 8 distinct values and a mode share <= 0.6 per
sample, and that channels 3-14 each average >= 0.3 counts/s in every sample.

## Early Strict v2 probe (author phase)

Four 21,600-row slices were range-fetched (20100415, 20111115, 20130915 and
20141115; about 32 MB) and gated with `zlsim.py gate`. The verdict was **OK**,
not redundant. The nearest family was
`nasa_pds_lro_lola_gdr_polar_shot_count_u8`: fdist 0.301, d_bf 22%, c_top3
27%. Next were `vl2_seis_event_envelope_u8` (0.338) and
`empiar_10511_k2_counting_movie_frames_u8` (0.361). The best ratio was 3.37
(top op `zl.sparse_num`), with a production gap of -2.3%.

## Strict v2 on the full build (build phase after the January 2010 re-pin)

`zlsim.py gate` on the 68 realized samples (with 20100116): verdict **OK**, not
redundant, no sibling, fill or interleave warnings. The best ratio is 3.45
(`zl.sparse_num`); production geomean 3.40, a gap of -2.02% (just past the
-2.0% parity reference; not flagged). Nearest neighbors:
`empiar_10511_k2_counting_movie_frames_u8` (fdist 0.262, d_bf 27%, c_top3 30%),
`vl2_seis_event_envelope_u8` (tr_ood 0.41; local 0.42 with d_bf 3.2% but
c_top3 21%), CMS `Electron_genPartFlav` (0.42),
`nasa_pds_lro_lola_gdr_polar_shot_count_u8` (0.43) and
`nist_mds2_4283_aztec_ebsd_detected_band_count_u8` (0.535, d_bf 1.9%, c_top3
3.9%, so compression-equivalent but statistically far).

## Strict v2 on the full build (build phase, before the January 2010 re-pin)

`zlsim.py gate` on the 68 realized samples: verdict **OK**, not redundant, no
sibling, fill or interleave warnings. The best ratio is 3.45 (`zl.sparse_num`),
with a production gap of -1.8%. Nearest neighbors:
`empiar_10511_k2_counting_movie_frames_u8` (fdist 0.275, d_bf 27%, c_top3 30%),
CMS `Electron_genPartFlav` (0.41), `vl2_seis_event_envelope_u8` (0.44, d_bf
3.2% but c_top3 21%), and `nasa_pds_lro_lola_gdr_polar_shot_count_u8` (0.46).
