# MSL Curiosity RAD Level-2 LET / neutral-D histogram float64 development

## Outcome

Accepted `cdaweb_msl_rad_l2_let_neutral_histogram_f64` after one repair cycle.

The recipe collects the Mars-surface radiation histograms that the Radiation Assessment Detector (RAD) on the Curiosity rover records at Gale crater, in two separate primary series:
- `let_a1a2_f64`: the charged-particle linear-energy-transfer spectrum in the A1/A2 silicon detectors, 52 LET bins from 0.153 to 1065 keV/um.
- `neutral_d_f64`: the neutral-particle (neutron + gamma) deposited-energy histogram in the CsI detector D, 96 bins from 0.216 to 819 MeV.

Both series hold live-time-corrected counts.

Corpus position:
- It is the first MSL RAD material and the first planetary-surface radiation spectrum in the corpus.
- The nearest families are magnetospheric particle-flux recipes from the same HelioCloud mirror (REPT FEDU, HPCA H+). Strict v2 separates the new series from both: LET is at fdist 0.287 and D at 0.257, and D has a production gap of -13.2%.

The repair cycle made these changes:
- Exact upstream duplicate observations are now dropped. These are records with the same EPOCH and byte-identical LET and D rows, 91 in total: 11 on 2022-229 and 80 on 2024-301, where the archived file repeats each observation.
- The README and manifest now document the full flag set, the archived non-monotonic EPOCH order, and the full-build Strict v2 numbers.

## Source and rights

- Source: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, prefix `spdf/cdaweb/data/aaa_planetary/msl/rad/cdf/obs-l2/` (SPDF CDAWeb `MSL_RAD_OBS-L2`). Access is anonymous HTTPS, not requester-pays.
- Selection: the latest vNN of every day, then every third available day from 2015-274 to 2025-365, giving 1,236 daily CDFs and 156,482,390 bytes. Key, version, size, S3 ETag (MD5) and LastModified are pinned in `sources.tsv`, which has SHA-256 `28fbd551…6664`.
- Processing generation: Git_commit `ed59381fe34c8d9fb3cb9bc0bb743cfb1bb6af98`, `CDFwrite version:3.7.0`, produced by BHE for SwRI in 2026-05. Days from any other generation are dropped.
- License: CC0-1.0.
  - The DataCite record of DOI 10.48322/20qb-4e17, the exact product, carries rightsList `cc0-1.0` (SPDX).
  - The NASA Science Data license page puts data from NASA-led missions under CC0 unless a file carries a restrictive notice.
  - The in-file attributes only ask users to acknowledge PI D. Hassler (SwRI) and to consult the RAD team; they do not restrict use.
  - `download.sh` fetches and checks both documents.

## Shape and conversion

- Natural record: one UTC-day CDF.
- Each sample holds that day's kept observations x bins (52 or 96), row-major, with the bin index fastest. There is one record per RAD observation, nominally about 16 min.
- Decoding uses a pure-stdlib CDF v3 reader: CDR, GDR, the zVDR chain, the VXR tree, then gzip CVVR or raw VVR leaves. Encoding is IBMPC, so the stored little-endian CDF_DOUBLE bytes are copied unchanged.
- Record policy, applied jointly to both series so they stay aligned:
  - drop every record with non-empty FLAGGED_DATA: 4,619 records ('Cmds' 3,712, 'DAN' 768, 'High Temp' 85, 'DAN,Cmds' 52, 'Cmds,High Temp' 2);
  - drop invalid values (FILLVAL, NaN, negative, above VALIDMAX): none found;
  - drop exact duplicates (same TT2000 EPOCH and byte-identical LET and D rows as an earlier kept record): 91 records.
- Records keep their archived order. 165 emitted samples contain a backward EPOCH step: upstream blocks of distinct observations carry overlapping time tags. The index flags these samples.
- Day policy: a day yields no sample if fewer than 20 records remain, if its bin grid differs from the pinned grid (by SHA-256 of one record), or if its processing generation differs. 7 of the 1,236 pinned days are dropped this way: 5 days in 2015-282..294 that briefly ran the old histogram configuration, plus 2016-334 and 2018-291 as short days.
- Not emitted: HISTOGRAM_NEUTRAL_E, HISTOGRAM_NEUTRAL_DE, the dosimetry variables, ALIVE_TIME, the bin axes, EPOCH and the flags.

## Accepted output

- Pinned days: 1,236. Realized days: 1,229 per series.
- `let_a1a2_f64`: 1,229 samples, 5,210,504 values, 41,684,032 bytes. Median 4,264 values per sample, range 1,872-5,616.
- `neutral_d_f64`: 1,229 samples, 9,619,392 values, 76,955,136 bytes. Median 7,872 values per sample, range 3,456-10,368.
- Total primary: 2,458 samples, 14,829,896 values, 118,639,168 bytes.
- Zero fraction per sample: LET 0.482-0.581, D 0.648-0.710.
- Per-sample maxima: LET 82-221, D 45-128.
- Strict v2 STRONG:
  - LET: nearest REPT FEDU, fdist 0.287, d_bf 0.23, gap -8.9%.
  - D: nearest HPCA H+ flux, fdist 0.257, d_bf 0.34, gap -13.2%.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it. It re-derived all 2,458 samples byte-exact, reported 91 duplicates and the same 7 dropped days, and confirmed that no emitted sample holds two identical (EPOCH, LET row, D row) triples.
- **Independent decode:** I wrote my own CDF v3 reader in `/tmp/autocollect/<id>/` (big-endian internal records, nested VXR, gzip CVVR) and applied the flag, invalid-value and dedup policy myself. LET and D bytes were equal on 24 days: both deduplicated days, 2016-154, 2019-146, 2017-121, 2016-286, the first and last pinned days, and 16 random days.
- **Duplicates:** across all 100,202 rows of each series, no nonzero row repeats. No row repeats its data under a different EPOCH. The 1,229 sample SHA-256s are unique in each series.
- **Width honesty:** about 0.2% of nonzero values are float32-exact (5,092 of 2,460,419 in LET; 6,116 of 3,172,859 in D). 118 LET and 140 D values are integers by coincidence, where k*f lands on an integer. Values sit on per-record k*f lattices, with f = nominal duration / ALIVE_TIME, about 1.00-1.06.
- **Out-of-order blocks:** on 2019-146, records 25 onward restart at +67 min with different ALIVE_TIME and sums. They are distinct observations with overlapping time tags, not repeats, and the README documents them.
- **Ingest stats:** the flag counts, per-day duplicate counts, dropped-day reasons and minimum kept records (36) match the README and manifest.
- **Rights:** I opened the downloaded DataCite JSON and the NASA license page myself and scanned the CDF text attributes. There is no restrictive notice and no credentials.
- **Novelty:** I ran a `/tmp` copy of `novelty.py`, patched because the stock tool crashes on a malformed corpus URL with "Invalid IPv6 URL". URL hits are only the shared HDRL CDAWeb prefix. Term hits are only this candidate. No other recipe has the same type or instrument line.
- **Minor note (not blocking):** the manifest says "no nonzero value is an integer", qualified with "in probed files". Across the full corpus there are 258 incidental integer values out of 5.6M.
