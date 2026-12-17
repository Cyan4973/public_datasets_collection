# Kepler FFI raw co-added channel counts int32: development report

## Outcome

Accepted `mast_kepler_ffi_orig_raw_counts_i32` after 1 repair cycle.

The family holds raw, uncalibrated Kepler photometer full-frame-image (FFI) pixel counts. Each value is a sum of 270 onboard frames of 6.02 s, before black, smear, gain or flat calibration and without requantization. Each sample is one whole CCD output image with its collateral black and smear regions.

- **Other Kepler family.** The only accepted Kepler family is `mast_kepler_fgs_guide_star_centroid_f64` (guide-star centroids, 64-bit), which is a different quantity.
- **Nearest 32-bit relative.** `mast_tess_spoc_tpf_raw_cnts_i32` holds small TESS 11x11 target stamps over time, requantized. This family instead has full spatial frames from another instrument, not requantized.
- **Measured breadth.** Strict v2 found no clone: the nearest family is at fdist 0.354.

**Repair history.** In cycle 1 the selection used 12 fixed channels in 8 FFIs, two per season. Every (season, channel) pair therefore appeared twice, one year apart, as a pixel-aligned re-exposure (science-region r 0.985-0.995). Only 28 sky groups were distinct.

The repair places each Kepler `SKYGROUP` (1-84) exactly once with a deterministic rule (`kffi.py select_channels`):
- sky group *g* goes to FFI `(g-1) mod 8`;
- it moves on cyclically when that FFI's season puts it on dead module 3, or when the FFI already holds 11 channels.

## Source and rights

- **Source:** the official MAST Kepler FFI directory `https://archive.stsci.edu/missions/kepler/ffi/` (155 ffi-orig, 53 ffi-cal and 53 ffi-uncert files).
- **Candidates:** only the 53 ffi-orig files with an ffi-cal counterpart, which are the prime-mission science FFIs.
- **Files:** one FFI per quarter, the middle FFI of the quarter in timestamp order. Each file is 408,136,320 bytes, and its size is checked against `Content-Range`.

| File | Quarter | Season | DATE-OBS |
|---|---|---|---|
| kplr2009231194831 | Q2 | 0 | 2009-08-19 |
| kplr2010049182302 | Q4 | 2 | 2010-02-18 |
| kplr2010140101631 | Q5 | 3 | 2010-05-20 |
| kplr2010326181728 | Q7 | 1 | 2010-11-22 |
| kplr2011240181752 | Q10 | 0 | 2011-08-28 |
| kplr2012060123308 | Q12 | 2 | 2012-02-29 |
| kplr2012151105138 | Q13 | 3 | 2012-05-30 |
| kplr2012341215621 | Q15 | 1 | 2012-12-06 |

- **Access:** anonymous HTTPS byte ranges. Each piece is one channel's 4-block header plus 4,844,960 data bytes, 4,856,480 bytes per piece. Each piece's SHA-256 is recorded in the download inventory.
- **License:** CC0-1.0 under the NASA science data license (https://science.data.nasa.gov/about/license). Quote: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." The FFI headers carry no restrictive notice. `download.sh` refetches the page and requires both phrases.

## Shape and conversion

- **Natural record:** one CCD-channel IMAGE HDU, with `EXTNAME='CHANNEL'`, `BITPIX=32`, `NAXIS1=1132` and `NAXIS2=1070`. The headers have no BZERO, BSCALE or BLANK, and the primary headers give `COMPTABL=-1` and `REQNFILE='None'`.
- **Conversion:** the words are copied unchanged in stored row-major order, and only big-endian is converted to little-endian. There is no pedestal removal. The collateral pixels are kept: black columns 0-11 and 1112-1131, masked-smear rows 0-19 and virtual-smear rows 1044-1069, including the bright rows 1059-1062 seen in every image.
- **Metadata:** channel, module, output, sky group, quarter, season and date are recorded in `samples.jsonl` only.
- **Header checks:** every header is validated for EXTNAME, CHANNEL, MODULE, OUTPUT, SKYGROUP (against `selection.tsv`), BITPIX, NAXISn and `NUM_FRM=270`.
- **Fatal data conditions:** a negative value, more than 1% zero values, fewer than 1000 distinct values, or a maximum below 2^17.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 84 (84 distinct sky groups, 84 distinct (season, channel) pairs, 79 distinct channels, 10-11 per FFI, no channels 5-8) |
| Primary values | 101,744,160 |
| Primary bytes | 406,976,640 |
| Sample size | 1,211,240 values (4,844,960 bytes) each |
| Value range | 138,091 to 4,065,844 (global max between 2^21 and 2^22); 0 values >= 2^24; 0 zero or negative values |
| Distinct values per image | 32,050-64,503 |
| Minimum pairwise WCS reference-point separation | 1.234° (Q2 ch81 vs Q7 ch32) |
| Download | about 408 MB of pieces, headers and license page, plus 8.8 MB of discovery probes |

- **Aggregate SHA-256** (sha256 of the concatenated per-sample index sha256 values, in index order): `5f88e291de3eae66d30303fe54500a022583e4fef1a4fc1de0882b7e45e473d4`
- **Strict v2:** verdict OK.
  - Nearest family: `tr_ood:ncbi_assembly_total_gene_count_u32`, fdist 0.3535, d_bf 0.58%, c_top3 3.1%.
  - best_bf 2.6948 (top op `zl.range_pack`), gap_pct -1.69, mode share 0.27%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it exited 0. Its decoder does not import the build code; it uses its own struct row decode and card reader. All 84 samples match byte for byte, as do the inventory hashes, index fields, statistics and manifest totals.
- **Selection reproducibility:** the `selection.candidate.tsv` left in `discovery/` was stale (from the intermediate 12-per-FFI attempt). I re-ran `kffi.py discover` offline on the 672 cached channel-header probes, and it reproduces the committed `selection.tsv` exactly.
- **Bytes** (array/struct on samples from Q2, Q4, Q7 and Q15):
  - byte 3 is always 0 and byte 2 is mostly 2-3, so values never fit in u16 and native int32 is honest;
  - low-byte and parity distributions are uniform;
  - the collateral geometry matches Kepler: separate column 0, black columns, smear rows and the bright rows 1059-1062;
  - science-region percentiles are physical (sky about 191k-205k);
  - the 138k minimum is an isolated outlier on a channel whose black level is about 174k.
- **Independence:** I computed clipped (p99) science-region correlations over a 31,464-point grid for all 3,486 sample pairs. The maximum r is 0.085 and the median is -0.0003; the cycle-1 duplicates gave r 0.68-0.995.
- **Rights:** I opened the NASA license page myself and scanned the FITS headers: there is no restrictive notice. The scripts contain no credentials.
- **Novelty:** `novelty.py --url` crashes on a malformed URL in another recipe, so I ran it through a /tmp wrapper.
  - It finds no Kepler FFI recipe, registry row, ledger row or downstream family.
  - `--type raw_space_frame` gives 4 neighbours at 32 bits (TESS TPF, SDO AIA, PSP WISPR and the FITS sample images), with 0 instrument-line and 0 archive matches.
  - None of the raw-frame families is among the 10 nearest Strict v2 neighbours.
