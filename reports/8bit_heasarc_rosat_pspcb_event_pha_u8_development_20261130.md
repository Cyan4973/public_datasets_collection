# ROSAT PSPC-B per-photon PHA uint8 development

## Outcome

Accepted `heasarc_rosat_pspcb_event_pha_u8`. Each byte is the raw 256-channel pulse-height-analyser (PHA) code of one soft X-ray event (0.1-2.4 keV) from the ROSAT Position Sensitive Proportional Counter B. There is one sample per pointed observation, in stored row order.

This is the first ROSAT material and the first gas-proportional-counter PHA in the corpus. It is distinct from these accepted families:

- `mast_fuse_fuv_ttag_raw_pha_u8`: microchannel-plate PHA with values 0-31.
- `nasa_heasarc_nicer_pi_i16`: gain-corrected PI from a silicon drift detector.
- `nasa_heasarc_nicer_detector_u8`: detector addresses.

Novelty kind is `new_source`. Measured breadth is OK; the nearest family is `zenodo_polarfront_ek60_angles_i8` at distance 0.0708.

## Source and rights

- **Source:** NASA HEASARC `https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/<group>/<seq>/<seq>_bas.fits.Z`. These are RDF BASIC files produced by the US ROSAT Science Data Center (SASS7_2..7_9).
- **Download:** 393 pinned files, 531,239,778 bytes of `.Z`.
  - The SHA-256 of `sources.tsv` is `a942f5d7a864c7fbfa84f3b941c977bfe4b892baed80847598a823f160e55cce`.
  - Each file is pinned by its size, STDEVT NAXIS2, CHECKSUM/DATASUM and DATE-OBS.
  - The SHA-256 of each `.Z` is recorded at download time and enforced by build and verify.
- **Rights:** HEASARC's "Use of HEASARC Data" page states "HEASARC materials are all available freely for your use". Only XMM-Newton has agency-specific terms on that page.
  - NASA SMD SPD-41a also applies. This is the same `LicenseRef-NASA-SMD-Open-Data` basis as the accepted NICER, BATSE and Fermi LAT recipes.
  - `download.sh` re-checks the page on every run.
  - No formal CC license is named.

## Shape and conversion

- **Natural record:** one pointed observation, i.e. the full STDEVT table (events accepted by SASS screening).
- **Selection:**
  - Only the eight science target-class groups 200000-900000 are used.
  - One sequence per ROR: n00, otherwise the lowest aNN. Merged mNN directories are never used.
  - The 3,554 RORs are cut into 400 equal strata, and the first qualifying ROR in each stratum is taken. 7 strata had no qualifying ROR.
  - A ROR qualifies if:
    - INSTRUME=PSPCB, OBS_MODE=POINTING, FILTER=NONE and SETUPID=NOMINAL;
    - DATE-OBS is after 1991-10-14;
    - PHA is stored as 1I with limits 1..256 and no scaling;
    - it has at least 1,000 events.
- **Conversion:**
  1. Decompress with `gzip -dc`.
  2. Check the ones-complement CHECKSUM of every HDU, the header rules and the pins.
  3. Locate the PHA column offset from TTYPEn/TFORMn.
  4. Write PHA-1 (0..255) as one byte per event. This is a lossless re-indexing of the 1-based FITS channel to the hardware ADC code.
- PI, X/Y, DETX/DETY, TIME and STATUS are not emitted.
- Rows stay in stored order. 12 files have 1-8 TIME decreases at row boundaries; these are counted in the index.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 393 |
| Primary values (= bytes) | 27,206,613 |
| Sample size, min / median / max | 1,063 / 41,986 / 623,449 values |
| Observation dates | 1991-10-29 to 1994-09-07 |
| Observations per year | 1991: 39, 1992: 201, 1993: 150, 1994: 3 |
| Sequences | 376 n00, 11 a00, 6 a01 |
| Distinct target names | 343 |
| Aggregate alphabet | 232 distinct values |
| Mode share per sample | 0.013-0.115 |

All values except three singleton events (at 5, 235 and 248) lie in 6..234, and 64.6% lie in 6..30.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself; it exited 0 after 2 min 37 s.
  - The LZW self-test passed on 102 synthetic streams, cross-checked against gzip.
  - All 393 samples were re-derived with pure-Python LZW and were byte-identical. Totals: 27,206,613 values, 232 distinct, min 5, max 248.
- **Independent decode:** I decoded 6 files (5 random plus the largest) with my own FITS walker and `struct` format `>hhhhdhhh`. All match the samples byte for byte. STATUS is 0 on every row.
- **Distributions:**
  - The histogram is smooth, with no parity or lattice artefacts.
  - The lower discriminator edge is 6 in 392 of 393 samples; the upper edge is 233-234 in 384.
  - Above about channel 170 there is a flat background floor of about 3,800 counts per channel.
  - Spectral peaks vary with the target. Lag-1 autocorrelation is about 0.01.
- **Gain cutover:** confirmed with WebFetch on HEASARC `docs/rosat/pspc_matrices.html`. It lists no other PSPC-B gain epoch.
- **Rights and safety:** I read the saved policy page. A grep for credentials found nothing, and OBSERVER is never copied.
- **Novelty:** `novelty.py` with the URLs and terms, and with the breadth keys, found no ROSAT material anywhere in the corpus.
