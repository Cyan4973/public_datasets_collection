# ARPA-I INSIGHTS Geiger-mode lidar intensity uint16: development report

## Outcome

`arpa_i_insights_geiger_lidar_point_intensity_u16` is accepted. It holds the native LAS `Intensity` field of complete ARPA-I INSIGHTS L3 dissemination tiles. The tiles come from a Geiger-mode (single-photon APD array) airborne lidar flown in June 2025 by MIT Lincoln Laboratory for U.S. DOT ARPA-I, over the Salt Lake City and Denver freeway corridors.

**How it differs from existing families:**
- **Linear-mode lidar intensity u16 recipes.** Three exist locally: `dc_lidar_2015_intensity_u16`, `ign_lidarhd_terrainmapper_intensity_u16` and `noaa_ngs_potomac_topobathy_vq880g_intensity_u16`. They carry quasi-continuous intensity. This sensor writes a discrete lattice of at most about 258 levels, about 46.37 apart.
- **The other Geiger-mode family.** `usgs_3dep_nc_geiger_laz_x_i32` comes from a different source and holds a different quantity: X coordinates at 32 bits.
- **Downstream.** The le-u16 corpus has no lidar intensity.

## Source and rights

- **Source:** the public AWS Open Data bucket `arpa-i-insights` (us-west-2), path `lidar/v1/data/<sortie>/Dissemination/L3_laz/*.copc.laz`.
  - Access is anonymous HTTPS; the bucket is not requester-pays.
  - The population is 82,429 tiles (861 GB) in 17 sorties.
- **Pinned subset:** 68 tiles, 560,203,263 bytes.
  - `sources.tsv` pins each tile's size, single-part ETag (MD5), LastModified and header point count.
  - `download.sh` checks size, MD5, the LAS 1.4 / PDRF 7 / 36-byte layout, the COPC and LASzip VLRs and the point count, and records SHA-256.
- **License:** CC BY 4.0.
  - AWS registry `arpa-i-insights.yaml`: "License: CC-BY-4.0".
  - VolpeUSDOT/ARPA-I_INSIGHTS_Documentation README: "**License:** CC-BY-4.0 (data), MIT (code)" and "requires no AWS credentials".
  - The README also carries "DISTRIBUTION STATEMENT A. Approved for public release. Distribution is unlimited."
- **Attribution:** Liu et al. 2026, arXiv:2612.17098, and the ARPA-I INSIGHTS dataset (Zenodo 10.5281/zenodo.25019558).

## Shape and conversion

- **Natural record:** one complete L3 COPC tile (LAS 1.4 PDRF 7, LASzip compressor 3, PDAL writer).
- **Decoding:** `tools/laz/laszip.py iter_chunks` decodes every chunk. Bytes 12–13 of each 36-byte record (Intensity, `<H`) are copied unchanged, in stored COPC octree-node order, into one little-endian uint16 `.bin` per tile.
- **Not emitted:** every other per-point field is constant in every tile: return byte 0x11, class 0, flags, scan angle, point source id, GPS time 0.0 and RGB 0.
- **Integrity checks in the build:**
  - point count, the 15 points-by-return counts and the X/Y/Z bounds, each against the header;
  - an empirical lattice rule (`scripts/lattice.py`), which checks values and never transforms them;
  - at least 40 distinct values and no value above 50%.
- **Selection:** in each of the 17 sorties, 4 tiles evenly spaced in key order among the 6–10 MB tiles (about 1.0–1.7 M points each). This excludes the 2–5 KB edge tiles. All 68 picks passed a 5-chunk decode probe (`probe.tsv`).

## Accepted output

- Primary series: `insights_geiger_intensity_u16` (uint, 16-bit, little-endian, native_numeric)
- Samples: 68 (17 sorties × 4)
- Primary values: 91,450,784
- Primary bytes: 182,901,568
- Sample size: minimum 967,140, median 1,383,394, maximum 1,630,640 values
- Value range: 47..11,961. Per-tile maxima are 3,200..11,961 and per-tile means 1,201..3,871.
- Distinct values: 79..289 per tile; 289 across the whole set, in 254 lattice sites
- Order-0 entropy: 4.80..6.95 bits per tile
- Dominant-value share: 1.7%..9.5%
- Strict v2 (driver): verdict OK.
  - Nearest family: `tr_train:air_pm25`, at fdist 0.395, d_bf 0.034 and c_top3 0.314.
  - Candidate: best_bf 2.73, top operation `zl.tokenize_numeric`, gap_pct −0.42.
  - The redundant, sibling, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed in 52 s. It re-decodes every tile through a separate struct-based extraction path and byte-compares all 68 samples. `build.sh` and its script make no network calls and fail on missing downloads.
- **Bytes, sample checks:** I decoded 7 samples with `struct` from `/tmp/autocollect/<id>/`. All showed the 47, 94, 140, 186, ... lattice. High bytes take 20–38 distinct values, so this is not an 8-bit code times 256 or 257. The level index k reaches 258, so it would not fit in 8 bits. Lag-1 repeats are only 1.4–7%.
- **Bytes, all 68 samples:**
  - The union of values is 289, in 254 sites. Site gaps are 46 or 47, plus 3 gaps of whole multiples where a level is empty.
  - That means one shared scale across all 17 sorties, with no per-sortie drift, so the series is homogeneous.
  - All 68 sha256 values are unique.
  - `ingest_stats.json` confirms constant auxiliary bytes and single returns.
- **Rights:** I fetched the AWS registry yaml and the documentation README myself; both state CC-BY-4.0 for the data. There are no credentials in any script and no personal data.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL already in the corpus ('Invalid IPv6 URL'), so I used term checks plus a grep for the host.
  - No INSIGHTS or arpa-i-insights recipe, registry row, ledger row or downstream entry exists.
  - The type, instrument and archive breadth checks found 0 overlaps.
  - Downstream le-u16 has no lidar intensity.
  - I label it `new_source`, not `new_modality`, because lidar intensity u16 already exists locally.
- **Precedent:** the shape matches the accepted `noaa_ngs_potomac_topobathy_vq880g_intensity_u16`: pinned COPC tiles evenly spaced over a size band, with native u16 Intensity in stored COPC order.
- **Minor note, not blocking:** the README's Strict v2 paragraph quotes an earlier 3-tile gate (nearest `pra_f4_307khz_mb_u16`, fdist 0.335). The driver's full-build measurement above supersedes it.
