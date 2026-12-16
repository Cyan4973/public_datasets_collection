# JPL GIM IONEX_final VTEC maps int16 development

## Outcome

Accepted `jpl_gim_ionex_final_vtec_maps_i16`. It holds JPL's final Global Ionospheric Maps (GIM V3.0), produced by JPL as an IGS Ionosphere Associate Analysis Center. The values are vertical total electron content (VTEC) on the standard 71 x 73 IONEX grid, stored as native int16 in units of 0.1 TECU.

This is the first ionospheric TEC product in the corpus, at any width, locally or downstream. The existing ionosphere families measure different quantities: the 8-bit ionosonde critical frequencies, the Digisonde channel amplitudes and the ISIS-2 ionograms. Smooth 16-bit geophysical grids already exist (OISST SST, SNODAS SWE, SoilGrids), so this counts as a new quantity in a known modality, not a new modality.

## Source and rights

- **Source:** `https://sideshow.jpl.nasa.gov/pub/iono_daily/IONEX_final/yYYYY/JPLGddd0.yyI.gz`, anonymous HTTPS.
- **Files:** 1,095 gzip IONEX 1.0 files, every day of 2014, 2019 and 2023. Download size is 133,028,339 bytes. Each file's size, Last-Modified, ETag and SHA-256 is pinned in `sources.tsv`.
- **Product identity:** the JPL `README.txt` (content-checked by download.sh) describes IONEX_final JPLG files as 2 h, 2.5 x 5 deg, a 450 km shell, "2 TECU bias added" and "Same as jplg* files at CDDIS archive".
- **License:** IGS Data and Product Disclaimer and Terms of Use, 5 August 2020. The PDF is pinned with SHA-256 `7b4e253c24073af930c38ac65b30ae5208850c4a5681a0e2c6bbf388e72f8226`. It lists "worldwide ionosphere maps" among IGS products, which "have been made openly available for use without restriction, and continue to be offered free of cost or obligation". Attribution is required.
- **Precedent:** the same terms were accepted for `igs_final_satellite_clock_bias_f64`.
- **Citation:** JPL GIM, plus Mannucci et al. 1998 (Radio Science 33(3)) and the IGS.

## Shape and conversion

- **Natural record:** one daily IONEX file. Only its 13 TEC MAP blocks are decoded, covering 00:00 to 24:00 UT every 2 h. Each block has 71 latitude rows (87.5 to -87.5) and 73 longitudes (-180 to 180), in I5 fields wrapped 16 per line.
- **Values:** copied unchanged, in file order, into little-endian int16 (shape [13, 71, 73] = 67,379 values = 134,758 bytes).
- **Not emitted:** RMS MAP blocks, the DIFFERENTIAL CODE BIASES aux section and the headers are parsed for structure only.
- **Kept as in the source:**
  - the JPL +2 TECU (20 count) bias;
  - the duplicated -180/180 longitude column;
  - the 24:00 map, which shares its epoch with the next day's 00:00 map. They are close but never identical (median mean absolute difference 3.88 counts).
- **Missing values:** a file with any 9999 (no value) entry would be excluded whole. None occurred.
- **One generation process:** every header is identical across the three years. All files have program `GIM V3.0 JPL - GNISD`, `MAPPING FUNCTION NONE`, HGT 450, INTERVAL 7200, EXPONENT -1 and the fixed grid.
- **Why 2023 instead of 2024:** the card proposed 2024, but JPL switched to an `EXTSLAB` mapping function at 2024 day 063, so 2023 was used instead.

## Accepted output

- Source files validated: 1,095 (365 each for 2014, 2019 and 2023)
- Files excluded for 9999: 0
- Primary series: `jpl_gim_vtec_0p1tecu_i16` (int16 LE, native_numeric)
- Primary samples: 1,095
- Primary values: 73,780,005
- Primary bytes: 147,560,010
- Sample size: 67,379 values each (minimum, median and maximum)
- Value range: 5 to 1,687 (0.1 TECU, bias included)
- Aggregate decoded SHA-256 (samples in index order): `d385f591efb2bd4812df098b75d70ff588a5b3bc0ee53c773defc2121f5538eb`
- Strict v2: verdict OK. Best ratio 3.87 (`zl.delta_int`), gap_pct 0.03. The nearest family is `tr_train:appl_rh` at feature distance 0.281 (clone threshold 0.15). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself and got `verify=ok samples=1095 … min=5 max=1687`. The independent regex/token parser matched every sample byte for byte. build.sh reads only local files.
- **Source cross-check:** for JPLG1800.19I, map 7 at latitude 0.0, the 73 sample values equal the source I5 text exactly. The RMS block for the same row holds clearly different values (25-38).
- **Value check:** I decoded 10 samples across the three years. Equatorial maxima are about 128 TECU at the 2014 solar maximum and about 40 TECU at the 2019 minimum, which matches the physics. Distinct values per sample run from 366 to 1,177 and the most common value covers at most 1.2%.
- **Duplicates and degeneracy:** all 1,095 sample sha256 values are unique. The smallest day-to-day difference is 6.25 counts and the smallest difference between consecutive maps within a day is 10.9. No map has standard deviation below 5.
- **Header audit:** I audited all 1,095 headers. Apart from the DCB list and the `# OF SATELLITES` record (absent in 2023), every content line is identical across years.
- **sources.tsv:** 1,095 rows, unique pinned SHA-256 values, sizes summing to 133,028,339, and URLs consistent with year and file name.
- **Rights:** I read the IGS terms PDF and the JPL README myself. Both hashes match the pins. I tried to reach other IGS data centres (BKG, IGN) to compare the JPL copy against an IGS data-centre copy, but they were not reachable anonymously. The rights finding therefore rests on the README statement and the IGS clock precedent.
- **Credentials and personal data:** the scripts contain no credentials, and no personal data is emitted.
- **Novelty:** `novelty.py` found no URL match. The term, type, instrument and archive queries found no TEC or IONEX family, locally or in the registry or ledger. A direct grep of downstream `numeric_datasets`, `transformer/source_data` and `dataset_registry.csv` also found none. I relabelled the card's `new_modality` as `new_quantity`.
