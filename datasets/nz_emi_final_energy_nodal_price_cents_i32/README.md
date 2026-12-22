# NZ EMI final half-hourly nodal energy prices (cents), int32

This recipe collects **final nodal wholesale electricity prices** for every New
Zealand grid point of connection (GXP/GIP node) and every 30-minute trading
period. The prices come from the system operator's final pricing run and are
published by the Electricity Authority as the EMI dataset
`DispatchAndPricing/FinalEnergyPrices`
(<https://www.emi.ea.govt.nz/Wholesale/Datasets/DispatchAndPricing/FinalEnergyPrices>).
The files are served from the anonymous Azure container
`emidatasets.blob.core.windows.net/publicdata`.

Upstream gives each price in $/MWh with exactly 2 decimals. The recipe stores
it as exact signed integer **cents** (little-endian int32). One sample is one
monthly `ByMonth/YYYYMM_FinalEnergyPrices.csv` file.

## Scope and calendar rule

The recipe takes the months January, April, July and October of every year
from 1997 to 2026 (`199701, 199704, ..., 202607, 202610`). That is 120 files,
1,210,750,784 bytes of CSV, all pinned in `sources.tsv`.

Excluded:

- `199610..199612`: the partial start-up months of the market.
- The other eight calendar months of each year. The full 1997-2026 run would
  be about 3.6 GB of text. The quarterly subset is a fixed calendar rule, not
  a selection by content.
- `202512_FinalEnergyPrices_incomplete.csv`: the only irregular name in the
  listing, and it is not a quarterly month anyway.
- The ByDay daily files. They sit under another prefix and duplicate recent
  months, so they are never mixed in.

The quarterly months cover every regime:

- the early market (1997-2000), which includes the ±$100,000/MWh penalty
  prices;
- dry-year scarcity (July 2008 probed; July 2024 probed) and the generally
  high-price post-2021 era;
- hydro-spill months with long runs of $0.01-0.05/MWh (January 2026: 32% of
  values are exactly 1 cent);
- the DST-end day (50 periods) in every April from 2008, and the DST-start
  day (46 periods) in every October from 1997 to 2006.

Expected output is about 120 × 360k ≈ 43M values (about 174 MB). The manifest
totals are finalized from the realized build.

## License and attribution

The data is under CC BY 4.0. The Electricity Authority copyright statement
(<https://www.ea.govt.nz/copyright-disclaimer-transparency/>) says:

> Copyright material on this website is protected by copyright owned by the
> Electricity Authority on behalf of the Crown. Unless indicated otherwise for
> specific items or collections of content (either below or within specific
> items or collections), this copyright material is licensed for re-use under
> the Creative Commons Attribution (CC-BY) 4.0 international licence.

The EMI site footer links to that statement. Its exclusions cover logos,
design, imagery, third-party works and MOSP agreements, not market data. There
is no dataset-specific licence page; the accepted
`nz_emi_metered_reactive_power_net_kvarh_i32` recipe relies on the same basis.

Credit: *Electricity Authority (Te Mana Hiko), Electricity Market Information
(EMI), DispatchAndPricing/FinalEnergyPrices, CC BY 4.0.*

## Source layout (probed 2026-12-22)

The header is `TradingDate,TradingPeriod,PointOfConnection,DollarsPerMegawattHour`.
It is identical in 1997, 1999, 2008, 2010, 2024 and 2026. Files have no BOM and
LF line endings, except the 2021 re-exports, which use CRLF (see below); the recipe decodes them as utf-8-sig anyway. Dates are in
`YYYY-MM-DD` form in every era. Rows are ordered by date, then trading period,
then node. Each period lists every node once: 239 nodes in 1997-04, 250 in
1999-10, 249 in 2008-07, 255 in 2010-01, 241 in 2024-07, and 244-245 in
2026-04, where the count changes within the month.

Full-file profiles of the probed months:

| month | rows | min (cents) | max (cents) | > 32767 | > 65535 | mode share | negatives | period-count days |
|---|---|---|---|---|---|---|---|---|
| 199704 | 344,160 | 0 | 17,772 | 0% | 0% | 0.2% | 0 | 30×48 |
| 199910 | 371,500 | -10,000,000 | 10,000,000 | 0.35% | 0.35% | 0.35% | 12 | 30×48, 1×46 |
| 200807 | 370,512 | 0 | 61,431 | 5.8% | 0% | 0.4% | 0 | 31×48 |
| 201001 | 379,440 | -8 | 42,941 | 0.08% | 0% | 0.3% | 1 | 31×48 |
| 202407 | 358,608 | 23 | 255,091 | 61.3% | 2.5% | 0.02% | 0 | 31×48 |
| 202601* | 361,584 | 0 | 24,056 | 0% | 0% | 32.0% | 0 | 31×48 |
| 202604 | 352,931 | -266 | 62,488 | 0.39% | 0% | 0.3% | 2 | 29×48, 1×50 |

\* 202601 is a probe of the spill regime; it is a quarterly month and is
included.

All 2.48M probed prices carry exactly 2 decimals.

**2021 re-export format.** The first full download showed that the four 2021
quarterly files (202101, 202104, 202107, 202110) are a different export.
These are the files whose listing entries carry a Content-MD5, as do all of
202101..202112. They have CRLF line endings, and every price is printed in its
shortest exact form with trailing zeros stripped: `126.6` is 126.60, `123` is
123.00, `0` is 0.00. In 202101, 320,801 prices have 2 decimals, 32,349 have
1 decimal and 5,458 are integers, the ~89/9/1.5% split that stripping uniform
cents produces. No value in these files is non-canonical: no 2-decimal value
ends in 0, there is no `x.0`, no leading zero, no `-0` and no 3-decimal value.
Their prices are therefore the same 2-decimal tick, written differently, and
they convert exactly. All other 116 files are fixed 2-decimal with LF. Negative prices are real but rare: -0.08 in 2010-01,
-2.66 at the COL nodes in 2026-04. In 1999-10, isolated nodes such as ROT1101
and one node on 1999-10-05 carry published ±100000.00 $/MWh values for runs
of periods. These are constraint-violation penalty prices from the early
pricing run. They are kept as published, because they are source values and
fit int32 (±10,000,000 cents).

## Conversion

- Decode as utf-8-sig and require the exact 4-column header.
- Each file must use exactly one price-text profile, recorded per month in the
  index as `price_text_format`, together with `line_terminator` and the counts
  of 2-decimal, 1-decimal and integer price texts:
  - `fixed2` (116 files): every price matches `^-?[0-9]+\.[0-9]{2}$`.
  - `trailing_zeros_stripped` (the 4 files from 2021): every price matches
    `^-?(0|[1-9][0-9]*)(\.[0-9]?[1-9])?$`, there is no `-0`, and at least half of
    the prices have 2 decimals, which guards against an export whose precision
    really dropped to 1 decimal.
- A file that mixes the profiles (for example `12.30` next to `12.3`) is fatal,
  and so is any other shape: 3 decimals, an exponent, a leading `+`, a blank,
  or mixed line endings.
- Cents are computed as `sign * (int(intpart) * 100 + int(frac right-padded to
  2 digits))`, which is exact string arithmetic with no float step. Verify
  re-derives the cents with `decimal.Decimal`. It then enforces the profile by
  rendering each value back to canonical text, fixed 2-decimal or shortest
  `Decimal.normalize()` form, and comparing it with the source string.
- Values are written as little-endian int32 in published row order (date,
  then period, then node), one file per month. Nothing is reordered, clipped
  or imputed.
- Coverage checks: every calendar day must be present, with periods `1..n`
  contiguous. `n` is 46 on the DST-start day, 50 on the DST-end day and 48
  otherwise. Build computes it from the NZ statute table; verify computes it
  independently from the `zoneinfo` Pacific/Auckland day length. In addition,
  POCs must be unique within a period, there must be at least 100 POCs per
  period, and the date must fall inside the file's month.

## Width honesty

Signed int32 is the natural container. Since real-time pricing began in
late 2022, ordinary prices sit at $100-300/MWh, above the int16 range (32767
cents = $327.67). In the July 2024 dry winter, 61% of values exceed int16 and
2.5% exceed uint16 (max $2,550.91/MWh). Early-market penalty prices reach
±10,000,000 cents. The 1997-2021 low-price months mostly fit in 16 bits, so
the realized share above 32767 is reported per month in `samples.jsonl` and
for the whole series in `filtered/.../build_stats.json`. Verify fails if no
value at all exceeds 32767.

## Files

- `sources.tsv`: the 120 pinned blobs (size, Content-MD5 where listed, ETag,
  Last-Modified, URL).
- `discover.sh`: re-lists the container, following NextMarker paging, and
  diffs the result against `sources.tsv`. It is documentation, not part of
  the acceptance path.
- `download.sh`: resumable curl with stall-based abort (no `--max-time`). It
  checks ETag and size per file. After all files are fetched it runs the full
  semantic validation on each one and writes `download_plan.tsv` with the
  SHA-256 of every file.
- `build.sh` → `scripts/emi_prices.py build` (it runs `selftest` first, on
  synthetic good and bad CSVs).
- `verify.sh` → `scripts/verify_prices.py`. It is an independent re-derivation
  checked byte-for-byte against the built samples. It also checks the index
  fields, manifest totals, floors, and non-degeneracy: at least 100 distinct
  values per month, no single value at 90% or more of a month (a warning at
  80%), and at least one value above int16.

## Novelty

This is the first nodal (LMP) cleared-price family. The nearest families:

- `aemo_nem_dispatch_regional_rrp_f64`: regional cleared price, 64-bit float.
- `elexon_bmrs_bod_ccgt_offer_price_pence_i32` and
  `omie_mibel_dayahead_offer_curve_price_centi_i32`: 32-bit offer and bid
  prices.
- `nz_emi_metered_reactive_power_net_kvarh_i32`: the same container but a
  different data object (metered reactive energy).

The stream has a distinctive structure. Each period is a block of about 250
near-equal node prices, which differ only by loss and constraint factors, and
the level steps between blocks. Byte-level Strict v2 has not been measured
yet.
