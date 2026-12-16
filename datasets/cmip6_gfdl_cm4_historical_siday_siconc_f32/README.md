# CMIP6 GFDL-CM4 historical daily sea-ice area fraction (SIday siconc, 1990-2014), float32

This recipe collects all 9125 daily-mean global sea-ice area fraction fields (`siconc`, %) from
the NOAA-GFDL GFDL-CM4 coupled climate model's CMIP6 *historical* run. They cover ensemble member
`r1i1p1f1`, grid `gr2`, dataset version `v20180701`, from 1990-01-01 to 2014-12-31 in the noleap
calendar. Each model day becomes one raw little-endian float32 sample of 90 x 144 = 12,960 values
in (lat, lon) row-major order. The values are exactly the stored model output, and the cells with
no ocean (fill 1e20) are kept in place.

## Source

- Bucket: `s3://esgf-world` (anonymous; AWS Registry of Open Data entry `cmip6`), the ESGF NetCDF
  mirror of CMIP6.
- Prefix: `CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/gr2/v20180701/`. It
  holds 9 twenty-year files (1850-2014) and has only this one grid and version.
- Pinned objects. The S3 ETags are multipart ETags (8 MiB parts), not MD5s; `download.sh`
  recomputes them locally.

  | file | bytes | ETag | tracking_id | days |
  |---|---|---|---|---|
  | `..._gr2_19900101-20091231.nc` | 83,402,421 | `2fb0a19b35403696d9d01f600b45d09f-10` | `hdl:21.14100/78c6bafc-14e8-4bc8-ac89-4903cbffa0b8` | 7300 |
  | `..._gr2_20100101-20141231.nc` | 20,718,067 | `9322f1c139384211527787515f2be37c-3` | `hdl:21.14100/832589f9-2177-4058-a23d-99faa005a95c` | 1825 |

  The SHA-256 of each file was recorded from the first verified download (2026-12-15) and is now
  required by `download.sh`: 1990-2009 `c7a71d2b1cb6db13fe36fe7791d0a9de9cec20ce0a9e4508ed99c163dca3cb78`,
  2010-2014 `5d5249f8d1dbe2f5c1f815da95d2ad57293af17eb0beb0e90daebdfb04f3d8c5`.
- Both files were written 2019-02-23 by GFDL's fremetar (GFDL analog of CMOR). The grid attribute
  reads "seaIce data regridded from tripolar - nominal 0.25 deg latitude/longitude to 90,144;
  interpolation method: conserve_order1".
- The other seven files (1850-1989) are excluded on purpose. 25 contiguous recent years make a
  coherent, bounded scope: 473 MB of output. Adding the 1970-1989 file would bring it to 851 MB,
  and all nine files would exceed the 1 GB cap. No other members, grids, versions or models are
  mixed in.

## License

GFDL-CM4 CMIP6 output is **CC BY 4.0**. The WCRP CMIP6 controlled vocabulary
`CMIP6_source_id.json` (<https://github.com/WCRP-CMIP/CMIP6_CVs>) records the following for
source_id GFDL-CM4:

```
"license_info": {"id": "CC BY 4.0",
  "license": "Creative Commons Attribution 4.0 International (CC BY 4.0; https://creativecommons.org/licenses/by/4.0/)",
  "history": "2018-03-01: initially published under CC BY-SA 4.0; 2022-06-08: relaxed to CC BY 4.0", ...}
```

The rendered table (<https://wcrp-cmip.github.io/CMIP6_CVs/docs/CMIP6_source_id_licenses.html>),
the PCMDI CMIP6 Terms of Use (relaxed to CC BY 4.0 in October 2022) and the DataCite record of
DOI 10.22033/ESGF/CMIP6.8594 also say CC BY 4.0. The files predate the relaxation, so their global
`license` attribute still says "Creative Commons Attribution-ShareAlike 4.0 International
License". If you honor that notice conservatively, it adds share-alike. On every run,
`download.sh` saves the JSON, the table, the Terms of Use and the AWS registry entry under
`downloads/<id>/docs/` and checks the GFDL-CM4 entry.

Citation: Guo, Huan et al. (2018). NOAA-GFDL GFDL-CM4 model output historical. Version 20180701.
Earth System Grid Federation. https://doi.org/10.22033/ESGF/CMIP6.8594

## Decode

The scripts are pure standard-library Python. `scripts/h5lite.py` is copied from the accepted
`cmip6_cesm2_historical_daily_precip_f32` recipe. The HDF5 layout was read from the GFDL files
themselves through range requests, not assumed from CESM2:

- superblock **version 2** (checksummed, no extension). CESM2 uses version 0.
- version-2 object headers, dense link/attribute storage (fractal heap + v2 B-trees)
- `siconc`: little-endian IEEE float32, dataspace (n, 90, 144), chunk (1, 90, 144), filter
  pipeline shuffle(4) then deflate (level 2), indexed by a **version-1 B-tree**. There is no fixed
  or extensible array index.
- fill value message version 3, holding float32 1e20 (`ec 78 ad 60`)
- time: float64, days since 1850-01-01, noleap, mid-day stamps (`51100.5` = 1990-01-01 12:00),
  `time_bnds = time -/+ 0.5`. Each time step is chunked separately.

Each chunk inflates to exactly 51,840 bytes. Build unshuffles it and writes the bytes unchanged.
The reader rejects anything outside this layout (other superblock versions, chunk index types,
filters, filter masks).

## Missing values and edge cases

- **Fill**: `_FillValue = missing_value = 1e20` (float32, bits `0x60AD78EC`) marks the 3605 cells
  (27.8%) that have no ocean at all on the native grid. Probed days show the same count on each
  day. Build and verify require an identical fill mask on every day, classify fill by the exact
  bit pattern, and keep it in place.
- **Zeros**: ice-free ocean is exactly 0.0. On probed days that was about 6,800-7,000 cells
  (52-54%). Zeros can never reach 80% of a day, because 27.8% of cells are fill. The highest
  per-day zero, fill and 100.0 shares are recorded in `build_summary.json` and below.
- **100.0**: full ice cover appears only a few times per day (0-17 cells, at most 0.13%, on six
  probed days). It is counted per sample.
- Any NaN or Inf, any other value outside 0..100, or a degenerate day (fewer than 500 distinct
  non-fill values or fewer than 500 ice cells) is fatal in both build and verify. Probed days had
  about 2,400-2,600 distinct values.

## Output

- `samples/cmip6_gfdl_cm4_historical_siday_siconc_f32/siconc_day_f32/siconc_SIday_<YYYYMMDD>.bin`:
  9125 files of 51,840 bytes each (473,040,000 bytes in total).
- `index/cmip6_gfdl_cm4_historical_siday_siconc_f32/samples.jsonl`: the standard fields plus
  `float_format`, `shape`, `axes`, `record_index`, `source_file`, `source_time_index`,
  `time_days_since_1850_01_01_noleap`, `time_bnds`, `date_label`, `fill_bits`, `min`/`max` (from
  the stored float32, fill excluded), `fill_values`, `zero_values`, `negative_zero_values`,
  `hundred_values`, `ice_values`, `distinct_values` and `sha256`.
- `filtered/cmip6_gfdl_cm4_historical_siday_siconc_f32/build_summary.json`: totals, the fill mask
  digest, the fill, zero and 100 shares (overall and the maximum per day), and the embedded
  license attributes.

## Realized output

Built 2026-12-15 (build about 56 s, verify about 24 s; `gate.py` PASS).

- 9125 samples (19900101..20141231, noleap), each 12,960 float32 values / 51,840 bytes;
  118,260,000 values and 473,040,000 bytes in total. One primary series, `siconc_day_f32`.
- Fill: exactly 3605 cells (27.82%) on every day, always the same positions (fill mask sha256
  `2849568f...`). No day reaches the 80% single-value threshold for fill.
- Exact zeros: 6502-7305 cells per day (median 6955), 53.5% of all values; highest per-day share
  56.4%. No day reaches 80%. Fill plus zero together are about 81% of all values, so only about
  19% of cells (2050-2853 per day, median 2400) carry nonzero ice.
- Exact 100.0: 0.078% of all values; present on 7284 of 9125 days, median 4 cells per day, at most
  196 cells (1.51%) on 1998-01-12. Not notable.
- Distinct non-fill values per day: 1850-2840 (median 2394). No negatives, no -0.0, no NaN/Inf.
  Non-fill min 0.0 and max 100.0 overall (1841 days have max below 100).
- Download SHA-256 values are pinned (see Source).

## Verify

`verify.sh` reruns the synthetic self-test. That test builds two small superblock-v2 files with
the GFDL layout and checks 33 rejection cases. Verify then does the following:

- It resolves `siconc` through the creation-order link index instead of the name index.
- It re-decodes every chunk and byte-compares it with the sample.
- On spot days (every 365th day and the last day of each file), it decodes again with an
  independent per-element unshuffle.
- It recomputes the statistics from bit patterns and sorted values instead of the build's
  set-based path, and re-derives the fill mask independently.
- It checks that the time axis is contiguous across the two files.
- It rejects orphan or missing files and duplicate fields, and checks the build summary and the
  manifest's `sample_count` and `total_size_bytes`.

## Notes

- Nearest local families:
  - `noaa_cdr_seaice_conc_nh_daily_u8`: observed passive-microwave sea-ice concentration,
    Northern Hemisphere only, 8-bit codes on a polar stereographic grid.
  - `cmip6_cesm2_historical_daily_precip_f32`: same bucket, a different model, realm and variable.
    It is a dense, heavy-tailed precipitation flux with no mask.

  This recipe is model sea ice in float32. It is a masked, sparse regime: about 52% exact zeros,
  28% one constant fill pattern, and about 20% continuous values in (0, 100].
- The material is GFDL's conservatively regridded gr2 product, not the native 1440x1080 tripolar
  field. The native-grid daily siconc (`gn`) is not on this mirror's prefix. The gr2 file is the
  published CMIP6 data object.
- Each sample is one model day. Days are not concatenated.
