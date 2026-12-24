# FRA Form 57 grade crossing collision speed uint8 development

## Outcome

Accepted `fra_form57_grade_crossing_collision_speed_mph_u8`. It holds two native uint8 series of per-incident collision speeds in integer mph from the Federal Railroad Administration's Highway-Rail Grade Crossing Accident/Incident Reports (Form FRA F 6180.57):

- `train_speed_estimated_mph_u8`: the `trainspeed` column (Form block 30), kept only where `estimatedrecordedspeedcode = 'E'`, meaning the crew estimated the speed.
- `vehicle_speed_estimated_mph_u8`: the `estimatedvehiclespeed` column (Form block 14), the estimated speed of the highway user at impact.

Both series are human estimates and show strong heaping at multiples of 5 over a skewed tail. Event-recorder train speeds (code R) come from a different generation process and are excluded rather than mixed in. This is the first recipe from the FRA Office of Safety Analysis accident-report tables.

## Source and rights

- Source: data.transportation.gov Socrata view `7wn6-i5b9`, "Highway-Rail Grade Crossing Incident Data (Form 57)".
- Access: anonymous SODA `/resource/7wn6-i5b9.csv` queries, one per report year, with an 11-column `$select`. The bulk `rows.csv` export returns HTTP 410.
- Snapshot: rowsUpdatedAt 1798014609 (2026-12-23T07:10Z). 251,926 rows in total, 250,312 of them in report years 1975-2025. 24,839,337 CSV bytes. Combined per-year sha256 `db6827ac5886761b7dfc79578f85948c190b271d0c5c0c8c996f21784f832d9f`. No drift from the authoring counts.
- License: the view metadata gives `licenseId: PUBLIC_DOMAIN`, `license.name: "Public Domain"` and `provenance: official`. Its Common Core 3 block gives Publisher "Federal Railroad Administration" and Rights "public". This is a U.S. Government work, and `download.sh` re-checks these fields on every run.
- Privacy: the narrative and highway-user age and gender columns are never requested. Samples contain only anonymous speeds.

## Shape and conversion

- Natural record: one report year (the `year` column, Form block 5), holding all incidents of that year.
- Order: the rows of each year are sorted by the string tuple (date, reportkey, railroadcode, incidentnumber, hour, minute, gradecrossingid, the two speeds, code). Output therefore does not depend on Socrata's internal row ids.
- Duplicates: rows identical in all 11 fields are kept once (17 dropped). Rows that share a reportkey but differ in any field are kept as separate incidents.
- Value policy, identical in build and verify:
  - Empty cells are skipped and counted.
  - Decimals with a non-zero fraction are dropped and logged by report key (1 value, 9.5 mph in 2025).
  - Integers above 255 are dropped and logged: train 310 and 750, vehicle 404, 409 and 510.
  - Everything else, including 0, is stored unchanged as uint8.
- Scope: 2026 is excluded as a partial year, so 1975-2025 is the only scope claimed.

## Accepted output

| series | samples | values = bytes | min / median / max per sample | top value share | multiples of 5 | sha256 of concatenated samples |
|---|---|---|---|---|---|---|
| train_speed_estimated_mph_u8 | 51 | 204,383 | 1,018 / 2,974 / 11,653 | 6.0-11.7% | 62.7% | `a7da0dab778430e9d50d275a8e1eea2b6cfb2dee40f6158270e237fc3f9765cb` |
| vehicle_speed_estimated_mph_u8 | 51 | 222,266 | 1,735 / 3,254 / 11,225 | 18.8-43.0% (value 0) | 87.6% | `ae674cbfef972c8bd4517211c0aa7de3107ac2f464edbd4c1cda0c6d32554093` |

- Totals: 102 primary samples, 426,649 values and bytes, median 3,027.5 values per sample.
- Train values are 0-110 mph, plus one 240. Vehicle values are 0-120 mph, plus four between 196 and 215; these are probably keying errors but fall within the documented 255 rule.
- Strict v2: STRONG.
  - Train: nearest `tr_ood:midi_note_velocity_u8` (fdist 0.259, d_bf 0.181), best_bf 1.56 with `zl.sparse_num`.
  - Vehicle: nearest `tr_ood:fbes_0p1mhz_u8` (fdist 0.456), best_bf 2.20 with `zl.fse`.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/fra_form57_grade_crossing_collision_speed_mph_u8`: PASS with no warnings.
- `bash staging/.../verify.sh`: verify OK. It re-derives each sample with a hand-written CSV parser and a set-based dedupe, and checks bytes, sha256, the index statistics, the drop and null accounting, and the manifest totals.
- Independent re-derivation from `/tmp/autocollect/<id>/`: I rebuilt all 51 years of both series with `csv.DictReader`, set-dedupe, the same sort and a float-integrality check. Zero byte mismatches.
- CSV dates all fall within their report year (10 are null). The E/R/null code split by decade confirms that R and null rows are excluded from the train series.
- Byte distributions match the claimed quantity: integer mph, digit heaping at multiples of 5 and 10, and many zeros for vehicles (stalled vehicles and pedestrians). uint8 is the native width.
- License: I read `view_metadata.json` myself (PUBLIC_DOMAIN, official, FRA publisher, Rights "public"). There are no credentials in any script, and build.sh and verify.sh make no network calls.
- Novelty:
  - The term search found nothing in recipes, the registry, the ledger or downstream.
  - The 8 accepted recipes on the same host use different Socrata views; none uses 7wn6-i5b9.
  - The breadth-key lookup returns 0 matches.
  - `novelty.py --url` crashed on a malformed URL in an unrelated recipe (a tool bug), so I checked by grep instead.
- Caveats:
  - The output is small (426 KB), but it is the full 51-year national population.
  - The 2009 train sample (1,018 values) is close to the build's per-sample minimum of 1,000, so an FRA revision could break a future rebuild.
  - The table is live. The snapshot files record exactly what was fetched.
