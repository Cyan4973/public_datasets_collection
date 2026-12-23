# Mars 2020 MEDA ATS1 thermocouple raw counts uint16 development

## Outcome

Accepted `nasa_pds_m2020_meda_ats_thermocouple_raw_counts_u16`. The family contains raw Level-0 ADC counts from the thermocouple of MEDA Air Temperature Sensor unit 1 on NASA's Perseverance rover. ATS1 is mounted on the Remote Sensing Mast at the 50° azimuth and logged at ~1 Hz. Each sol's ESD_ATS raw EDR table is one sample.

The family is distinct from the accepted `nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32`, which comes from the same PDS bundle. That recipe reads a different product file (ESD_PS), a different sensor (Vaisala Barocap oscillator counts), a different physical quantity (pressure) and a different width. This recipe keeps the near-surface air-temperature thermocouple channel. That channel has strong day/night heteroscedasticity: night delta stdev is about 60–85 counts and convective daytime delta stdev about 400–560 counts, on a high offset of about 31k–52k.

## Source and rights

- Source: NASA PDS Atmospheres Node, bundle `urn:nasa:pds:mars2020_meda`, collection `data_raw_env`, at https://atmos.nmsu.edu/PDS/data/PDS4/Mars2020/mars2020_meda/data_raw_env/
- Files: 310 `WE__<sol>___________ESD_ATS_________________J<nn>.CSV` products (289 at v1.0, 19 at v2.0, 2 at v3.0), 1,681,432,520 bytes. `files.tsv` pins the folder, file name, sol, label byte size, label MD5, label record count and version of each.
- Selection: fixed from the PDS4 labels before any values were read. The rule requires the standard 13-field schema, a 126-byte header, the exact ATS_ATS1 declaration, a label sol equal to the folder sol, and at least 1,000 records. 1,859 sols qualify; sorted by sol, every 6th one is kept, covering sols 1–1975 from all 17 range folders.
- License: CC0-1.0. The NASA science data license page (science.data.nasa.gov/about/license) says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero." The ESD_ATS labels carry no restrictive notice.
- Citation: the PDS MEDA bundle and Rodriguez-Manfredi et al. (2021), Space Sci Rev 217:48.

## Shape and conversion

- Each natural record is one sol's ESD_ATS PDS4 Table_Delimited CSV. The sample is the `ATS_ATS1` column (field 4, ASCII_Integer, max length 5).
- Values are parsed with `int()` and written as little-endian uint16 in stored SCLK row order.
- Nothing is scaled, clipped, reordered or filled. Session gaps are left as they are.
- Empty ATS1 fields are dropped and counted.
- A sol is skipped whole if it has an integer outside 0..65535, fails the 1 Hz cadence rule (more than 1% of intra-session steps off 1.0 ± 0.1 s), has fewer than 1,000 values, or has one value covering at least 80% of the sample.
- The 2 Hz early-mission sols 18–150 (22 files) fail the cadence rule (100% off-cadence) and are excluded rather than mixed in.
- Excluded columns:
  - ATS2 and ATS3, the other two RSM units, statistically identical siblings
  - ATS4 and ATS5, the deck units
  - the five PRT reference-junction columns, a smooth and different regime
  - the SCLK, LMST and LTST timestamps

## Accepted output

- Files downloaded and MD5-validated: 310
- Sols skipped (`cadence_not_1hz`): 22 (sols 18–150)
- Primary samples: 288 in one series, `meda_ats1_rsm50_thermocouple_counts_u16`
- Primary values: 13,827,091
- Primary bytes: 27,654,182
- Sample size: minimum 1,795 values (sol 1), median 48,520, maximum 88,774
- Stored value range: 26,427–54,173. Distinct values per sample: 1,400 to about 10.8k, median 10,832.
- Empty ATS1 fields dropped: 1,468, in 4 files. There were 0 non-integer fields, 0 out-of-range values and 0 non-monotonic SCLK steps.
- Aggregate SHA-256 of all samples concatenated in index order: `ac02ece41f283cf20bfd6d7ca2715cbea42af76ac7058584ce20ef1e100316a7`
- Strict v2 verdict: OK. Best depth-3 ratio 1.661 (`zl.delta_int`), production gap −0.8%, mode share 0.003. The nearest family is `tr_ood:nclt_velodyne_sync_xyz_u16` at fdist 0.347 (d_bf 0.012, c_top3 0.031), which is not a clone.

## Judge checks

- **Mechanics:** `gate.py` passed with no warnings: 288 samples, 13,827,091 values, 27,654,182 bytes, median 48,519.5, width 16.
- **Reproducibility:** I ran `verify.sh` myself and it passed, with a byte-for-byte rebuild through an independent csv/Decimal/array('H') path. build.sh and verify.sh make no network calls.
- **Bytes:**
  - My own parse of the raw CSVs for sols 407 and 1608 equals the stored samples exactly.
  - I decoded 21 samples across the mission. Per-sample ranges are about 31k–52k, so the upper byte is used. Median |Δ| is 29–122 counts and zlib ratio 1.15–1.30.
  - Large jumps are 1 s daytime convective excursions or session boundaries. There are no 0 or 65535 sentinels.
  - SHA-256 hashes are unique and there are no duplicate prefixes. The five sols 1202–1227 share an 8,520-row schedule but differ in content.
- **Rights:** I fetched the NASA license page and confirmed the CC0 clause. I grepped the sol-300 label and found no license, copyright or restriction text. The scripts contain no credentials.
- **Novelty:** `novelty.py --url` crashes on an unrelated corpus URL, so I grepped manifests for the host instead. The only same-bundle recipe is the 32-bit PS one, with a different file and sensor. `--terms` and `--type/--instrument` find no ATS or Mars air-temperature family locally or downstream. Air temperature does exist at other widths, and other temperature-sensor families exist at 16 bits, so this is labeled `new_content_same_modality`.
- **Homogeneity:** one channel, one unit, one 1 Hz cadence. The worst off-cadence fraction among kept sols is 4.3e-5.
- **Volume:** 288 samples. Kept signal is about 1.6% of the download, because the source has no column projection; this matches the accepted MEDA PS precedent. About 250 MB of 2 Hz files are fetched but skipped; this is documented.
