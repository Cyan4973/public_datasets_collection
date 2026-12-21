# USBR RISE Daily Reservoir Storage (whole acre-feet), UInt32

Daily reservoir storage volume, as published by the US Bureau of Reclamation in
RISE (Reclamation Information Sharing Environment). The RISE parameter is
`Lake/Reservoir Storage` (parameterId 3), with unit `af`, timestep `daily` and
aggregation `instant`. Each sample is one reservoir's complete daily record,
from the start of the series through the end of water year 2026 (2026-09-30).
Values are stored unchanged as little-endian `uint32` whole acre-feet.

Reclamation computes storage operationally: it measures the pool elevation
and converts it to a volume through the reservoir's area-capacity table. The
series are slow state curves: seasonal fill and drawdown, multi-year droughts
and flood-control steps. They are not cumulative sums. Daily changes range
from 0 to about 10^5 af.

## Source and license

- API: `https://data.usbr.gov/rise/api/`. Access is anonymous and keyless.
- Data: one CSV per catalog item, from
  `result/download?type=csv&itemId=<id>&after=1900-01-01&before=2026-09-30&order=ASC`.
  A metadata check runs against `catalog-item/<id>`.
- License: the data are a US Government work (17 U.S.C. 105). They are
  Reclamation's own operational records, not donated material. The DOI
  copyright notice (<https://www.doi.gov/copyright>) states: "Generally,
  materials produced by federal agencies are in the public domain and may be
  reproduced without permission." `download.sh` fetches that page and fails if
  the sentence is missing. The RISE item disclaimer only says the data are
  provisional ("Data are provisional and subject to revision unless otherwise
  noted").

## Scope (pinned in `items.tsv`)

`discover.sh` ran once on 2026-12-21. It crawled all 90 catalog pages
(8,930 items) sequentially, because the listing ignores `parameterId`
filters. It found 225 daily, instant `Lake/Reservoir Storage` items in
`af`, sorted below by source system and outcome.

| Source system | Items | Decision |
|---|---|---|
| HAR (California-Great Basin / CVO) | 12 | 8 pinned (5 built, 3 rejected for fractional rows); 4 afterbays excluded |
| lchdb2 (Lower Colorado hdb) | 3 | pinned; Mead and Havasu built, Mohave rejected (1 fractional row) |
| uchdb2 (Upper Colorado hdb) | 57 | excluded: fractional af (e.g. Paonia 13,561 of 14,388 rows) |
| GPHYDROMET (Great Plains / Missouri Basin) | 83 | excluded: fractional af (e.g. Green Mountain 12,533 rows) |
| CPNHydromet (Columbia-Pacific Northwest) | 66 | excluded: fractional af (probes: American Falls 402, Kachess 882, Grand Coulee 9 fractional rows) |
| UCHDB2 | 4 | excluded: modeled (`isModeled = true`, 2010-2099) |

Not counted above: the 56 uchdb2 `Lake/Reservoir Change In Storage` items
(the "Delta Storage" titles) and the 2 `Bank Storage` items. They are
different quantities (daily sums), and their parameter name does not match
anyway.

The fractional-af systems are left out whole. Rounding them would invent a
quantization, and rescaling them would change the unit. In CPNHydromet the
values are mostly integral, with scattered fractional rows. Keeping only the
items that happen to have no fractional row would be a selection artefact, so
the whole system is excluded.

Afterbays excluded for width honesty: Keswick (10794), Lewiston (10798),
Natoma (10819) and Spring Creek (10837). These small re-regulating reservoirs
have capacities between about 5,900 and 24,000 af, so their samples would
never leave the uint16 range. `build.sh` also rejects any series whose
maximum is below 65,536 af.

Pinned and downloaded: 11 items. Built: 7 samples. Four series were
rejected whole at build time because their records contain fractional
values. They were not rounded:

| item | reservoir | system | fractional rows | first fractional row |
|---|---|---|---|---|
| 6134 | Lake Mohave (Davis Dam) | lchdb2 | 1 | 2006-12-02: 1509.6, a mis-scaled 1,509,620 |
| 10774 | Folsom Lake | HAR | 4 | 1955-04-01: 78662.2 |
| 10787 | Cachuma Lake (Bradbury Dam) | HAR | 1,064 | 1988-09-22: 99916.1 |
| 10843 | New Melones Lake | HAR | 76 | 1992-09-13: 99561.3 |

Realized output (build of 2026-12-21):

| item | reservoir | system | period | values | min | max | distinct |
|---|---|---|---|---|---|---|---|
| 6124 | Lake Mead (Hoover Dam) | lchdb2 | 1937-05-28..2026-09-30 | 32,633 | 6,826,340 | 29,904,000 | 17,621 |
| 6129 | Lake Havasu (Parker Dam) | lchdb2 | 1938-10-01..2026-09-30 | 31,600 | 23,500 | 856,600 | 6,022 |
| 10782 | Lake Berryessa (Monticello Dam) | HAR | 1957-01-09..2026-09-30 | 25,463 | 0 | 1,733,450 | 9,845 |
| 10807 | Millerton Lake (Friant Dam) | HAR | 1944-02-22..2026-09-30 | 30,169 | 24,700 | 528,768 | 10,872 |
| 10827 | Whiskeytown Lake | HAR | 1963-05-01..2026-09-30 | 22,947 | 0 | 258,552 | 2,325 |
| 10854 | Trinity Lake | HAR | 1962-11-01..2026-09-30 | 23,342 | 222,350 | 2,588,340 | 10,974 |
| 10864 | Shasta Lake | HAR | 1943-12-30..2026-09-30 | 30,223 | 15,200 | 4,550,300 | 12,880 |

Total: 196,377 values, 785,508 bytes, median 30,169 values per sample. Every
sample maximum is at least 258,552 af, well above the uint16 range. This is
every large Reclamation reservoir whose complete RISE record is in integral
acre-feet. The family is small because the source is small, not because it
was cut down.

## Download (`download.sh`)

- Items are fetched strictly one at a time, with 6 s pauses. Each request
  uses `curl --retry 5 --retry-all-errors`, and up to 5 or 6 outer attempts
  with 60-90 s back-off. The RISE server answers request bursts with empty
  replies for 1-2 minutes.
- The query window is pinned: `after=1900-01-01`, `before=2026-09-30`.
- Each CSV is validated by `scripts/rise.py validate-csv`. The checks are:
  - the `#SERIES DATA#` marker is present;
  - the header is exact: 7 columns for HAR, or 9 columns with
    `timeStep,resultType` for lchdb2;
  - every row has the pinned location name, parameter
    `Lake/Reservoir Storage` and `af`/`daily`/`instant`. The pinned name
    is the one the CSV itself publishes, which can differ from the catalog
    title. Trinity (10854) is titled "...Dam and Power Plant" in the
    catalog, but its CSV rows read `Trinity Lake Dam and Powerplant`.
    Item identity is pinned separately by item id and `locationSourceCode`;
  - `Result` is empty or plain decimal text;
  - timestamps strictly increase and stay inside the window;
  - there are at least 1,000 rows.

  Any failure rejects the payload.
- Pinning: the CSV preamble contains the download date, so the whole-file
  hash changes every day. The pin is therefore `series_sha256`, the SHA-256 of
  the bytes after the `#SERIES DATA#` line, plus the row count. Both live in
  `items.tsv` and were filled from the 2026-12-21 `download_inventory.jsonl`.
  A mismatch means Reclamation revised the provisional record:
  `download.sh` stops and does not retry. `verify.sh` re-checks the pins
  against the stored CSVs.
- The catalog JSON per item is checked for parameterId 3, unit, timestep,
  transformation, `isModeled = false` and the pinned source and location
  codes.

## Build (`build.sh`)

The build has row rules and series rules. `verify.sh` applies the same rules
with an independent parser.

Row rules:
- An empty `Result` (missing day) is dropped.
- If a `resultType` column exists and its value is not `observed`, the row is
  dropped.
- Zero placeholders are dropped. These are interior zero runs, meaning a
  maximal run of `0` with non-zero values on both sides, plus a lone `0` at a
  series edge next to a non-zero value. In the realized data:
  - Whiskeytown has 31 zeros on weekends and holidays from May to August
    1963, during its first filling (e.g. 10,300, 0, 0, 13,800).
  - Havasu has 0 on 1994-10-08 and 1994-10-09, between 557,050 and
    555,030 af.
  - Shasta's 2026-11-30 edge zero, between 2,286,270 and 2,316,100 af, falls
    outside the pinned window, but it is the same pattern.

  A reservoir cannot empty and refill within a day. `series_decisions.tsv`
  lists every dropped timestamp.
- Leading or trailing zero runs of length 2 or more are kept as published.
  They show an empty pool at dam closure: Berryessa on 1957-01-09/10 (then
  809, 1,585, ...) and Whiskeytown on 1963-05-01/02 (then 714, 1,010, ...).
- Non-zero values are never altered (see Caveats).
- Gaps are not filled.

Series rules: the whole series is rejected if any of these hold. A rejected
series is never rounded.
- any non-integral `Result`;
- any value that is negative or at least 2^32;
- fewer than 1,000 retained values;
- fewer than 100 distinct values;
- a maximum below 65,536 af.

Output:
- One `<item_id>_<locationSourceCode>.bin` per kept reservoir.
- `samples.jsonl`, which also records the first and last timestamp, the
  min/max, the distinct count, and the counts of dropped rows by rule.
- `filtered/.../series_decisions.tsv`, which records every item's outcome and
  the timestamps of any dropped zero placeholders.

## Verify (`verify.sh`)

`verify.sh` re-parses every CSV with a regex line parser (no `csv` module, no
`Decimal`) and re-applies the rules above. It then checks:
- each sample is byte-identical to the re-derivation;
- every index field;
- that rejected items agree with `series_decisions.tsv`;
- the series pins;
- each sample has at least 100 distinct values and a maximum of at least
  65,536;
- the floors;
- the manifest `sample_count` and `total_size_bytes`.

## Caveats

- Values are provisional and Reclamation revises them, mostly in the latest
  months. The pins detect revisions; they cannot restore an older version.
- The precision step changes within a record. Mid-century values sit mostly
  on a 100-af or 10-af lattice, while modern ones use 1-10 af. Records are
  kept whole and not split by era. It is one unit and one process.
- Some histories begin with the first filling, starting from a few thousand
  af (e.g. Shasta from 15,200 af in 1943).
- Published non-zero values are kept even where they are evidently data-entry
  errors. Havasu has two: 1952-12-02 reads 856,600 between 587,700 and
  585,500, which also makes it the sample maximum, and 1977-05-09 reads
  60,000 between 609,600 and 610,800. No spike rule is applied, because one
  would have to guess a threshold. Large real steps, such as the Millerton
  rise on 1955-12-23 during the December 1955 flood, must stay.
- Nearest existing families are the USGS NWIS daily streamflow and gage
  height families (float64) and NWM retrospective streamflow (int32). None of
  them is a reservoir storage volume. Storage is an integrated state measured
  in acre-feet, with multi-year drawdown and fill cycles, not a flux or a
  stage.
