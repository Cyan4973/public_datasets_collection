# NREL InSPIRE agrivoltaic ground-irradiance float64 development

## Outcome

Accepted `oedi_inspire_agrivoltaic_ground_irradiance_f64` from the public NREL InSPIRE "U.S. Agrivoltaics Irradiance Database" v1.0 on the OEDI S3 data lake.

The family is simulated hourly irradiance reaching the ground under and between the rows of a ground-mounted agrivoltaic PV array. It is recorded at 10 positions across the inter-row space, so each hour is a 10-point across-row shading profile.

It is a new quantity in a known modality. The local corpus already has hourly surface shortwave irradiance at 32-bit (`open_meteo_hourly_shortwave_radiation`) and daily POWER solar fluxes at 64-bit (`nasa_power_daily_solar_flux`). Neither has the under-array, row-shaded field with a spatial inner axis. Measured breadth (zlsim) is OK: the nearest family is `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64` at feature distance 0.0497 with compression loss 0.1361, so it is not compression-equivalent.

## Source and rights

- Source: OEDI submission 8568, "U.S. Agrivoltaics Irradiance Database", DOI 10.25984/3363762. Published 2025-11-05 by NREL / InSPIRE (Ovaitt, Ford, Lepley, Fields, Doubleday, Kinzer, Macknick).
- Store: `s3://oedi-data-lake/inspire/agrivoltaics_irradiance/v1.0/configuration_01.zarr`, zarr v2, served by anonymous HTTPS. Objects were last modified 2026-02-19.
- Array: `ground_irradiance`, `<f8`, shape [523385 gid, 8760 time, 10 distance], chunks [40, 8760, 10], Blosc1 LZ4 clevel 5 with byte shuffle, fill NaN. Time is `hours since 2001-01-01`.
- License: CC BY 4.0. The submission's JSON-LD declares `"license": "https://creativecommons.org/licenses/by/4.0/"`, the license badge links to the same deed, and the S3 data lake is the submission's data resource. The page's generative-AI terms belong to the site's chatbot, not to the data.
- Download: 22 objects, 151,703,369 bytes. They are the two `.zarray` files, 8 `gid` chunks and 12 `ground_irradiance` chunks. Exact sizes and S3 ETags (8 MiB multipart MD5) are pinned in `sources.tsv`, plus SHA-256 for the metadata and gid files.

## Shape and conversion

The natural record is one NSRDB grid point (gid): its full simulated year as a C-order [8760 hours, 10 positions] float64 slab (87,600 values, 700,800 bytes). The slab is written unchanged, with no transpose, rounding or scaling.

Decoding steps:

1. A pure-stdlib Blosc1 frame parser reads the header and block-offset table. Each block holds 8 split streams, or 1 for the short final block, which this writer leaves unsplit.
2. Each stream is LZ4-block-decoded.
3. The inverse 8-byte shuffle is applied.

The decoder requires every block to consume exactly its byte range.

Scope:

- Chunks are taken at a fixed stride, k = 545 + 1090·i for i = 0..11, out of 13,085 (165.5 GB store). This spans NSRDB gids 157,188 to 1,174,398.
- All 40 rows of each chunk are candidates.
- A gid containing any NaN would be dropped; none was.
- Night zeros (exact 0.0) are physical and kept, because the hourly lattice is fixed.
- Excluded: the store's other variables (NSRDB inputs `ghi`, `dni`, `dhi`, `temp_air`, ...; SAM outputs `poa_front`, `poa_rear`, `celltemp`, ...) and the other 10 array configurations.

## Accepted output

- Chunks: 12 of 13,085
- Primary samples: 480 (0 NaN gids dropped)
- Values per sample: 87,600 ([8760, 10])
- Primary values: 42,048,000
- Primary bytes: 336,384,000
- Gid range: 157,188 – 1,174,398 (12 regional clusters of 40 gids)
- Zero fraction per sample: 0.508 / 0.516 / 0.524 (min / median / max)
- Per-sample maximum: 941.4 – 1105.6 W/m²; no negative, NaN or infinite values
- Width honesty: 0 of 1,920,000 checked nonzero values are float32-exact, and 0 have their low 29 mantissa bits all zero
- Compression of one sample: zstd -19 gives 2.19x, xz -9 gives 2.27x
- Aggregate SHA-256 of the samples concatenated in index order: `ec5cd734774ab750c1ff692eda215f36775ec4630bdcb215ae01ae6051aeb7e9`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/oedi_inspire_agrivoltaic_ground_irradiance_f64` passed with no warnings: 42,048,000 values, 336,384,000 bytes, 480 samples, median 87,600 values.
- **Verify:** I re-ran `bash staging/.../verify.sh`; it exited 0 and reproduced the totals, zero fractions and width-honesty counts above. `build.py` reads only `.data/downloads/<id>/` and `sources.tsv`. The scripts contain no credentials.
- **Independent decode:** I wrote a separate Blosc parser that wraps each LZ4 stream in a legacy LZ4 frame and decodes it with `/usr/bin/lz4`, then does its own unshuffle. It matched the SHA-256 of all 40 samples in chunk 9265 and all 40 in chunk 2725, both in the index and on disk. These are in addition to the builder's cross-check of chunks 545, 7085 and 12535. All headers are flags 0x21, typesize 8, nbytes 28,032,000, with 27 blocks and an unsplit 769,024 B final block.
- **Physics:** A mid-year afternoon shows the PV-row shadow sweeping across the 10 positions (about 1000 W/m² in sun vs about 30 W/m² in shade), followed by exact night zeros. The annual per-position means are symmetric and peak mid-row in all 12 chunks.
- **Near-duplicates:** Adjacent gids in a chunk correlate at r 0.92–0.99, but almost none of their nonzero values are exactly equal. 31–65% of daytime values differ by more than 5%, and the mean relative absolute difference is 7–28%. Gids from different chunks correlate at r 0.68–0.83. This is spatial correlation, not duplication. verify also rejects identical SHA-256s.
- **Metadata probe:** `.zmetadata` confirms the time units (`hours since 2001-01-01`, 8760 steps) and the 10-position distance axis. `distances_m` is stored per gid, so positions are fractional stations across each site's pitch: same quantity, same generator.
- **Rights:** I fetched the submission page myself and confirmed the CC BY 4.0 JSON-LD and badge for this DOI and S3 resource.
- **Novelty:** `novelty.py` with the inspire URL and submission URL matches only the same host (ResStock, a different dataset). Hits for 'inspire' are INSPIRE-HEP. 'agrivoltaic' and 'ground_irradiance' have no matches. `--type/--instrument/--archive` gives 0/0/0. Related irradiance families are noted in the Outcome.
