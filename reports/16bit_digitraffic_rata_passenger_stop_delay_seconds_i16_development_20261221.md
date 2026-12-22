# Digitraffic rata passenger stop-delay int16 development

## Outcome

Accepted `digitraffic_rata_passenger_stop_delay_seconds_i16`. It holds the per-stop measured delay of Finnish passenger trains, in integer seconds, from the Fintraffic Digitraffic per-date trains API. There is one int16 sample per operating day, for 2023-01-01..2024-12-31.

The corpus already has a train-service-delay family, `rijdendetreinen_nl_train_departure_delay_minutes_u8` (Dutch departures, whole minutes, u8). This recipe adds a new source, the Finnish network, at second resolution and int16 width. It also differs from the accepted `digitraffic_rata_train_gps_speed_u8`, which uses a different endpoint (train-location dumps) and a different quantity (onboard GPS speed).

The recipe went through one repair cycle:
- The 7 excluded days had been called "tracking-archive gaps". They are now correctly described as near-total passenger cancellation days.
- The realized download is now pinned in a `sources.tsv` file in the recipe.
- The README no longer calls this a new modality.

## Source and rights

- API: `https://rata.digitraffic.fi/api/v1/trains/{YYYY-MM-DD}`. It is anonymous and is fetched at about 1 request/s with a `Digitraffic-User` identification header. The bulk trains dump routes return 404.
- Download: 731 gzip JSON bodies, 569,401,707 bytes.
- Pinning: the API is live and serves no ETag. Each day is pinned by the sha256 of its inflated JSON in `sources.tsv`, a byte copy of the 2026-12-21 `day_manifest.tsv`. A re-download only warns when a day drifts.
- License: CC BY 4.0. https://www.digitraffic.fi/en/terms-of-service/ states that "Fintraffic's open data is licensed under the Creative Commons 4.0 By license". Its attribution example is explicitly rata.digitraffic.fi API data.
- Credit: "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY". The manifest also carries a modification notice.

## Shape and conversion

- Natural record: one per-date API response, i.e. all trains of one operating day.
- Kept trains: `trainCategory` in {Commuter, Long-distance}, sorted by trainNumber.
- Kept rows: every timetable row that carries both `actualTime` and `scheduledTime`, in API route order.
- Value: actualTime minus scheduledTime, exact integer seconds (positive = late). It is written as little-endian int16. The publisher serves the minute-rounded version of the same value as `differenceInMinutes`.
- Exclusions:
  - 35 rows outside the int16 range, all on 2024-09-01 (night trains PYO 265 and PYO 273); they are counted.
  - 7 days on which fewer than 50% of passenger rows carry an actualTime: 2023-03-20..23, 2023-12-14, 2024-02-02 and 2024-02-12. On these days, 1,096–1,127 of 1,121–1,159 passenger trains are cancelled, and 94.6–99.8% of passenger rows are flagged cancelled. No cause is asserted.
- Kept, not filtered:
  - native extremes, realized range -13,040..+32,280 s;
  - 2,149 rows flagged cancelled that still carry an actualTime.

## Accepted output

- Days fetched: 731. Days emitted: 724. Days excluded: 7.
- Primary samples: 724
- Primary values: 34,379,578
- Primary bytes: 68,759,156
- Values per sample: 30,959 minimum, 48,283.5 median, 57,512 maximum
- Distinct values: 18,046
- Mean +128.3 s, standard deviation 497.3 s
- Exact zeros: 0.65%. The most common value (+14 s) covers 1.0%.
- Values outside -256..255: 10.65%
- Strict v2: OK. The nearest family is `tr_train:suitesparse_bcsstk18_gap` (fdist 0.332, d_bf 0.075, c_top3 0.314). Production gap is +1.99%.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **verify.sh.** I ran it myself: VERIFY OK in 5m14s. Its independent parse path re-derived all 731 days, and every sample matched byte for byte. 0 days drifted from `sources.tsv`.
- **sources.tsv.** `cmp` shows it is byte-identical to `day_manifest.tsv`.
- **build.sh.** It reads only local files.
- **Bytes.** I decoded 8 samples spanning 2023–2024 with struct `<h`:
  - per-day medians are 27–92 s;
  - multiples of 60 are 1.5–1.9%, so the values are true seconds;
  - the high byte is 0x00 for 74%, 0xFF for 15%, and 0x01–0x03 for 7.6%, so the width is honest;
  - about 25% of first differences are zero, from pass-through stations;
  - all 724 sha256 values are unique, and positional equality between same-weekday days is about 0.6%.
- **Own parser.** My own strptime parser reproduced 2023-06-15 and 2024-09-01 exactly. On every kept row, `differenceInMinutes` agrees with seconds/60.
- **Composition.** By values, HL commuter is about 67%, IC 22–25% and S 6%; minor passenger types make up about 2–3%. It is one quantity and one lattice.
- **Rights.** I fetched the terms-of-service page myself. A grep of the recipe found no credentials.
- **Novelty.** `novelty.py --terms` and `--type train_service_delay` were run; `--url` crashes on a corpus URL, which is a tool bug. The only same-type family is the Dutch u8 minutes recipe, and downstream has none.
- **Strict v2 flags.** redundant, sibling, fill and interleave lists are all empty.
- **Repair wording.** No stale "tracking-archive gap" or "new modality" wording remains in the recipe.
