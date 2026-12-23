# CTSM 5.4 surface-dataset monthly LAI float64 development

## Outcome

Accepted `gdex_cesm_ctsm54_surfdata_monthly_lai_f64`. The recipe takes the per-PFT monthly leaf area index (`MONTHLY_LAI`) from the CTSM 5.4 land surface datasets in NSF NCAR GDEX d651077 "CESM Input Data". It emits one native float64 sample per distinct CESM model grid.

This is the first leaf-area-index family at any width. The nearest related accepted recipe is `mpc_modis_mod15a2h_fpar_u8`, which holds scaled 8-bit FPAR, a different quantity. No CESM inputdata or land-model parameter family exists locally or downstream.

## Source and rights

- Source: GDEX d651077 THREDDS fileServer, `cesmdata/inputdata/lnd/clm2/surfdata_esmf/ctsm5.4.0/surfdata_<grid>_hist_2000_<16|78>pfts_c251022.nc`.
- Each of the 13 files is pinned in `selection.tsv` by:
  - exact file size;
  - lsmpft, ncell and spatial dims;
  - MONTHLY_LAI begin offset and recsize;
  - mesh name;
  - payload sha256.
- Generator version `alpha-ctsm5.4.CMIP7.14.ctsm5.3.079`, raw LAI file `mksrf_pftlai_clm6_histLUH3_2005_c251012.nc` and raw vegetation file `mksrf_landuse_clm6_histLUH3_2000.c251012.nc` are checked fatally for every file.
- License: CC BY 4.0. The landing page states "Data License: This work is licensed under a Creative Commons Attribution 4.0 International License" for the whole collection, including "Land Input Data Files: 22.86 TB". Its JSON-LD carries `https://creativecommons.org/licenses/by/4.0/`. Citation: DOI 10.5065/S5ZA-4Z26.
- Access: anonymous, sequential HTTP Range GETs. Every response must be a 206 whose Content-Range matches the pinned file size. 745,312,292 bytes were fetched, 5.8% of the 12.8 GB of whole files.

## Shape and conversion

- **Natural record:** one surface-dataset file, i.e. one model grid. A sample is `MONTHLY_LAI[0:12, 1:16, :]`, shaped (12 months, 15 lsmpft, ncell) in stored cell order.
  - Slabs 1-14 are the natural PFTs; slab 15 is the generic C3 rainfed crop.
- **Dropped slabs:** slab 0 (bare ground) is verified identically +0.0, and slab 16 (irrigated C3 crop) is verified byte-identical to slab 15. Both checks are fatal in build and verify.
- **Decoding:** a pure-stdlib CDF-5 header parser plans the byte ranges and checks record-variable tiling, then big-endian NC_DOUBLE values are byte-swapped bit-exactly to little-endian.
- **Grids:**
  - global lat-lon 10x15, 4x5, 1.9x2.5 and 0.9x1.25;
  - regional 0.125-degree NLDAS2 and the 5x5 Amazon grid;
  - C96 cubed sphere;
  - MPAS 480 km and 120 km;
  - spectral-element ne3pg3, ne16pg3 and ne30pg3;
  - the ARCTIC ne30x4 regionally refined mesh.
- **Excluded files:** 16/78-pft twins, same-resolution pg2/np4 variants, 1x1 single-point sites (204 values) and grids over ~200 MB (kept out for the 1 GB cap).

## Accepted output

- Primary samples: 13
- Primary values: 82,075,860
- Primary bytes: 656,606,880
- Minimum sample: 4,500 values (5x5 Amazon)
- Median sample: 2,488,320 values
- Maximum sample: 21,131,640 values (ARCTIC ne30x4)
- Zero share: 0.000 to 0.717 per sample, 0.565 overall. Values lie in [0, 7.0] and are all finite.
- Strict v2: OK. The nearest family is `cdaweb_msl_rad_l2_let_neutral_histogram_f64` (fdist 0.193, d_bf 0.117, c_top3 0.129), and the production gap is -4.71%.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` myself (exit 0). It re-derives every sample through an independent struct path, compares bytes, re-checks the trim rule and checks the index stats and manifest totals.
- **Bytes** (stdlib `array`/`struct`, all 13 samples):
  - No -0.0 values, and the 7.0 cap occurs only 0-48 times per sample.
  - Land fraction and zero share agree: only 2-10% of land cells are zero, so the zeros are the structural no-land mask plus seasonal zeros in deciduous slabs.
  - Seasonal cycles are physically plausible: tropical evergreen LAI is about 4 all year, and boreal deciduous LAI is 0 from Sep to Apr with a July peak.
  - Nonzero mantissas are full: 6.6-11.8% are f32-exact, apart from NLDAS2 at 0.53 and Amazon at 0.017. Float64 is the honest width.
- **Redundancy:**
  - Within a sample, no PFT slab clones another and consecutive months are not copied.
  - Between grids, exact nonzero-value overlap is only 0.3-2%, so the samples are not near-duplicates even though they regrid one climatology.
  - Nonzero distinct shares are 0.58-0.82.
- **Fill warning:** the strict_v2 `mode_share` of 0.802 is a max over 4 centred windows per file. Whole-sample zero shares are at most 0.717 and come from the source's no-land mask, so the warning is justified rather than a defect.
- **Rights:** I read the saved landing page myself; the CC BY 4.0 text and JSON-LD cover the whole d651077 collection, including the land input files. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --terms` finds no LAI, surfdata or d651077 recipe.
  - `--type/--instrument/--archive` returns 0 families.
  - `--url` crashes in urlparse ("Invalid IPv6 URL"), a tool bug unrelated to this recipe. I replaced it with a manual grep of `datasets/*/manifest.toml` (only `usgs_hytest_conus404_hourly_mlcape_f32`, GDEX d559000, uses the host) and a listing of `transformer/source_data/le-u64` (no LAI or land-model family).
- **Minor nit:** README line 36 says "2-9%" f32-exact nonzeros, while the manifest and diagnostics say 1-12% (0.53 for NLDAS2). The manifest figure matches my measurement. This does not affect acceptance.
