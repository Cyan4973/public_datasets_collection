# Movebank Migrate Technology Intigeo geolocator light (milli-lux) uint32 development

## Outcome

Accepted `movebank_migrate_intigeo_gls_light_lux_milli_u32` on the first judge pass, with no repair cycles.

The family holds raw light-level logs from Migrate Technology Intigeo solar geolocators (models P55B1-7 and C65) worn by wild birds.
- One sample is one deployment: one tag on one bird, from attachment to retrieval or tag failure.
- The logger samples a wide-dynamic-range photodiode every minute and stores the maximum of each 5-minute interval.
- Movebank publishes that maximum as calibrated lux with up to 3 decimals (`gls:light-level`).
- The recipe stores the exact integer milli-lux of the published text.

The local corpus already has solar-geolocator light at 8 bits only: `movebank_bas_gls_light_level_u8`. That recipe uses a different instrument (BAS/Biotrack native 0..64 code) and different packages. There is no geolocator or lux family at 32 bits, locally or downstream. Novelty kind: new content in a known modality. Measured breadth (Strict v2): **STRONG**.

## Source and rights

Four Movebank Data Repository (DSpace 7) packages, fetched anonymously over HTTPS:

| package | handle / DOI | light bitstream | bytes | DSpace MD5 | license |
|---|---|---|---|---|---|
| white-crested elaenia, Patagonia (Cueto & Bravo 2017) | 10255/move.651, doi:10.5441/001/1.406327g0 | `...-light-levels.csv` | 238,108,867 | 733a0bdf3cada797f5ff5a6438b0c969 | CC0 1.0 |
| white-crested elaenia, Cape Horn (Jara, Jiménez & Rozzi 2024) | 10255/move.3097, doi:10.5441/001/1.325 | `...Cape Horn.csv` | 220,231,391 | d1858b3cc10fb7b611a2d05e87d026ad | CC0 1.0 |
| water rail, Norway (Lislevand et al. 2020) | 10255/move.1208, doi:10.5441/001/1.761jk64n | `...-light-levels.csv` | 122,987,458 | 7bbec55193a6f7a0d31c70beb33688ea | CC0 1.0 |
| long-tailed jaeger, Canadian Arctic (Seyer, Gauthier & Lecomte 2022) | 10255/move.1434, doi:10.5441/001/1.558kn337 | `...-light-levels.csv.zip` (one 682,362,356-byte member) | 34,515,153 | 2565d8fd75d3141fe5ceaa770041767c | CC0 1.0 |

- **Pinning:** the reference-data CSVs and READMEs are pinned by size, MD5 and SHA-256.
- **License re-check:** on every download and build, `check-meta` re-checks the license against DSpace `dc.rights` = 'CC0 1.0 Universal' and `dc.rights.uri` = `http://creativecommons.org/publicdomain/zero/1.0/`. It also checks the README sentence 'This data file is licensed by the Creative Commons Zero (CC0 1.0) license'.
- **Download size:** 616,186,512 bytes in total.
- **Content:** bird-borne light-sensor values only. No location field is emitted.
- **Excluded packages:**
  - the Juan Fernández petrel package (move.3694), already used by `movebank_jfpetrel_intigeo_wet_count_u8`
  - the Intigeo rows of the red-backed shrike package, whose file `movebank_bas_gls_light_level_u8` already downloads

## Shape and conversion

- **Parsing:** each light table is streamed with stdlib csv/zipfile, decoded as latin-1, against a pinned header. Only `solar-geolocator-raw` rows of reference deployments are kept.
- **Model check:** each package's reference data must list the pinned maker/model for every deployment, otherwise the build fails.
- **Grouping and order:** rows are grouped by (tag-local-identifier, individual-local-identifier) and sorted by (timestamp, event-id). Rows outside the owners' deploy-on..deploy-off window are dropped; none were.
- **Value conversion:** integer part ×1000 plus the fraction right-padded to 3 digits, by string arithmetic ('1.136'→1136, '173.74'→173740, '74418.605'→74418605). No float is involved.
- **Lattice:** every value must lie on the pinned 249-point two-gain lattice `round(1135.5551·k)` milli-lux. The selftest re-derives the lattice.
- **Deployment drops:** a deployment is dropped whole if it is off-lattice, has fewer than 1,000 values, has a modal step other than 300 s, has fewer than 16 distinct values, never reaches 9,303.603 lux, or has one value at 80% or more. None were dropped.
- **Jaeger rows without an individual ID:** 349,343 rows were dropped and counted. They are 283,807 `roof_top_calib` rows plus 65,536 pre-attachment rows (`on_bird_migrat`/`NA`, all dated before each tag's deploy-on). The README describes all of them as rooftop calibration.
- **Output:** one little-endian uint32 per record, with gaps not filled. Non-modal steps and max gap are recorded per sample in `samples.jsonl`.
- **Width:** u32 is the narrowest exact container for 3-decimal lux up to 74,418.605. f32 is not exact at that range. Re-deriving the device's k code would be a local remap.

## Accepted output

| package | samples | values (= bytes/4) | min / median / max per sample | floor share | clip share | max mode share | span |
|---|---|---|---|---|---|---|---|
| elaenia | 15 | 1,364,853 | 73,584 / 93,289 / 103,106 | 0.446 | 0.044 | 0.465 | 2013-12-21..2015-10-14 |
| capehorn | 15 | 1,314,226 | 67,158 / 81,523 / 194,306 | 0.442 | 0.052 | 0.478 | 2014-01-13..2019-12-07 |
| rail | 11 | 842,399 | 58,752 / 78,624 / 83,808 | 0.413 | 0.0004 | 0.538 | 2014-01-31..2016-04-03 |
| jaeger | 39 | 3,484,004 | 14,924 / 102,551 / 162,028 | 0.340 | 0.015 | 0.405 | 2014-06-30..2019-06-26 |
| **total** | **80** | **7,005,482** | 14,924 / 85,173 / 194,306 | 0.389 | 0.026 | | |

- Primary bytes: 28,021,928
- Distinct values: 249, and every sample uses all 249. Range 1,136..74,418,605.
- Share of values ≥2^16: 54.1%. Share ≥2^24: 9.6%.
- Aggregate SHA-256 of the samples concatenated in index order: `5bb239c887cdb8a4327b710baf0cc83d7fe335058a378dcca295a80cba8e4633`
- Strict v2: verdict STRONG, best_bf 7.94, top op `zl.tokenize_numeric_sorted`, gap_pct +1.51.
  - Nearest family: `physionet_bigideas_e4_eda_f32`, fdist 0.5497, d_bf 0.38, c_top3 0.50, not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** `verify.sh`, run by me, PASS (71 s). It re-parses every table with a split tokenizer, Decimal and datetime, and re-derives the selection, every byte, the index stats and the manifest totals. `build.sh` and `verify.sh` make no network calls.
- **Byte inspection:** I read all 80 samples with `struct`.
  - Every value is on the lattice, and per-sample entropy is 4.6–7.1 bits per value.
  - Mode share is 0.05–0.54, and the mode is always the 1.136 lux night floor.
  - Max step gap is ≤301 s everywhere.
  - Re-used tags (rail H922/H925) and re-tagged jaegers fall in different years, so they are distinct deployments.
- **Spot check:** I parsed elaenia P859/B005560 and rail H922/I-2015 straight from the CSV text and compared them with the sample bytes: 76,126 and 77,760 values, 0 mismatches.
- **Jaeger file:** I streamed the zip member and tabulated `comments` × individual presence. 3,386,868 `on_bird_migrat` rows plus 97,136 `NA` rows (X595/X596, inside their reference window) have an individual ID; together that is exactly the 3,484,004 kept jaeger values. Every dropped no-individual row is calibration or pre-attachment.
- **Rights:** I read the fetched DSpace item JSON for all four handles (dc.rights and dc.rights.uri are CC0) and the README license sentences. A grep of the scripts found no credentials.
- **Novelty:** `novelty.py --url` (run via a /tmp wrapper because novelty.py raises on a bracketed URL elsewhere in the corpus) and a grep for the UUIDs, handles and DOIs both show no shared source file. The only same-measurement-type family is the 8-bit BAS GLS recipe, which uses a different instrument and different packages.
- **README corrections (documentation only, bytes unaffected):**
  - The README says the largest sample is 162,028 values (jaeger F639). It is actually capehorn BJ354 with 194,306 values.
  - The README calls the 349,343 dropped jaeger rows rooftop calibration. They include 65,536 pre-attachment rows.
  - The manifest totals are correct and are checked by verify.
