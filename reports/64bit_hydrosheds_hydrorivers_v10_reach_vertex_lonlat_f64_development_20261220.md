# HydroSHEDS HydroRIVERS v1.0 reach-vertex lon/lat float64 development

## Outcome

Accepted `hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64`. It contains the native float64 vertex coordinates of the HydroRIVERS v1.0 global river network (WWF / McGill University; Lehner & Grill 2013), decoded from all nine regional ESRI Shapefile PolyLine layers.

The family is distinct from the accepted HydroSHEDS rasters on the same host:

- `hydrosheds_v1_flow_direction_30s_u8` holds D8 codes.
- `hydrosheds_v1_flow_accumulation_30s_u32` holds cell counts.

This recipe holds the vectorised river-centreline geometry instead. It is new content in a known modality: GIS vector vertex coordinates at 64 bits already exist through `natural_earth_10m_geometry_xy_f64`, and lon/lat f64 families exist downstream. Strict v2 nevertheless finds no close family (verdict STRONG), so the bytes are distinct.

## Source and rights

- Source: official HydroSHEDS server `data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_<r>_shp.zip`, for r in af ar as au eu gr na sa si.
- Download size: 555,124,304 bytes for the nine zips, plus the 475,736-byte TechDoc v1.4 (555,600,040 bytes in total).
- Integrity:
  - sha256 pinned for all 10 files.
  - Backblaze SHA-1 pinned for 8 zips and the TechDoc; the af object has none.
  - Member names, methods, sizes and CRC32 pinned in `scripts/pins.json`.
- License: HydroSHEDS version 1 License Agreement (WWF), Appendix A of TechDoc v1.4 (sha256 `66d20ae9…07e4`, the same file pinned by the accepted DIR recipe).
  - The HydroRIVERS product page says: "freely available for scientific, educational and commercial use … same license agreement as the HydroSHEDS core products".
  - HydroRIVERS TechDoc v1.0 §4.1, shipped in every zip, says: "HydroRIVERS data are covered by the same License Agreement as the HydroSHEDS database … free for non-commercial and commercial use".
  - Agreement §2.1.2 forbids distributing the Licensed Materials as a stand-alone product. The repository stores only the recipe, and the README carries the Exhibit B attribution and the Lehner & Grill (2013) citation.
  - The same license is already accepted twice in the corpus.

## Shape and conversion

One sample is one regional shapefile, which is the producer's distribution unit and the whole natural population. The global zip only duplicates the regions and is not used.

Individual reaches (about 5.7 vertices each) are edges of a connected network, and basins are not contiguous in the file, so neither is a usable natural record.

Conversion steps:

1. Python `zipfile` inflates the `.shp` member and checks its CRC32.
2. Record headers are read big-endian and shape content little-endian. Shape type must be 3; null shapes, empty parts or points, non-finite values and content-length mismatches are fatal.
3. The `NumPoints` float64 (X, Y) pairs are de-interleaved into a longitude stream and a latitude stream. Values keep stored record order and stored point order (upstream to downstream).

Every value is the stored float64, unchanged. No multi-part and no single-point records occur. All vertices lie on the 1/480-degree lattice: interior vertices are 15″ cell centres and reach end points are often cell edges. Above 60°N the producer used HYDRO1k under the same 15″ grid.

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `reach_vertex_lon_f64` | 9 | 48,292,662 | 386,341,296 |
| `reach_vertex_lat_f64` | 9 | 48,292,662 | 386,341,296 |

| region | records | vertices per series | lon distinct | lat distinct |
|---|---|---|---|---|
| af | 1,527,551 | 9,470,800 | 33,141 | 34,496 |
| ar | 324,078 | 1,849,947 | 54,917 | 14,496 |
| as | 1,428,959 | 7,963,954 | 43,021 | 26,174 |
| au | 836,472 | 4,239,726 | 38,148 | 31,565 |
| eu | 938,544 | 6,187,997 | 42,853 | 31,479 |
| gr | 137,088 | 770,810 | 22,734 | 11,121 |
| na | 986,463 | 5,996,906 | 40,716 | 26,444 |
| sa | 1,620,963 | 7,597,099 | 22,675 | 32,748 |
| si | 677,765 | 4,215,423 | 57,950 | 16,131 |

- Total: 18 samples, 96,585,324 values, 772,682,592 primary bytes.
- Sample sizes: minimum 770,810 values (gr), median 5,996,906, maximum 9,470,800 (af).
- Maximum single-value fill: 0.0006.
- Cell-edge share: 4.3–7.8% of vertices.

Strict v2 (driver):

| series | best_bf | gap_pct | nearest family | fdist |
|---|---|---|---|---|
| lon | 11.77 | −1.33 | sensorless drive diagnosis feature 048 | 0.52 |
| lat | 17.21 | +3.32 | USGS NWIS dissolved oxygen | 0.33 |

There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `gate.py` myself. Result: PASS with no warnings, and the totals above.
- **Verify:** I ran `verify.sh` myself. Result: exit 0 and `verify ok samples=18 primary_bytes=772682592`. The verifier walks each `.shp` through the `.shx` offsets, cross-checks the `.dbf` record count, compares every sample byte for byte, and re-checks the index sha256 and min/max and the manifest totals.
- **Provenance:** the sha256 values in `download_plan.tsv` match `pins.json` and the manifest for all 10 files. `build.sh` and `verify.sh` read only local zips; no network calls and no credentials.
- **Independent decode:** my own minimal decoder, which walks the record headers and slices bytes, re-read `HydroRIVERS_v10_gr.shp`. Both gr samples matched byte for byte (770,810 values each). The gr points per record range from 2 to 125, with 51,458 two-point reaches.
- **Bytes** (gr, au, si fully characterised; gr, af, ar residues measured over whole files):
  - Ranges match each region's geography.
  - At most 0.003% of values are float32-exact.
  - 90–97% of vertices are on cell centres (odd k).
  - Deltas are dominated by 0, ±2 and ±4 lattice units.
  - The maximum residue from k/480 is 1.9e-12 deg.
  - The number of distinct float values equals the number of distinct lattice indices, so the residue is a deterministic export artifact and the stored f64 is the native, honest width (the Shapefile format mandates float64).
- **Rights:** I read the product page (WebFetch), Appendix A of TechDoc v1.4 (§2.1.1, §2.1.2 and the stand-alone clause), and HydroRIVERS TechDoc v1.0 §4.1 extracted from the gr zip.
- **Novelty:** the repo `novelty.py` crashes on a malformed URL elsewhere in the corpus, so I ran a copy in `/tmp` that skips URLs it cannot parse. Results:
  - Same-host matches are only the DIR and ACC rasters.
  - `gis_vector_geometry` at 64 bits already exists (Natural Earth), so the label is `new_content_same_modality`, not the card's `new_modality`.
- **Documentation errors (not blocking):** the manifest description, the lon `semantic_meaning` and the README state the residue as "~1e-10 deg" or "about 6e-10 deg". The measured value is at most 2e-12 deg; the card's figure was in lattice units. The README's "5–10 %" cell-edge share is 4.3–7.8% in the build log. Neither affects the data or the conclusions.
