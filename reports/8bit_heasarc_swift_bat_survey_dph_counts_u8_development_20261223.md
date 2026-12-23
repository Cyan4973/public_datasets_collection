# Swift BAT survey DPH counts uint8 development

## Outcome

Accepted `heasarc_swift_bat_survey_dph_counts_u8`: Swift BAT survey-mode detector plane histograms (DPH) as native 8-bit onboard photon counts per detector and per energy channel, one uint8 sample per survey snapshot row.

This successor follows the 16-bit attempt `heasarc_swift_bat_survey_dph_counts_i16`, rejected on 2026-12-23 because its width was hollow. This recipe meets each retry condition from that rejection:
- lossless narrowing to uint8, with the build failing on any value above 255;
- the modulo-256 wrap in channels 0 and 79 filtered out;
- a Strict v2 check against 8-bit families.

The family is distinct from the accepted Swift XRT recipes from the same archive (`heasarc_swift_xrt_pc_unfiltered_event_grade_u8` and `heasarc_swift_xrt_pc_cleaned_event_frame_time_f64`). Those are photon event lists from the XRT CCD. This recipe uses BAT CdZnTe coded-mask detector-plane spectral cubes, taken from different files (`obs/<month>/<obsid>/bat/survey/`).

## Source and rights

- Source: HEASARC Swift archive, `https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/<YYYY_MM>/<obsid>/bat/survey/sw<obsid>bsvpbo*.dph.gz`
- Selection: 30 pointed survey DPH files (`bsvpbo`), one per month bucket `round(i*251/29)` over 2005_01..2025_12. In each month, the file whose listed size is closest to the median of a 40-obsid window centred on the middle of the month's obsid list is chosen. Every bucket took its first-ranked candidate.
- Pins (sources.tsv): URL, gzip size, ETag, Last-Modified, NAXIS2, BAT_DPH data offset, DATE-OBS, OBJECT, PROCVER, and the CHECKSUM/DATASUM strings. download.sh records the SHA-256 of each file, and build and verify enforce it.
- Download: 30 files, 42,022,819 gzip bytes.
- License: CC0-1.0 under the NASA SMD data license. The page says that "data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero". download.sh re-fetches the page on every run and checks for that sentence. Swift is a NASA MIDEX mission led by GSFC, and BAT is a GSFC instrument. The DPH headers (ORIGIN='GSFC', CREATOR='BAT2FITS V7.21') carry no restrictive or observer keywords.

## Shape and conversion

- Natural record: one BAT_DPH row (one survey snapshot) of one DPH file. Files hold 1-3 rows, 63 rows in total.
- Decode:
  1. gzip-decode the file and walk the FITS HDUs to EXTNAME `BAT_DPH`.
  2. Check DATASUM.
  3. Locate DPH_COUNTS from the TFORMs: `3958240I`, `TDIM (80,286,173)`, TNULL -32768, no scaling.
  4. Read the big-endian int16 values and assert 0..255.
  5. Take the low byte.
  6. Drop channel indices 0 (underflow) and 79 (overflow) of the fastest axis.
  7. Write DETY 173 × DETX 286 × channel 78 = 3,859,284 uint8 values in stored order.
- Row policy (mirrored independently in verify.sh):
  - a TNULL value drops the row;
  - any other value outside 0..255 is fatal;
  - rows are also dropped for DATA_FLAGS ≠ 0, EXPOSURE ≤ 0, EXPOSURE < 20 s, or an in-band value ≥ 250 (wrap guard);
  - every row's decision is written to `filtered/<id>/row_decisions.tsv`.
- Zeros (module gaps, disabled detectors, empty bins) are kept in place.

## Accepted output

- Files: 30. Rows: 63. Kept: 62. Dropped: 1 (sw00083534005 row 2, a 7 s fragment with 99.1% zeros, `short_exposure_lt_20s`).
- Primary samples: 62 × 3,859,284 values = 239,275,608 values and bytes (uint8).
- Exposure per kept row: 28-360 s (median 248.5 s).
- Per-sample maximum: 9-228 (median 86). No row reached the 250 wrap guard.
- Zero fraction: 0.626-0.955 (median 0.795).
- Coverage: 21 calendar years (2005-2025), 30 pointings. Targets include AGN, X-ray binaries, SMC transients, Galactic survey tiles, 7 saa-cold fields and 2 early engineering pointings.
- Strict v2: STRONG. No redundant series and no sibling clones. Nearest family: `nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8` (fdist 0.467, d_bf 1.67). best_bf 6.82 (top op `zl.tokenize_numeric_sorted`), gap 2.89%.
- Fill warning (mode_share 0.986, value 0) is justified: 33.8% of detector-plane cells are always-zero module gaps, detectors are progressively disabled over the mission, and short snapshots leave the high-energy bins empty.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: PASS. files=30 rows=63 samples=62 bytes=239,275,608, dropped {short_exposure_lt_20s: 1}.
- `build.sh` runs only the synthetic selftest and build.py on local files under `.data/`. A grep found no network calls and no credentials in any script.
- Independent decode: I unpacked sw00092283012 rows 0 and 1 with `struct` ('>3958240h') and dropped channels 0 and 79; both equal the stored samples exactly.
- Axis order: dead DETX columns 16,17,34,35,… (period 18) and dead DETY rows 8-10,19-21,… (period 11) match the BAT 16×16-sandwich geometry, which confirms channel-fastest / DETX / DETY order.
- Distribution: low-count Poisson-like histograms. The tail above 150 holds only singletons, and the maximum is 228. The summed spectrum falls with energy. Rates of 4-38k counts/s are physical. The live-cell count falls from 30,388 (2005) to 15,079 (2025).
- Edge channels, from raw decodes of 4 files:
  - Channel 79 in high-rate rows spreads flat over 0..255 with a per-detector mean of 114-160, while channel 78 has mean about 1.2 and max ≤ 9. That is a modulo-256 wrap, so the drop is justified.
  - Channel 0 reaches 254 on noisy detectors.
  - Adjacent in-band channels 1 and 78 stay at ≤ 197 and ≤ 9.
- Rights: I read the downloaded NASA SMD license page and scanned every HDU header for restrictive or observer keywords; there are none.
- Novelty: the novelty.py term search, the breadth-key lookups (0 same type, 0 same instrument line) and a manifest host grep found no prior BAT DPH family. I label it `new_content_same_modality`, not the card's `new_modality`, because the EDX spectrum-image u8 family already covers 8-bit X-ray count spectral cubes. `novelty.py --url` crashed on a malformed URL in another recipe; that is a tooling issue, not a problem with this candidate.
- Non-blocking documentation drift:
  - manifest semantic_meaning says "55-95% zeros" and "typically 55-900 s" snapshots, while the realized values are 62.6-95.5% zeros and 28-360 s per row;
  - README says "about 0.55-0.95".
  These describe the product in general and are not scope claims.
