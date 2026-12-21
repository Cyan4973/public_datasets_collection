# ESA Permafrost_cci v5.0 NH annual permafrost area fraction (PFR), uint8

Four complete annual Northern-Hemisphere **PFR** rasters from the ESA Climate
Change Initiative Permafrost_cci v5.0 permafrost-extent product
(DOI [10.5285/d235665772ec4b558e9a89ac85595e71](https://dx.doi.org/10.5285/d235665772ec4b558e9a89ac85595e71)).
PFR is the permafrost area fraction in integer percent per ~1 km cell. It
comes from the CryoGrid ground-thermal model, forced by Terra/Aqua MODIS land
surface temperature, run as a small sub-grid ensemble. Each sample is the
whole stored 6000 x 36000 `uint8` grid (0.01°, 25–85 N, 180 W–180 E) of one
year, with the native `_FillValue` 255 left in place.

| | |
|---|---|
| Years | 2003, 2010, 2016, 2023 (MODIS-forced "Case A" files only) |
| Samples | 4 × 216,000,000 values = 864,000,000 bytes |
| Download | 4 × ~12.3 MB NetCDF4 (49,227,458 B) + README + terms PDF |
| Values | 0..100 percent; 99.94% of non-fill cells on the k/7 lattice {0,14,29,43,57,71,86,100}; 255 = fill |
| Fill share | 80.032% in every year (172,869,206 of 216,000,000 cells; identical static domain mask); 17–30% of non-fill cells differ between sampled years |

## Licence

[ESA CCI Permafrost terms and conditions](https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_permafrost_terms_and_conditions.pdf):
"The CCI datasets held on the CCI Open Data Portal may be used by any user for
any purpose", provided users acknowledge the ESA Climate Change Initiative and
the Permafrost CCI project and cite the dataset DOI. The CEDA catalogue
record says "Public data: access to these data is available to both
registered and non-registered users". The 00README's line "contact the CEDA
helpdesk for access" is boilerplate: the files download anonymously.
`download.sh` refetches the README and the PDF and pins their SHA-256, so a
licence change stops the pipeline.

Citation: Westermann, S. et al. (2025): ESA Permafrost Climate Change
Initiative (Permafrost_cci): Permafrost extent for the Northern Hemisphere,
v5.0. NERC EDS Centre for Environmental Data Analysis.
doi:10.5285/d235665772ec4b558e9a89ac85595e71.

## Scope decisions

- **Forcing homogeneity.** The 1997–2002 files
  (`ERA5_MODISLST_BIASCORRECTED`, "Case B") are excluded. They are driven by
  downscaled ERA5 air temperature, bias-corrected against the MODIS
  product, which is a different generation process.
- **Sample count.** Each annual grid is 216 MB, so the 1 GB primary cap
  allows four. The years are spread across the 21-year MODIS era to limit
  near-duplicate maps. Consecutive annual maps are still strongly correlated:
  the permafrost domain changes slowly.
- **Fill kept in place.** Fill (ocean and land outside the modelled domain)
  is a static, spatially contiguous mask. Dropping it would be a local remap.
  The ~43M non-fill cells per grid fill large land regions and spread over 8
  well-populated levels. That is unlike the MCD64A1 burn-date case, where
  the signal was a sparse scatter. Fill share is about 80%, at the Strict v2
  fill-warning threshold.
- **Variables.** Only `PFR` is collected. `PFR_uncertainty` is a different
  quantity, and the coordinate variables are checked but not emitted.

## Decode

The scripts use only the Python standard library (`scripts/h5lite.py` is
copied from the accepted `noaa_cdr_seaice_conc_nh_daily_u8` recipe):

1. The root links are dense (fractal heap + v2 B-trees). Build resolves `PFR`
   by the name index; verify uses the creation-order index.
2. `PFR` has shape (1, 6000, 36000), little-endian uint8 and
   chunks of (1, 1000, 1000). The filters are shuffle (element size 1, so
   the identity) followed by deflate.
3. A version-1 chunk B-tree, rooted at level 1, gives 216 chunk keys. Each key
   must be aligned, in range and unique, with filter mask 0. Each chunk must
   inflate to exactly 1,000,000 bytes. Any unallocated chunk would be filled
   with 255 and counted; none were found in 2010 (216/216 allocated).
4. The grid is written row-major exactly as stored. The `lat` axis ascends:
   row 0 is 25.005 N and row 5999 is 84.995 N. The file's `GeoTransform`
   attribute disagrees with this axis and is ignored.

`scripts/selftest_pfr.py` writes a synthetic HDF5 file with the same
structure: a two-level chunk B-tree, scrambled chunk order, one unallocated
chunk, a decoy `PFR_uncertainty`, and float32 axes with 4-byte shuffle. It
checks both decode routes and more than 20 corruption and scope cases. It runs
before `build.sh` and `verify.sh`.

`verify.sh` re-decodes every file independently and byte-compares each
1000-row block of each sample. It also recounts values with a different
method and checks the index, stats and manifest totals.

## Usage

```bash
bash staging/esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8/download.sh
bash staging/esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8/build.sh
bash staging/esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8/verify.sh
```

`DATA_DIR` (default `.data`) relocates downloads, samples, the index and the
logs (`$DATA_DIR/logs/esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8/`).
