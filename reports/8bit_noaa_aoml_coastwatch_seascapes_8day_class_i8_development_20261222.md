# NOAA AOML CoastWatch dynamic pelagic seascapes int8: development report

## Outcome

Accepted `noaa_aoml_coastwatch_seascapes_8day_class_i8`. It is the 8-day global Kavanaugh et al. dynamic seascape classification (U.S. MBON), product `SEASCAPE_8DAY_360`, reprocessed with MODIS-Aqua R2022.0. The data comes from the NOAA AOML CoastWatch ERDDAP.

Each sample is one complete global 8-day composite of the native `CLASS` byte variable. It is a new quantity from a new source: a satellite-derived ocean habitat classification. The modality is already known, because the corpus has other 8-bit categorical geo rasters (Köppen-Geiger, ESA WorldCover, OSI SAF sea-ice type, JRC drought class). So the honest novelty label is `new_quantity`, not the scout's `new_modality`.

## Source and rights

- ERDDAP griddap dataset `noaa_aoml_seascapes_8day_360`, which fronts the THREDDS aggregation `SEASCAPE_8DAY_360/SEASCAPES.nc`.
- Time axis: 1,088 composites from 2002-08-29 to 2026-06-26. The axis is not evenly spaced (the average step is 8 days and about 8 minutes).
- Requests: one per composite, `CLASS[(t)][(-89.975):1:(89.975)][(0.025):1:(359.975)]`, fetched as netCDF-3 classic.
- License: the dataset's `license` attribute, which I confirmed on the live info CSV and which is embedded in every file. It reads: "The data may be used and redistributed for free but is not intended for legal use, since it may contain inaccuracies…" The registry has accepted this NOAA text before (`noaa_wcsd_em302_water_column_i8`, `noaa_wcsd_saildrone_ek80_wbt_complex_samples_f32`).
- Attribution: NOAA AOML CoastWatch (J. Trinanes) and OSU (M. Kavanaugh). Cite Kavanaugh et al. 2016, ICES J. Mar. Sci. 73(7), doi:10.1093/icesjms/fsw086.

## Shape and conversion

- Selection: every 36th time index from 0 to 1080, so 31 composites about 288 days apart that drift through the seasons. The stamps are copied verbatim into `composites.tsv`, which is pinned by SHA-256. `download.sh` re-fetches the time axis and fails if any pinned stamp has moved from its index.
- Parsing: `scripts/nc3.py`, a pure-stdlib netCDF-3 header parser, reads each file. The recipe then checks:
  - dims exactly 1×3600×7200;
  - variables time, latitude, longitude, CLASS, laid out contiguously with CLASS ending at EOF;
  - CLASS is NC_BYTE with `_FillValue` 0, `flag_values` 1..33 and 33 `flag_meanings`;
  - title, reprocessing tags and license are the expected strings;
  - the time value equals the requested epoch;
  - both axis lattices are as expected, with latitude ascending.
- Output: the 25,920,000 CLASS bytes are written unchanged as int8, row-major, starting at the south pole, with longitude running 0.025→359.975.
- Fill: the native fill 0 (land, cloud and sun-glint gaps, polar no-data) is kept.
- Fatal conditions: fill of 80% or more, fewer than 20 classes, one value covering 80% or more of cells, or any value outside 0..33.

## Accepted output

| Item | Value |
|---|---|
| Series | `seascape_class_i8` (primary, native_numeric, int8, little-endian) |
| Samples | 31 (2002-08-29T12Z .. 2026-05-01T12Z) |
| Values per sample | 25,920,000 (3600 × 7200) |
| Total primary values / bytes | 803,520,000 / 803,520,000 |
| Fill fraction per sample | 0.5379 – 0.6368 (mean 0.5725) |
| Distinct classes per sample | 30 – 33; all 33 occur across the series |
| Download | 31 × 25,969,084 B = 805,041,604 B netCDF-3, plus a 22,857 B time-axis CSV |
| Pinned payload | 2015-04-07 CLASS SHA-256 `7dc1286f78364e09ff2e4d5c3418068b5aeabad7cd73f285e068e167e499941c`, identical on the builder's probe fetch and the driver's download |
| Strict v2 | OK. best_bf 8.75 (top op `zl.delta_int`), gap_pct +5.78, nearest is local Köppen-Geiger u8 at fdist 0.187, d_bf 1.80, c_top3 1.80. No clones, no fill warnings, no interleave warnings. |

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 31 samples, median 25,920,000 values, width 8.
- **verify.sh:** I ran it myself and it exited 0, including the 11-case synthetic self-test.
- **Build:** `build.sh` only reads `.data/downloads/<id>/`, and the scripts contain no credentials.
- **Bytes:** I read 7 samples spread across 2002–2026 with stdlib `struct` as int8.
  - Every value is in 0..33.
  - The south-pole row is all 0 (Antarctic land) and the north-pole row is all 33. The header's `flag_meanings` say 33 is `PACK_ICE`, so latitude is ascending as claimed.
  - The equator row has 1,071–1,435 class changes per 7,200 cells.
  - Two picks agree on only 41–63% of cells where both have data, so the samples are not near-duplicates.
  - The fill share comes from the source and stays under the 80% threshold.
- **Reconciliation:** the composites.tsv SHA-256 matches the value pinned in download.sh. The file sizes in `sha256.tsv` sum to the manifest's `size_bytes`. Index min, max and size agree with the manifest.
- **Rights:** I fetched the ERDDAP info CSV and confirmed the `license`, `institution`, `reprocessing_*` and time-coverage attributes.
- **Novelty:**
  - novelty.py crashes on an unrelated recipe URL containing `${links[0]}`, so I ran it through a wrapper in /tmp. The repository was not modified.
  - URL and term searches (seascape, kavanaugh, cwcgom, MBON) find only this candidate. The aoml and pelagic hits are unrelated Argo, drifter and fishery recipes.
  - The type, instrument and archive queries each return 0 matches.
  - The vocabulary shows the categorical-raster modality is already present, which is why the label is `new_quantity`.
- **Volume:** 31 of 1,088 available composites. At 26 MB per natural record, about 38 fit under the 1 GB cap, so 31 is sized to the population within the cap and is not a thin aggregate.
