# Geobasis NRW LoD2 CityGML building vertex easting float64 development

## Outcome

Accepted `geobasis_nrw_lod2_citygml_building_vertex_easting_f64` from the official Geobasis NRW (Bezirksregierung Köln) LoD2 3D building model, published as 1 km CityGML 1.0 tiles on OpenGeodata.NRW.

This family is related to the accepted 32-bit `tudelft_3dbag_v20250903_cityjson_vertex_mm_i32`, which also holds lidar-reconstructed LoD2 building vertices. It differs in three ways:

- **Producer:** a different producer and country.
- **Encoding:** CityGML restates every vertex in each ring that uses it, where CityJSON keeps one shared vertex list.
- **Representation:** absolute projected eastings parsed from 3-decimal text to IEEE binary64, where 3DBAG stores quantized int32 offsets.

Novelty kind: new content in a known modality, at 64 bits.

## Source and rights

- **Source:** https://www.opengeodata.nrw.de/produkte/geobasis/3dg/lod2_gml/lod2_gml/
  - 35,022 tiles, 219,586,150,915 bytes.
  - All tiles are timestamped 2026-05-26.
  - The listing is published as `index.json`.
- **Selection:** sort all tiles by name, keep tiles of at least 1,000,000 bytes (21,392), then take every 100th starting with the first.
  - Result: 214 tiles, 2,236,469,123 bytes, 1.52-67.5 MB each.
  - `sources.tsv` pins size, timestamp, ETag and sha256 for every tile.
- **License:** Datenlizenz Deutschland – Zero – Version 2.0 (dl-de/zero-2-0).
  - Evidence: `lizenzbedingungen_geobasis_nrw.pdf` (Stand 3/2020, sha256 `313f49bd6e7ac00e1408a43c71c9a6f3c69c80e5a2426931f57a7fd8a5549dce`): "Jede Nutzung ist ohne Einschränkungen oder Bedingungen zulässig."
  - The 3D-Gebäudemodelle product page applies these terms to the LoD2 vector downloads.
- **Republication:** `download.sh` checks the live `index.json` first. It fails with an explicit REPUBLISHED / SIZE / SHA-256 MISMATCH message rather than drifting to a new release.

## Shape and conversion

- **Natural record:** one published 1 km tile file. Tiles are never merged or split.
- **Kept geometry:** every `gml:posList` on the exact path `(Building|BuildingPart)/boundedBy/{Wall,Roof,Ground}Surface/lod2MultiSurface/MultiSurface/surfaceMember/Polygon/{exterior,interior}/LinearRing`.
- **Excluded and counted:**
  - ClosureSurface rings (virtual surfaces between building parts): 94,939.
  - `lod2TerrainIntersection` LineStrings: 143,899.
- **No double counting:** `lod2Solid` contains only `xlink:href` references to the boundedBy polygons, and inline solid geometry is fatal.
- **Conversion:** `float()` of tokens 0, 3, 6, ... (easting), packed `'<d'` in document order, with no rescaling or offset. The closing vertex is kept as published.
- **Fatal checks:**
  - any other CRS;
  - any `srsDimension` other than 3;
  - unknown coordinate contexts;
  - malformed tokens;
  - eastings outside 250-600 km.
- **Omitted components:** northing is a symmetric sibling. Height is already covered at 32 bits by 3DBAG.

## Accepted output

- Primary samples: 214
- Primary values: 8,342,134
- Primary bytes: 66,737,072
- Values per sample: minimum 3,847, median 17,851, maximum 242,402
- Kept rings: 1,564,478, from 118,122 Buildings and 41,778 BuildingParts. 112 are interior rings and none are open.
- Value range: 280,844.863 to 521,001.130 m, all within the float64 binade [2^18, 2^19). Every value has at most 3 decimals.
- Whole metres: 8,360 values (0.10%). Exactly representable in float32: 66,721 values (0.80%).
- Values distinct within their own tile: 861,279 (10.3%), reflecting CityGML's per-ring vertex restatement.
- Aggregate SHA-256 of the samples concatenated in index order: `06d768b8a1cc0ba64d4d8e18673ec951f59838ced0cf9e67cfa073aa1d518178`
- Strict v2 verdict: OK.
  - Nearest family: `heasarc_nustar_mast_aspect_metrology_f64` (fdist 0.3126, d_bf 0.84, c_top3 0.92).
  - best_bf 9.10, gap_pct 3.91.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (gate median 17,699 values).
- **Verify:** `verify.sh` re-run by me succeeded. It rebuilds all 214 samples byte for byte with the independent regex scanner and re-checks every source's size and sha256.
- **Build inputs:** `build.sh` is local-only (no network imports in `nrw_lod2.py`). All 214 sha256 values are pinned, and the sizes sum to the expected 2,236,469,123 bytes.
- **Independent re-derivation:** my own iterparse script reproduced 3 tiles byte for byte (`280_5657`, `295_5628` with 242,402 values, `473_5733`). Tallying every coordinate element's ancestor path accounts for all of them: kept rings, ClosureSurface rings, terrain LineStrings and the Envelope corners.
- **Bytes:** I read 8 tiles across the selection with `struct`:
  - every value lies exactly on the mm lattice and within -38 m to +1,015 m of the tile's km easting;
  - the leading values follow the a,b,b,a,a wall-ring pattern;
  - mode share is at most 1% and zlib-9 compresses 5.9-6.6x;
  - nothing is degenerate or duplicated.
- **Rights:** I fetched the license PDF myself (sha256 matches the manifest) and the product page; both confirm dl-de/zero-2-0. No credentials appear in any script, and Address elements are not emitted.
- **Novelty:**
  - `novelty.py` (run as a patched copy in /tmp, because a malformed URL in an existing recipe crashes `normalize_url`) finds no other recipe on this host and no downstream term matches.
  - The only same-type family is the 32-bit 3DBAG recipe.
  - Same instrument_line and same archive_collection both return 0 matches.
- **Precedent:** tile- and regional-file samples are established (3DBAG quadtree tiles, HydroRIVERS regional shapefiles).
