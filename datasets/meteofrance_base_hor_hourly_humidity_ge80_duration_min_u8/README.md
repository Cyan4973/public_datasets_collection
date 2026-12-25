# Météo-France BASE/HOR: hourly duration with RH >= 80 % (DHUMI80), uint8

This recipe collects `DHUMI80` from Météo-France's hourly climatological base, the "Données climatologiques de base - horaires" dataset on data.gouv.fr (Licence Ouverte v2.0). `DHUMI80` is the number of minutes in each clock hour during which the station's sheltered hygrometer read a relative humidity of at least 80 %. Agronomic leaf-wetness and plant-disease models use this threshold duration. Field definition from `H_descriptif_champs.csv`: `DHUMI80 : durée avec humidité ≥ 80% (en mn)`.

Each sample is one station's complete stored 2010-2019 series as raw `uint8` (values 0..60) in stored time order. Blank hours are dropped and gaps are not filled.

## Scope

- Period: the 2010-2019 decade files only (one file family, one decade).
- Spatial subset: the 48 odd-numbered metropolitan départements (01, 03, ..., 95). The full decade is 105 files and about 4.92 GB. Half of the metropolitan files (2,149,129,933 bytes) stay well under the download cap and give 470 kept stations. Overseas files (971..988) are excluded because their tropical humidity regime differs. Corsica (file `20`) is even-numbered and so not included.
- Stations: every station in those files with at least 8,760 kept values (one year of hours), at least 20 distinct values, and no single value above 90 % of its values. The last two rules exclude stuck or near-constant hygrometers. Stations without a hygrometer have only blank `DHUMI80` and produce nothing.

## Files

- `sources.tsv` pins the 48 objects: key, exact size, MD5 ETag (single-part S3 upload), Last-Modified, and the API's informational `filesize`.
- `scripts/discover.sh` shows how `sources.tsv` was resolved from the data.gouv.fr API and HEAD requests. It is not run by `download.sh`.
- `download.sh` fetches the API record and refuses unless the licence is `lov2`. It then fetches `H_descriptif_champs.csv` (and checks the DHUMI80 definition) and the 48 `.csv.gz` files, resumably with `curl -C -` and stall-based limits. Each file is accepted on exact size plus MD5 = ETag, then gzip magic, the CSV header (NUM_POSTE, AAAAMMJJHH, DHUMI80, QDHUMI80) and a first record from the right département are checked. `downloads/<id>/download_inventory.tsv` records md5 and sha256. No decompressed data is ever written to disk.
- `build.sh` runs `scripts/dhumi80.py`, which streams each gzip file line by line, finds columns by header name and applies the rules below. It writes `samples/<id>/dhumi80_minutes_u8/station_<NUM_POSTE>.bin`, `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json` (per-station counts, distinct-value count, 0/60 shares, top values and exclusion reason).
- `verify.sh` runs `scripts/verify_dhumi80.py`, an independent csv-module re-derivation with the same policy. It compares bytes, index fields (sha256, min/max, distinct count) and manifest totals, and rejects constant samples, breaches of the floors or the 1 GB cap, and an aggregate alphabet that is not the full 0..60.

## Rules

- A blank `DHUMI80` is dropped (counted). A row with `QDHUMI80 = 2` (doubtful, under verification) is dropped (counted). Q codes 0 (protected), 1 (validated) and 9 (filtered) are kept. Any other code next to a value is fatal.
- A value must be a plain decimal integer 0..60. Anything else is fatal.
- `NUM_POSTE` must be 8 digits with the file's département prefix. `AAAAMMJJHH` must be within 2010010100..2019123123 and strictly increasing per station (fatal otherwise). A station re-appearing in a later block of a file is appended in stored order, never re-sorted. The number of blocks is reported.

## Notes and known quirks

- In the probes, some stations (for example Aix-les-Milles 13001006 and 07005002) show small excesses at 30, 16, 10 and 46/50 minutes. This suggests a coarser sampling of the hygrometer at those sites. The values are kept as stored, and `build_stats.json` reports per-station distinct counts and top values.
- The sibling columns `DHUMI40` and `DG` (mostly zeros) and plain RH `U` are deliberately not emitted.
- Probe Strict v2 on 2026-12-25, run on 13 station series from 4 MB file prefixes: verdict OK. Nearest neighbour was `bam_read_mapq_u8` at fdist 0.30. `dwd_cdc_hourly_sunshine_duration_u8` was at fdist 0.41 (d_bf 0.61). Production gap was −3.6 %.
- Full Strict v2 on 2026-12-25, run on the realized 470 samples: verdict OK. There are no sibling clones, fill warnings or interleave warnings. Nearest neighbours: `bam_read_mapq_u8` at fdist 0.245 (d_bf 0.21), `earthsearch_s2c1_l2a_snow_probability_u8` at fdist 0.333 (d_bf 0.079, c_top3 0.090), `movebank_jfpetrel_intigeo_wet_count_u8` at fdist 0.345, and `dwd_cdc_hourly_sunshine_duration_u8` at fdist 0.358 (d_bf 0.64). best_bf is 5.77 (top op `zl.sparse_num`). The production gap is −5.23 %.

## Realized output (first build, 2026-12-25)

- 48 files, 60,102,117 rows and 1,890 stations. 1,398 stations have no hygrometer (DHUMI80 all blank). 22 stations are excluded with fewer than 8,760 values. No station failed the distinct-value or mode-share rule. **470 stations are kept**: 34,243,205 values, which is also the byte count.
- Per sample: 9,806..87,648 values, median 86,691 (about 9.9 years of hours). Distinct values per station: 61 for 380 stations, 60 for 39, 59 for 37 and 58 for 14. The largest single-value share in any kept station is 0.75 (Tignes, value 60). Aggregate shares: 0 is 41.9 % and 60 is 47.3 %.
- No row had `QDHUMI80 = 2`, and no station re-appeared in a second block within a file. Across the kept stations, no value other than 0 or 60 holds more than 3 % of a station's values, so the 30/16-minute excesses seen in the probes are minor.

## Licence

The data.gouv.fr API record has `"license": "lov2"`, the Licence Ouverte / Open Licence 2.0 (Etalab). It allows reuse, including commercial reuse and redistribution, provided Météo-France and the date of last update are credited.
