# Copernicus DEM GLO-30 editing-mask (EDM) uint8 development

## Outcome

Accepted `aws_copernicus_dem_glo30_editing_mask_codes_u8`. Each sample is one whole Copernicus DEM GLO-30 Public 1x1-degree tile of the Editing Mask (EDM). The EDM is the producer's per-pixel uint8 code for the last terrain or hydro editing operation applied to the TanDEM-X WorldDEM height. The codes are: 0 void, 1 not edited, 2 infill, 3 interpolated, 4 smoothed, 5 airport, 6 raised negative, 7 flattened, 8 ocean, 9 lake, 10 river, 11 shoreline, 12 morphed, 13 shifted.

This is the first Copernicus DEM layer in the corpus, and the first DEM editing-provenance quantity, at any width. Categorical geo rasters are already a known modality (Sentinel-2 SCL, ESA WorldCover, MRMS PrecipFlag, SUVI thematic maps, geomorphons). Novelty is therefore `new_quantity`.

## Source and rights

- Bucket: AWS Open Data `copernicus-dem-30m` (eu-central-1, Sinergise). It is read over anonymous HTTPS and is not requester-pays. It holds the COG conversion of COP-DEM_GLO-30-DGED; objects are LastModified 2022-05-09.
- Selection provenance: `tileList.txt`, 1,110,900 bytes, MD5/ETag `637fe75ddf7615ba853dd83caf05cd82`, SHA-256 `10604e30...16dc`, 26,450 tiles.
- Data objects: 26 `<tile>_DEM/AUXFILES/<tile>_EDM.tif`, 6,649,751 bytes in total. Each is pinned by size and MD5 (the single-part S3 ETag); SHA-256 is recorded at download time.
- Licence: `INFO/eula_F.pdf` (117,522 bytes, SHA-256 `32049914c37f14e7d53b48d13d74a49e77c030236e2acc7a0df426f9344feba2`), the "Licence for Copernicus DEM instance COP-DEM-GLO-30-F Global 30m Full, Free & Open".
  - The preamble makes the data available "on a free basis for the general public".
  - Art. 3: worldwide, without limitation in time.
  - Art. 4: reproduction, distribution, communication to the public, adaptation and modification.
  - Art. 5: free of charge.
  - Art. 6(b) attribution and Art. 6(c) no-liability sentences are reproduced verbatim in the README and manifest.

## Shape and conversion

- Natural record: one complete full-resolution tile raster (IFD 0). COG overviews are never used.
- Decoder: pure stdlib. It checks the GDAL ghost header (IFDS_BEFORE_DATA, uint32 block leaders, 4-byte trailers) and the IFD0 layout: 8-bit, SampleFormat 1, Deflate, predictor 2, 1024x1024 tiles, NewSubfileType 0. Each tile is inflated to exactly 1 MiB. The predictor is undone over the full padded 1024-byte row, and edge tiles are cropped.
- Codes are emitted unchanged, as row-major raw uint8.
- Policy:
  - Any value outside 0..13 is fatal.
  - A tile fails if its dominant code covers ≥ 0.80 of its pixels or it has fewer than 4 distinct codes.
  - Duplicate rasters are rejected.
- Selection (authoring time, `discover.sh`):
  - Walk tileList.txt with stride 50, giving 529 candidates.
  - Decode the smallest overview of each candidate. Keep it if the dominant code covers ≤ 0.75, at least 4 codes appear, and all values are in the table.
  - 26 pass, and all 26 are taken.
  - This screen drops near-constant inland (code 1) and open-sea (code 8) tiles. The result is coast-heavy, which the README states.
- Shapes (rows x cols): 12 x 3600x3600, 1 x 3600x2400, 9 x 3600x1800, 3 x 3600x1200, 1 x 3600x720. Column count follows the latitude band, so ground spacing stays near 30 m.

## Accepted output

- Primary samples: 26 (series `edm_code_u8`)
- Primary values / bytes: 238,032,000
- Sample size: 2,592,000 to 12,960,000 values (median 7,560,000)
- Download: 7,878,173 bytes, of which 6,649,751 are EDM COGs
- Realized codes: 1-13 (none is 0)
- Aggregate shares: 1 = 47.61%, 8 = 47.00%, 2 = 2.42%, 9 = 2.39%, 4 = 0.32%, 10 = 0.16%, 3 = 0.08%, 11 = 0.02%; 5, 6, 7 and 13 are trace
- Per-tile dominant share: 0.526 to 0.746. Distinct codes per tile: 6 to 10.
- Compressibility: zlib-6 64.4x and xz-1 69.6x overall; zlib ranges from 10.8x (N27E092) to 567x (N69W141) per tile
- Aggregate decoded SHA-256 (index order): `53e1707e19f62caae1a0b863b5b6c8553a281e9f9edf01fa3b2a2c694d227d05`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** ran `verify.sh` myself: `verify ok samples=26 bytes=238032000`. This includes the selftest, the source MD5 re-check, a primary re-decode with byte equality, and an independent decode of every 1024x1024 tile.
- **Local-only build:** confirmed that build.sh and verify.sh make no network calls.
- **Bytes:**
  - Read all 26 samples and recomputed the histograms. Only codes 1-13 occur.
  - ASCII renders show plausible real geography: the Gulf of Paria / Orinoco coast at N10W064, and code-2 infill and code-4 smoothing patches in the Bhutan Himalaya at N27E092.
  - Samples are whole tiles with no concatenation, and there are no duplicate digests.
- **Compressibility in context:** EDM at zlib 64x falls within the range of accepted categorical rasters. On 5-sample probes I measured SUVI thematic map 108x, MRMS PrecipFlag 94x, MODIS fire mask 96x, ESA WorldCover 29x and SHARP masks 28x.
- **Rights:** extracted the text of the pinned eula_F.pdf, whose SHA-256 matches the manifest, and confirmed Arts. 3-6. The README and manifest carry the notices verbatim. No credentials appear in any script.
- **Novelty:**
  - novelty.py term search and `--type/--instrument/--archive` find no Copernicus DEM recipe, registry row, ledger row (other than this candidate) or downstream entry. The only other hit is a mention in the GWA recipe.
  - `--url` crashes on an existing recipe URL (a tool bug), so I grepped datasets/, staging/, the registry and the ledger by hand.
- **Strict v2:**
  - Verdict OK. The nearest family is local `noaa_goesr_suvi_l2_thematic_map_feature_class_u8`, at fdist 0.222.
  - No redundant, sibling, fill or interleave flags (mode share 0.719).
  - Caveat: the reported best_bf of 28,340 (top op `zl.constant`) is an artifact. Only one of the centered 1 MiB slices is constant (N47W059). zl.constant succeeds only there, and strict_v2 takes the per-op median over successful files only, so that single value becomes best_bf and inflates d_bf.
  - The non-clone verdict rests on fdist ≥ 0.15, so the artifact does not change the outcome.
- **Room for improvement (not blocking):** 26 samples is above the ~20 guidance, and the output is above 100 MB. About 1,300 tiles in the source would pass the screen, so a later stride-25 walk (~50 tiles) could add regional and code diversity.
