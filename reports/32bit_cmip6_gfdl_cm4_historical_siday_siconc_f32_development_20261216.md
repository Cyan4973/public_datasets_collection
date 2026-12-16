# CMIP6 GFDL-CM4 historical daily sea-ice area fraction float32 development

## Outcome

Accepted `cmip6_gfdl_cm4_historical_siday_siconc_f32`. It holds all 9,125 daily-mean global sea-ice area fraction fields (`siconc`, %) from the CMIP6 NOAA-GFDL GFDL-CM4 *historical* run:
- ensemble member `r1i1p1f1`;
- grid `gr2` (90 x 144, 2 x 2.5 degrees);
- dataset version `v20180701`;
- 1990-01-01 to 2014-12-31 in the noleap calendar.

This is the corpus's first simulated sea-ice field and its first sea-ice material at 32 bits. The only other sea-ice concentration family, `noaa_cdr_seaice_conc_nh_daily_u8`, is observed passive-microwave data in 8-bit codes on a polar stereographic grid. The material is a sparse masked regime:
- 27.8% is a fixed land-fill pattern;
- 53.5% is exact zeros over ice-free ocean;
- 18.7% is continuous values in (0, 100].

Strict v2 measured the breadth as **STRONG**. The nearest family is `local:ourworldindata_energy_mix:owid_energy_mix_nuclear_f32` at fdist 0.4599 (d_bf 0.74), and the Transformer gap is -12.0%. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- Source: anonymous `s3://esgf-world` (AWS Registry of Open Data entry `cmip6`), the ESGF NetCDF mirror of CMIP6.
- Prefix: `CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/gr2/v20180701/`. It holds one grid and one version, in 9 files from 1850 to 2014.

| file | bytes | S3 multipart ETag | SHA-256 | tracking_id | days |
|---|---|---|---|---|---|
| `..._gr2_19900101-20091231.nc` | 83,402,421 | `2fb0a19b35403696d9d01f600b45d09f-10` | `c7a71d2b…a3cb78` | `hdl:21.14100/78c6bafc-14e8-4bc8-ac89-4903cbffa0b8` | 7,300 |
| `..._gr2_20100101-20141231.nc` | 20,718,067 | `9322f1c139384211527787515f2be37c-3` | `5d5249f8…f3d8c5` | `hdl:21.14100/832589f9-2177-4058-a23d-99faa005a95c` | 1,825 |

- License: CC BY 4.0.
  - The WCRP `CMIP6_source_id.json` (CV 6.2.60.0) gives GFDL-CM4 license_info `CC BY 4.0`, with history "2018-03-01: initially published under CC BY-SA 4.0; 2022-06-08: relaxed to CC BY 4.0". The rendered license table agrees.
  - The PCMDI CMIP6 Terms of Use 6-2 state that the license page "supercedes the information stated in the 'license' global attribute found in the netCDF file headers".
  - The files (written 2019-02-23) still embed the old CC BY-SA 4.0 notice. It is recorded word for word in `build_summary.json` and disclosed in the manifest. This is the same situation as the accepted `cmip6_cesm2_historical_daily_precip_f32`.
- `download.sh` saves and checks the JSON, the table, the Terms of Use and the AWS registry YAML on every run.
- Citation: Guo, Huan et al. (2018). NOAA-GFDL GFDL-CM4 model output historical. Version 20180701. Earth System Grid Federation. doi:10.22033/ESGF/CMIP6.8594

## Shape and conversion

Each natural record is one model day: a 90 x 144 (lat x lon) field of 12,960 float32 values, stored as one HDF5 chunk (1, 90, 144). The files use:
- superblock v2 and version-2 object headers, with dense link and attribute storage;
- little-endian IEEE float32;
- the shuffle(4) then deflate filter pipeline, indexed by a v1 B-tree;
- fill value message v3, holding float32 1e20 (`ec 78 ad 60`).

The pure-stdlib `scripts/h5lite.py` is copied from the accepted CESM2 recipe; its logic is unchanged and only the docstring differs. It verifies lookup3 checksums on metadata blocks. Each chunk inflates to exactly 51,840 bytes, is unshuffled, and is written unchanged, with fill cells in place. There is no scaling, masking, regridding or concatenation.

Build and verify both check:
- the global attributes, including tracking_id, the grid note and the license notice;
- the datatype, chunking, filters and fill message;
- units `%`, standard_name `sea_ice_area_fraction` and cell_methods;
- the noleap mid-day time axis, contiguous across the two files;
- the lat/lon centres;
- a complete chunk index;
- the same fill mask on every day.

The same checks also reject NaN, Inf, values outside 0–100, degenerate days and duplicate fields. Verify resolves links through the creation-order index rather than the name index and recomputes the statistics from bit patterns.

The 1850–1989 files are excluded because all nine would exceed the 1 GB output cap. The 25 most recent contiguous years make a coherent bounded scope.

## Accepted output

- Primary series: `siconc_day_f32` (`role = "primary"`, `native_numeric`, float32 ieee754 LE)
- Samples: 9,125 (19900101..20141231, noleap; one per model day)
- Values: 118,260,000. Bytes: 473,040,000 (51,840 per sample)
- Download: 104,120,488 bytes (two pinned files) plus about 410 KB of license documents
- Fill (1e20, bits 0x60AD78EC): 3,605 cells per day, the same positions every day (mask sha256 `2849568f…`), 27.816% of values
- Exact zeros: 53.517% of values; maximum per day 56.37%
- Exact 100.0: 0.0777% of values; maximum per day 1.512% (1998-01-12)
- Cells with ice (> 0): 18.666% of values
- Non-fill range 0.0 to 100.0; no negatives, -0.0, NaN or Inf
- Distinct non-fill values per day: 1,850–2,840
- Unique sample SHA-256 digests: 9,125

## Judge checks

- `gate.py staging/cmip6_gfdl_cm4_historical_siday_siconc_f32`: PASS, no warnings.
- I ran `verify.sh` myself: exit 0. The self-test with 33 rejection cases passed. All 9,125 samples byte-matched a fresh decode through the creation-order index, the independent unshuffle spot checks passed, and the summary and manifest totals matched.
- Independent decode without the recipe's HDF5 reader:
  - I scanned the raw 2010–2014 file for zlib streams and found exactly 1,825 that inflate to 51,840 bytes.
  - After a manual 4-byte unshuffle, their SHA-256 hashes equal the 1,825 index hashes, as a set and in file order.
- Byte inspection with stdlib `struct`:
  - Row 0 (89°S) is all fill over Antarctica and row 89 (89°N) is all ice at a mean of 99.2%, so the (lat, lon) orientation is correct.
  - Across about 55k sampled ice values, all 256 low mantissa bytes occur (none above 0.65%). Exponents span 2^-99 to 2^6, which 16 bits cannot hold, so float32 is the honest width.
  - Consecutive days share 0–14 bit-identical ice cells and differ by up to 20–37 percentage points, so there are no near-duplicates.
  - The area-weighted annual cycle is physical. NH ice is lowest in late August to September (about 5–8 M km²; series minimum 4.0 M km² on 2011-09-13) and highest in February-March. SH ice peaks in September (about 20 M km²). NH summer ice declines from 1990 to 2010.
- Rights: I read the saved `CMIP6_source_id.json` GFDL-CM4 entry, the license table row and the Terms of Use supersession sentence. No credentials appear in any script, and the build and verify Python imports only the standard library (no network or subprocess).
- `novelty.py`:
  - The URL and terms checks (siconc, sea ice, SIday, GFDL-CM4, sea_ice_area_fraction) found no 32-bit sea-ice material locally or downstream. The related families are the u8 observed CDR, a rejected ESA CCI thickness and the same-bucket CESM2 precipitation.
  - The type, instrument and archive keys each have 0 existing families.
  - It is labelled `new_content_same_modality` because sea-ice concentration already exists at 8 bits.
- Sparsity: about 81% of values are fill or zeros. This is the published regime (a land mask fixed in time plus ice-free ocean), not padding. The largest single-value share is 53.5% (zeros), below the 80% fill-warning threshold, and Strict v2 shows the production model is 12% worse on it, so it is useful training material.
