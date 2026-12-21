# USGS ENHD NHDPlusV2 flowline drainage area and path length float64 development

## Outcome

Accepted `usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64`. It has two primary series, both taken from the USGS ENHD ver. 2.0 network-attribute table, which covers 2,667,754 CONUS NHDPlusV2 flowlines:

- `enhd_totdasqkm_f64`: total upstream drainage area per flowline (km²).
- `enhd_pathlength_f64`: distance along the network to the terminal outlet (km).

Each series has one sample per NHDPlusV2 Vector Processing Unit (VPU), stored as little-endian IEEE-754 float64.

This is the first per-reach accumulated drainage area or outlet path length in the corpus at any width. Related families measure other things:

- `hydrosheds_v1_flow_accumulation_30s_u32`: raster upstream cell counts.
- `usgs_nhd_hu8_flowline_route_measure_f64`: per-vertex route measures from 0 to 100.
- `hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64`: vertex lon/lat only; its UPLAND_SKM and DIST_DN_KM attributes are not emitted.

Strict v2 measured OK:

| series | best_bf | production gap | nearest family (fdist) |
|---|---|---|---|
| totdasqkm | 3.31 | +4.75% | gtdb branch length f64 (0.320) |
| pathlength | 3.91 | −3.53% | polymarket LOB size (0.292) |

There were no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** USGS ScienceBase item `63cb311ed34e06fef14f40a3`, *Updated CONUS river network attributes based on the E2NHDPlusV2 and NWMv2.1 networks* (D. L. Blodgett, ver. 2.0, February 2023, doi:10.5066/P976XCVT).
- **Data file:** `enhd_nhdplusatts.csv`
  - 513,270,898 B
  - ScienceBase MD5 `184afe5acbe0bcef6ac7730893d0e80e`
  - SHA-256 `07d3dbe726916da673a15137b4690db9ac35fa1b132e82f451767c61120a47b8`
  - 32 columns; the header is checked verbatim.
- **Metadata:** the FGDC file `enhd_nwm_network.xml` (47,835 B, MD5 `dbabcb91…`) and `enhd_nhdplusatts_version_history.txt` (ver. 2.0, which fixed the diversion routing) are pinned and text-checked by `download.sh`.
- **License:** U.S. Government public domain (a USGS data release). The FGDC record has `<accconst>None.  Please see 'Distribution Info' for details.</accconst>` and `<useconst>None.  Users are advised to read the dataset's metadata thoroughly …</useconst>`. It documents the exact entity `enhd_nhdplusatts.csv`, including the `totdasqkm` and `pathlength` attributes ("recalculated with nhdplusTools"; pathlength in km).
- **Download behaviour:** ScienceBase `file/get` ignores HTTP Range, so `download.sh` restarts from zero on failure (up to 6 attempts). It catches stalls with `--speed-limit/--speed-time`, has no `--max-time`, and checks liveness with HEAD.

## Shape and conversion

- **Natural record:** one NHDPlusV2 VPU (01, 02, 03N, 03S, 03W, 04–09, 10L, 10U, 11–18), the documented NHDPlusV2 production and distribution unit. In the CSV each VPU is one contiguous block of rows, 21 runs in total. Within a VPU, rows follow the source order along level paths. A single flowline is one scalar, so no smaller multi-value record exists. This matches the HU8-per-sample precedent.
- **Conversion:**
  - `csv.reader` streams the rows.
  - `float(cell)` of `totdasqkm` and of `pathlength` is appended to the row's VPU array.
  - The arrays are written as raw little-endian float64, with no rounding, so the R double drift is kept (e.g. `89454.2732999999`).
  - IDs, codes, names, `arbolatesu`, `areasqkm`, `lengthkm` and the other columns are not emitted.
- **Missing-value policy (the same in build and verify):**
  - Empty, `NA`, non-finite and negative cells are dropped and counted; exact 0 is kept.
  - An undocumented vpuid or unparsable text is fatal.
  - More than 25% dropped cells in a series/VPU is fatal.
  - Realized: 0 cells dropped in either series.
- **Width:** about 0.5–3.6% of values per sample are float32-exact. Values sit on a 1e-4 km² or 1e-3 km decimal lattice up to 2.88e6 or 6,043, so float64 (the R double) is the honest width.

## Accepted output

- **Totals:** 42 primary samples (2 series × 21 VPUs), 5,335,508 values (2,667,754 per series), 42,684,064 B (21,342,032 B per series).
- **Sample sizes:** minimum 29,053 values (VPU 09), median 125,398, maximum 261,005 (VPU 10U).
- **totdasqkm:**
  - Range 0 to 2,881,160.8398 km².
  - Zero share 0.37–2.30% per VPU.
  - 100% of values on the 1e-4 lattice; 99.5% are exactly the nearest lattice double, the rest carry drift.
- **pathlength:**
  - Range 0 to 6,042.927 km.
  - Zero share 0.03–2.79% per VPU (terminal flowlines).
  - 100% of values on the 1e-3 lattice; 91.5% are exactly the nearest lattice double.
- **Fill check:** the most frequent value holds at most 2.80% of any sample. The longest zero run is 38 values.
- **Network consistency** (verify, whole CSV):
  - pathlength(comid) = pathlength(tocomid) + lengthkm(tocomid): 2,653,360 / 2,653,360
  - totdasqkm ≥ areasqkm: 2,667,754 / 2,667,754
  - totdasqkm non-decreasing downstream: 2,653,360 / 2,653,360
- **Aggregate SHA-256** of the samples in index order: `822efd84ee74e04f0e9ba0528d2d3b373fbceb3eacb28af9d2ceb0b587597d26`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64` gave PASS with no warnings (values=5335508, bytes=42684064, samples=42, median 125398).
- **Verify:** I ran `bash staging/…/verify.sh` myself. It printed VERIFY OK in 27 s, with byte-exact re-derivation of all 42 samples, the three network checks at 100%, and matching manifest totals.
- **No network in build or verify:** `build.sh`, `verify.sh` and both Python scripts contain no curl, urllib, http or socket use. `build.sh` reads only the local CSV and checks its size. No credentials appear in any script.
- **Independent decode:** my own `/tmp` parser (a line split, with `csv` used only for the 327 quoted lines) checked 10,982 random cells against the stored doubles at their positions: 0 mismatches.
- **Byte statistics** (struct, 5 VPUs per series in detail, lattice and zero-run checks on all 42):
  - The distributions match the claimed quantities: heavy-tailed km² areas with medians of 6–13 km²; path lengths whose regional ranges reflect distance from the outlet.
  - Neither series is degenerate or a proxy; xz ratio is about 2.5–3.9x.
- **Row layout:** the CSV holds exactly 21 contiguous vpuid runs, in the order 18, 14, 15, 16, 04, 02, 05, 06, 07, 08, 10L, 10U, 11, 01, 17, …
- **Rights:** I read the pinned FGDC XML. I also fetched the ScienceBase item JSON, which lists `enhd_nhdplusatts.csv` with the pinned size and MD5 in the same item.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe's manifest, so I ran `--terms` alone and grepped by hand.
  - `63cb311e`, `enhd` and `totdasqkm` appear only in this staging recipe; the other sciencebase.gov items are unrelated.
  - `--type/--instrument/--archive` give 0/0/0 collisions.
  - Downstream 64-bit has no drainage-area or path-length family.
- **Documentation errors (not blocking, no payload impact):**
  - The README Build section, the manifest `deterministic_notes` and the builder summary say the CSV "interleaves VPUs". It does not: each VPU is one contiguous block. Grouping rows by vpuid yields the same bytes either way.
  - The README lists `areasqkm` among the "sibling accumulations", but it is the local catchment area, not an accumulation.
  - The card's "about 3.2e6" maximum is wrong; the realized maximum is 2,881,160.84, and the README says about 2.9e6.
