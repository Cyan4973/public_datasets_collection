# ICECAPS CAPABL 2014 high-channel background-subtracted counts (HBSR) float64 development

## Outcome

Accepted `arcticdata_icecaps_capabl_2014_high_channel_background_subtracted_counts_f64`. It collects the complete `HBSR` variable of every 2014 c1 daily file of the CU Boulder CAPABL 532 nm polarization lidar at Summit Station, Greenland (ICECAPS).

`HBSR` is the high-channel integrated photon count of each range bin minus that profile's mean background. The publisher stores it as netCDF `NC_DOUBLE`. Every profile is integers plus one fraction k/75 shared by all 1024 bins. This is the first CAPABL, ICECAPS or Summit lidar material in the corpus. The only other 64-bit atmospheric-lidar family is the Cloudnet Cabauw WLS200S relative beta, which is a different instrument and quantity.

## Source and rights

- Source: NSF Arctic Data Center package doi:10.18739/A2QB9V62J, "Cloud and Aerosol Polarization and Backscatter LiDAR measurements taken at Summit Station, Greenland, 2014". It is the latest version and obsoletes doi:10.18739/A2HD7NT07.
- License: CC BY 4.0, from the EML `intellectualRights`: "This work is licensed under the Creative Commons Attribution 4.0 International License."
  - The EML is pinned at 94,276 bytes, SHA-256 `c343dece4641603d586fa17441dc9b1f59f96c36f18357bc07c0cdbbb7eb40c9`.
  - `download.sh` re-checks the license sentence and the title.
  - The EML lists exactly the 63 `.cdf` entities.
- Access: anonymous DataONE object API. The Solr listing is validated against the pinned object ids, sizes and SHA-1s in `files.tsv`, and no file may be obsoleted.
  - Each file gets two exact HTTP range GETs: a 16 KiB header prefix and the HBSR span.
  - Each GET must return HTTP 206 with a matching Content-Range.
  - Resume is manual and stall-based.

## Shape and conversion

- Natural record: one c1 daily file (`smtcapablX1.c1.2014MMDD.HHMMSS.cdf`, about 24 h of about 83 s profiles). A sample is its full `HBSR[Time, Alt=1024]` array in stored C order (time-major).
- Header: CDF-2 (64-bit offset), parsed per file by a stdlib parser that runs its self-test at every run. The header must give:
  - nc_type 6 and dims (Time, Alt=1024), fixed, with vsize = Time×1024×8;
  - Unit 'Counts' and Long_Name 'High Relative Backscatter';
  - placeholder 'NaN';
  - a variable layout ending exactly at the pinned object size.

  Offsets are read from each header, never hard-coded.
- Conversion: the big-endian IEEE-754 binary64 values are byte-swapped to little-endian, bit-exact. Nothing is dropped, rounded or replaced.
- Excluded:
  - the sibling variables BS (calibrated backscatter, 1/(m sr)), HD, HsigDiat, Hd, HsigD, Hdelta and HsigDelta;
  - the float32 CAPABL eras (2010-2013 Alt=1536, 2015 Alt=1166, 2016-2021 Alt=666).
- Missing/anomalous values are kept in place and counted per sample:
  - `fill_count`: values below -1e9;
  - `outlier_count`: non-fill values with |v| > 1e6.

  Infinities, more than 50% NaN+fill, values outside -1e9..2.2e9, more than 1% outliers per sample, constant or low-distinct samples, and all-integral samples are fatal.

## Accepted output

- Primary series: `capabl_2014_high_channel_hbsr_counts_f64` (float64, little-endian, ieee754, native_numeric)
- Samples: 63 (2014-06-03 to 2014-08-04, one per daily file; Time 1007 to 1036)
- Primary values: 66,762,752
- Primary bytes: 534,102,016
- Values per sample: min 1,031,168, median 1,059,840, max 1,060,864
- Distinct non-missing values per sample: min 35,881, median 53,267, max 87,705
- Non-anomalous range: about -3,041 to 3,918 counts
- NaN: 0
- Values below -1e9: 20,322 (max 1,648 in one sample, 988 in one profile)
- Non-fill values with |v| > 1e6: 2,151 in 4 samples
- Profiles with a single k/75 fraction: 65,198 / 65,198
- All 75 values of k occur
- Float32-exact values: 787,715 (1.18%), all from the 846 profiles with k=0
- Max mode share: 0.11%
- Ranged download: 535,134,208 bytes (63 × 16,384 header bytes plus 534,102,016 span bytes), out of 4.27 GB of whole objects
- Aggregate SHA-256 of the samples concatenated in index order: `98bc4f2eafdad60843e07821c6eacda38b7202eb8f6991f3bf8cfd97d2a7a52f`
- Strict v2: STRONG.
  - best_bf 7.139 (`zl.range_pack`), production gap -33.18%.
  - Nearest family `materialscloud_2d_soc_wannier90_hr_hopping_real_f64`: fdist 0.138, d_bf 5.5%, c_top3 21.4%, gap-incompatible, so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: `verify_ok samples=63 values=66762752 bytes=534102016 nan=0 fill=20322 outliers=2151 float32_exact=787715 single_fraction_profiles=65198/65198`.
- Reproducibility: build and verify only read `.data/` and `files.tsv`. The latest `download.sh` run started at 10:28:46, after the last edits to `capabl.py`, `download.sh` and `files.tsv`. Only README and manifest wording changed afterwards, and the driver rebuilt and re-verified after those edits.
- Header: the judge parsed the 20140703 header with an independent struct script. It gives HBSR begin 8,490,260 and vsize 8,478,720, matching `files.tsv`. It also confirms that BS is "Calibrated Backscatter" (1/(m sr)), a different quantity that was correctly left out.
- Bytes, decoded with `struct`:
  - Range profiles decay from about 2,300 counts in bin 0 to about 0 by bin 1000, with symmetric noise in the far bins. Cloud and aerosol peaks appear in the p95 values.
  - The per-profile k/75 fraction was confirmed independently.
  - Every float32-exact value lies in a k=0 profile, so the native double carries real fractional information and is not a widening.
  - The 63 sample digests are unique.
- Rights: the judge read the pinned local EML (SHA-256 matches). The CC BY 4.0 grant is at package level, and the 63 entities are the 63 `.cdf` files. No credentials in any script; no personal data is emitted.
- Novelty: `novelty.py --url` crashes on an existing recipe URL ("Invalid IPv6 URL"). The judge re-ran it through a wrapper that skips unparsable recipe URLs:
  - URL matches are only other arcticdata.io packages.
  - CAPABL, ICECAPS, HBSR, 'Summit Station' and smtcapabl match nothing outside this candidate.
  - `--type atmospheric_lidar_backscatter` lists 5 Cloudnet families. Only one is 64-bit (Cabauw WLS200S relative beta). Same instrument line: 0; same archive collection: 0.

## Documentation correction

None of the items below changes an emitted byte or the enforced policy.

- The manifest `missing_value_policy` and the README call the values below -1e9 an "int32-fill-minus-background sentinel ... about -2147483647.43". On the bytes, they are not a constant sentinel:
  - In 39 profiles, a leading run of 32 to 949 bins is offset by about -2^31. These values range from -2,147,483,766 to -2,147,480,304 and keep the profile's shape.
  - In 4 profiles, the background itself is corrupt, so the whole profile is shifted and partly wraps through int32: 20140605 row 627, 20140623 row 571, 20140625 row 408 and 20140627 row 460.
  - In total, 43 of 65,198 profiles are affected (22,473 values, 0.034%). They are publisher values that still sit on their profile's k/75 lattice.
- The README says "at most 988 [fill values] per sample". 988 is the maximum per profile (20140625 row 408). The per-sample maximum is 1,648 (20140616).
- The manifest `representation_notes` quotes the scout's probe figure "0 of 8,192-16,384 probed values were float32-exact". The realized figure, which verify enforces at the 5% cap, is 1.18%.
