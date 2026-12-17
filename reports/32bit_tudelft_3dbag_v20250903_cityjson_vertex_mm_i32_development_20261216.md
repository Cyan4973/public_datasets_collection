# 3DBAG CityJSON tile vertex int32 development

## Outcome

Accepted `tudelft_3dbag_v20250903_cityjson_vertex_mm_i32` from the official 3DBAG release v2025.09.03 object storage.

This is the first 3D building-model family in the corpus. Each sample is the shared, quantized vertex list of one 3DBAG quadtree tile. The buildings are reconstructed by geoflow from BAG footprints and AHN airborne lidar. The vertex components are emitted as two single-component series:

- vertex height Z: piecewise constant, with ground, eave and ridge levels repeated per building, plus the LoD0 footprint level at 0 m NAP;
- vertex easting X: the in-tile offset from the tile centre.

Northing is left out as a symmetric sibling of easting. The `boundaries` vertex-index topology is left out as an index stream.

Nearby families exist (Google Open Buildings f32 footprints, Protomaps building coordinates i16, OSM densenode e7 i32, LAS X/Z i32). None of them holds polyhedral 3D building vertices on a 1 mm lattice. Strict v2 measured STRONG for both series and flagged no clones.

## Source and rights

- Source: `https://3dbag.fsn1.your-objectstorage.com/v20250903/`, the public object storage linked from https://3dbag.nl/en/download.
- Tile index: `tile_index.fgb`, 3,330,872 bytes, SHA-256 `aef4d4b259692a4a5f8303187ad07dc202c2086a14186f17d8373e47d24d4fb9`, 8,941 leaf tiles.
- Tiles: 640 `<L>-<X>-<Y>.city.json.gz` objects, 819,191,221 bytes. Each is pinned in `sources.tsv` by byte size, S3 ETag MD5 and the official `cj_sha256` from the index.
- License: CC BY 4.0.
  - The release `metadata.json` `resourceConstraints` links `http://creativecommons.org/licenses/by/4.0/` with the attribution "3DBAG door de 3D geoinformation onderzoeksgroep (TU Delft) en 3DGI", and the abstract says "De 3DBAG is open data".
  - https://docs.3dbag.nl/en/copyright/ states: "3DBAG by 3D geoinformation research group and 3DGI is licensed under CC BY 4.0 … This includes all downloadable data files and data distributed through web services."
  - Credit: "© 3DBAG by tudelft3d and 3DGI".
- `metadata.json` is checked for edition and license href on every download; its bytes are not pinned.

## Shape and conversion

- One natural record is one 3DBAG quadtree leaf tile: one gzipped CityJSON 2.0 file with one shared vertex list.
- Selection: the 8,941 index features in packed Hilbert R-tree leaf order, taking index `(2i+1)*8941//1280` for i = 0..639.
  - Levels: 10:77, 9:281, 8:192, 7:85, 6:4, 5:1.
  - The selection spans the Netherlands: RD x 22.6–267.6 km, y 307.9–606.9 km.
  - `check-index` re-derives the selection on every download, build and verify run.
- Decode: `gzip.decompress` then `json.loads`. The build asserts CityJSON 2.0, `transform.scale = [0.001]*3`, EPSG:7415, metadata version v2025.09.03 and all-int32 vertices.
- Output: the native integer vertex components, written unchanged as little-endian int32 in source order, with no dedup, sorting or re-offsetting. The per-tile `transform.translate` goes into `samples.jsonl` and `tile_stats.json` as metadata only.
- Width note (Z):
  - The translate sits at mid-height, so Z is symmetric around 0.
  - 565 of 640 tiles (94.4% of values) fit in int16. 75 tiles (5.6% of values) exceed it, up to ±102,506 (18 bits).
  - CityJSON stores JSON integers with no narrower native type, and int32 is the smallest standard width that holds the range. So Z is partly hollow but not widened.
- Width note (X): ±4,024,793. 94.6% of values need more than 16 bits; it is a 20–23-bit signal.

## Accepted output

- Tiles: 640
- Primary samples: 1,280 (640 per series)
- Primary values: 69,138,906 (34,569,453 per series)
- Primary bytes: 276,555,624 (138,277,812 per series)
- Values per sample: minimum 68, median 46,411, maximum 143,300. 11 rural tiles have fewer than 1,000 values.
- `vertex_z_mm_i32`: global range −102,506..102,506; median per-tile max |z| 15,691; median distinct values per tile 7,896.
- `vertex_x_mm_i32`: global range −4,024,792..4,024,793; median per-tile max |x| 522,851; median distinct values per tile 12,056.
- Strict v2: STRONG.
  - Z: best_bf 4.65, nearest fdist 0.650 (sofia_hawc_plus_raw_sq1_feedback_i32), gap −3.23%.
  - X: best_bf 3.82, nearest fdist 0.345 (gleif_entity_creation_days_i32), gap −29.96%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings. Primary: 69,138,906 values, 276,555,624 bytes, 1,280 samples, median 46,411, widths [32].
- `verify.sh`, run by the judge: exit 0.
  - Index re-derivation and all 640 source SHA-256 checks passed.
  - The independent `struct.pack` re-decode matched for all tiles, and `manifest_ok` was printed.
- Independent decode: my own gzip+json decode, written without `bag3d.py`, of tiles 7/976/832 (68 vertices), 9/560/624 (143,300) and 6/544/1184 (175) matched the Z and X sample bytes exactly.
  - All vertices are referenced by `boundaries`.
  - CityObjects are Building/BuildingPart only, with LoD 0, 1.2, 1.3 and 2.2.
  - LoD0 vertices dequantize to 0 m NAP.
- Full-census bit usage: Z 94.40% ≤16 signed bits and 100% ≤18; X 5.36% ≤16, 74.5% ≤20, 99.6% ≤22. No value exceeds int24.
- Tile index: 8,941 features, and no two tiles overlap (all pairs checked).
- Scripts: `build.sh` and `bag3d.py` contain no network calls and no credentials, and the build reads only `.data/downloads`.
- Novelty:
  - `novelty.py --terms` matched only this candidate.
  - `novelty.py --url` crashed inside the tool on an existing corpus URL ("Invalid IPv6 URL"), so URL and host overlap was checked by grepping `datasets/`, `staging/`, the registry and the ledger: no 3DBAG, CityJSON or object-storage hits.
  - `--type/--instrument/--archive` returned 0 members.
- Rights: I read the license in the downloaded `metadata.json` and on the 3DBAG docs copyright page.
