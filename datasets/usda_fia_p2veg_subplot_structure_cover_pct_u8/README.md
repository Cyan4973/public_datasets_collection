# USDA FIA P2 Understory Vegetation Structure: COVER_PCT per State Table (uint8)

One uint8 sample per US state holding every `COVER_PCT` value of that
state's FIA DataMart `P2VEG_SUBP_STRUCTURE` table, in published row order.

## Material

The USDA Forest Service Forest Inventory and Analysis (FIA) Phase-2
vegetation-structure protocol has the field crew estimate, on each 24-ft
subplot, the percent of the subplot area covered by each growth habit
(`GROWTH_HABIT_CD`) in each height layer (`LAYER` 1-4 by height class,
5 = aerial view, all layers combined). The estimate is ocular, recorded as a
whole percent 0-100, so values heap at 0, 1, 5, 10, 15, ... Layer 5 is a
separate overall estimate, not the sum of layers 1-4.

Growth habits: tally tree TT, non-tally tree NT, shrub SH, forb FB and
graminoid GR occur in all 50 states; FN occurs in 24 states. Three minor codes
also occur: DS (8 interior-west states), SS (AK, CA, OR, WA) and MB (HI only).

Row structure, measured by grouping rows on
(`PLT_CN`, `SUBP`, `CONDID`, `GROWTH_HABIT_CD`) (per-state counts in
`ingest_stats.json` under `per_state.<ST>.structure`):

- 10,647,460 of 10,925,249 values (97.46%) sit in complete LAYER 1-5 blocks.
- 276,053 values (2.53%) come from groups recorded only at layer 5 (aerial
  total):
  - Legacy PNW SH/FB/GR records: CA 70,344 (7.7% of CA, INVYR 2001-2010),
    OR 126,198 (7.4%, 2001-2010), WA 66,414 (7.7%, 2002-2010). They are
    almost free of zeros (15, 36 and 6 zeros, about 0.02%), whereas layer 5
    inside complete blocks of these states is 27% zeros. They sit in the first
    ~10% of each file (CA rows 2.6k-86k, OR 19k-153k, WA 1.1k-81k), in 40-77
    contiguous runs.
  - AK 3,937 (SH/FB/GR, plus 280 TT, INVYR 2005-2011) and HI 387 (SH/FB/GR,
    2010).
  - DS-habit records, INVYR 2019-2023: AZ 2,178, CO 1,172, ID 110, MT 108,
    NM 1,433, NV 1,913, UT 1,709, WY 150.
- 1,736 values (0.016%) come from LAYER-1-only groups: SS in AK (4), CA (202),
  OR (231) and WA (59), and MB in HI (1,240, INVYR 2019).
- Block rows are not always contiguous in published order: 178,576 groups in
  28 states have their rows interleaved with other groups.

These non-block rows are kept. They are the same FIADB column, in the same
unit, on the same 0-100 whole-percent lattice, and come from the same ocular
field estimate. Earlier or regional protocol versions recorded only the aerial
total, or omitted zero rows for a habit. Filtering them out would introduce a
local row selector that the source does not have, so the recipe keeps every
published row.

- Quantity: `COVER_PCT`, integer percent, 0-100, native integer, stored
  unchanged as uint8.
- One FIADB table and schema, one quantity and one lattice across all 50
  states. The P2 vegetation protocol has versions (see the row structure
  above), but every version records the same ocular percent cover.
- Realized build (2026-12-21): 50 samples, 10,925,249 values/bytes. Per state:
  52-101 distinct values, zero share 40.5-61.7% (zero is always the mode, so
  the max mode share is 61.7%, SD). No blanks and no non-integral values.

## Source and scope

- Portal: <https://apps.fs.usda.gov/fia/datamart/CSV/>
- Files: `{ST}_P2VEG_SUBP_STRUCTURE.zip` for the 50 states (`resources.tsv`
  pins the size, HEAD `Last-Modified` 2026-12-16/17, and the sha256 of every
  ZIP from the validated 2026-12-21 download). Total 63,887,743 bytes. The largest is OR at
  10.2 MB and the smallest is RI at 7.5 KB.
- Each ZIP has exactly one member, `{ST}_P2VEG_SUBP_STRUCTURE.csv`, with
  header `CN,PLT_CN,STATECD,UNITCD,COUNTYCD,PLOT,INVYR,SUBP,CONDID,GROWTH_HABIT_CD,LAYER,COVER_PCT,CREATED_DATE,MODIFIED_DATE,CYCLE,SUBCYCLE`.
- Scope is the 50 US states. Not included:
  - DC: the URL returns HTTP 404 with an HTML body.
  - PR and VI: 253-byte header-only ZIPs (no rows).
  - AS, FM, GU, MH, MP and PW (33-142 KB ZIPs): US-affiliated island
    inventories, outside the 50-state scope.
- The ZIPs are downloaded, not the `.csv` URLs. The card's CSV HEAD sizes
  total 1.04 GB, while the ZIPs carry the same table in 64 MB.

## Natural record

A sample is one published state table, the DataMart's file unit. It covers
all inventory years and all subplots of that state. Individual rows (one cover
value) and individual plot visits (on the order of 100 values: 4 subplots x 5-6 growth
habits x 5 layers) are far below the median
floor and are not independently published files. The sample sizes are very
uneven: min 1,230 (RI), then ND 3,095 and DE 3,240; median 50,925; max
1,697,679 (OR). Seven states have fewer than 10,000 values, and the large
western states run from about 400k to 1.7M. Build reports the exact
distribution in `ingest_stats.json`.

## Conversion

- `COVER_PCT` is looked up by header name. Parsing is `int(float(text))` with
  an exact integrality check, and the value must be in 0..100.
- One byte per row, in file order. There is no filtering or reordering by
  layer, growth habit, year or cycle.
- Output: `samples/<id>/cover_pct_u8/{ST}.bin`, plus `index/<id>/samples.jsonl`
  with state, source rows, `blank_skipped`, min/max, distinct count, zero
  share, mode share and sha256.
- Missing values: a blank `COVER_PCT` is skipped and counted (none observed).
  Non-integral values, values out of range, ragged rows or a foreign `STATECD`
  are fatal in download, build and verify.
- Only `COVER_PCT` is emitted. CN, PLT_CN, PLOT, INVYR, LAYER,
  GROWTH_HABIT_CD, dates and cycles are IDs, codes or calendar proxies.
- The sibling cover tables `P2VEG_SUBPLOT_SPP` and `INVASIVE_SUBPLOT_SPP` are
  deliberately not included: this recipe keeps one representative series.

## Scripts

- `download.sh`: curl with resume (`-C -`, retry, stall-based
  `--speed-limit`), into a `.part` file that is renamed when complete.
  - Checks the pinned size and sha256.
  - `scripts/validate_zip.py` checks the ZIP magic (rejects HTML),
    `testzip` CRCs, the member name, the exact header, row width, `STATECD`,
    the `COVER_PCT` lattice, and requires at least 1,000 values.
  - Writes `SHA256SUMS` and per-state inventories.
  - DataMart re-exports tables when new panels load. A refreshed file fails
    the pin unless `FIA_ACCEPT_REFRESH=1` is set; the file is still validated,
    and `resources.tsv` should then be re-pinned.
- `build.sh` / `scripts/build_samples.py`: uses local files only. It rejects
  samples with fewer than 1,000 values, fewer than 10 distinct values, or one
  value filling at least 80%.
- `verify.sh` / `scripts/verify_samples.py`: re-derives each sample
  independently (`csv.DictReader` + `Decimal`). It compares the bytes, sha256
  and every index field, checks the file inventory and the manifest
  `sample_count`/`total_size_bytes`, the floors, and non-degeneracy.

## License

The data.gov catalog record "Forest Inventory and Analysis Database"
(<https://catalog.data.gov/dataset/forest-inventory-and-analysis-database>,
publisher U.S. Forest Service, metadata modified 2026-05-27) lists the
distribution "FIA Datamart" (accessURL
`https://apps.fs.usda.gov/fia/datamart/datamart.html`) with license
`https://creativecommons.org/publicdomain/zero/1.0`. Its `rights` field says,
verbatim:

> Additionally, The U.S. Forest Service waives copyright and related rights in
> the work worldwide through the CC0 1.0 Universal Public Domain Dedication
> (which can be found at https://creativecommons.org/publicdomain/zero/1.0/).

The same field carries the usual no-warranty disclaimer. The accepted recipe
`usda_fia_ca_tree_measurements_f32` uses the same portal under U.S.
Government public data terms. The fs.usda.gov DataMart and FIADB user-guide
pages refused automated fetches during authoring (they return a block page),
so the license is taken from the data.gov record.

Citation: USDA Forest Service, Forest Inventory and Analysis Program. FIA
DataMart, P2VEG_SUBP_STRUCTURE state tables.

## Caveats

- The extraction ratio is about 64 MB of ZIP for a few MB of uint8. That is
  acceptable because there is no leaner source.
- A state table is a concatenation of subplot-visit records, mostly
  complete 5-layer blocks but with 2.5% layer-5-only and 0.016% layer-1-only
  groups (see Material). It is the published file unit, as in other per-state
  table recipes.
- `ingest_stats.json` also records, per state, row counts by `LAYER` and by
  `GROWTH_HABIT_CD` and the group-class breakdown above. This is auxiliary
  bookkeeping and does not affect the sample bytes or the index.
