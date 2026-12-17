# ncnr_dcs_tof_detector_histograms_u16

Raw neutron time-of-flight (TOF) count histograms from the NIST Center for
Neutron Research **Disk Chopper Spectrometer (DCS)**, a cold-neutron
direct-geometry inelastic TOF spectrometer. One sample = the complete
`histodata` matrix of one sample run: 913 He-3 detector tubes x 1024 TOF
channels = 934,912 raw counts, stored as little-endian `uint16`
(1,869,824 bytes).

- Source: https://www.ncnr.nist.gov/pub/ncnrdata/dcs/ (anonymous HTTPS,
  JSON-LD listings with per-file SHA-256), DOI 10.18434/t4201b
- License: NCNR Data Management Plan, "unrestricted use and distribution of
  all NCNR raw data ... subject to" citing the researchers and acknowledging
  NCNR (`LicenseRef-NIST-NCNR-Data-Policy`); same grant as the accepted
  `ncnr_ng7sans_ornl_detector_counts_i16` and
  `ncnr_bt1_powder_diffraction_counts_u16`.
  https://www.nist.gov/ncnr/for-users/data-and-tools/ncnr-data-management-plan

## Source format

Each run `<yyyymmdd>_<nnn>.dcs.gz` is a gzip-compressed Octave `-binary`
save file (`Octave-1-L`, IEEE little-endian). Each variable is stored as name,
doc, global flag and type code (1 scalar, 2 matrix, 5 string, 7 string array),
and matrices use precision codes 0..7 (uint8..float64) in column-major order.
The probes of 2000, 2005, 2006, 2010, 2014, 2017, 2019, 2020 and 2026 runs all
decompress to ~7.66 MB. All of them carry `histodata` as a 1024 x 913 float64
matrix of exact integer counts, plus header strings (`comments`, `user`,
`start_date`), scalars (`duration`, `ch_wl` wavelength, `ch_res` chopper
mode, `ch_ms` master speed, `tsdmin`, `temp_setpoint`) and auxiliary arrays
(`detsum`, `timsum`, `histohigh`, `tchanlook`, temperature logs).
`scripts/octave_bin.py` is a strict stdlib reader that rejects any other
type, N-d headers and truncation. `scripts/selftest_octave.py` checks it, and
the independent verifier decoder, on synthetic files: scalar, every matrix
precision, string, string array, column-major indexing, and malformed or
out-of-range inputs. Both `build.sh` and `verify.sh` run the self-test.

## Layout

The Octave matrix has rows = 1024 TOF channels and cols = 913 detectors,
stored column-major. The sample keeps that stored order, so it is
**detector-major**: detector 0's 1024-channel TOF spectrum, then
detector 1's, and so on. In the index, `sample_shape = [913, 1024]` and
`sample_axes = ["detector", "tof_channel"]`.

## Selection

1. **Pool** (`discover.sh`: `scripts/crawl_listings.py` +
   `scripts/select_sources.py`, author-time, metadata only, crawled
   2026-12-16). The crawl covered 331 listing directories and 241,938 run
   files in 131 cycles (200003..202610). The pool keeps files whose listing
   carries a sha256 (cycles 2000-2005 have none) and whose gz size is
   350,000..2,000,000 bytes, which leaves 9,868 eligible files in 89 cycles.
   Per cycle, sorted by path, it takes up to 8 evenly spaced files, giving
   **691 files and 324,922,638 bytes**, pinned in `sources.tsv` with a
   bit-reversed `try_rank` so the first tries span the cycle. One pick,
   `201210/20121119_011.dcs.gz`, is dropped without a replacement. Its listed
   sha256 (`ae94b012…c900`) does not match the served bytes (`96ebd900…2ffd`),
   although the size is right and the gzip is valid (first download run,
   2026-12-16). Every run gunzips to the same size, so gz size tracks how many counts a run holds.
2. **Build rule** (`scripts/dcs_recipe.py`). Rows are processed in
   `sources.tsv` order; each decision is logged in
   `filtered/<id>/decisions.jsonl`:
   - a cycle that already has 2 kept runs is not decoded further
   - parse error -> reject; no `histodata` -> reject; not 1024 x 913
     float64 -> exclude
   - `comments` matching the calibration regex (vanadium, empty can, dark
     counts, background, blank, cadmium, alignment, test, white-beam mode,
     calibration) -> exclude
   - any non-integral or negative value -> reject; any value > 65535 ->
     reject (**never clipped**)
   - zero fraction > 0.65 -> exclude; fewer than 16 distinct values -> exclude
   - same normalized `user` string as a run already kept in this cycle ->
     exclude; duplicate payload -> exclude
   - otherwise keep
3. **Realized scope (build 2026-12-16).** 147 samples, 274,864,128 bytes
   (137,432,064 uint16 values) from 85 cycles, years 2005-2020 and 2026.
   Between 202011 and 202610 the crawl found only cycle 202102 (18 files)
   and 202608 (5,043 files), none inside the 350,000..2,000,000-byte gz
   window, so those years are absent. The ceiling was 2 x 89 = 178.
   Decisions over the 691 pool files: keep 147, not_needed_cycle_quota 292,
   exclude_zero_fraction 128, exclude_same_user_in_cycle 115,
   exclude_calibration_comment 7, reject_count_above_u16 2. Four cycles
   (200602, 200911, 201505, 201905) kept nothing (every candidate failed the
   zero-fraction cut); 62 cycles kept 2 and 23 kept 1.

The selection deliberately favours longer, higher-count sample runs (a
signal-bearing run policy). Dark, empty-can, vanadium and short runs are
70-99% zeros. Even in genuine sample runs, zero fractions of 0.3-0.73 were
seen; much of that comes from empty TOF channels outside the scattered-neutron
window, so the 0.65 cut also drops some real sample runs. In a 19-run probe,
1 was excluded by comment, 8 by zero fraction and 10 kept.

## Auxiliary material not emitted

`detsum`, `timsum`, `histohigh` (monitor and high-rate channels),
`tchanlook`, `grandsum`, temperature logs and header strings. The kept runs'
numeric run parameters are recorded only in the index.

## Scripts

- `discover.sh`: author-time listing crawl and pool pinning (not run by
  `download.sh`)
- `download.sh`: batched curl of the pinned files, a size and SHA-256 check
  before rename (resumable), then a full audit that confirms the payloads
  are Octave-1-L
- `build.sh`: self-test, then decode, select and emit samples, the index,
  the decision log and the summary
- `verify.sh`: self-test, then `scripts/verify_dcs.py`. It uses an
  independent Octave walker, re-derives every decision, byte-compares every
  sample, recomputes min/max/zero fraction from the stored uint16, checks
  degeneracy (non-constant, at least 16 distinct values, at least half of
  the detectors live), requires at least 20 cycles, and checks
  sample_count/total_size_bytes against the manifest

## Breadth (zlsim Strict v2)

`zlsim.py gate` on the full built output (147 samples, build phase
2026-12-16): verdict **STRONG**, not redundant, no sibling clones, no fill or
interleave warnings. Own compressor ratio 9.62 (top op `zl.range_pack`),
mode_share 0.65 (the zero count; fill line 0.80). Nearest families:
`ukdale_iam_active_power_w_u16` (fdist 0.52, d_bf 3.6),
`cloudnet_lindenberg_ld40_spf_backscatter_u16` (fdist 0.57, d_bf 0.45, gap
-0.99%), `nasa_pds_lro_crater_pha_events_u16` (fdist 0.60). The redundancy
thresholds are fdist 0.15 and d_bf 0.05. `ncnr_ng7sans_ornl_detector_counts_i16`,
`nasa_heasarc_batse_cont_counts_i16`,
`nasa_pds_messenger_grs_hpge_gamma_spectra_u16` and
`ncnr_bt1_powder_diffraction_counts_u16` are not among the 10 nearest
neighbours. The author-time probe on 10 samples gave the same verdict.
