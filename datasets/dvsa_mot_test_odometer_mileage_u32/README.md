# dvsa_mot_test_odometer_mileage_u32

Odometer readings (`test_mileage`) recorded by MOT testers at every periodic
roadworthiness test carried out in Great Britain in 2010. The source is the
Department for Transport / DVSA *Anonymised MOT tests and results* file
`test_result_2010.txt.gz`, published under the Open Government Licence v3.0.
Each test day becomes one raw little-endian `uint32` sample.

## Source

- Catalogue: <https://www.data.gov.uk/dataset/e3939ef8-30c7-4ca8-9c7c-ad9475cc9b2f/anonymised_mot_test>
  (CKAN `license_id = uk-ogl`, publisher Department for Transport).
- Data: `https://data.dft.gov.uk/anonymised-mot-test/test_data/test_result_2010.txt.gz`
  (1,018,342,757 bytes; gzip member `test_result_2010.txt`).
- Field reference: `mot-testing-data-user-guide-v5.1.odt` (sha256-pinned).
  It defines Test Mileage as "Mileage recorded at point of test"
  (`TESTMILEAGE INT UNSIGNED`).

Only 2010 is used: one year has about 36M tests, and 2010 alone gives
142,824,620 bytes of primary data. The 2005-2016 files share one schema. The 2017+
releases are zips compressed with Deflate64, which Python cannot decode, and
are not used.

## Download notes

`data.dft.gov.uk` ignores `Range` and answers `HEAD` with 405, so `curl -C -`
cannot resume. `download.sh` therefore restarts from zero on each attempt
(8 attempts at most), writes into a `.part` file, and uses
`--speed-limit 1024 --speed-time 120` to detect stalls instead of a hard
timeout. It checks:

- the exact size;
- `gzip -t` integrity over the whole file;
- the exact header line, plus the format of the first 100k rows;
- the licence and resource listing in the CKAN record;
- the pinned sha256 of the user guide.

The data file's sha256 is pinned in `download.sh`, `verify.sh` and the
manifest: `b3a730544a67bcf4dc98c1f083e9292e1c64af876a656658049dc9aa3d9bde04`.

## Output

- `samples/dvsa_mot_test_odometer_mileage_u32/test_mileage_u32/YYYY-MM-DD.u32`
  holds the non-empty `test_mileage` values of that test day, in file order.
- `index/dvsa_mot_test_odometer_mileage_u32/samples.jsonl` has one row per
  day: the standard fields plus test_date, source_rows, empty_mileage_rows,
  zero_values, value_999999, min, max, distinct and sha256.
- `filtered/dvsa_mot_test_odometer_mileage_u32/ingest_stats.json` holds the
  totals and the test_class_id and test_type tallies.

## Realized output (2010)

- 365 samples (2010-01-01 to 2010-12-31, every calendar day present),
  35,706,155 values, 142,824,620 bytes.
- Source rows: 36,134,920. Empty `test_mileage` rows dropped: 428,765.
- Values per day: min 37 (2010-12-25), median 122,062, max 167,443. Eleven
  Sunday/holiday samples hold fewer than 1,000 values.
- Placeholders kept as source values: there are 0 zero readings in 2010 (the
  minimum is 1), and 218 values equal 999999.
- 17,642,098 values (49.4%) are above 65,535.
- test_class_id tallies: 4 = 34,179,326; 7 = 809,685; 2 = 783,497;
  1 = 293,776; 5 = 53,216; 3 = 15,420. test_type tallies: NT = 28,242,327;
  RT = 7,892,516; ES = 77.
- Typical weekday (2010-06-15): p1 4,300, median 63,369, p99 203,752.

## Policy

- **Sample boundary:** the file is ordered by `test_date`. The build fails if
  a date regresses or appears in two separate runs. Sunday and holiday
  samples are small (hundreds of tests) and weekday samples are large
  (about 100k). The median is far above 1,000.
- **Missing values:** an empty `test_mileage` is dropped and counted.
  Everything else is kept unchanged, including the 0 and 999999 placeholders,
  whose counts are recorded per day and in total.
- **Units:** the pre-2017 schema has no unit field. The user guide states that
  before 2022 the value "sometimes holds a value that is actually kilometres
  rather than miles". No correction was applied upstream or here.
- **Homogeneity:** all test classes (mostly class 4 cars and light vans) and
  test types (NT and RT) are kept, because the quantity is the same
  tester-recorded odometer reading in all of them.
- **Privacy:** `vehicle_id`, `test_id`, `postcode_area`, make, model and
  colour are never emitted.

## Run

```
bash staging/dvsa_mot_test_odometer_mileage_u32/download.sh
bash staging/dvsa_mot_test_odometer_mileage_u32/build.sh
bash staging/dvsa_mot_test_odometer_mileage_u32/verify.sh
```

`verify.sh` re-derives every sample with a separate decoder: raw zlib over
every gzip member, manual line splitting and `struct` packing. It checks the
samples byte for byte, along with every index field, the date order, the row
accounting, the floors and the manifest totals.
