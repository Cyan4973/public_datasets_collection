# NOAA GFS 0.25-degree Haines Index uint8 development

## Outcome

Accepted `noaa_gfs_pgrb2_0p25_haines_index_u8`. Each sample is one complete NOAA Global Forecast System (GFS v16, NCEP FV3) Haines Index field (`HINDEX:surface:24 hour fcst`, the Lower Atmosphere Severity Index, integer classes 2..6) on the full 0.25-degree 1440 x 721 global grid. Every field is the 24-hour forecast of the 00 UTC cycle, taken every 10th day from 2021-04-01 to 2025-12-26. This is model forecast output, not observation.

The family is new to the corpus as a quantity: the first NWP fire-weather stability index, and the first GFS atmospheric pgrb2 field at any width. The only other recipe on the same bucket, `noaa_gfswave_ww3_station_2d_spectra_f32`, uses a different product and shares no files.

## Source and rights

- Source: public NODD bucket `s3://noaa-gfs-bdp-pds` (anonymous HTTPS, us-east-1). Files are `gfs.<yyyymmdd>/00/atmos/gfs.t00z.pgrb2.0p25.f024` plus their `.idx` sidecars.
- Selection: the single HINDEX message is located by parameter name in the `.idx` and range-fetched. Byte offset, length and sha256 are pinned for all 174 days in `scripts/plan.tsv`; no day was missing.
- Messages: 35,649,888 bytes in total (196,537 .. 211,291 per message). On-disk download including `.idx` and check files: 42,982,501 bytes.
- License: the AWS Open Data Registry entry `noaa-gfs-bdp-pds.yaml` says "NOAA data disseminated through NODD are open to the public and can be used as desired". It asks for attribution and forbids implying endorsement or presenting modified data as unaltered. The manifest and README quote it, credit NOAA/NCEP, and identify the 255 fill as an addition.

## Shape and conversion

- Natural record: one GRIB2 message, i.e. one GFS run, one forecast hour and one field.
- Decoding: a pure-stdlib section walker with template 5.3 (complex packing, order-2 spatial differencing, 1-octet extra descriptors). R = 2.0, E = 0 and D = 0 are asserted, so class = 2 + X, with nothing rescaled.
- Asserted per message:
  - discipline 2, centre 7/0, operational forecast, reference `<date> 00:00`
  - section 3 byte-identical to grid 3.0 (1440 x 721, 90N..90S, 0..359.75E, scan 0x00)
  - product 4.0 with parameter 2/4/2 (Haines Index), generating process 96, 24 h forecast
  - explicit bitmap whose popcount equals the section-5 point count
- Layout: values are placed through the section-6 bitmap onto the full grid in GRIB scan order (721 rows from 90N to 90S, 1440 columns from 0E eastward).
- Sentinel: bitmap-off cells get 255. These are ocean, high-terrain plateaus (Tibet, Greenland, interior Antarctica) and a seasonally varying sea-ice margin.
- Bitmap variation: the bitmap differs between dates (407,171 .. 442,864 on cells; all 174 distinct). The varying cells lie almost entirely poleward of 50 degrees. The on-count and bitmap sha256 are recorded per sample.

## Accepted output

| Item | Value |
| --- | --- |
| Primary series | `haines_index_class_u8` (uint8, little-endian, native_numeric) |
| Samples | 174 |
| Values per sample | 1,038,240 (721 x 1440) |
| Primary values / bytes | 180,653,760 / 180,653,760 |
| Sentinel share per grid | 57.35% .. 60.78% (pooled 59.22%) |
| Pooled land shares of classes 2/3/4/5/6 | 34.64 / 29.81 / 15.10 / 11.95 / 8.50 % |
| Classes per sample | all five in every sample |
| Group-reference bit count | 4 in 149 messages, 5 in 25 (encoder parameter, read per message) |
| zlib-9 ratio | about 0.052 on the full grid, about 0.09 on the land-only stream |
| Strict v2 | OK; best_bf 22.14, top op `zl.delta_int`, gap −4.9%; nearest `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` at fdist 0.249 (d_bf 1.5%, c_top3 1.5%; not a clone) |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it myself: exit 0, 174 samples, 180,653,760 bytes. The independent decoder matches every build sample byte for byte.
- **Pins:** all 174 sha256 pins in `plan.tsv` match the realized `messages.tsv`. The plan equals the recomputed 10-day grid.
- **Local-only build:** build and verify contain no network calls.
- **No external decoder:** wgrib2, eccodes and numpy are absent.
- **Decode evidence:**
  - Two independent decoders agree.
  - Synthetic round-trips pass.
  - Group lengths and bitmap popcounts check out.
  - About 74 M order-2-integrated values fall exactly within 2..6 across 174 messages.
  - Section 3 decodes to the documented grid.
- **Physical plausibility:** coarse ASCII maps of 2024-07-04 and 2025-01-10 show Haines 5–6 over the Sahara, Arabia and Iran and the SW US in July, and over interior Australia in January. High plateaus and the oceans are off. Arctic and Antarctic sea-ice rows switch on in their winters.
- **Diversity:**
  - Consecutive samples (10 days apart) agree on 38.0–52.6% of common land cells, against 25.3% by chance.
  - Pairs one year apart agree on about 44%.
  - There are no duplicates.
  - The class-6 share follows the seasons.
- **Homogeneity:** the bitmap on-count timeline shows recurring seasonal variation only, with no step at the v16.3 upgrade (2022-11-29). The group-reference bit count (4 or 5) is scattered across the window.
- **Rights:** I fetched the registry YAML myself and confirmed the NODD license text covers the bucket. There are no credentials and no personal data.
- **Novelty:**
  - `novelty.py --terms haines hindex pgrb2 noaa-gfs-bdp-pds` returns only the gfswave recipe, through the bucket name.
  - `--url` crashes inside the tool on an unrelated corpus URL. A manual grep of `datasets/` for pgrb2, nomads and gfs.tHHz found nothing.
  - The downstream u8 mirror has no GFS, Haines or fire family.
  - Breadth keys return 0/0/1.
- **Sentinel precedent:** filling bitmap-off cells with 255 follows the accepted `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` (NODATA → 255). The land-only values (about 74 M) clear the floors without the sentinel.
