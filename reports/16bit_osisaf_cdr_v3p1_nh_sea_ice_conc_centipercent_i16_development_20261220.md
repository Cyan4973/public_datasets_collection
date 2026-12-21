# OSI SAF sea ice concentration CDR v3.1 NH daily int16 development

## Outcome

Accepted `osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16`. It holds the daily Northern-Hemisphere `ice_conc` grids of the EUMETSAT OSI SAF global sea ice concentration climate data record v3.1 (OSI-450-a1), stored on the native 0.01 % integer lattice as little-endian int16.

The family is new content in a known modality. Passive-microwave sea ice concentration is already in the corpus only at 8 bits, as `noaa_cdr_seaice_conc_nh_daily_u8`, and that recipe differs in four ways:

- producer: NOAA/NSIDC G02202 v4;
- algorithm: NASA Team/Bootstrap;
- grid: 448×304 polar stereographic;
- values: integer percent plus flag codes.

This recipe is EUMETSAT's independent CDR (SICCI3LF hybrid dynamic tie-point algorithm, 19V/37V/37H, ERA5 atmospheric correction) on the EASE2 432×432 grid, with about 3–7k distinct 0.01 % values per grid. The 32-bit CMIP6 `siconc` family is model output, not a retrieval.

## Source and rights

- Source: met.no THREDDS fileServer, `osisaf/met.no/reprocessed/ice/conc_450a1_files/YYYY/MM/ice_conc_nh_ease2-250_cdr-v3p1_YYYYMMDD1200.nc`
- Files: 792, totalling 884,682,976 bytes. Exact sizes and Last-Modified (2025-02-24) are pinned in `file_list.tsv` (sha256 `4e51e7ee648c84844ffa393d48eefa4baf28d47d3063ff3ad5c6eef40857d06d`). THREDDS publishes no checksums, so a local sha256 ledger is written at download time and re-checked by build and verify.
- Product: OSI-450-a1, product_version 3.1, doi:10.15770/EUM_SAF_OSI_0023
- License: CC BY 4.0. Every file carries the global attribute `license = http://creativecommons.org/licenses/by/4.0/`. The OSI SAF product page states "Licensed under CC BY 4.0 by EUMETSAT", and its footer says the products are "made available without charge under a CC-BY-4.0 licence".
- Attribution: *EUMETSAT OSI SAF, Global sea ice concentration climate data record 1978-2020 (v3.1, 2025), OSI-450-a1, doi:10.15770/EUM_SAF_OSI_0023. Copyright EUMETSAT / OSI SAF.*

## Shape and conversion

**Natural record.** One daily NH netCDF4 file, holding one (1,432,432) `ice_conc` grid.

**Selection.** The daily SSM/I+SSMIS era, 1988–2020, two files per month: the first available day in 1..14 and the first in 15..end. Only two months fall back to another day: 1988-01-13 (SSM/I gap) and 2000-12-02.

**Excluded.**
- The every-other-day SMMR era.
- The Southern Hemisphere.
- The 2021+ interim record (ICDR).
- All other variables: raw_ice_conc_values, the uncertainties, status_flag and the coordinates.

**Decode.**
- `ice_conc` is int32 LE in a single chunk filtered by shuffle(4) then deflate, indexed by a v1 B-tree. The chunk inflates to exactly 746,496 bytes, is unshuffled, and every value is checked to lie in {-32767} ∪ [0,10000].
- Values are then narrowed losslessly to int16 and written row-major (yc, xc). No scaling, remapping or rounding is applied.
- The native `_FillValue` -32767 is kept. It is a static land/off-grid mask of 88,847 cells (47.6 %).

**Attribute checks, per file.** product_id, version, license, doi, the date against the filename, the CRS, units, standard_name, fill, valid range and scale_factor.

## Accepted output

- Primary samples: 792 (one series, `ice_conc_nh_i16`)
- Values per sample: 186,624, so the median is 186,624
- Primary values: 147,806,208
- Primary bytes: 295,612,416
- Distinct values across the series: 10,002 (0..10000 plus the fill)
- Per grid: zeros 71,289–91,253; cells at 10000: 0–9,279; intermediate cells 6,313–21,425; distinct valid values 3,233–6,945
- Largest single-value share: 0.489 (the fill). Fill plus zero reaches 0.965 in summer-minimum grids.
- Strict v2: STRONG. best_bf 12.80, top op `zl.sparse_num`, gap −1.99 %. Nearest is tr_ood `normal_cam_f16` with fdist 0.58 (d_bf 0.46, c_top3 0.46). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh` re-run by the judge: OK in 45 s.
  - The synthetic selftest passed.
  - Verify re-decoded all 792 files on its own path (creation-order link index, arithmetic unshuffle) and byte-compared every sample.
  - It reported `fill_count_distribution={88847: 792}` and `distinct_values=10002`.
- `scripts/h5lite.py` is byte-identical (cmp) to the accepted copy in `datasets/noaa_cdr_seaice_conc_nh_daily_u8`. build.sh and verify.sh use local files only.
- Rights:
  - I read the global attributes of all 792 downloaded files with h5lite. All carry the CC BY 4.0 license URL, the DOI 10.15770/EUM_SAF_OSI_0023 and product_version 3.1.
  - The product page confirms CC BY 4.0. The card had quoted the older v3.0 EUMETSAT grant text; the v3.1 objects are CC BY 4.0.
  - No credentials appear in any script.
- Bytes (struct, stored int16):
  - Ice extent (cells ≥15 % × 625 km²) has the expected seasonal cycle: March mean 15.3 M km², September mean 5.98 M km².
  - September 15 minima are 7.57 (1988), 6.16 (2004), 4.39 (2007), 3.78 (2012, the record low) and 4.21 (2020) M km². A mis-decode could not produce this.
  - The land mask is identical in all 792 grids.
  - Intermediate values use the full 0.01 % lattice: last digits are uniform, about 1 % fall on whole percents and about 10 % on multiples of 10.
  - Rows show smooth physical gradients, and there are no duplicate samples.
- Novelty:
  - `novelty.py` crashes with "Invalid IPv6 URL" on a malformed URL in another recipe, so I ran it through a /tmp wrapper that guards normalize_url.
  - It finds no thredds.met.no or OSI SAF match anywhere.
  - Sea ice concentration appears only at 8 bits (NOAA CDR, NIC charts) and 32 bits (CMIP6). There is none at 16 bits.
  - The `--type`, `--instrument` and `--archive` queries each return 0.
- Volume: 792 samples spread evenly across seasons and 33 years, out of roughly 12,000 available daily grids. Taking every file would exceed the 1 GB cap, so a bounded subset is appropriate.
