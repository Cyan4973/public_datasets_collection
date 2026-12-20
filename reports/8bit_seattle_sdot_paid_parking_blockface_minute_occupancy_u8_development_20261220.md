# Seattle SDOT paid parking blockface minute occupancy uint8 development

## Outcome

Accepted `seattle_sdot_paid_parking_blockface_minute_occupancy_u8`. The series is the City of Seattle (SDOT) published `paidoccupancy` column from the *2024 Paid Parking Occupancy* table. It counts the parking spaces on one blockface that have an active paid session (pay station or PayByPhone) in each paid minute. It is stored as native uint8, one complete 2024 timeline per blockface.

This is the first on-street parking family and the first data.seattle.gov / SDOT family in the corpus. The closest relatives are:
- `uci_parking_birmingham_occupancy_i16`: 16-bit, off-street car-park facilities, 30-minute cadence, 35,717 values in total.
- `opendata_bcn_bicing_station_bikes_available_u8`: GBFS dock counts, about 5-minute cadence.

Neither is a Strict v2 clone. The production model compresses this material 23% worse than the depth-3 oracle.

## Source and rights

- Source: data.seattle.gov Socrata view `snbb-v8b9` ("2024 Paid Parking Occupancy"), SODA 2 CSV endpoint, anonymous HTTPS
- Version pin: `rowsUpdatedAt` 1772312435 (2026-02-28T16:30:35Z). `download.sh` fails if upstream republishes the table.
- License: Public Domain. The view metadata has `"licenseId": "PUBLIC_DOMAIN"`, `"license": {"name": "Public Domain"}`, attribution "Seattle Department of Transportation" and provenance "official". `download.sh` re-checks these fields on every run.
- Safety: aggregate per-blockface session counts only. No plates, payment identities or transactions.

## Shape and conversion

- **Natural record:** one paid-parking blockface (`sourceelementkey`) over calendar 2024.
- **Sample content:** all of the blockface's rows in `occupancydatetime` order (paid days in calendar order, paid minutes ascending), concatenated without padding.
- **Paid hours:** usually 08:00-17:59, 08:00-19:59 or 08:00-21:59, Monday to Saturday.
- **Absent minutes:** nights, Sundays, holidays and upstream outages produce no values.
- **Timestamps:** kept only as run-length metadata in `filtered/<id>/day_runs.jsonl`.
- **Conversion:** the published integer is written unchanged as one byte. There is no rescaling to percent of capacity, no smoothing and no resampling.

**Selection (pinned in `scripts/selected_blockfaces.tsv`):** keys with `parkingcategory = 'Paid Parking'` and at least 150,000 rows in 2024 (1,259 keys), sorted by key, every second one (630 keys). Restricted Parking Zone and Carpool keys are excluded server-side.

**Download:** 366 one-day SoQL requests, each restricted to the 630 keys and ordered by (key, time), kept gzip-compressed. Each day file is validated for header, key set, whole-minute timestamps, integer values 0..255, strict ordering and truncation. Over all days, every key's row count, sum and maximum must equal the values pinned from a whole-table group query.

**Caveats (kept as published):**
- `paidoccupancy` can exceed `parkingspacecount`, because sessions outlast early departures.
- Some days have gaps inside them.
- 122 paid keys change capacity during the year.

## Accepted output

- Download: 395,984,134 bytes (366 day files, 300 non-empty)
- Primary samples: 630 (0 dropped by the fixed rule: fewer than 1,000 nonzero minutes or fewer than 3 distinct values)
- Primary values and bytes: 131,030,663
- Sample length: 151,200 minimum, 214,560 median, 251,160 maximum
- Value range: 0..96; zero share 22.66%; values 1 and 2 are 21.8% and 18.0%
- Capacity across samples: 1-40 spaces
- Paid days per sample: 191 minimum, 299 median, 300 maximum
- Strict v2: STRONG
  - best_bf 31.23, top op `zl.delta_int`, gap_pct -22.99
  - nearest: covertype `cov_col_55` at fdist 0.157, d_bf 0.378, c_top3 0.44
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` (OK, 630 samples, 131,030,663 bytes). Its decoder is separate (zlib stream and byte split) and requires SHA-256 identity with the samples plus the pinned per-key totals.
- **Local-only build:** `build.sh` reads only local day files and the pinned TSV.
- **Bytes on 6 samples across the key range:**
  - 95.8-98.1% of minute-to-minute changes are zero and nearly all others are ±1.
  - Changes of 2 or more are 0.03-0.12%; the largest jumps sit at day boundaries.
  - The max-96 outlier is a 40-space blockface with a Saturday peak, consistent with the documented session overshoot.
- **Raw cross-check:** re-parsed gzip CSV rows for 3 blockface-days (840, 720 and 600 rows) match the sample segments byte for byte.
- **Duplicates:**
  - 35 of 185,109 blockface-days are constant and none is all-zero.
  - The day vectors shared across keys all have only 1-2 changes (a single session).
  - No key pair shares an informative day (4 or more changes) on the same date, so there are no mirrored blockfaces.
- **Empty days:** 52 Sundays plus 11 holidays (Jan 1, MLK, Presidents, Memorial, Juneteenth, Jul 4, Labor, Indigenous Peoples, Veterans, Thanksgiving, Christmas). Jan 30, Nov 5 and Nov 27 are also empty, and Nov 26 holds only one blockface-day. These are upstream gaps: the whole-table group-query totals match the download.
- **Rights:** I fetched the view metadata live myself. PUBLIC_DOMAIN and the pinned `rowsUpdatedAt` are confirmed. No credentials appear in any script.
- **Novelty:**
  - No recipe, registry, ledger or downstream match for `snbb-v8b9` or data.seattle.gov.
  - The 'sdot' hits are only substrings of usdot/wsdot.
  - The type, instrument and archive breadth keys have 0 matches.
- **Precedent:** per-entity complete timelines are accepted natural records (`complete_parking_facility_timeline` for Birmingham, station-month timelines for Bicing).
