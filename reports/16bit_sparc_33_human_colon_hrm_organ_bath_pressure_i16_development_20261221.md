# SPARC 33 organ-bath colon high-resolution manometry int16 development

## Outcome

Accepted `sparc_33_human_colon_hrm_organ_bath_pressure_i16` after one repair cycle.

- **What it is:** calibrated intraluminal pressure from a 1 cm-spaced high-resolution manometry catheter, recorded at 10 Hz in surgically excised human distal colon segments kept in an organ bath (Dinning/Brookes lab, Flinders University).
- **Nearest neighbours:** this is the first gastrointestinal manometry family, locally or downstream. The nearest physiological-pressure families are a different organ, sensor and generation process:
  - `sparc_463_uromoca_bladder_pressure_raw_codes_u16` (implanted wireless bladder pressure);
  - `physionet_charis_icp_i16` (clinical intracranial pressure).
- **What the repair fixed:** the first build kept one exporter-interpolated edge column (sub-49 sensor 21). Its 0.05 mmHg midpoints drove a x20 scale, which left the lowest bit hollow in every other value. That column is now dropped, and codes are stored at the export's true 0.1 mmHg lattice.

## Source and rights

- **Source:** SPARC / Pennsieve Discover dataset 33, version 3, *High resolution manometry* (DOI 10.26275/ryft-516s, published 2023-08-18). Fetched from the anonymous public publish bucket `sparc-prod-aod-discover-publish50-use1`.
- **Pins:** each object is pinned in `scripts/files.tsv` by S3 version, size and SHA-256. The column-layout docx (`Description_of_data_files.docx`) is pinned too.
- **License: CC BY 4.0.**
  - The Pennsieve record says `"license": "Creative Commons Attribution"`, with embargo false and status PUBLISH_SUCCEEDED.
  - DataCite metadata for the DOI gives `rightsIdentifier: cc-by-4.0` (SPDX), with the CC BY 4.0 legalcode URI, for version 3.
  - `download.sh` re-checks id, version, license, DOI, status and embargo.
- **Privacy:** upstream file and folder names and the params files encode patient sex and date of birth. The recipe keeps only `sub-NN` ids, saves files as `sub-NN.txt`, reads only five acquisition fields from the params files, and `verify.sh` fails on any file-name token or demographic wording in its outputs.

## Shape and conversion

- **Natural record:** one recording text file, which becomes one sample.
  - Rows are separated by CR and columns by tabs: time (s), marker, then one calibrated mmHg column per sensor, oral end first.
  - Each sample is the `[kept_sensors, time_steps]` array in sensor-major order, so each sensor's full time course is contiguous.
- **Recording selection:** 22 of 34 recordings share one export format: a 0.1 s step and at most 2 decimals. Two groups are excluded and never downloaded:
  - 8 recordings with 3-decimal values (a different processing chain);
  - 4 recordings with a 0.02 s step.
- **Columns dropped per recording:**
  - the time and marker columns;
  - columns exactly equal to the mean of both neighbours on every row (interior dead-sensor interpolation; 62 columns, 0-4 per recording);
  - columns containing any 0.05 mmHg midpoint (edge interpolation against an unexported neighbour; exactly 1 column, sub-49 sensor 21);
  - constant and duplicate columns (none found).
- **Stored value:** every kept token is asserted to lie on the 0.1 mmHg lattice and is stored exactly as int16 = mmHg x 10. There is no resampling, filtering, baseline correction or clipping.

## Accepted output

- Samples: 22 (sub-32 … sub-63)
- Primary values: 43,273,216
- Primary bytes: 86,546,432
- Minimum sample: 526,400 values (sub-32, 14 sensors x 37,600 steps)
- Median sample: 1,632,420 values
- Maximum sample: 4,371,500 values (sub-52, 25 sensors x 174,860 steps)
- Kept sensors per recording: 12-26. Recording lengths: 1.0-5.5 h.
- Code range: -370 to 7,662 (-37.0 to 766.2 mmHg). Distinct codes per sample: 599-3,834. Largest top-value share: 4.5%.
- Aggregate SHA-256 of the samples, concatenated in index order: `c15d43e897393d7fca5580100f330748cfb523b0f3231e38cb218228441807a1`
- Strict v2: OK, measured after the rescale (it was STRONG on the old x20 codes).
  - Nearest family: `movebank_gulfcal_sperm_whale_mk10_dive_depth_i16`, at fdist 0.106, d_bf 0.30 and c_top3 0.35, so not a clone.
  - Best depth-3 ratio: 6.69 (`zl.range_pack`). gap_pct: -1.4.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself. All 22 samples were re-derived byte-exact by the independent Decimal parser and second-difference classifier. Manifest totals match.
- **Bytes:** I read every sample with `array('h')`.
  - The last decimal digit is spread evenly (about 10% each) and the odd share is 47.5-52.3%. The rescale is honest: no hollow bit, no widened codes.
  - Steps of 0, ±1, ±3 and ±4 codes recur in every recording.
  - Adjacent sensors are never more than 2.1% equal. The few pairs with corr > 0.99 have independent noise and varying offsets: genuine sensors following a shared tonic contraction.
  - The largest neighbour-mean share in any kept interior column is 1.5%.
  - High values (above 300 mmHg) are rare transients within evoked bursts, not saturation.
- **Rights:** I opened the local Pennsieve record and queried DataCite live (cc-by-4.0). Grep found no credentials in any script and no source file-name pattern in the recipe.
- **Novelty:** URL, term, type, instrument and archive checks found no prior GI manometry, SPARC 33 or organ-bath family.
- **Note for the driver (outside the recipe):** the tracked card `pipeline/cards/sparc_33_human_colon_hrm_organ_bath_pressure_i16.md` still quotes an upstream file name that encodes sex and date of birth (Resources line). The card also describes the superseded 0.05 mmHg / x20 representation. Scrub the file name from the card before or with the commit.
