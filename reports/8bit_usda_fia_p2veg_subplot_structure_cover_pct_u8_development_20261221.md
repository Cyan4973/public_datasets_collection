# USDA FIA P2 understory vegetation structure cover percent uint8 development

## Outcome

Accepted `usda_fia_p2veg_subplot_structure_cover_pct_u8` from the official USDA Forest Service FIA DataMart per-state `P2VEG_SUBP_STRUCTURE` tables.

The quantity is field-crew ocular percent cover (`COVER_PCT`, a whole percent from 0 to 100) for each growth habit in each height layer of an FIA Phase-2 subplot. Layers 1–4 are height classes and layer 5 is the aerial-view total.

This family is distinct from the accepted `usda_fia_ca_tree_measurements_f32`. That recipe reads float32 per-tree dimensions and biomass from the CA `TREE` table. This recipe reads a different FIADB table with a different measurement process: an ocular vegetation-structure cover estimate.

The first judge round asked for a documentation-only repair: the claim of "fixed 5-layer blocks" and the territory-exclusion rationale were contradicted by the bytes. The repair corrected the text, and the payload is byte-identical.

## Source and rights

- Source: `https://apps.fs.usda.gov/fia/datamart/CSV/{ST}_P2VEG_SUBP_STRUCTURE.zip` for the 50 US states.
- Compressed bytes: 63,887,743 in total. The largest file is OR at 10.2 MB and the smallest is RI at 7.5 KB.
- Pins: `resources.tsv` records the size, `Last-Modified` (2026-12-16/17) and sha256 of every ZIP. A re-export fails the pin unless `FIA_ACCEPT_REFRESH=1` is set.
- License: CC0 1.0. The data.gov record "Forest Inventory and Analysis Database" (publisher U.S. Forest Service) lists the "FIA Datamart" distribution with Access & Use `https://creativecommons.org/publicdomain/zero/1.0`. Its rights field states: "The U.S. Forest Service waives copyright and related rights in the work worldwide through the CC0 1.0 Universal Public Domain Dedication".
- Scope is the 50 US states. Not included:
  - DC: HTTP 404 with an HTML body.
  - PR and VI: header-only ZIPs.
  - AS, FM, GU, MH, MP and PW: US-affiliated island inventories outside the 50-state scope.

## Shape and conversion

Each natural record is one published state table, the DataMart's file unit. Individual plot visits (about 100 values) are rows inside that table, not separately published records.

- `COVER_PCT` is looked up by header name and parsed with `int(float())`, with an exact integrality check and a 0..100 range check.
- It is written as one uint8 per row, in published row order.
- No row is filtered or reordered by layer, growth habit, inventory year or cycle.
- IDs, codes, dates and cycle fields are not emitted.
- Blank cells would be skipped and counted; none occur.

Row structure, grouped by (`PLT_CN`, `SUBP`, `CONDID`, `GROWTH_HABIT_CD`):

- 10,647,460 values (97.46%) are in complete LAYER 1–5 blocks.
- 276,053 values (2.53%) are layer-5-only (aerial total) records:
  - legacy PNW SH/FB/GR records: CA 70,344, OR 126,198 and WA 66,414, from INVYR 2001–2010, about 0.02% zeros;
  - AK 3,937 and HI 387;
  - interior-west DS records from 2019–2023, 8,773 values in total.
- 1,736 values (0.016%) are LAYER-1-only SS/MB records.

These rows record the same quantity in the same unit and on the same lattice, under earlier or regional protocol versions. They are kept, so no local row selector is introduced.

## Accepted output

- Primary series: `cover_pct_u8` (native_numeric, uint8)
- Primary samples: 50
- Primary values and bytes: 10,925,249
- Minimum sample: 1,230 values (RI)
- Median sample: 50,925 values
- Maximum sample: 1,697,679 values (OR)
- Per-state zero share: 40.5–61.7% (zero is always the mode, below the 80% fill limit)
- Per-state distinct values: 52–101
- Blanks skipped: 0
- Aggregate SHA-256 of the samples concatenated in index order: `a843e95c5d0812b634100e1d5140392e73c1677ea64bf9078fb507572854d7b1`
- Strict v2: STRONG. Best bf 2.5862 (top op `zl.sparse_num`), gap -6.27%, nearest family `dwd_cdc_hourly_present_weather_ww_code_u8` at fdist 0.4497.

## Judge checks

- `gate.py`: PASS with no warnings (10,925,249 values, 50 samples, median 50,925, widths [8]).
- `verify.sh`, run by the judge: `verify_ok samples=50 total_bytes=10925249`. Verification re-derives every sample independently (DictReader + Decimal) and checks the bytes, sha256, index fields and manifest totals.
- Payload unchanged by the repair: the per-state verify and build output of the pre-repair and post-repair driver runs is identical, and the Strict v2 JSON is identical.
- Bytes: seven states inspected with stdlib Python. Values run 0..100 with ocular heaping at 0/1/2/3/5/10/15/20, and the 5-row layer blocks are visible with layer 5 at least as large as layers 1–4. All 50 sample hashes are unique.
- Structure numbers recomputed independently from the ZIPs: the layer-5-only zero counts (CA 15, OR 36, WA 6, AK 0) and row spans match the README and `ingest_stats.json`. This settles the 0.8% vs 0.02% question in the builder's favour.
- `ingest_stats.json` totals match the README and `semantic_meaning` exactly: complete 10,647,460, layer-5-only 276,053, layer-1-only 1,736, and 178,576 non-contiguous groups in 28 states. Growth habits: TT, NT, SH, FB and GR in 50 states, FN in 24, DS in 8, SS in 4, MB in 1.
- Rights: the data.gov FIA record was re-fetched, and its CC0 Access & Use and rights text cover the FIA Datamart distribution.
- Credentials: grep found no tokens, keys, passwords or Authorization headers. The build and verify paths make no network calls.
- Novelty:
  - `novelty.py --terms`: only self-matches.
  - `--type`, `--instrument`, `--archive`: 0 families each.
  - `--url`: crashes on an unrelated malformed manifest (a known tool bug). A manual grep finds only the CA TREE recipe on the FIA host.
- Stale claims: grep finds no "fixed 5-layer" wording and no "extra MB / different protocol" territory rationale left in the recipe.
