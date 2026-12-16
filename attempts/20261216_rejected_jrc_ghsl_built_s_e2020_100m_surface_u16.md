# jrc_ghsl_built_s_e2020_100m_surface_u16

- Date: 2026-12-16
- Status: rejected
- Candidate dataset: JRC GHSL GHS-BUILT-S R2023A, epoch 2020, 100 m, World Mollweide (ESRI:54009), V1-0 producer tiles. Each tile is one 10000x10000 uint16 BigTIFF: m² of built-up surface per cell, range 0-10000, NoData 65535.
- Source: https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_S_GLOBE_R2023A/GHS_BUILT_S_E2020_GLOBE_R2023A_54009_100/V1-0/tiles/ (375 zips, 1.4M-40M each, 1.66 GiB in total, CC BY 4.0 per copyright.txt)
- Why it looked promising: It is a new quantity at native uint16 (built-up surface area), under CC BY 4.0. The source is the same host as the accepted GHS-POP f64 recipe, but a different product file. The decode path is pure stdlib.
- Failure class: material quality. The zero/fill share is too high at the natural record boundary (the producer tile).
- What happened: The screener required choosing 4 tiles whose zero+65535 share is "well under 80%". The method:
  - I fully decoded the R7_C9 tile the scout had already probed. It is 78.44% zero, 16.00% NoData and 5.56% positive, with 9,337 distinct values and max 10000. Its 14.67 MB of LZW data costs about 2.45 bytes per positive cell, and this held from 2.43 to 2.92 across block-density bins.
  - The GeoTIFF is the first member of each zip (deflate), and its IFD sits at offset 16 with TileOffsets/TileByteCounts (LONG8) inside the first 26 KB. A 64 KiB head range of each zip therefore gives all 1,600 block byte counts.
  - I head-probed the 13 largest zips and estimated the positive share from block sizes. The estimator was calibrated on R7_C9: 0.055 estimated against 0.0556 measured.
- Evidence: Estimated fill (zero+NoData), clamped per block. Columns are three calibrations in bytes per positive cell: 2.45 is measured; 2.1 is implied by the largest blocks (~140 KB at full density); 1.9 is optimistic.

  | Tile | 2.45 | 2.1 | 1.9 |
  |---|---|---|---|
  | R5_C11 | 0.828 | 0.799 | 0.778 |
  | R5_C29 | 0.835 | 0.808 | 0.788 |
  | R4_C19 | 0.840 | 0.813 | 0.794 |
  | R6_C29 | 0.843 | 0.817 | 0.798 |
  | R7_C26 | 0.876 | 0.856 | 0.841 |
  | R4_C20 | 0.880 | 0.860 | 0.845 |
  | R10_C22 | 0.881 | 0.861 | 0.847 |
  | R6_C26 | 0.883 | 0.864 | 0.849 |
  | R5_C12 | 0.888 | 0.869 | 0.855 |
  | R6_C25 | 0.898 | 0.881 | 0.869 |
  | R9_C22 | 0.916 | 0.902 | 0.892 |
  | R7_C27 | 0.919 | 0.906 | 0.896 |

  Median block sizes in the densest tiles are 13-23 KB, about 14% positive cells. Ocean is encoded as 0, not NoData, so the zero share alone stays close to the fill share. These are the densest tiles worldwide (ranked by zip size). No 4-tile set reaches "well under 80%", and every kept tile would trip the gate's warning for a single value at 80% or more.
- Logs: Probe scratch is under /tmp/autocollect/jrc_ghsl_built_s_e2020_100m_surface_u16/ (heads/*.head, est.py, realtest.py). The staged decoder is at staging/jrc_ghsl_built_s_e2020_100m_surface_u16/scripts/ghsl_built_s.py: it passes a synthetic LZW + classic/BigTIFF uint16 self-test, and its build and ref LZW decoders give the same SHA-256 (218f2f9c…) on the real R7_C9 tile. The draft recipe is incomplete: manifest.toml, README.md and sources.tsv were never written. The JRC /ftp/ backend was intermittent during probing: TLS connected, then requests hung 100-300 s with no reply, recovering after about 10-20 min.
- Decision: Rejected. The only non-shard natural record is the 1000 km producer tile, and at that boundary even the best tiles are about 80-84% zero. Cropping to dense urban windows would be preparation, not collection. Other epochs repeat the same cells, and sibling GHSL products (BUILT-V, BUILT-H, NRES) share the same footprint sparsity.
- Retry conditions: Retry if the policy explicitly accepts whole tiles with a ~80-84% zero share (judge waiver of the fill warning). Also retry if JRC publishes an official denser natural record of BUILT_S at uint16, such as per-city or per-FUA raster extracts. In either case, reuse the staged decoder and select R5_C11, R5_C29, R4_C19 and R6_C29 (~165 MB of zips, 800 MB of output).
