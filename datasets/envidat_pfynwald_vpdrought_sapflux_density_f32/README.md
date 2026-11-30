# envidat_pfynwald_vpdrought_sapflux_density_f32

This recipe collects sap flux density, in cm3 cm-2 h-1, from heat-ratio
sap-flow sensors (Implexx IX-SF30). The sensors sit at breast height on the
north side of Scots pines (*Pinus sylvestris*) in the WSL Pfynwald VPDrought
experiment (Valais, Switzerland), 2024-2025. Readings are every 10 minutes,
and there is one little-endian float32 sample per probe-depth channel
(`SFD_Inner_n` or `SFD_Outer_n` of one tree) per calendar year.

- Source: EnviDat package `pfynwald-vpdrought-experiment-stem-radius-changes-treenet`.
  The slug is historical. The package title is "Pfynwald VPDrought experiment
  sap flow parameter", DOI [10.16904/envidat.750](https://doi.org/10.16904/envidat.750).
- License: CC BY 4.0 (package_show `license_id = "cc-by"`). `download.sh` checks
  the license, the DOI, the title and the resource pins on every run. Cite
  Peters, Gisler, Trotsiuk et al. (2026), EnviDat, doi:10.16904/envidat.750.

## Resources

| resource | bytes | pin |
|---|---:|---|
| `pfynwald_vpdrought_sapflow_10Minutes_2024.zip` | 53,546,175 | S3 ETag MD5 `5941dd038e035f7afce6db77aaea109c`, member CRC32s |
| `pfynwald_vpdrought_sapflow_10Minutes_2025.zip` | 53,424,631 | S3 ETag MD5 `7bef31a2d7061e3b33093d69d0eb6487`, member CRC32s |
| `package_show.json` | ~15 KB | license, DOI, title, resource ids, URLs and sizes checked |

Resource names carry a capital M (`10Minutes`). The download URLs are the
lowercase ones that package_show lists, and envidat 302-redirects them to a
signed SWITCH S3 URL. Each zip holds `<year>/pfynwald_vpdrought_sapflow_10Minutes_<year>.txt`
(307 MB for 2024, 319 MB for 2025), `<year>/pfynwald_vpdrought_sapflow_metadata_<year>.txt`,
a column description, and `__MACOSX` resource forks, which are ignored. Build
and verify find the members by listing the zip. The 10-minute member is
streamed from the zip and never extracted.

The data columns are `messvar_id,aggregation,messtime,messval,valtype,quality_flag`.
The metadata maps `messvar_id` to installation, treatment, tree, species, DBH,
sensor and `imp_name` (`SFD_Inner_<n>` / `SFD_Outer_<n>`).

## Selection and homogeneity

Every metadata row in the pinned release is `Stem sapflow detail`, `cm3/cm2/h`,
`varvpos 1.5`, *Pinus sylvestris*: 88 messvars in 2024 (44 trees × inner and
outer) and 90 in 2025 (45 trees). The build selects by exact varname, unit and
`imp_name` pattern, and fails on any other species. It also fails on any data
row whose aggregation is not `10 Minutes`, and on any flag pair outside
`corrected/good`, `interpolated/interpolated` and `corrected/removed`.

Inner and outer depths are one series. In a 46 MB probe (12 channels of 2024),
both depths spanned about -1.5 to 21 cm3 cm-2 h-1, and either depth could be
the larger one depending on the tree (tree 38: outer 21 vs inner 8.5;
tree 795: inner 16.9 vs outer 11.2). They share one unit, one sensor and one
processing chain. A sample never mixes depths, trees or years. Treatments
(control, irrigation, irrigation_vpd, roof, roof_vpd) change amplitude, not
the regime.

## Missing values

- `corrected/removed` rows are dropped and counted per sample
  (`removed_rows_dropped`). These are the providers' datacleanr outlier
  removals, and in the probe they are exactly the `NA` rows (about 5-8%,
  often a winter block at the start of a year or a block at the end). A
  removed row that still carries a number is dropped too and counted in
  `removed_numeric_rows_dropped`.
- Unflagged `NA`, empty or non-finite values would be dropped and counted
  (`na_unflagged_rows_dropped`); the probe found none.
- `interpolated/interpolated` rows are the providers' gap fill (about 0.1-1%).
  They are kept as published and counted (`interpolated_rows`).
- Small negative values near zero flow are real heat-ratio outputs and are
  kept (`negative_values` is recorded).
- Dropped rows leave gaps: no sentinel and no local interpolation.
  `missing_slots` (relative to 144 slots per day for the year) and `gap_runs`
  are recorded per sample.
- Channel-years with fewer than 144 kept values are skipped and logged.
- `verify.sh` applies the same rule.

## Conversion

`messval` is decimal text with about 13-17 significant digits (float64 repr
from R, some in exponent form such as `8.6475571815232e-4`). It is cast to
float32 by round-to-nearest. **The cast is lossy**, at about 6e-8 relative
(at most about 2e-6 cm3 cm-2 h-1 at the realized maximum of 35.72), far
below sensor precision. The index min and max are computed from the stored float32
values. Rows are sorted by `messtime`, and duplicate or off-lattice
timestamps are fatal.

Output: `samples/<id>/sap_flux_density_f32/<year>_mv<messvar_id>_tree<tree_id>_<inner|outer>.bin`.
Index rows also carry year, messvar, `imp_name`, depth, tree, treatment,
installation, sensor, DBH, first and last time, the gap, removal,
interpolation and negative counts, stored-f32 min and max, the
dominant-value fraction and the sha256.

Realized scope (build of 2026-11-30): 178 channel-years (88 for 2024, 90 for
2025; 89 inner and 89 outer), 8,554,806 values, 34,219,224 bytes. Median
49,095 values per sample. The range is 11,122-52,516 values: tree 671 started
in late 2024, and trees 703 and 916 have partial years. Treatments: 36 samples
each for control, irrigation, irrigation_vpd and roof, and 34 for roof_vpd.
669,016 removed rows were dropped; 36 of them still carried a number. 24,402
interpolated rows were kept, and no unflagged NA was found. 687,891 kept
values (8%) are negative. Stored float32 range: -1.4998 to 35.7249.

Every sample's minimum lies in [-1.50, -0.17], and none is below -1.5. The
providers' cleaning appears to remove values under -1.5 cm3 cm-2 h-1. No
cut is visible at the top (maxima run from 2.6 to 35.7). This
is a property of the published product, not of this recipe.

## Scripts

- `download.sh`: package_show check, then a resumable curl of both zips
  (`-C -`, stall-based abort) with size and MD5 checks, then
  `scripts/check_zip.py`. That script checks the pinned member table, inflates
  every member in full for the CRC check, checks the headers and first row,
  and checks that the metadata holds only SFD channels. The sha256 is logged.
- `build.sh` → `scripts/build_sfd.py` (local files only).
- `verify.sh` → `scripts/verify_sfd.py`: an independent csv.reader, datetime
  and struct re-derivation with a byte comparison, index fields and stored-f32
  min/max, manifest totals, floors, and degeneracy checks (constant, fewer
  than 50 distinct values, or more than 50% one value).

The parsers were self-tested on synthetic zips built from the probe rows:
shuffled rows, a removed row that still carries a number, a short channel,
`__MACOSX` entries, and a corrupted sample, which verify rejects.

## Breadth

Author phase: a zlsim gate run on 12 prototype 2024 samples from the probe returned `OK`.
The nearest family was `physionet_eit_thorax_images_f32` at distance 0.093
with 11% loss, so no family is both close and compression-equivalent.

Full build (178 samples, `zlsim.py gate`, 2026-11-30): verdict `OK`, not
redundant, own ratio 1.44, nearest distance 0.092 (`physionet_eit_thorax_images_f32`,
loss 0.11). The STEREO-A IMPACT magnetometer series
(`stereo_a_impact_mag_rtn_bfield_f32`) are compression-equivalent (loss
0.006) but lie at feature distance 0.104-0.116, above the 0.05 threshold. No
neighbour meets both thresholds.

The sibling draft
`envidat_pfynwald_treenet_dendrometer_src_f32` comes from the same experiment
but uses a different sensor and quantity (stem radius change, µm). It was not
in the zlsim library at probe time.
