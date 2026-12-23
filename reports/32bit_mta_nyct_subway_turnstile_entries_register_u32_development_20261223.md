# MTA NYCT subway turnstile ENTRIES register uint32 development

## Outcome

Accepted `mta_nyct_subway_turnstile_entries_register_u32`. Each sample is one Saturday-to-Friday MTA weekly turnstile report. It holds the raw cumulative ENTRIES register reading of every turnstile (SCP) at every audit event, stored as native little-endian uint32 in device order.

This is the first transit fare-gate counter in the corpus, and the first data.ny.gov source. Cumulative machine counters already exist at 64 bits: SMART LBA counters, interface byte counters and MSR residency counters. At 32 bits the closest families are the DVSA odometer readings (independent per-test values with no run structure) and the Scania histogram counts. Novelty kind: `new_source`.

## Source and rights

- Source: the nine retired, static Socrata views "MTA Subway Turnstile Usage Data: YYYY" on data.ny.gov: 2014 `i55r-43gk`, 2015 `ug6q-shqc`, 2016 `ekwu-khcy`, 2017 `v5y5-mwpb`, 2018 `bjcb-yee3`, 2019 `xfn5-qji9`, 2020 `py8k-a8wg`, 2021 `uu7b-3kff`, 2022 `k7j9-jnct`.
  - Each view's `rowsUpdatedAt` is pinned.
  - The views split by audit date and do not overlap.
  - The 2014-2017 per-division duplicate views are not used.
- Rights: OPEN-NY Terms of Use. PDF `data.ny.gov/download/77gx-ii52`, 128,817 bytes, sha256 `9437c849705d58df008f01fc23f404444becce6b86676adc3974f9160a4cb650`. download.sh re-checks the permissive sentences on every run. The terms say:
  - "use our government information however you wish"
  - the terms impose no attribution, re-posting, share-alike or pre-approval requirements
  - "you may use it as you wish, subject to no other requirements"
  - the State grants "a non-exclusive, revocable license to use the Content"
- The views carry `licenseId = null` and the attribution "Metropolitan Transportation Authority". The same NYC Open Data portal-terms precedent supports `nyc_311_descriptor_u16` and `nyc_tlc_yellow_taxi_meter_fare_distance_f64`.
- Caveat: the ToU's anti-script clause sits in the Public Participation section, which covers accounts and uploads. The recipe uses only the documented anonymous SODA API, with sequential requests.

## Shape and conversion

- Natural record: one MTA weekly turnstile report, i.e. every audit row whose date falls in one Saturday-to-Friday week.
- Week selection (`discover.sh`, recorded in `discover_decisions.tsv`): for each month, the first Saturday whose 7 days lie in one view, all have rows, and contain no duplicated `(c_a, unit, scp, date, time, description)` key.
  - 94 months use their first Saturday.
  - 13 fall back to a later Saturday: 10 because weekly files are missing from the portal, 3 because the portal loaded a weekly file twice (2015-01-03, 2020-08, 2020-10).
  - 2014-01 has no data.
- Only `entries` is fetched, with `$order=c_a,unit,scp,date,time,description(2014: desc),:id`. The `:id` tiebreak makes offset paging total.
- Per week, the server `count(*)`, `count(entries)`, `min`, `max` and `sum` must equal the weeks.tsv pins before paging, and the duplicate-key query must return `[]`. After paging, the fetched rows must reproduce count, min, max and sum exactly.
- Values go through `int()`, are checked to be 0 <= v < 2^32 and are packed as `array('I')` little-endian. They are kept exactly as published: no de-cumulation, no dedup, RECOVR AUD rows kept. No missing values exist; any malformed cell is fatal.
- EXITS (a sibling register), station, SCP and time are not emitted.

## Accepted output

- Primary series: `entries_u32` (uint32, little-endian, native_numeric)
- Samples: 107
- Values: 21,889,647
- Bytes: 87,558,588
- Sample size: 189,182 min, 201,118 median, 291,188 max values
- Distinct values per sample: about 150k-203k
- Value range: 0 to 2,147,479,647
- Share of values >= 2^16: 0.67-0.89 per sample (median 0.87)
- Share of values >= 2^24: 0.02-0.10 per sample (median 0.089)
- Zero share: median 1.6%; 9.7% in the four 2014-02..05 weeks
- Download: about 207 MB of projected CSV pages

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` (run by the judge): PASS. It re-derives all 107 samples with an independent regex parser and checks page sha256, the pinned aggregates, the index and the manifest totals.
- `build.sh` reads only local pages; no credentials appear in any script.
- Bytes, decoded with `struct`, in 6 samples plus a scan of all 107:
  - Runs of 42 audits per device (6 per day x 7 days), followed by jumps to the next device's level.
  - About 4,700-7,200 runs per week, with zero exactly duplicated runs.
  - Near-duplicate run pairs occur at the same rate in every year, so there is no hidden double-load in the larger 2014-02..05 weeks.
  - The top byte takes 119 distinct values, all < 0x80, so the 32-bit width is honest.
- Rights: the judge extracted the ToU PDF text and confirmed the quotes, the license grant, and that the anti-script clause sits in the Public Participation section. The view metadata has no dataset-specific license. The mta.info site terms cover mta.info Materials, not the portal copies.
- Novelty:
  - `novelty.py --url data.ny.gov --terms turnstile mta subway nyct`: no hits outside this candidate.
  - `--type/--instrument/--archive`: 0 matches.
  - Strict v2 STRONG: best_bf 3.50 (`zl.delta_int`), gap -4.38%, nearest `jhu_covid19_confirmed_global_daily` at fdist 0.71, not a clone.
  - No redundant, sibling-clone, fill or interleave warnings.
- Homogeneity: one register quantity, one audit system, one schema, one integer lattice. PATH, SRT and RIT devices (about 7%) appear in the same weekly files as the same register type.
