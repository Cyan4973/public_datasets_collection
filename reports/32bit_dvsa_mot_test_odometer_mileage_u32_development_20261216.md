# DVSA MOT test odometer reading uint32 development

## Outcome

Accepted `dvsa_mot_test_odometer_mileage_u32` from the Department for
Transport's anonymised MOT test results for 2010.

This is the first odometer or vehicle-lifetime-distance quantity in the
corpus, locally or downstream. The nearest vocabulary entries measure other
processes: `vehicle_telemetry` (bus and OBD channels), `trajectory_positions`
(NGSIM, OpenF1) and `vehicle_axle_load` (WIM). The NYC TLC taxi draft carries
taximeter trip distance, which is a different quantity at 64 bits.

## Source and rights

- Catalogue: data.gov.uk `anonymised_mot_test` (e3939ef8-30c7-4ca8-9c7c-ad9475cc9b2f), publisher Department for Transport
- Data: `https://data.dft.gov.uk/anonymised-mot-test/test_data/test_result_2010.txt.gz`
- Compressed bytes: 1,018,342,757
- SHA-256: `b3a730544a67bcf4dc98c1f083e9292e1c64af876a656658049dc9aa3d9bde04`
- Field reference: `mot-testing-data-user-guide-v5.1.odt` (73,606 bytes, sha256 `af4739c4...974ad2`). It defines Test Mileage as "Mileage recorded at point of test" (`TESTMILEAGE INT UNSIGNED`) and warns that before 2022 the field sometimes holds kilometres.
- License: Open Government Licence v3.0. The CKAN record has `license_id = uk-ogl`, `license_url` pointing to OGL v3, an empty `licence-custom` field, and no per-resource override. `download.sh` re-checks the licence and the resource listing on every run.

## Shape and conversion

The source is one pipe-separated text table per year, ordered by
`test_date`. Each sample is one test day: that day's non-empty `test_mileage`
integers, in file order, stored unchanged as raw little-endian uint32. The
build is fatal if:

- the 14-column header is not exact, or any row has a different field count;
- a date regresses, appears in two runs, or falls outside 2010;
- a mileage value is non-decimal or overflows uint32.

Empty mileage values are dropped and counted. All integer values are kept,
including placeholder-like entries. IDs, postcode, make, model and the other
columns are never emitted. All test classes and test types are kept, because
the quantity is the same tester-recorded odometer reading in all of them:
class 4 is 34.18M rows (94.6%); class 7 has 0.81M; classes 1 and 2 have 1.08M;
classes 3 and 5 have 0.07M.

The 2017+ releases are Deflate64 zips and are not used.

## Accepted output

- Source rows: 36,134,920
- Empty mileage values dropped: 428,765
- Primary samples: 365 (2010-01-01 to 2010-12-31)
- Primary values: 35,706,155
- Primary bytes: 142,824,620
- Minimum sample: 37 values (2010-12-25)
- Median sample: 122,062 values
- Maximum sample: 167,443 values
- Values above 65,535: 17,642,098 (49.4%); maximum 999,999
- Zero readings: 0; readings of 999999: 218

The local build and the independent byte-for-byte verification both completed
successfully against the pinned file.

## Judge checks

- `gate.py`: PASS with no warnings (widths=[32], median 122,062).
- `verify.sh`, run by the judge: exit 0. `input_checksum=ok`. A separate zlib decoder reproduced all 365 samples byte for byte, and the row accounting closes (35,706,155 + 428,765 = 36,134,920).
- Bytes: five weekdays across the year decoded with `struct`.
  - Median about 60-66k, p99 about 200k.
  - Lag-1 correlation 0.009-0.017 and no equal adjacent pairs, so readings within a day are independent.
  - Multiples of 100 at 1.05%, so readings are not rounded.
  - Bit lengths are mostly 15-18 and never exceed 20.
  - No duplicate sample sha256.
  - Placeholder-like values total about 0.02% and are kept as published: 1 ×1,641, 99999 ×1,061, 100000 ×827, 999999 ×218, 123456/11111/111111 about 165 each. The README names only 0 and 999999.
- Rights: the judge opened the `package_show.json` that `download.sh` fetched, and the data.gov.uk page (Licence field UK OGL; publisher Department for Transport; no per-file exception).
- Novelty: `novelty.py --terms odometer mileage test_mileage anonymised` gave no registry or downstream hits. Type, instrument and archive gave 0/0/0. A host grep for `data.dft.gov.uk` and `e3939ef8` matched only this candidate. `novelty.py --url` crashed on a malformed URL in another recipe, which is a tool issue to fix separately.
- Strict v2 (driver): OK. Nearest `tr_train:prob_dino_attn` at fdist 0.2158; best_bf 1.757 (top op `zl.field_lz`); gap -7.42%. No redundant, sibling, fill or interleave flags.
- Homogeneity judgement: classes and test types are one quantity on one lattice, with the same population mix every day. The pre-2022 km minority is source-documented and disclosed. Accepted without a class-4-only restriction.
