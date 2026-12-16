# Cloudnet Jülich target classification uint8 development

## Outcome

Accepted `cloudnet_juelich_target_classification_u8`. It holds the ACTRIS Cloudnet synergy target classification of the Jülich Observatory for Cloud Evolution (JOYCE). There is one complete daily time × height code matrix per Cloudnet `classification` product file, for every day from 2021-01-01 to 2021-11-16.

This family is distinct from the two accepted Cloudnet recipes (`cloudnet_lindenberg_chm15k_beta_raw_f32` and `cloudnet_lindenberg_ld40_spf_backscatter_u16`). Those keep raw ceilometer attenuated backscatter. This recipe keeps the derived categorical product, which combines cloud radar, lidar, microwave radiometer, disdrometer and NWP model data on a vertical-profile time × height grid. The closest categorical relatives in the corpus are horizontal maps (`fmi_radar_ppi_hclass_u8`, `sentinel2_l2a_scene_classification_u8`) and lidar point classes. Strict v2 measured the family as OK.

## Source and rights

- Source: ACTRIS Cloudnet data portal (cloudnet.fmi.fi, FMI). The files API listing is checked on every download, then each file is fetched from `/api/download/product/<uuid>/<YYYYMMDD>_juelich_classification.nc`.
- Files: 318 daily NetCDF4/HDF5 files, all `volatile=false`, `legacy=false`, no tombstone. Each is pinned by uuid, size, SHA-256 and API coverage in `sources.tsv`, which is itself pinned by SHA-256 `d4a4032c…`.
- Download bytes: 70,746,559.
- Software: CloudnetPy 1.96.5 and cloudnet-processing 2.65.8 (files reprocessed 2026-09-25).
- License: CC BY 4.0. docs.cloudnet.fmi.fi, section "License": "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." This is the same evidence as the two accepted Cloudnet recipes. Attribution (Cloudnet, ACTRIS, JOYCE, the CloudnetPy JOSS citation) and per-file PIDs are kept.

## Shape and conversion

Each natural record is one site-day classification file. A sample is the complete `target_classification` variable:
- Layout: N profiles × 413 height gates, row-major, time-major.
- Storage upstream: little-endian int32, chunked, with shuffle(4) + deflate filters.
- Decode: a pure-stdlib HDF5 reader (h5lite, byte-identical to the accepted Lindenberg CHM15k copy) inflates and unshuffles each chunk.
- Output: values are range-checked to codes 0..10 and narrowed losslessly to uint8, with no remap.
- Codes: 0 clear sky, 1 droplets, 2 drizzle/rain, 3 drizzle+droplets, 4 ice, 5 ice+supercooled, 6 melting, 7 melting+droplets, 8 aerosol, 9 insects, 10 aerosol+insects.
- Missing 30 s profiles are absent from the source time axis. The row count must equal round(coverage × 2880), and no rows are synthesized.
- `_FillValue` or any value outside 0..10 is fatal, and none occurred.

Homogeneity:
- Per-file globals pin the input set: MIRA-35, CHM15k, HATPRO, Parsivel2, ECMWF IFS, plus the instrument PIDs and categorize uuid.
- The height grid is byte-identical in every file: 413 gates, 254.904–15,077.016 m, 35.976 m step, SHA-256 `90e324a2…`.
- Excluded: the 43 files from 2021-11-17 on, because the MIRA-35 grid changed to 445 gates. This also removes the RPG-FMCW-94 days 2021-11-19..22. 2021-06-03 and 2021-06-15 have no file upstream.
- No selection by weather or quality.

## Accepted output

- Primary samples: 318 (one per day, 2021-01-01..2021-11-16)
- Primary values: 332,600,877
- Primary bytes: 332,600,877 (uint8)
- Profiles: 805,329
- Rows per sample: 357 (2021-02-11) to 2825, median 2812
- Median sample: 1,161,356 values
- Family class fractions:
  - 0 clear sky: 0.8049
  - 4 ice: 0.0977
  - 10 aerosol+insects: 0.0308
  - 8 aerosol: 0.0283
  - 2 drizzle/rain: 0.0155
  - 9 insects: 0.0085
  - 3 drizzle+droplets: 0.0053
  - 5 ice+supercooled: 0.0035
  - 1 droplets: 0.0034
  - 6 melting: 0.0018
  - 7 melting+droplets: 0.0002
- Clear-sky share per day: 41.1%–95.0% (median 82.6%)
- Distinct codes per sample: 11 on 189 days, at least 4 on every day
- Strict v2: OK. best_bf 40.69, top op `zl.field_lz`, gap_pct 10.63, nearest family `local:sentinel2_l2a_scene_classification_u8` at fdist 0.1731 (not a clone).

## Judge checks

- **Gate:** `gate.py` passes with no warnings. Counts match the manifest and index.
- **Verify:** `verify.sh` passes when I run it (318 samples, 332,600,877 values, 8.6 s). Build and verify use separate chunk-walk, inflate and extraction routes.
- **Independent decode:** a scan of the raw .nc files for zlib streams, without h5lite, finds four int32 N×413 streams per file. On 8 days spread over the year (01-01, 02-11, 04-11, 06-11, 07-22, 09-10, 10-20, 11-16), exactly one stream has bytes 1–3 all zero and byte 0 identical to the emitted sample.
- **Semantics:**
  - Winter ice reaches the lowest band: 18.6% at 0.3–1.3 km in DJF, against 0% in JJA.
  - Insects and aerosol dominate the summer boundary layer: 64% code 10 at 0.3–1.3 km in JJA.
  - The melting codes show up at 2.3–4.2 km in summer.
  - Above 10 km the column is 98.5–99.9% clear.
  - This is target_classification behaviour, not detection_status.
- **Height grid:** decoded independently from 2021-07-11. It is 254.904 m to 15,077.016 m with a 35.976 m step, and its SHA-256 prefix `90e324a2` matches the pin.
- **Structure:**
  - 97% of pixels equal the one in the previous row, and rows show layered structure.
  - zlib ratio per sample is 22.9–124x.
  - Days with only 4–5 codes are clear high-pressure days (February–March 2021 cold spell), which is realistic.
- **Fill warning:** justified. Code 0 is the documented "Clear sky" class, the true state of the upper column, not padding or missing data.
- **Novelty:**
  - `novelty.py` with URL, terms, type, instrument and archive finds no Cloudnet classification product locally, in the registry, the ledger or downstream.
  - Labelled `new_content_same_modality`, because other categorical u8 atmospheric and geo class rasters exist.
- **Rights and safety:**
  - I read the CC BY 4.0 statement on docs.cloudnet.fmi.fi myself.
  - No credentials in any script, no personal data.
  - Build and verify read local files only.
