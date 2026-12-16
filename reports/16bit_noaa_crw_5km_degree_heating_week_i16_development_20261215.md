# NOAA Coral Reef Watch 5 km Degree Heating Week int16 development

## Outcome

Accepted `noaa_crw_5km_degree_heating_week_i16`: the native int16 Degree Heating Week (DHW) grids of the NOAA Coral Reef Watch (CRW) Daily Global 5 km Satellite Coral Bleaching Heat Stress product suite v3.1.

DHW is the trailing 12-week accumulation of CoralTemp SST HotSpots that are at least 1 degC above each pixel's maximum monthly mean. It is a sparse, non-negative, zero-heavy accumulated index with smooth positive patches. The corpus has no comparable quantity. The nearest local families are `noaa_cdr_oisst_v21_sst_i16`, a dense SST field, and `nsidc_snodas_masked_swe_i16`, a masked snow-water-equivalent grid. Strict v2 measures this family as novel (OK), and the production model is below parity on it (gap_pct -4.81).

## Source and rights

- Source: NOAA NESDIS STAR CRW operational archive, `https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/{YYYY}/ct5km_dhw_v3.1_{YYYYMMDD}.nc`
- Files: 18 daily files (YYYY0401 and YYYY1001, YYYY = 2016..2024), 94,327,957 bytes in total, plus 18 `.md5` sidecars.
- Pinning: `scripts/files.tsv` pins the date, Content-Length and MD5 of every file. Its SHA-256, `d27b64eb...b008`, is pinned in `scripts/crw_dhw.py`. Every file must also agree with its official `.md5` sidecar. `discover.sh` reproduces the table from HEAD requests and the sidecars.
- License: the global `license` attribute in each file reads "The data produced by Coral Reef Watch are available for use without restriction ... credit and courtesy should be given to NOAA Coral Reef Watch." The CRW citation page states: "All content on this website is considered to be in the public domain and may be distributed freely." The producer is NOAA/NESDIS/STAR, a U.S. federal agency. Credit NOAA Coral Reef Watch and cite Skirving et al. 2020 (Remote Sensing 12, 3856).

## Shape and conversion

Each natural record is one daily global file. The recipe decodes its `degree_heating_week` variable with the pure-stdlib HDF5 reader copied unchanged from `itslive_landsat8_greenland_velocity_pair_vxvy_i16`.

The variable's layout:
- superblock v0;
- v1 object headers;
- a symbol-table root group;
- a v1 B-tree chunk index;
- shuffle(2)+deflate chunks of 1x900x1800, all 16 stored;
- dataspace (1,3600,7200), int16 LE.

Each sample is the full stored grid in row-major order: row 0 is 89.975 N, column 0 is 179.975 W.
- Stored integers are written unchanged in 0.01 degC-weeks; `scale_factor` 0.01 is not applied.
- Values above the attribute `valid_max` 10000 are kept unclipped.
- `_FillValue` -32768 stays in place for land, sea-ice and missing cells. Because the ice and missing classes change daily, no static compaction mask exists.

Every file must carry these attributes, or the scripts reject it:
- `product_version` 3.1, the product `id`, `naming_authority` and `time_coverage_start`, and the license prefix;
- `units` degree_Celsius_weeks, `scale_factor` 0.01, `_FillValue` -32768, `valid_min`/`valid_max` 0/10000, and no `add_offset`.

Fatal policy, in both build and verify:
- fill fraction between 0.40 and 0.60;
- no negative non-fill values;
- water zero fraction at most 0.90;
- most common value below 80% of a sample;
- at least 500 distinct values and at least 100,000 non-zero water cells;
- no duplicate samples.

## Accepted output

- Series: `crw_dhw_5km_daily_i16` (primary, native_numeric, int16 LE)
- Primary samples: 18
- Values per sample: 25,920,000 (51,840,000 bytes)
- Primary values: 466,560,000
- Primary bytes: 933,120,000
- Fill fraction: 0.4670-0.4958 per sample, 0.482705 in aggregate. The fill is the most common value in every sample, at most 0.495796 of a sample.
- Water zero fraction: 0.543086-0.760390 per sample, 0.666566 in aggregate.
- Value range: 0..20,620. The April maxima are 5,664-6,487 and the October maxima 12,421-20,620.
- 11,547 cells above `valid_max` 10000, all on October dates, mostly at 50-70 N.
- Distinct values per sample: 3,834-11,422.

## Judge checks

- I ran `gate.py`: PASS with no warnings, and totals that match the manifest.
- I ran `verify.sh` myself: exit 0 in 76 s, all 18 samples byte-identical to the independent decode. The fill cells equal each file's `mask` != 0 cells. The mask counts are land 8.67-8.70 M, ice 3.68-4.03 M and missing 23-34 k cells.
- `cmp` confirms `h5lite.py` and `itslive_h5.py` are byte-identical to the accepted ITS_LIVE recipe. `build.sh` reads only local files, and no script contains credentials.
- Bytes (struct/array): the first cells are `0x0080`, which is LE -32768. The smallest positive value in every inspected sample is 14, exactly one day of a 1 degC HotSpot divided by 7 in 0.01 degC-week units. That confirms both the unit and that the stored codes are unscaled. Sample 20160401 has non-zero quantiles p50 368 and p99.9 3,069. The values above 10000 sit at 50-70 N plus a few Gulf of California coastal cells, consistent with CRW's high-latitude climatology behaviour. They are real source values.
- Near-duplication: in cross-year same-season pairs (2022 vs 2023, April and October), equal non-zero cells make up only 0.04-0.07% of common water cells. The fill pattern differs by 150k-540k cells between dates.
- Rights: I decoded the in-file `license` attribute myself and fetched the CRW citation page. Both support unrestricted or public-domain use with attribution.
- Novelty: `novelty.py --url/--terms` matched only this candidate and its ledger row. `--type/--instrument/--archive` returned 0/0/0. Strict v2 measures OK: nearest family `tr_ood:snodas_swe_mm_i16` at fdist 0.2164, d_bf 0.26, not a clone.
- Noted but not blocking:
  - 18 samples is just under the soft ~20 guidance. The count is bound by the 1 GB cap for full 51.84 MB grids, and compacting or tiling would break the natural record.
  - About 48% of each grid is the native fill sentinel, which is justified by the source and well under the 80% warning.
  - The builder summary's phrase "April maximum about 0.6 K" is wrong (the April maxima are about 57-65 degC-weeks), but the manifest and README do not repeat it.
