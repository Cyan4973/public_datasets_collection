# ESA CCI Soil Moisture v09.2 COMBINED: daily global surface soil moisture (float32, valid cells)

One primary series, `esacci_sm_v092_combined_daily_sm_valid_f32`. Each sample
is one UTC day of 2020 from the ESA Climate Change Initiative Soil Moisture
**COMBINED** product, version **v09.2**: the native `float32` `sm` variable
(volumetric soil moisture, m³ m⁻³) on the regular global 0.25° grid
(720 × 1440). Only valid cells are kept, in stored row-major order: latitude
from 89.875 southward, longitude from −179.875 eastward. The −9999
`_FillValue` cells are removed.

| | |
|---|---|
| Scope | every day of 2020 (2020-01-01 .. 2020-12-31) |
| Samples | 366 |
| Values per sample | valid cells of that day; probes: 77,632 (Jan 1) and 184,680 (Jul 15) |
| Primary values / bytes | 47,329,546 values / 189,318,184 bytes (realized build) |
| Download | 724,454,063 bytes (366 NetCDF4 files of 1.41–2.63 MB), plus two licence artefacts (~434 KB) |

## Source and license

- Archive: CEDA (NERC EDS), the CCI Open Data Portal host:
  `https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020/`.
  Access is anonymous over HTTPS.
- Catalogue record: https://catalogue.ceda.ac.uk/uuid/d4e66299f5054129b8076fb7502949e1
  (DOI 10.5285/d4e66299f5054129b8076fb7502949e1).
- `00README_catalogue_and_licence.txt` (in the version directory) says: "Use
  of these data is covered by the following licence(s):
  https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_soilmoisture_terms_and_conditions_v2.pdf
  ... When using these data you must cite them correctly using the citation
  given on the catalogue record." It also says: "Public data: access to these
  data is available to both registered and non-registered users."
- The terms PDF (433,642 bytes, SHA-256 `19ebf686…6c46`). Its text was
  extracted with a small stdlib PDF stream parser. Operative clauses,
  verbatim:
  > The CCI datasets held on the CCI Open Data Portal may be used by any user
  > for any purpose, with the following terms and conditions:
  > 1) Users of the CCI data are required to acknowledge the ESA Climate
  > Change Initiative and the Soil Moisture CCI project together with the
  > individual data providers if the data are used in a presentation or
  > publication. Please also cite any relevant dataset DOIs. […]
  > 2) Users of the CCI data are encouraged to interact with the CCI programme
  > on use of the products, and to provide a copy of all reports and
  > publications using the dataset. An offer of co-authorship should be
  > considered, if the CCI data constitute a major component of a scientific
  > publication.
  > 3) Intellectual property rights (IPR) in the CCI data lie with the
  > researchers and organisations producing the data.
  > 4) Liability: No warranty is given as to the quality or the accuracy of
  > the CCI data or its suitability for any use. […]

  None of these clauses restricts commercial use, redistribution or derived
  works. The obligations are attribution (clause 1) and a disclaimer
  (clause 4). Clause 2 is only an encouragement. Clause 3 states who owns the
  IPR; it adds no restriction.
- The CEDA ISO 19115 record says: "appropriate use of these data may fall
  under any use". Each file's global attribute is
  `license = "ESA CCI Data Policy: free and open access."`.
- `download.sh` fetches the 00README and the PDF on every run and fails if
  either changed, so that a changed licence gets re-reviewed.
- Citation: Dorigo, W., Preimesberger, W., Hahn, S., Van der Schalie, R.,
  De Jeu, R., Kidd, R., Rodriguez-Fernandez, N., Hirschi, M., Stradiotti, P.,
  Frederikse, T., Gruber, A., Duchemin, D. (2025): ESA Soil Moisture CCI
  COMBINED product, Version 09.2. NERC EDS CEDA.
  https://doi.org/10.5285/d4e66299f5054129b8076fb7502949e1. The PDF also asks
  for Gruber et al. 2019 (ESSD 11, 717–739), Dorigo et al. 2017 (RSE) and
  Preimesberger et al. 2021 (IEEE TGRS 59(4)).

## Values

- `sm` is stored as IEEE float32 with `_FillValue` −9999, `valid_range`
  [0, 1], `units` "m3 m-3" and **no** `scale_factor`, `add_offset` or
  `missing_value`. The recipe checks that these attributes are absent, so the
  stored floats are the physical values.
- Probe files 2020-01-01 and 2020-07-15:

  | | 2020-01-01 | 2020-07-15 |
  |---|---|---|
  | Valid cells | 77,632 (7.5%) | 184,680 (17.8%) |
  | Fill cells | 959,168 | 852,120 |
  | NaN cells | 0 | 0 |
  | Range | [0.0, 1.0] | [0.0, 1.0] |
  | Mean | 0.194 | 0.199 |
  | q10 / median / q90 | 0.072 / 0.192 / 0.321 | 0.088 / 0.199 / 0.306 |

- **Quantization:** none detectable. Distinct values nearly equal valid cells
  (77,435 of 77,632 on Jan 1; 183,545 of 184,680 on Jul 15). Only 0.03–0.05%
  of values have their 12 low mantissa bits zero, and the smallest gaps
  between sorted distinct values are a few float32 ulps (~4e-9). So this is
  full-precision float32 output of the merging algorithm, not a coarse
  lattice. The merging clips to [0, 1]: a handful of cells per day are
  exactly 0.0 (8–16) or 1.0 (1). This clipping is the only visible
  structure.
- Valid coverage is seasonal. Northern-Hemisphere winter (frozen and snow
  cover) is the low point. Realized per-day valid count: min 77,632
  (2020-01-01), median 114,947, max 187,579; distinct values per day min
  77,435, median 114,583; 0 NaN cells in the whole year; overall valid
  fraction 12.47%. `ingest_stats.json` records these. Build fails if a day has fewer
  than 1,000 valid cells or the median falls below 50,000.

## Missing-value policy

The −9999.0 `_FillValue` cells are removed, in row-major order. They cover
ocean, ice sheets, frozen or snow-covered ground, dense vegetation and days
without a usable retrieval, about 82–93% of the grid. NaN cells would also be
removed and counted; the probes have none. Keeping the fill would make every
sample mostly a constant sentinel, with a mask that changes daily. Cell
positions are not emitted: a sample is the ordered vector of valid values,
and positions can be recovered from the source file's fill mask. `verify.sh`
re-derives the same policy with independent code (bit patterns instead of
float comparison).

Fatal in build and verify:

- a kept value outside [0, 1], including ±inf
- fewer than 1,000 valid cells or fewer than 1,000 distinct values in a day
- a median below 50,000 valid cells per day
- a wrong shape, datatype, filter pipeline, attribute, axis or date
- packing attributes present
- an MD5 or HDF5 checksum mismatch
- a chunk that does not inflate to exactly 4,147,200 bytes

## Excluded

- The **ACTIVE** product (scatterometer only, units of percent of saturation)
  and the **PASSIVE** product (radiometer only). These are different products
  and different scales, so they stay out.
- Other versions and years.
- All other variables in the files: `sm_uncertainty`, `flag`, `freqbandID`,
  `dnflag`, `mode`, `sensor`, `t0` and the coordinates. They are either
  categorical bookkeeping or a different quantity (the uncertainty), so they
  are not in the primary payload.

## Decode path (pure standard library)

`scripts/h5lite.py` is copied unchanged from the accepted recipe
`noaa_cdr_oisst_v21_sst_i16`, apart from its provenance note. It is a narrow
HDF5 reader that checks the Jenkins lookup3 checksum of every metadata block
it touches. In the probes it reads these files (superblock v2, dense links in
a fractal heap, v1 chunk B-tree) without changes.

`scripts/esacci_sm.py` does the following for each file:

1. Checks size and MD5 against `scripts/inventory.tsv`, whose SHA-256 is
   pinned.
2. Resolves the root link `sm` by **name**. Build uses the name-index v2
   B-tree; verify uses the creation-order v2 B-tree.
3. Requires the following, and checks that the global attributes (`id`, time
   coverage) match the file date:
   - Dataspace `(1, 720, 1440)`
   - Datatype IEEE float32 little-endian
   - Filters exactly shuffle(4) then deflate
   - Layout v3 chunked `(1, 720, 1440, 4)`
   - A single chunk at offset 0 with filter mask 0
   - `lat` and `lon` contiguous float32 axes with exactly 89.875 − 0.25·i
     and −179.875 + 0.25·j
   - Global attributes: COMBINED title, `product_version` v09.2,
     `key_variables` sm, the licence string and the 0.25° global bounds
4. Inflates the chunk to exactly 4,147,200 bytes and undoes the shuffle
   (byte *j* of element *i* is at *j*·n + *i*). Build uses strided slices;
   verify uses a 4-way zip.
5. Removes fill and NaN cells. Build compares floats on a typed array; verify
   classifies 32-bit patterns (`0xC61C3C00`; exponent all ones with a nonzero
   mantissa). Verify byte-compares every sample, index row and the stats file
   with what it re-derived.

`scripts/selftest_esacci_sm.py` runs before build and verify. It builds
synthetic NetCDF4-like files (superblock v0 and v2, OCHK continuation,
indirect fractal heap, depth-1 name B-tree, creation-order B-tree, dense
attributes, contiguous axes, decoy dataset) with fill and NaN cells, and
checks:

- both routes return the exact grid and the exact valid-cell sample
- rejection of: a wrong date, a non-COMBINED title, `scale_factor` or
  `add_offset` present, another fill value, a flipped lat axis, shuffle
  element size 2, deflate without shuffle, an extra filter, a big-endian or
  float64 datatype, a truncated chunk, a missing link, out-of-range values
  (1.5, −0.01, ±inf, on both routes), too few valid cells, constant valid
  cells, an all-fill grid, and corrupted metadata blocks

## Scope and homogeneity

- One product (COMBINED), one version (v09.2, one production run dated
  2025-10-17, one CEDA fileset), one grid, one variable, one unit (m³ m⁻³),
  one fill convention.
- All 366 days of 2020, so the full seasonal cycle of coverage and wetness.
  The upstream record is daily from 1978-11 to 2024-12 (~16,800 files,
  ~25 GB). One complete year keeps the download near 0.72 GB and the output
  near 0.19 GB.
- The sensor mix changes inside the merged product over the record. 2020 is
  one constant constellation era (ASCAT-A/B/C plus AMSR2, SMAP, SMOS, GMI,
  FY-3 MWRI), merged into the same climatology-scaled unit.

## Integrity

- `scripts/inventory.tsv` has 366 rows (date, name, size, MD5) taken from
  the CEDA archive JSON listing. Its SHA-256 is pinned in
  `scripts/esacci_sm.py`. The MD5s of two probe files were confirmed locally.
- Downloads go to `.part` files with `curl --continue-at -` and stall-based
  limits (`--speed-limit 1024 --speed-time 120`), 4 in parallel, with up to 6
  validation passes. Re-runs skip files that are already valid.
- After download, every file is decoded once as a semantic check.

## Run

```bash
bash staging/esacci_sm_combined_daily_soil_moisture_f32/download.sh   # ~725 MB
bash staging/esacci_sm_combined_daily_soil_moisture_f32/build.sh
bash staging/esacci_sm_combined_daily_soil_moisture_f32/verify.sh
```

`discover.sh` only regenerates the inventory, which is already pinned. Its
listing goes to `/tmp` by default.

Outputs, relative to `${DATA_DIR:-.data}`:

- `samples/esacci_sm_combined_daily_soil_moisture_f32/esacci_sm_v092_combined_daily_sm_valid_f32/2020/esacci_sm_YYYYMMDD.bin`
- `index/esacci_sm_combined_daily_soil_moisture_f32/samples.jsonl`
- `filtered/esacci_sm_combined_daily_soil_moisture_f32/ingest_stats.json`
- logs under `logs/esacci_sm_combined_daily_soil_moisture_f32/`

## Novelty and risks

- No soil-moisture recipe or registry row exists (`datasets/`,
  `attempts/dataset_status.tsv`), and there is no ESA CCI recipe. The nearest
  families are other smooth float32 geophysical grids:
  `gwa_v4_country_wind_speed_100m_f32`, `cmip6_cesm2_historical_daily_precip_f32`
  and `weatherbench2_era5_pressure_level_fields_f32`. There are also int16
  and u8 land rasters such as `nsidc_snodas_masked_swe_i16`. This recipe
  differs in two ways: it is a satellite microwave retrieval product, and
  each sample is a sparse valid-cell vector rather than a dense grid. The
  zlsim gate decides similarity on bytes.
- Removing fill puts spatially distant cells next to each other at the end
  of each row segment. The sample is still dominated by long runs of
  adjacent valid land cells.
- The terms PDF is the operative licence. It grants "any user for any
  purpose" with attribution. It is a CCI-specific document, not a standard
  SPDX license, so the manifest uses `LicenseRef-ESA-CCI-Soil-Moisture-Terms`.
