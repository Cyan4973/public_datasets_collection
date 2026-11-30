# NHTSA NCAP frontal rigid-barrier load-cell force, float32

This recipe collects per-cell impact-force time histories from the rigid
load-cell barrier wall used in NHTSA New Car Assessment Program (NCAP) 35 mph
full-frontal crash tests. The barrier face is a grid of 11 rows x 16 columns
of load cells (the "ADVANCED RESEARCH LOAD CELL BARRIER"). Each cell records
the longitudinal force (`XG FORCE`, newtons) that the crushing vehicle front
applies to it, every 100 us from -30 ms to +299.9 ms around first contact.

One natural record is one curve: one load-cell channel of one crash test. In
NHTSA's distribution it is one UDS-1992 file inside the test's UDS zip. Each
sample holds 3,300 float32 values (13,200 bytes).

Run from the repository root:

```bash
bash staging/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/download.sh
bash staging/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/build.sh
bash staging/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/verify.sh
```

## Source and rights

- API: `https://nrd.api.nhtsa.dot.gov/nhtsa/vehicle/api/v1`
  (`by-search`, `vehicle-documents/test-no/<n>`, `get-barrier-info/<n>`).
- Files: `https://nrd-static.nhtsa.dot.gov/compress/uds/vehdb/v<NN000>/v<NNN00>/v<NNNNN>UDS.zip`.
  The naive `v<n>/v<n>` path returns 403, so URLs come from the documents
  API's `udsFiles` field.
- Rights: the work was produced for NHTSA (a U.S. federal agency), so it is
  public domain under 17 USC 105. The data.gov / DOT catalog entry "Vehicle
  Crash Test Database" (`https://catalog.data.gov/dataset/vehicle-crash-test-database`,
  identifier `https://data.transportation.gov/api/views/ubt8-8i5i`) lists
  `accessLevel public`, `rights ["public"]`, publisher National Highway
  Traffic Safety Administration, and the description "The NHTSA Vehicle Crash
  Test Database contains engineering data measured during various types of
  research, the New Car Assessment Program (NCAP), and compliance crash
  tests." Its `license` field is empty. This is the same basis as the accepted
  `nhtsa_fars_2022_crash_tables_f64`.

## How the test list was resolved (`discover.py`, `discovery_census.json`)

1. `by-search` over test numbers 5000-13000, sharded because pages cap near
   2,500 rows. Keep `NEW CAR ASSESSMENT TEST` / `VEHICLE INTO BARRIER` /
   `impactAngle 0`.
2. `get-barrier-info` keeps `LOAD CELL BARRIER` + `ADVANCED RESEARCH LOAD
   CELL BARRIER` + `RIGID` + angle 0. In 9000-11000 this leaves 91 of the
   145 NCAP frontal tests. The rest are:
   - the 36-cell `FRONTAL FLAT BARRIER WITH 36 LOADCELLS` (20, e.g. 9982);
   - the TRC `HIGH RESOLUTION 11X16 LOAD CELL BARRIER` (28);
   - plain flat barriers, or no barrier record.

   Before about test 8200 (model years 2005-2012) no NCAP frontal test uses
   the ARLCB. Those tests have flat, 36-cell or uncommented barriers.
3. `vehicle-documents` gives the UDS zip URL. A HEAD request gives its size,
   ETag and Last-Modified. The ETag equals the MD5 for single-part S3
   objects, and every kept test is single-part. This was checked on locally
   fetched zips.
4. Range requests read each zip's central directory and three mid-archive
   members, without downloading the whole archive. Their curve headers give
   the number format, the point window and the increment. All 138 ARLCB
   tests:

   | lab | barrier-channel window | rate | 8000-8999 | 9000-11000 | 11001+ |
   |---|---|---|---|---|---|
   | KARCO | -300..2999 | 100 us | **8 (kept)** | **30 (kept)** | 0 |
   | KARCO | -300..3000 | 100 us | 1 | 9 | 0 |
   | KARCO | -500..2999 | 100 us | 0 | 7 | 7 |
   | MGA | -200..2999 | 100 us | 5 | 0 | 0 |
   | MGA | -500..2999 / -500..3000 | 100 us | 7 | 35 | 6 |
   | MGA | -500..9, all barrier channels `CHANNEL FAILED` | 100 us | 0 | 1 (10552) | 0 |
   | Calspan | -1000..6000 | 50 us (20 kHz) | 0 | 9 | 13 |

The recipe keeps exactly one regime: KARCO-run ARLCB tests whose barrier
channels use the -300..2999 window at 100 us, big-endian `SUN` files (one
lab, one barrier, one DAS configuration). That is **38 tests** (8204-10681,
model years 2013-2019, 128,453,840 download bytes), which is every test of
this regime that the API lists. It falls short of the screener's suggested
40-80 tests because the regime itself is finite: KARCO used -300..3000 in
2014-16 and switched to -500..2999 from 2019. The neighbouring regimes are
excluded on purpose:

- other window lengths (3301 and 3500 points), as the screener required;
- MGA, which uses a different lab DAS and comment convention
  (`BARRIER K-01 FX`);
- Calspan's 20 kHz re-exports.

Widening to KARCO -300..3000 (+10 tests) or to the MGA -500..2999 tests
would be possible, but it would mix sample lengths and labs.

## UDS-1992 decoding (`scripts/uds1992.py`)

The file is a sequence of 512-byte records. Each record starts with a
12-byte ASCII tag:

- record 0, `UDS-1992`: the file header. Bytes 26-29 give the number format
  (`SUN ` = big-endian, `IEEE` = little-endian) and bytes 49-52 hold the
  test number.
- record 1, `CURVE HDR`: the curve header, with fixed-width ASCII fields.
  Sensor attachment (`LOAD CELL ROW r COLUMN c`) at +42, axis at +86, sensor
  type at +88, units at +108, status at +168, comment at +208, and barrier
  comment at +372. First and last point index (int32) are at +278/+282 and
  the increment (float32) at +286.
- records 2 onward, `Y DATA`: each carries 125 float32 values (500 bytes)
  after its tag. A curve holds last-first+1 values. The unused slots of the
  last record are zero. Some `IEEE` exports add one empty record when the
  count is a multiple of 125.

The scout's probe hit a stray value of 2.8e15 because it read straight
across a record boundary into the next `Y DATA` tag (`0x59202020` = "Y   ").
The parser removes every tag. A self-test runs at every build: it
round-trips synthetic big- and little-endian curves and rejects corrupted
tags, non-zero padding and surplus records. On the real data it was checked
against the ISO-MME ASCII export of test 10000. All 580 non-acceleration
curves, including all 176 BARRIER FX curves, match value-for-value. The 52
acceleration channels differ only because ISO stores m/s^2 where UDS stores g.

## Selection and missing-value policy

A curve is kept when all of these hold:

- sensor `FORCE`, axis `XG`, units `NEWTONS`;
- attachment `LOAD CELL ROW r COLUMN c`;
- comment exactly `BARRIER FX` (a trailing comma is tolerated);
- status `AS MEASURED`;
- barrier comment `ADVANCED RESEARCH LOAD CELL BARRIER`;
- window -300..2999 and increment float32 `0x38d1b717` (1e-4 s).

Annotated curves such as `BARRIER FX, CHANNEL FAILED ...` are excluded. A
kept curve is then excluded whole if any of these is true:

- it contains a non-finite value;
- any |F| is above 1e6 N;
- it is constant;
- its peak |F| is below **500 N**. This is the baseline-only threshold,
  about 50 quantization steps. On test 10000 every cell peaks at 1.48 kN or
  more, so the rule only removes dead or out-of-footprint cells.

No value inside a kept curve is changed, dropped or imputed. `verify.sh`
recomputes the same tallies with an independent decoder and requires them to
equal the build's.

## Output

- `samples/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/barrier_fx_f32/v<test>_r<row>c<col>.f32`:
  3,300 little-endian float32 values each.
- `index/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/samples.jsonl`: the
  standard fields plus test number, model year, vehicle, cell row/column, UDS
  member, min/max (from the stored float32), peak |F|, distinct-value count,
  mode share and SHA-256.
- `filtered/nhtsa_vehdb_ncap_barrier_loadcell_force_f32/build_stats.json`:
  per-test kept/excluded tallies, aggregate SHA-256, and quantization
  statistics.

## Quantization (for the judge)

These values are engineering-unit DAS readings: an ADC count times a
non-dyadic per-channel scale, with a step of about 9.7-11.3 N. They are not
continuous floats. On test 10000 (176 curves) the statistics are:

- distinct values per 3,300-sample curve: min 108, median 189, p90 612,
  max 814;
- share of the most common value: median 0.124, p90 0.336, max 0.595;
- peak |F|: min 1.48 kN, median 4.79 kN, max 87.8 kN.

UDS float32 is NHTSA's own native distribution format. The alternatives are
ISO-MME ASCII and TDMS float64, and raw counts are not published.

Corpus-wide (realized build, 6,614 curves, from `build_stats.json`):

- distinct values per curve: min 69, p10 144, median 230, p90 580, max 1,188
  (out of 3,300 samples);
- share of the most common value: min 0.006, median 0.104, p90 0.171,
  max 0.716 (in quiet cells the mode is usually exact 0.0; median exact-zero
  share is 0.018, and 22 curves exceed 0.3);
- peak |F|: min 721 N, p10 1.81 kN, median 4.94 kN, max 265.5 kN.
  37 curves peak below 1 kN and 371 below 1.5 kN. These are cells outside the
  vehicle footprint that show only noise and small vibration. They are kept,
  because 500 N is the documented threshold and they are real AS MEASURED
  channels. 51 curves peak above 100 kN; these are mostly the
  engine and frame-rail cells of trucks and SUVs (F250, Expedition, Armada,
  Titan).
- Questionable outlier: test 9757 (Nissan Versa Note) cell r8c3 has a single
  -265.5 kN sample amid a curve whose neighbours peak near 12 kN. Exact 0.0
  makes up 53% of its samples. NHTSA does not annotate it, and the recipe does
  not apply ad-hoc per-curve spike filtering, so it is kept as published.
- zlsim breadth gate: verdict OK, own held-out ratio 4.62. The nearest family
  is `open_meteo_dew_point_f32` (feature distance 0.049, compression loss
  0.075), then `air_dewp` and `ptbxl_ecg_lr_12x1000_f32`; none is within the
  redundancy rule.

## Novelty

`tools/autocollect/novelty.py` (URL `nrd-static.nhtsa.dot.gov/compress/uds/vehdb/`,
terms crash, barrier, load cell, nhtsa, uds) finds no recipe, registry entry
or downstream family with crash-test transducer data. The only NHTSA family is
`nhtsa_fars_2022_crash_tables_f64` (downstream `nhtsa_fars_f64`), which holds
tabular accident records from a different database. The closest physical
quantity in the corpus is the walking-gait force plate
(`figshare_fukuchi_forceplate_c3d_f32`). That data is quasi-static body
weight (~1 kN) and continuous. These curves are ~100 ms impact pulses
(per-cell peaks from about 0.7 kN up to ~265 kN) on a ~10 N DAS lattice,
preceded and followed by baseline. The zlsim result is given above.

## Scope

- Realized: 38 tests (model years 2013-2019; 2017 and 2018 have 12 tests each,
  the other years 2-5), 6,614 curves x 3,300 float32 values = 21,826,200
  values, 87,304,800 bytes. Aggregate SHA-256 (over `name\tsha256` lines):
  `abe7ad01a9681461cecef655ce76177cb8b430a2d2229c96856c83c457d4b457`.
- Exclusions: 59 annotated (`CHANNEL FAILED ...`), 2 status not AS MEASURED
  (10168), 1 with a different barrier comment (10681), 1 baseline-only peak
  below 500 N (10027). Test 10027's zip carries only 165 BARRIER FX channels
  (11 cells absent at source), so it yields 163. The heaviest losses are
  10349 (157 kept), 10346 (164) and 10189 (166).
