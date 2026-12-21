# JRC EDO Combined Drought Indicator uint8 development

## Outcome

Accepted `jrc_edo_combined_drought_indicator_class_u8`: native uint8 Combined Drought Indicator (CDI) class codes from the Copernicus European Drought Observatory (JRC), product version 4.1.0. One sample is one complete dekadal (10-day) map over Europe.

This is the corpus's first drought indicator. It is a new quantity inside an existing modality: u8 ordinal or categorical class rasters already include the NOAA CRW bleaching alert level, the DWD fire-danger level, Köppen-Geiger, WorldCover and sea-ice type. Strict v2 rates it OK. The nearest family is `janelia_hemibrain_tissue_type_mask_512nm_u8` at fdist 0.2707 and d_bf 1.30, which is not a clone. Best depth-3 ratio is 36.0 (zl.delta_int) and the Transformer gap is -5.52%.

## Source and rights

- Source: https://drought.emergency.copernicus.eu/data/Drought_Observatories_datasets/EDO_Combined_Drought_Indicator/ver4-1-1/
- Files: `cdinx_m_edo_<YYYY>0101_<YYYY>1221_t.zip` for 2012..2025, 14 zips, 48,207,914 bytes.
- Pins: `sources.tsv` lists 532 members with CRC32, compressed and uncompressed size, plus each zip's size. The observed zip sha256 values are logged to `SHA256SUMS.observed`. The 2024 sha256 `5fa059e0…` matched between authoring and the driver's download.
- License: CC BY 4.0, attribution "(c) European Union, Joint Research Centre", with changes indicated. The evidence:
  - `copyright.txt` in the folder (fetched by the judge) and in every zip (CRC pinned);
  - the JRC data catalogue entry `afa8a5ee-5473-439a-b062-ffdaedc38b2d`;
  - the live GDAL metadata (`09_LICENSE`, `10_CITATION_STATEMENT`) of every TIFF.
- Caveat: each TIFF also holds an orphaned earlier GDAL metadata block at offset 574, left behind when the IFD was rewritten. It contains an older "non-commercial" citation statement. Tag 42112 points only to the newer CC BY 4.0 block, so the older statement is superseded and none of it reaches the output.

## Shape and conversion

- Each map is a classic little-endian TIFF: 1824x1200, uint8, LZW, 8x5 tiles of 256x256, EPSG:4326, upper-left corner (-25, 72), 1/24-degree cells, GDAL_NODATA 8.
- Decode path:
  1. stdlib `zipfile`, with a CRC check;
  2. a `struct` parse of the IFD;
  3. a pure-Python TIFF-LZW decode of each tile, which must give exactly 65,536 bytes and end at EOI;
  4. paste the tiles in place and crop the right and bottom padding;
  5. check the sum against `32_CHECKSUM_VALUE`;
  6. write the raster row-major, north to south.
- Codes 0..8 are unchanged: 0 no drought, 1 Watch, 2 Warning, 3 Alert, 4 to 6 recovery states, 7 no data inside the domain, 8 outside the domain.
- Selection: the dekad starting on the 11th of each month. All 504 v4.1.0 dekads would be 1.10 GB, over the cap. Only final `z01` files are used.
- Excluded: the 2026 zip, because its name moves as dekads are added and its v4.1.1 part has a different fAPAR satellite.

## Accepted output

- Samples: 168, from 2012-01-11 to 2025-12-11
- Values and bytes: 367,718,400, at 2,188,800 per sample
- Union histogram for codes 0..8: about 89.6M, 11.4M, 24.9M, 4.3M, 6.8M, 2.1M, 0.8M, 0, and 227.9M (code 8)
- Code 8: a fixed mask of 1,356,303 cells, 61.97%, identical in all maps; code 7 is absent
- Aggregate decoded SHA-256 (samples concatenated in sorted order): `60591b9f986f5a11252c0db3ba6375589981759382682d5c2d27d890ab89a824`

## Judge checks

- `gate.py` passes with no warnings. I ran `verify.sh` myself and it passed in 49 s: the reference bit-serial decoder gives byte-identical output, all 168 GDAL checksums match, the outside mask is identical, there are no duplicates, and the manifest totals match.
- Bytes, read with stdlib Python:
  - all files are 2,188,800 bytes with values only in 0..8;
  - the in-domain share of code 0 ranges from 0.39 to 0.88;
  - there are 34k to 157k value changes per map in raster order;
  - consecutive months share a median 70% of in-domain cells (range 52-86%), so they are not near-duplicates;
  - an ASCII render shows Europe north-up, with the 2022 drought belt visible.
- Metadata tally over all 168 TIFFs: one value each for 28_PRODUCT_VERSION 4.1.0, final status, 29_SW_VERSION v2.1.1, 34_RUN_IMG_REF, grid, extent and legend. Every map was produced in 2026-02, and every source_key is under ver4-1-0.
- License: checked three ways, as listed above. Tag 42112's offset confirms which metadata block is live.
- Novelty:
  - `novelty.py --url` crashes inside its own URL normalization, so I relied on terms plus a manifest grep for the host, `cdinx` and `EDO_Combined`, which found no prior recipe;
  - the type, instrument and archive checks each return 0;
  - nothing turned up in the downstream corpus.
- Minor documentation slip, not blocking: the README's caveat says "9 symbols, 7 used". In fact 8 codes appear (0..6 and 8). The manifest semantics are accurate.
