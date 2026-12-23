# LRO Diviner calibrated RDR channel-7 radiance float64 development

## Outcome

Accepted `nasa_pds_lro_diviner_rdr_ch7_calibrated_radiance_f64`, from the NASA PDS Geosciences Node collection LRO-L-DLRE-4-RDR-V1.0 (volume `lrodlr_1001`, data_calibrated1).

This family is distinct from the accepted `nasa_pds_lro_diviner_edr_detector_counts_u16` recipe:

| | Earlier recipe (EDR) | This recipe (RDR) |
|---|---|---|
| Collection | Level-1 EDR, `lro-l-dlre-2-edr-v1` | Level-4 calibrated RDR, `lro-l-dlre-4-rdr-v1` |
| Material | Raw 16-bit thermopile ADC counts, all channels and views | Calibrated physical radiance of one thermal channel (7, 25-41 um) |
| Scope | 2012 hourly tables | Lunar nadir soundings only, 2015-2016 ten-minute tables |
| Width | 16-bit | 64-bit, decimal 1e-4 lattice |

## Source and rights

- Source: `https://pds-geosciences.wustl.edu/lro/lro-l-dlre-4-rdr-v1/lrodlr_1001/data/<YYYY>/<YYYYMM>/<YYYYMMDD>/<YYYYMMDDHHMM>_rdr.zip`, plus the PDS3 `.lbl` and PDS4 `.xml` labels and `label/dlre_rdr.fmt`.
- 96 pinned products, totalling 4,059,474,371 zip bytes and 85,048,488 table rows:
  - each zip is size- and MD5-pinned from the collection list `lrodlr_1001_261216.md5`;
  - each label is MD5-pinned;
  - `DLRE_RDR.FMT` is SHA-256 pinned (`31951ce1…edb70`).
- Every label is checked for:
  - DATA_SET_ID `LRO-L-DLRE-4-RDR-V1.0`;
  - ROW_BYTES 342, 33 columns, 1368-byte header;
  - CALIBRATION_SOFTWARE_VER_ID 4.1, SOFTWARE_VERSION_ID 1.8, PRODUCT_VERSION_ID 1.
- License: NASA SMD Scientific Information Policy ("information produced from SMD-funded scientific research activities be made publicly available"; "Mission data are released as soon as possible").
  - The bundle `readme.txt` and the volume `aareadme.txt` state no use restriction. Access is anonymous HTTPS.
  - This is the same basis and host as the accepted Diviner EDR and LOLA RDR recipes.

## Shape and conversion

- Natural record: one complete 10-minute RDR table, `<PRODUCT>_RDR.TAB`, the single deflate member of each zip (885,843 or 886,032 rows of 342 bytes).
- Sample content: the `radiance` column (ASCII_REAL, bytes 241-250) of every channel-7 record whose activity flag marks an on-Moon nadir sounding, in stored record order (time-major, detectors 1..21), parsed with `float()` and written as little-endian IEEE 754 float64.
- Kept rows: `af >= 0`, `af // 100 == 1` and `(af // 10) % 10 in {1, 2}`, per RDR SIS v1.21 Appendix B.
  - Moving rows (negative af) are dropped and counted per sample in the index.
  - So are space (x5x), blackbody (x8x), solar-target (x6x), stowed/homed (4xx), limb/off-Moon (2xx/3xx) and observation-unknown (x9x) rows.
- Kept radiance text must be exact 4-decimal, lie within ±1000 and round-trip on the 1e-4 lattice. Anything else is fatal.
- Fills (-9999/-9998): none occurred.
- Pinned MIN_KEPT = 1,000 rule: a table keeping fewer values yields no sample. It skips exactly `201601100340` (441 kept; its on-Moon channel-7 rows are ~90k af 190). The next-smallest table keeps 5,040.
- Not emitted: `tb` (a monotone transform of radiance), other channels and geometry.

## Accepted output

| | |
|---|---|
| Pinned tables decoded | 96 |
| Samples | 95 (47 day, 1 day_relaxed, 47 night) |
| Primary values | 7,293,741 |
| Primary bytes | 58,349,928 |
| Values per sample | min 5,040 / median 90,027 / max 98,196 |
| Value range | -0.0936 .. 24.9945 W m-2 sr-1 |
| Median per-sample maximum | day 19.08, night 1.80 |
| Distinct values | 245,557 overall; float32-exact share 0.162% |
| Dropped over the 95 sampled tables | moving 335,580; not on Moon 1,161,006; on Moon but not nadir (af 190) 561,057; af unknown 0; fill 0 |
| Aggregate SHA-256 of samples in index order | `6f650638810b4ae77b2dc4d3852b8ac9c62809c5ccdae4a9cabfaf7dbbb64468` |
| Strict v2 | OK: best_bf 4.69 (top op `zl.range_pack`), gap_pct -7.37; nearest nasa_power_daily_humidity rh2m_f64 at fdist 0.1745, d_bf 0.094, c_top3 0.196, not a clone |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. The independent re-derivation matches all 95 samples byte for byte, and the skip, index fields and totals match. build.sh and verify.sh read only local files.
- **Bytes:** I decoded all 95 samples with `struct`. Every value is finite and on the 1e-4 lattice. There are no duplicate samples or identical heads. Day and night distributions are as claimed. Lag-21 differences are smaller than lag-1, which fits a single-quantity [time × 21 detectors] raster; I confirmed the detector order 1..21 in the source rows.
- **Activity-flag semantics:** I extracted SIS Appendix B from `document/diviner_rdr_sis.pdf` with a stdlib FlateDecode pass. The filter matches it.
- **Kept af codes:** I scanned the af codes of all 96 tables. Kept codes are only 110, 111 (small roll) and 114 (frozen); their total is 7,294,182 = 7,293,741 + 441 skipped.
  - af 111 and af 114 radiances are continuous with af 110 in the same pass, and calibration views continue in those tables.
  - qca on kept rows is 000, plus one table at 002 (Nearest Marker Method, a valid calibration path).
- **High night maxima:** the night tables with high maxima (201610240400, 201511100500) sit at local time ≈18 h with CSUNZEN 90-93°. Their kept rows are af 110, below the blackbody level of 15.5-17.8.
- **Rights:** I fetched the NASA SMD policy page, the bundle readme, the volume aareadme and the errata myself. None restricts use. There are no credentials in any script.
- **Novelty:**
  - `novelty.py --terms lro-l-dlre` matches only the EDR u16 recipe.
  - `--type/--instrument/--archive` return 0/0/0 matches.
  - `--url` crashes on a malformed URL in some other recipe, so I grepped `datasets/` and `staging/` instead; no other recipe uses the RDR collection.
- **Manifest wording (minor, not blocking):**
  - `representation_notes` says "about 0.1%" float32-exact; the realized share is 0.162%.
  - `semantic_meaning` describes night as 0.1-0.6, while a few post-dusk night tables reach 10-13.7. The README documents this.
