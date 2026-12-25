# ERA5 hourly precipitation-type code uint8 development

## Outcome

Accepted `google_arco_era5_hourly_precipitation_type_code_u8`. It holds complete global hourly ERA5 precipitation-type (`ptype`) fields from Google's public ARCO-ERA5 Zarr store, stored as their native ECMWF GRIB code-table-4.201 integers in uint8.

This is new content in a known modality. Precipitation-type rasters already exist in the corpus (`noaa_mrms_conus_precipflag_codes_u8`: radar-derived, CONUS, 1 km, a different code set), and so do global NWP weather-code fields (`dwd_icon_global_nwp_significant_weather_ww_codes_u8`). ERA5 was present only as continuous float32 pressure-level fields (`weatherbench2_era5_pressure_level_fields_f32`, downstream `era5_*_f32`). This recipe adds a global reanalysis categorical diagnostic with an 86-year record and a distinct code mix. About 61% of cells carry a precipitation type because ERA5 assigns one wherever any trace precipitation falls.

## Source and rights

- Source: `gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3/precipitation_type`, served over public anonymous HTTPS from storage.googleapis.com.
- Zarr array: `<f4`, chunks `[1,721,1440]`, Blosc LZ4 clevel 5 with byte shuffle, fill NaN, `short_name = ptype`, `units = code table (4.201)`.
- Store attributes at download (2026-12-25): `valid_time_start` 1940-01-01, `valid_time_stop` 2026-09-30, `valid_time_stop_era5t` 2026-12-19.
- Download size:
  - 206 ptype chunks: 123,513,269 bytes, each 325,286–662,437 bytes.
  - 12 time chunks plus the latitude and longitude chunks: 45,377 bytes.
  - All 220 objects are pinned by size and GCS MD5 in `chunk_plan.tsv`, whose own SHA-256 is `86fb1da0ae82a49c6cdaf1900ade1439f8adc8279af5648cb8f970c8a6bf22ae`.
- Licence: CC-BY-4.0.
  - The CDS catalogue record `reanalysis-era5-single-levels` declares `"license": "CC-BY-4.0"`, with `rel=license` pointing to SPDX CC-BY-4.0 and DOI 10.24381/cds.adbb2d47. `download.sh` asserts this on every run.
  - The ARCO-ERA5 README says: "Yes, you can use our ERA5 data according to the terms of the Copernicus license" and "We thank C3S for allowing us to redistribute the data". It lists training ML models among the uses.
- Attribution: C3S / Hersbach et al., and Carver & Merose (2023).

## Shape and conversion

Each natural record is one hourly global field, which is one Zarr chunk.

1. The pure-stdlib Blosc1 decoder (`scripts/blosc1.py`) reads the frame. Flags are 0x21 (byte shuffle + LZ4), typesize 4, nbytes 4,152,960. Full blocks are split into 4 streams; the leftover block is not split. Run streams (negative csize) and raw (memcpy) streams are supported. The decoder self-tests on synthetic frames before each run.
2. The decoded bytes are unshuffled (typesize 4) and read as little-endian float32.
3. Every distinct float must lie within 1e-3 of an allowed code in {0,1,3,5,6,7,8,12}, and the float-to-code mapping must be 1:1. NaN is fatal.
4. Each value is rounded to its code and written as one uint8 per cell, in source row-major order: latitude 90→-90, longitude 0→359.75.
5. The time, latitude and longitude coordinates are checked against the coordinate chunks.

Nothing is remapped, regridded, subset or filled.

The time indices are t = 350640 + 3701·k hours since 1900-01-01, for k = 0..205. The 1940-01-01T00 hour is excluded because that chunk is all NaN fill.

## Accepted output

- Primary series: `era5_ptype_code_u8`, uint8, little-endian, `native_numeric`, role primary.
- Samples: 206, each 1,038,240 values (721 × 1440). Median sample: 1,038,240 values.
- Primary values and bytes: 213,877,440.
- Time span: 1940-01-02T00Z to 2026-07-21T17Z, 87 distinct years, all 24 UTC hours, all 12 months. Every sample precedes `valid_time_stop` 2026-09-30.
- Codes present in every sample: {0,1,3,5,6,7,8}. Code 12 (freezing drizzle) never occurs.
- Aggregate code fractions: 0 = 0.3116, 1 = 0.3928, 3 = 0.0007, 5 = 0.2640, 6 = 0.0217, 7 = 0.0082, 8 = 0.0010.
- Per-sample zero fraction is 0.267–0.362, and the dominant code covers 0.341–0.503 of a field.
- Strict v2: verdict OK. best_bf is 24.78 (top op `zl.delta_int`) and the Transformer gap is -0.11%. The nearest family is `local:jrc_edo_combined_drought_indicator_class_u8` at fdist 0.2312, d_bf 0.374, c_top3 0.476, so it is not a clone. There are no redundant series, sibling clones, fill warnings or interleave warnings.

Provenance footnotes:
- Float representation: 205 samples carry the GRIB-packed float set (1.0000458, 3.0000153, 4.9999847, 6.00003, 6.99995). The 2026-07-21 sample stores exact integers, which is also why its chunk is the smallest (325 KB). Both decode to identical codes.
- ERA5T bytes: by GCS generation timestamps, four samples (2025-04-15, 2025-09-16, 2026-02-17, 2026-07-21) were written 5–6 days after their valid time and never rewritten, so they are ERA5T-ingested bytes that ARCO declares final.
- README overstatement: the README says ten post-2023 samples are ERA5T. The other six samples from 2023-03 to 2024-11 were written 88–210 days after their valid time, which is consistent with final ERA5. ERA5T comes from the same model system, so this does not affect homogeneity.

## Judge checks

- `python3 tools/autocollect/gate.py staging/google_arco_era5_hourly_precipitation_type_code_u8` passes with no warnings.
- I re-ran `bash staging/.../verify.sh` myself: it succeeded in 52 s, re-decoding all 206 chunks with pure-Python LZ4 and checking bytes, SHA-256, index, totals and scope. build.sh only reads `.data/downloads`, and there is no network code in the build or verify scripts.
- Byte inspection with stdlib Python, 10 samples from 1940 to 2026:
  - Code sets and fractions: listed under Accepted output.
  - Runs: about 59k–69k transitions per field, a mean run of about 16.
  - Geometry: pole rows are constant; vertical and horizontal neighbours agree 0.90 and 0.94; the 0/359.75 longitude wrap agrees 0.88–0.92. This confirms the 721×1440 geometry.
  - Latitude bands are physical: Arctic winter snow, Arctic July rain and wet snow, Antarctic snow, tropical rain.
  - Samples 15 apart agree on only 49–60% of cells, so there are no near-duplicates.
- Licence: I read the downloaded CDS catalogue JSON (CC-BY-4.0) and fetched the ARCO-ERA5 README FAQ myself (Copernicus licence, redistribution by permission of C3S). No credentials appear in any script.
- Novelty: `novelty.py` crashes on a malformed URL in another recipe's scripts (`ValueError: Invalid IPv6 URL`). I re-ran it through a `/tmp` wrapper that tolerates bad URLs.
  - The ARCO bucket and the CDS path have no prior recipe.
  - `--type precipitation_type_classification` matches only MRMS PrecipFlag.
  - Instrument and archive match nothing.
  - Downstream has ERA5 only at 32-bit.
- Tooling follow-up: harden `novelty.normalize_url` against unparseable URLs.
