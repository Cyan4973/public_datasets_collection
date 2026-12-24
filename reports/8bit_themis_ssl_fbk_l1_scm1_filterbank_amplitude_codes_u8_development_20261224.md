# THEMIS-A L1 FBK SCM1 filter-bank amplitude codes uint8 development

## Outcome

Accepted `themis_ssl_fbk_l1_scm1_filterbank_amplitude_codes_u8`. It holds the native 8-bit quasi-logarithmic amplitude codes from the THEMIS-A Digital Fields Board filter bank, fed by the SCM1 search-coil axis. Five frequency bands are emitted as five separate homogeneous uint8 series, one sample per UTC day per band.

This family is distinct from the two accepted THEMIS SSL L1 recipes:
- `themis_ssl_sst_l1_electron_fdf_compressed_counts_u8` holds particle-telescope compressed counts.
- `themis_ssl_mom_l1_esa_ion_pressure_xx_word_i32` holds onboard plasma moments.

Its nearest local modality is the Voyager-1 PWS spectrum-analyzer DN family (u8). Strict v2 finds no clone, so the novelty is labelled `new_content_same_modality`.

## Source and rights

- Source: UC Berkeley SSL THEMIS server, `https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk/YYYY/tha_l1_fbk_YYYYMMDD_v01.cdf`.
- Selection: every third calendar day from 2007-08-01 to 2024-12-31 among the listed files, 2104 days pinned in `sources.tsv`.
  - Each day is pinned by size, Apache ETag, Last-Modified and per-file SHA-256.
  - The SHA-256 of `sources.tsv` (`8a3e5cf4…b63768`) is enforced by `scripts/themis_fbk.py`.
- Download: 1,116,827,645 bytes of uncompressed NETWORK-encoded CDF v3 files.
- License: CC0 1.0.
  - The NASA Science Data license page states that data from NASA-led missions are Creative Commons Zero unless a file carries a restrictive notice.
  - The DataCite record of the THEMIS-A FBK DOI `10.48322/ed7r-tt72` has rightsIdentifier `cc0-1.0`.
  - Its SPASE record `NASA/NumericalData/THEMIS/A/FBK/PT4S` declares CC0-1.0.
  - In-file notices (`Rules_of_use` 'Open Data for Scientific Use', `Acknowledgement` 'NASA Contract NAS5-02099') are not restrictive.
  - The L1 files have no DOI of their own and rest on the NASA default, as in the accepted SST and MOM L1 recipes.
  - `download.sh` re-checks all three statements on every run.

## Shape and conversion

Each natural record is one daily L1 FBK CDF. The zVariable `tha_fb2` (`CDF_UINT1 [6]`, UNITS `ADC`, '[ADC UNITS ONLY] Source #2, Raw Spectra') holds one six-band record every 4 s. Headers come one per 256-record block (`tha_fbk_hed`, `tha_fb2_src`).

Block policy. A block is kept only if all of these hold:
- `tha_fb2_src == 9` (`scm1`);
- header config byte == 0x32 and speed byte == 0x20;
- no code > 220 in `tha_fb2` or `tha_fb1` (corrupted telemetry stretches).

Headers are paired with data blocks by `tha_fbk_hed_time` within 1 s. The pairing is the identity in 2103 files; 2008-07-14 has one data-less header.

Record policy. Records are dropped for an invalid time or if all six codes are 0.

Day skip. A day is skipped if fewer than 1,024 records remain, or if any kept band has fewer than 8 distinct codes or a mode share ≥ 0.95.

Bands 2-6 (`tha_fbk_fcenter` 572, 144.2, 36.2, 9.05 and 2.26 Hz) are written unchanged as separate series. The split resolves a lag-6 interleave of heterogeneous components. Band 1 (2689 Hz) is excluded because the floor code dominates it.

The decoder is a pure-stdlib CDF v3 reader, `cdfrange.py`, identical to the SST recipe's copy apart from its header comment.

## Accepted output

- Source days: 2104; source records: 43,988,480 in 171,830 data blocks.
- Block drops: 868 src-6, 3,402 other configuration (0x24, 0x0c, 0x08 perigee, 0x05), 711 corrupted, 0 speed, 0 unmatched; 81 shifted blocks.
- Record drops: 10,904 all-zero, 0 bad time.
- Days skipped: 20. They comprise commissioning config only, src-6 only, 0x0c only, and 3 short days with low band-2 diversity.
- Samples: 2084 days × 5 bands = 10,420.
- Primary values and bytes: 213,436,680 (42,687,336 per series).
- Values per sample: minimum 1,024, median 20,992, maximum 21,760.
- Every year 2007-2024 is present in every series.
- Strict v2 per band (best_bf / top op / gap / nearest fdist):
  - band 2: 3.96 / range_pack / -0.2% / 0.274
  - band 3: 3.24 / sparse_num / -1.9% / 0.242
  - band 4: 2.81 / sparse_num / -1.4% / 0.233
  - band 5: 2.27 / sparse_num / -2.1% / 0.288
  - band 6: 1.73 / sparse_num / -2.3% / 0.238
- Verdict OK. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `bash verify.sh` (run by the judge): exit 0.
  - The selftest passes.
  - The independent CDF walk and policy reproduce all 10,420 samples byte for byte, along with the index rows, the skip list and the manifest totals.
- `build.sh` reads only `.data/downloads`. All network I/O is curl in `download.sh` and `fetch_day.sh`. No credentials.
- Bytes: stdlib scans of all samples.
  - Per-day medians of mode share: 0.34/0.23/0.23/0.16/0.07; of distinct codes: 110/124/88/119/169.
  - Floors: band 2 at 32-33, band 3 at about 39, band 4 at about 48. Band 5 is about 20 before 2013 and 32-38 after. Band 6 is 3-25 before about 2016 and 32 after; both transitions toggle with season, which points to drift, not a software change.
  - Low codes show the native quantization lattice.
  - Within-series SHA-256 values are all unique.
- Natural features found and judged non-blocking:
  - A daily 14-15-record constant plateau (band 3 = 126, band 4 = 179, band 5 = 214) on 1,757 days, 0.06% of records, consistent with the once-per-orbit SCM calibration signal.
  - About 0.03% of records are corruption leftovers below the >220 threshold. The README's "legitimate codes never exceed 216" holds for the probes; realized maxima reach 217-218 inside such leftovers.
  - Partial dropouts with ≥3 zero bands are 0.015% of records.
- Rights: I read the NASA license sentence, the DataCite `rightsList` (cc0-1.0, SPDX) and the SPASE rights block from the downloaded evidence files.
- Novelty:
  - Term search finds no FBK or SCM family; `--url` crashes on an unrelated recipe URL.
  - Breadth-key query returns 0/0/0.
  - The vocabulary places this next to `plasma_wave_spectral_density` (Voyager-1 PWS SA DN u8, SELENE LRS WFC i8), hence `new_content_same_modality`.
- Side effect: the judge's first inspection run left a gitignored `scripts/__pycache__/themis_fbk.cpython-314.pyc` in the staging directory. It is a generated cache, matched by the `__pycache__` ignore rule, and will not be committed.
