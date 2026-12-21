# ICES DATRAS otter-trawl survey otolith-read fish age (CA AgeRings), int8

Fish ages in whole years, read by counting annual growth rings in otoliths.
The source is the `AgeRings` field of the ICES DATRAS CA (age/biological
sample) exchange records from the ICES-coordinated otter-trawl bottom-trawl
surveys. One sample is one survey-year-quarter, which is one published file
covering every national vessel. Each CA row contributes its value in
published row order.

- Source: ICES DATRAS, https://datras.ices.dk/ (portal page
  https://www.ices.dk/data/data-portals/Pages/DATRAS.aspx)
- License: CC BY 4.0. The ICES Data Policy (approved by ICES Council in
  October 2021, fetched 2026-12-21) says "All public data are under the
  Creative Commons (CC BY 4.0) licence".
- Citation: ICES Database on Trawl Surveys (DATRAS), accessed 2026-12-21, ICES,
  Copenhagen, Denmark.
- Field semantics, from the ICES DATRAS field description workbook
  (`DATRAS_Field_descriptions_and_example_file_September2026.xlsx`):
  - the age field is "Age of specimen in years";
  - "For the fields with no information but header, please submit -9".

## Relation to the accepted DATRAS recipe

`ices_datras_hl_catch_category_weight_g_u32` reads a different file. It uses
the HL (length-frequency/catch) record type, with the HH haul headers, and
its quantity is catch weight in grams. This recipe downloads only the CA
record type, which is a separate published file per survey-quarter, and its
quantity is individual fish age. No CA file and no HL column is shared
between the two.

## Scope (one rule for every survey)

`resources.tsv` lists 573 (survey, year, quarter) triples. `discover.sh`
resolved them on 2026-12-21 from the DATRAS XML services `getSurveyList`,
`getSurveyYearList` and `getSurveyYearQuarterList`. The rule is: the
ICES-coordinated otter-trawl bottom-trawl surveys, survey years up to 2025.

| Survey | Area | Gear |
|---|---|---|
| NS-IBTS | North Sea | GOV otter trawl |
| EVHOE | Bay of Biscay / Celtic Sea | GOV |
| FR-CGFS | Eastern Channel | GOV |
| IE-IGFS | Irish shelf | GOV |
| NIGFS | Irish Sea | rockhopper otter trawl |
| SCOWCGFS, SWC-IBTS | Scottish west coast | GOV |
| SCOROC, ROCKALL | Rockall | GOV |
| SP-NORTH, SP-PORC, SP-ARSA | Spain north / Porcupine / Gulf of Cadiz | Baka otter trawls |
| PT-IBTS | Portugal | NCT otter trawl |
| BITS | Baltic Sea (WGBIFS) | TV3 otter trawls |

Excluded surveys:
- Beam-trawl surveys (BTS, BTS-VIII, BTS-GSA17, DYFS, SNS), which use
  different gear and catch a different regime of small flatfish and shrimp.
- DWS, the deep-water survey. Its long-lived deep-water species can exceed
  100 years, which is a different regime and close to the int8 limit.
- Test-DATRAS.
- The special-purpose surveys Can-Mar, CODS-Q4, FR-WCGFS, IE-IAMS, IS-IDPS,
  NL-BSAS, NS-IDPS, NSSS and SE-SOUND.

BITS is included, unlike the HL recipe. AgeRings is the same quantity there,
read with the same otolith method from the same kind of gear, and it falls in
the same value range: probes of BITS 2015 Q1 and 2022 Q4 give a maximum of 22
and a -9 share of 7% and 17%. The HL recipe left BITS out for HL-specific
reasons, since catch weights depend on the regional catch regime.

## Quantity and value semantics

- Each CA row is one biological sample record. Usually that is one fish
  (`CANoAtLngt` = 1). Sometimes it is an age-length group of several fish
  that share length, sex, maturity and age. The value is written once per
  row, as published, and is not expanded by `CANoAtLngt`.
- Rows come grouped by haul, then species, then ascending length class. Ages
  therefore form stepped, mostly non-decreasing runs inside each species
  block.
- When `PlusGr` is `+`, the value is the plus-group age as published (that
  age or older). These rows are counted in `ingest_stats.json`.
- `-9` is the DATRAS missing code. It means the fish was measured, and
  perhaps sexed, weighed or staged for maturity, but not aged. Labs age only
  target species or subsamples, so blocks of `-9` alternate with aged blocks.
  The code is kept as the native value; this is why the stream is signed
  int8.
- A blank or `NA` cell is not a documented DATRAS code. Such rows are dropped
  and counted. Probes found none.
- A negative value other than -9 is neither a valid age nor a documented
  code. Such rows are dropped and counted (`invalid_negative_dropped`), never
  remapped to -9. The full download had 2,324: Spanish hake (`126484`) coded
  `-1` in SP-NORTH 2021/2022/2025 Q4 and SP-PORC 2021 Q3 (2,322 rows), and
  the Polish typos `-5` and `-95` in BITS 2023 Q1.
- Any non-integral value and any value above 127 is fatal. Integral float
  strings such as `2.0` are read as integers.
- In-range published values are not edited. BITS 2007–2012 contains 54
  Danish cod values of `99`, which is probably a national "unreadable" code
  rather than an age, and one `53`. Both are kept as published (0.002% of
  values).

## Pipeline

1. `download.sh` makes one `GetDATRAS.aspx?recordtype=CA` call for each
   pinned triple. Calls run one at a time, with `DELAY=1` s between them and
   up to `MAX_TRIES=6` tries each, under User-Agent
   `openzl-public-datasets-ices-datras/1.0`. Responses are handled as
   follows:
   - A zip is checked by `scripts/datras_ca.py check-zip`. It must hold
     exactly one `Table.csv` with the required CA header fields, and every
     row must be `CA` for the requested survey, year and quarter. Every
     `AgeRings` cell must be blank, `NA`, or an integral number.
   - HTTP 204 means the quarter has no CA rows. It gets a `.empty` marker.
   - The 11-byte `Bad Request` body (HTTP 400), an HTML page served with
     HTTP 200, any other body that is not a zip, and zips that fail
     validation are rejected and retried.
   - The run fails in two cases: a triple still fails after the retries, or
     more than 50% of triples have no CA rows.

   Each zip's size, sha256 and row count go to `downloads/<id>/inventory.tsv`
   and `logs/<id>/inventory.<ts>.tsv`, along with its -9, blank/NA and
   out-of-range counts and its maximum `AgeRings` and `DateofCalculation`.
   Hashes are not pinned, for two reasons: DATRAS reprocesses its data, and
   the server rebuilds each zip on request (EVHOE 2015 Q4 came back as
   28,807 bytes and then 28,783 bytes). Re-running the script resumes; valid
   cached zips are kept.
2. `build.sh` first runs `datras_ca.py selftest`, which checks both parsers on
   a synthetic zip containing BOM, CRLF, `2.0`, blank, `NA`, plus-group rows
   the dropped negatives `-1` and `-95`, and the fatal cases `2.5`, `abc`,
   `128` and `-2.5`. It then runs
   `datras_ca.py build` (`csv.DictReader`, `int(float())`), which writes each
   kept quarter to `samples/<id>/<id>/<SURVEY>_<YEAR>_Q<Q>.i8.bin` in
   published row order. Two kinds of quarter are dropped: those with fewer
   than 1,000 values, and those where `-9` makes up 80% or more of the
   values, which includes quarters where nothing was aged. Per-quarter
   counts, drop reasons, the stored-value histogram and the series-level
   `-9` share go to `filtered/<id>/ingest_stats.json`. Index min/max are
   computed from the stored int8 bytes.
3. `verify.sh` (`datras_ca.py verify`) re-derives every sample independently,
   using `csv.reader` with header positions and a regex integer parse, and
   applies the same drop rules. It checks:
   - bytes, sha256, min, max, counts and survey/year/quarter against the
     index;
   - that each sample has at least 3 distinct values, no single value at 80%
     or more, and at least one positive age;
   - the manifest totals and the repository floors.

   It prints the value histogram, the `-9` share at series level and for the
   worst sample, and the number of samples per survey.

## Probe evidence (2026-12-21)

| File | rows | -9 share | max | distinct |
|---|---:|---:|---:|---:|
| NS-IBTS 2020 Q1 | 49,959 | 0.491 | 21 | 21 |
| NS-IBTS 2024 Q3 | 35,562 | 0.262 | 24 | 23 |
| NS-IBTS 2010 Q3 | 22,680 | 0.175 | 22 | 23 |
| NS-IBTS 1995 Q1 | 3,701 | 0.000 | 12 | 12 |
| BITS 2015 Q1 | 12,638 | 0.070 | 22 | 24 |
| BITS 2022 Q4 | 13,747 | 0.167 | 22 | 24 |
| IE-IGFS 2018 Q4 | 14,437 | 0.421 | 23 | 24 |
| EVHOE 2015 Q4 | 4,168 | 0.319 | 15 | 14 |
| SP-PORC 2015 Q3 | 3,430 | 0.677 | 17 | 19 |
| PT-IBTS 2015 Q4 | 3,718 | 0.949 (dropped) | 19 | 21 |
| SCOROC 2015 Q3 | 950 (dropped) | 0.000 | 11 | 11 |

Two quarters returned HTTP 204: SWC-IBTS 2005 Q1 and DWS 2015 Q3 (DWS is out
of scope).

A Strict v2 gate (`zlsim.py gate`) on the 13 kept probe quarters returned
**STRONG**. The nearest family was `nasa_pds_viking2_seis_highrate_velocity_i8`
at fdist 0.4375, with no clone against any 8-bit family.

## Realized output

Download (2026-12-21): 573 pinned triples, giving 427 zips (23,152,983 bytes) and
146 HTTP 204 empty quarters (mostly early survey years from before CA data
existed). No triple failed.

Build and verify:
- 332 samples, 3,277,331 int8 values (3,277,331 bytes), median 5,158.5
  values per sample (range 1,002–63,357).
- 95 quarters dropped: 63 with fewer than 1,000 values, and 32 with a `-9`
  share of 80% or more.
- Samples per survey: BITS 65, EVHOE 17, FR-CGFS 8, IE-IGFS 23, NIGFS 31,
  NS-IBTS 66, PT-IBTS 4, ROCKALL 6, SCOROC 11, SCOWCGFS 29, SP-ARSA 2,
  SP-NORTH 30, SP-PORC 21, SWC-IBTS 19.
- `-9` share is 0.260 for the series and 0.787 for the worst sample. No
  blank or `NA` cells were found; 2,324 invalid negatives were dropped;
  1,685 rows are plus-group rows.
- Stored values: `-9` 852,232; ages 0–31 (0: 179,803, 1: 567,855,
  2: 571,953, 3: 418,196, 4: 272,724, 5: 167,980, then a declining tail);
  `53` ×1 and `99` ×54 as published.

Strict v2 gate (`zlsim.py gate`) on the full build: verdict **OK**, with no
redundancy, no sibling clones and no fill or interleave warnings.
- Best ratio 3.69, top op `zl.delta_int`, mode share 0.572.
- Nearest families by fdist:
  - `dwd_cdc_hourly_cloud_layer1_genus_code_u8`: fdist 0.348, d_bf 0.31,
    not a clone
  - `homehar_esp32c6_csi_iq_i8` (transformer training pool): fdist 0.478
  - `modis_mod21a2_8day_emis31_u8`: fdist 0.491
