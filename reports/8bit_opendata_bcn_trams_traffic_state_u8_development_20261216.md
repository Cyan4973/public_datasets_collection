# Open Data BCN TRAMS road-section traffic state uint8 development

## Outcome

Accepted `opendata_bcn_trams_traffic_state_u8`. Each sample is the native traffic-state code timeline (`estatActual`, ordinal 0–6) of one Barcelona street section over one month. The codes are published by the city's traffic management centre in the Open Data BCN `trams` dataset, calendar 2025.

The family is new to the local and downstream corpora. Before it, there was no road-traffic congestion-state material at any width. The same portal already supplies the accepted `opendata_bcn_bicing_station_bikes_available_u8` recipe, but that is a different CKAN dataset and a different material (GBFS dock counts). Novelty is labelled `new_quantity`, not `new_modality`, because ordinal state timelines exist elsewhere (e.g. `bike_weathersit`, ChromHMM states, MetroPT digital states).

The first judge pass found three problems and asked for a repair:
- 485 byte-identical copies of the same street measurement: consecutive segments of one street, e.g. Ganduxer 57/58.
- About 6% near-twins.
- {0,2} day/night placeholder schedules.

Repair cycle 1 added a five-step retention rule, which verify.sh re-derives independently.

## Source and rights

- Portal: https://opendata-ajuntament.barcelona.cat/data/en/dataset/trams (CKAN `package_show?id=trams`, organization Transport, metadata_modified 2026-11-30).
- License: CC BY 4.0. The package declares `license_id = CC-BY-4.0` and `license_url = https://creativecommons.org/licenses/by/4.0/`. The 12 monthly resources `2025_MM_<Mes>_TRAMS_TRAMS.csv` belong to that package. Attribute Ajuntament de Barcelona / Open Data BCN.
- Resources: 12 plain CSVs, 535,209,084 bytes in total (35.2–51.7 MB each). The CKAN resource ids, sizes and Last-Modified dates are pinned in `sources.tsv`. CKAN publishes no checksum. `download.sh` therefore checks:
  - that the size matches the CKAN size (which equals Content-Length)
  - the exact header and LF termination
  - that the first and last timestamps fall inside the month

  It then records SHA-256 values in `download_plan.tsv`. It uses curl with resume and a stall timeout, and no `--max-time`.
- Safety: aggregate road-section state only. No persons, vehicles or trips.

## Shape and conversion

- **Rows and natural record.** Each row is `idTram,data,estatActual,estatPrevist`. Every snapshot (mostly 10 or 15 minutes apart, some 5) publishes one row for each of 532 sections, with native ids 1..539. The natural record is one section's `estatActual` sequence over one monthly file.
- **Grouping and sort.** Rows are grouped by native `idTram` and stably sorted by the `data` timestamp. No resampling is done and gaps are left as they are. 77 of 44,130 snapshot blocks are full 532-row snapshots published after a later one, and the sort puts them back in time order. There are no duplicate (idTram, data) pairs.
- **Conversion.** Single-digit decimal text becomes uint8 with no remap. Code 0 ("sense dades") is the source's own no-data marker and is kept natively.
- **Forecast column.** `estatPrevist`, the 15-minute forecast, is validated but not emitted, to avoid a sibling clone.

### Retention rules

Rules are applied per (month, idTram), in ascending idTram order:

1. Drop if code 0 makes up 80% or more of the values.
2. Drop if there are fewer than 1,000 values.
3. Drop low-activity months: codes 1..6 other than the most frequent one make up less than 1% of values.
4. Drop if the sample is byte-identical to a section already retained in the same month. The lowest idTram is kept.
5. Drop if it differs in at most 1% of positions from a section already retained in the same month.

## Accepted output

| quantity | value |
|---|---|
| rows read | 23,477,160 |
| section-months seen | 6,384 (532 sections × 12) |
| dropped: no data | 1,757 |
| dropped: short | 0 |
| dropped: low activity | 317 |
| dropped: exact duplicate | 431 |
| dropped: near duplicate | 119 |
| primary samples | 3,760 (293–337 per month) |
| primary values / bytes | 13,836,176 |
| sample length | min 2,900 (Apr), median 3,755, max 4,260 (Dec) |
| retained code histogram 0..6 | 3,170,803 / 3,714,584 / 5,197,175 / 1,086,971 / 420,516 / 211,054 / 35,073 (code 0 = 22.9%) |
| median per-sample dominant-code share | 0.473 |
| aggregate SHA-256 (samples in index order) | `904ea8e19c427ecb1a138628689a8651f4d2f850970a3dead9f3ae6163988d63` |

Strict v2 verdict: STRONG.
- best_bf 6.569, top op `zl.delta_int`, gap_pct −14.65.
- Nearest family: `tr_train:bike_weathersit` (fdist 0.211, d_bf 0.36, c_top3 0.50). The next is the gpt_oss e8m0 scales (fdist 0.25).
- No redundant series, no sibling clones, no fill or interleave warnings. mode_share is 0.715.

Known limitations, all documented or native to the source:
- Month-boundary source gaps: March ends 03-31 21:10, April covers 04-01 08:35 to 04-30 15:45, and May starts 05-02.
- Within-month outages that the README does not list individually: about 7.9 days in August, 2.7 days in July and 1.2 days in April.
- The snapshot sequence is native, not a regular time grid.
- The thresholds (80% no data, 1% minority share, 1% near-duplicate) are documented choices.

## Judge checks

- **Mechanics.** `gate.py staging/opendata_bcn_trams_traffic_state_u8` passed with no warnings.
- **Reproducibility.** I ran `verify.sh` myself and it passed. It is an independent csv-module re-derivation of all five rules, and it checks:
  - the drop counts and [dropped, representative] pairs
  - bytes, index fields and manifest counts
  - global sha256 uniqueness
  - 587,811 same-month pairs, all at more than 1% difference

  build.sh and the build/verify scripts make no network calls.
- **Rights.** I fetched CKAN `package_show?id=trams` myself. It shows license_id CC-BY-4.0, and all 12 2025 resource ids and sizes equal `sources.tsv`.
- **Bytes.**
  - Randomly chosen samples show genuine diurnal congestion dynamics (ramps to codes 3/4/5) and night-time 0/1 flicker.
  - I re-derived June sections 25, 100 and 524 from the raw CSV with my own parser, and the bytes are identical.
  - Dropped pairs 16/18, 57/58 and 72/74 are byte-identical. Near pairs 19/17, 169/167 and 183/182 differ in 1, 34 and 1 of 3,933 positions.
  - June's low-activity drops are {0,2} placeholders, all-6 closed months and near-constant sections. The median no-data drop is 100% zeros.
  - Nearest-neighbour diff for retained samples: minimum 1.04%, median 28%. 102 samples (2.7%) are at 1–3%, which are distinct adjacent segments.
- **Homogeneity.**
  - Every month has the same cadence mix (10/15 min, with some 5 min).
  - Timestamps are local time. The 2025-10-26 fall-back hour appears once and 2025-03-30 skips 02:xx, so the sort never interleaves two hours.
  - Late blocks do not coincide with DST.
- **Novelty.** `novelty.py` (patched /tmp copy; the repo tool crashes on an unrelated bracketed URL) finds only the candidate itself and the Bicing recipe (a different dataset). The terms match nothing in the registry or downstream. The type/instrument/archive queries return 0. `transformer/source_data/u8` and `numeric_datasets/8bit` have no traffic-congestion family.
