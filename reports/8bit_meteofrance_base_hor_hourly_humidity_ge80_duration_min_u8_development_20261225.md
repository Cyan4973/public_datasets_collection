# Météo-France BASE/HOR hourly DHUMI80 uint8 development

## Outcome

Accepted `meteofrance_base_hor_hourly_humidity_ge80_duration_min_u8`. Each sample is one station's hourly DHUMI80 series for 2010-2019 from Météo-France's hourly climatological base (BASE/HOR). DHUMI80 is the number of minutes in each clock hour during which the station's sheltered hygrometer read a relative humidity of at least 80 %.

This is a new quantity for the corpus: an RH threshold duration. The nearest family in meaning is `dwd_cdc_hourly_sunshine_duration_u8`, which also counts minutes per hour. The two are statistically distinct:
- DHUMI80 runs around the clock, saturates at night and in humid spells, and its distribution is bimodal at 0 and 60.
- Strict v2 puts DWD sunshine at fdist 0.358 and d_bf 0.64.

The nearest family overall is `bam_read_mapq_u8` at fdist 0.245.

## Source and rights

- Source: data.gouv.fr dataset `donnees-climatologiques-de-base-horaires`, publisher Météo-France. The objects are on the anonymous OVH S3 bucket `meteofrance.s3.sbg.io.cloud.ovh.net/data/synchro_ftp/BASE/HOR/`.
- Files: the 48 decade files `H_<dep>_2010-2019.csv.gz` of the odd-numbered metropolitan départements (01, 03, ..., 95), 2,149,129,933 bytes. Each object's size, MD5 (its single-part S3 ETag) and Last-Modified (2026-06-24/25) are pinned in `sources.tsv`.
- Field definition: `H_descriptif_champs.csv` (sha256 `1ff2c0fe…21da`) says `DHUMI80 : durée avec humidité ≥ 80% (en mn)`.
- Licence: the dataset API record has `"license": "lov2"`. The data.gouv.fr licences API maps this to Licence Ouverte / Open Licence version 2.0 (Etalab), which allows commercial reuse and redistribution with attribution. `download.sh` refuses to continue if the licence changes. The accepted `meteofrance_sim2_daily_soil_wetness_index_milli_u16` uses the same basis.

## Shape and conversion

- Natural record: one station (`NUM_POSTE`) and its complete stored 2010-2019 DHUMI80 series inside its département decade file, in stored `AAAAMMJJHH` order.
- Conversion: each gzip CSV is streamed line by line, with columns found by header name.
  - Blank DHUMI80 cells (no hygrometer, or an unmeasured hour) are dropped, and missing hours are not inserted.
  - `QDHUMI80 = 2` (doubtful) would be dropped; no row has it. Q 9 (filtered) and Q 1 (validated) values are kept.
  - The integer string is written unchanged as one uint8.
  - Malformed values, unknown Q codes and timestamps that do not increase are fatal.
- Selection: a station is kept if it has at least 8,760 values, at least 20 distinct values and no single value above 90 % of its values. All 22 exclusions were for too few values.
- Not emitted: DHUMI40, DG (mostly zeros) and U (RH percent is already covered by NOAA USCRN).

## Accepted output

- Files and rows: 48 files, 60,102,117 rows, 1,890 stations. 1,398 have no hygrometer, 22 have under one year of values, and 470 are kept.
- Primary series `dhumi80_minutes_u8`: 470 samples, 34,243,205 values, 34,243,205 bytes.
- Per sample: minimum 9,806 values, median 86,691 (about 9.9 years of hours), maximum 87,648.
- Distinct values per station: 61 for 380 stations, 60 for 39, 59 for 37, 58 for 14.
- Value shares: 60 is 47.3 % of all values and 0 is 41.9 %. The largest single-value share in any station is 0.75 (Tignes, value 60).
- Quality codes of kept values: Q 9 34,196,116, Q 1 47,089, Q 2 0.
- Strict v2: verdict OK. best_bf 5.77 (top operation `zl.sparse_num`), production gap −5.23 %. No sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh`. It passed in 51 s, with the independent csv-module re-derivation byte-identical for all 470 stations. `build.sh` reads only local files under `.data/downloads`.
- **Bytes match the source:** the first 40 values of station 59183001 (Dunkerque) in the sample file are identical to the raw CSV.
- **Duplicates:** there are no duplicate sample hashes.
  - CHOMERAC SA_RCE and SA_DOUBLE do not overlap in time, and neither do the two MARSEILLE stations (both are renumberings).
  - Distinct nearby stations (Aix-les-Milles vs Aix-en-Provence, Pauillac vs Pauillac-Sud) agree exactly on only 79-83 % of overlapping hours, so they are independent sensors, not copies.
- **Degeneracy:** the longest 60-run is 798 h (Belmont, Vosges, in winter) and the longest 0-run is 755 h (Le Castellet). Both are plausible weather. Only 0.23 % of all values lie inside 60-runs of 14 days or more, so no stuck sensors are hidden.
- **Coarser polling at 72 stations:** at these mostly agricultural and vineyard sites, intermediate values (1..59) cluster on multiples of 6 and 10. They still use 58-61 distinct values on the same integer-minute lattice, and intermediates are only 5-20 % of hours. I read this as minor instrument variation within one regime.
- **Rights:** I opened the downloaded `dataset_api.json` (license `lov2`, organization Météo-France, resources listing the pinned URLs) and confirmed `lov2` in the data.gouv.fr licences API. There are no credentials in any script.
- **Novelty:** `novelty.py` finds no URL match outside this staging directory and no registry, downstream or ledger hits for DHUMI80 or the BASE/HOR product. The type, instrument and archive queries return 0/0/0.
  - `novelty.py --url` crashes on a malformed URL in another recipe, so I ran it through a wrapper in `/tmp` that skips unparsable URLs. That tool bug should be fixed separately.
- **Scope and volume:**
  - Only the odd-numbered départements are taken, a deterministic half chosen to fit the download cap.
  - 34 MB is kept from 2.15 GB downloaded. That is a poor ratio, but the kept data is real per-hour measurement rather than an aggregate, and no leaner anonymous source exists.
