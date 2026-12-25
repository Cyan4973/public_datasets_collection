# STOFS-3D-Atlantic SCHISM hotstart vertical eddy viscosity (float64)

## Outcome

Accepted `noaa_stofs3d_atl_schism_hotstart_vertical_eddy_viscosity_f64`: native little-endian IEEE float64 vertical eddy viscosity `dfv` (m²/s) from NOAA's operational STOFS-3D-Atlantic v2.1 model, which runs SCHISM with a generic-length-scale (k-kl) turbulence closure. The values come from the daily t12z rerun hotstart files (`restart.nc`).

This is the first ocean-model three-dimensional turbulence-closure field in the corpus.
- The only other STOFS family, `noaa_stofs2d_glo_adcirc_station_water_level_f64`, is a different model (ADCIRC) and a different quantity (station water level).
- The only other eddy-viscosity family, `airfrans_openfoam_sst_eddy_viscosity_nut_f32`, is a 32-bit 2-D airfoil RANS field.
- Strict v2 measured STRONG: nearest family fdist 0.4397, best_bf 1.5675 with top operation `zl.range_pack`, gap_pct −1.55.

## Source and rights

- **Source:** NOAA NODD bucket `noaa-nos-stofs3d-pds`, keys `STOFS-3D-Atl/stofs_3d_atl.YYYYMMDD/rerun/stofs_3d_atl.t12z.restart.nc`. Access is anonymous HTTPS and not requester-pays.
- **Pinning:** each of the 48 objects is 24,962,763,195 bytes and is pinned by key, size and multipart ETag (`-2976` parts) in `sources.tsv`. That table is itself pinned by SHA-256 (`fe03bfb0…050ee`).
- **License:** the AWS Open Data Registry file `noaa-nos-stofs3d.yaml` says "NOAA data disseminated through NODD are open to the public and can be used as desired." It requests attribution, forbids implying endorsement, and lists ARN `arn:aws:s3:::noaa-nos-stofs3d-pds`, the exact bucket read.

## Shape and conversion

- **The natural record** is one daily hotstart's `dfv` array: 2,926,236 nodes × 49 LSC2 levels, stored as a contiguous, unfiltered HDF5 float64 dataset.
- **Why a subset:** that array is 1.147 GB on its own, above the 1 GB cap, so protocol rule 7 forces a bounded subset.
- **What each sample holds:** one contiguous byte range of 20,000 whole node profiles from one date. It is read directly from address A + 392·n0 and written unchanged, in node-major, level-fastest order.
- **Locating the data:** A is parsed from each file's own 64 KiB header (superblock v0, dense root links via fractal heap and v2 B-trees, with lookup3 checksums verified). It was 20,374,425,147 on every file.
- **Dates:** 2024-06-01 + 17k days for k = 0..47. 2025-11-10 has no restart, so 2025-11-12 is used.
- **Node selection:** a fixed rule from the mesh structure, with 24 non-overlapping slots n0 = 24,000 + 20,000·(5k mod 24) inside the leading offshore block [20,084, 520,000). That block is about 99.9% wet according to the restart's `idry` flag.
- **Excluded:**
  - the coastal, estuarine and floodplain regime, which sits at the 1e-6 floor for 60–100% of its values;
  - the sibling variables `dfh`, `q2`, `xl`, `dfq1` and `dfq2`;
  - the earlier and later meshes.

## Accepted output

| | |
|---|---|
| Primary samples | 48 |
| Values per sample | 980,000 (20,000 × 49); median 980,000 |
| Primary values | 47,040,000 |
| Primary bytes | 376,320,000 |
| Download | about 380 MB of byte ranges (48 × 64 KiB headers + 48 × 7.84 MB slabs) |
| Value range | exactly 1e-6 (diffmin) to exactly 1.0 (diffmax) |
| Floor values | 51,460 (0.109% overall; largest sample 1.95%) |
| Cap values | 5,099 |
| Distinct values per sample | 244,843 to 967,381 |
| Largest single-value share | 10.68% (0.0012396128, the bottom-boundary value) |
| Aggregate SHA-256 of samples in index order | `99d89770ffe9de69cd35ff6c99b09ca4c9c929968b2ea0f29142ea94bc5587aa` |

Known caveat: `nsteps_from_cold` shows operational cold restarts inside the date range, around 2024-06-05, 2025-06-06 and 2026-06-17. The 2026-06-19 sample is two days into spin-up (max 0.062). The variable, mesh and model are unchanged.

## Judge checks

- **Gate:** I ran `gate.py` myself. It passed with no warnings.
- **Verify:** I ran `verify.sh` myself; it passed in about 21 s. It runs the selftest, resolves `dfv` through the creation-order link index, checks every sample byte for byte against its slab, and recomputes the index and manifest totals.
- **Reproducibility:** `build.sh` reads only local files. The vendored `h5lite.py` is byte-identical to the accepted STOFS-2D copy. The download log is clean: one pass, all checks OK.
- **Upstream probe:** I fetched the first and last 392-byte node profiles of the 2024-06-01 and 2026-01-17 slabs, with If-Match on the pinned ETag. All four matched the stored samples byte for byte.
- **Bytes:** values are positive and finite, with exponents from −20 to 0. 0–0.04% are float32-exact (only the 1.0 caps), and no value has zero low 32 bits, so the float64 width is honest. Leading runs at levels 1+ confirm that level 1 is the bottom and that below-bottom values are repeated, as documented. The mode sits only in those bottom runs.
- **Near-duplicates:** same-slot pairs taken 408 days apart (slots 0, 5, 7, 12, 14, 16, 23) are 0.05–10% bit-equal. The deep stratified interior sits at quasi-static background values that agree to about 1e-4 relative; the surface layer differs strongly. This is physical persistence, not duplication.
- **Rights:** I opened the registry YAML myself; its bucket ARN matches. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashes on two malformed URLs already in the corpus, so I re-ran its own logic with a tolerant URL parser. No other recipe uses the bucket. Term and vocabulary checks found no SCHISM or STOFS-3D recipe and no 64-bit eddy-viscosity or ocean turbulence-closure family; nothing shares the instrument line or the archive.
- **Ledger mismatch:** the card's ledger title still describes the scout's original plan (50,000-node slabs, mesh era 2024-06..2025-05). The recipe as built (20,000-node slabs, 2024-06..2026-08) is what the manifest and this report describe.
