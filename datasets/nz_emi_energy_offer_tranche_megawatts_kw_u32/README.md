# NZ EMI generator energy-offer tranche quantities (kW), uint32

This recipe collects the **offered quantities of New Zealand wholesale
electricity generators' energy offers**. Each value is the MW offered from one
generating unit, in one price tranche (1-5), for one 30-minute trading period,
in one offer submission. The source is the Electricity Authority's EMI dataset
`BidsAndOffers/Offers`
(<https://www.emi.ea.govt.nz/Wholesale/Datasets/BidsAndOffers/Offers>), served
from the anonymous Azure container `emidatasets.blob.core.windows.net/publicdata`.

Upstream gives `Megawatts` with exactly 3 decimals. The recipe stores it as
exact integer **kW** (little-endian uint32). One sample is one daily
`Offers/YYYY/YYYYMMDD_Offers.csv` file.

## Scope and calendar rule

The recipe takes the first day of every month from 2013-01 to 2022-10
(`20130101, 20130201, ..., 20221001`). That is 118 files and
2,211,842,375 bytes of CSV, all pinned in `sources.tsv` (size, ETag,
Last-Modified).

- 2013-01-01 is the first published day. The listing has nothing earlier.
- The recipe stops at 2022-10, the last month before NZ real-time pricing
  started on 1 November 2022. After that, offer volumes and file sizes change
  regime: daily files average 17-25 MB in 2013-2022, 52 MB in 2024 (max
  179 MB) and 240 MB in 2026. Stopping there keeps one offer and resubmission
  regime.
- Only the 1st of each month is taken, as a fixed calendar rule. All days
  would be about 70 GB of text.
- 2018-04-01 is a DST-end day with 50 trading periods. All other kept days
  have 48.

## What is kept

- Rows with `ProductType = Energy` and `ProductClass = Injection`, which are
  generator energy offers. Reserve offers (`Reserve`, FIR/SIR, Injection and
  Offtake) are a different product and are skipped. In probes they are about
  40% of rows.
- **Every submission revision.** The daily file lists every offer submission
  for each unit and period (`SubmissionOrder` 1..k). The submission in force
  has `IsLatestYesNo = Y`; superseded ones have `N`, and about 1/3 to 1/2 of
  energy rows are `Y`. All of them are kept. That repetition is the real
  structure of the published offer book: a generator re-offers the same or
  slightly shifted tranche quantities many times during the day. It is not
  local duplication. The recipe emits no `Y`-only variant, and it does not
  mix in one.

## Conversion

- Decode as utf-8-sig, use `csv.reader`, and require the exact 21-column
  header `TradingDate,...,Megawatts,DollarsPerMegawattHour`. Columns are
  addressed by header name.
- For every row, check the TradingDate against the file's day, the
  TradingPeriod against `1..n` (DST-aware), and the product type and class
  against `{Energy, Reserve} × {Injection, Offtake}`.
- For kept rows, these are fatal: a blank participant, POC or unit; a Tranche
  outside 1..5; a non-positive SubmissionOrder; an `IsLatestYesNo` other
  than Y or N; and any `Megawatts` that does not match `^[0-9]+\.[0-9]{3}$`.
  The last rule rejects negatives, 2-decimal values, exponents and blanks.
- `kW = int(whole) * 1000 + int(frac3)`. This is exact string arithmetic.
  Verify re-derives each value with `decimal.Decimal` and checks
  exponent == -3.
- **Ordering.** Kept rows are stably sorted by
  `(TradingPeriod, ParticipantCode, PointOfConnection, Unit, Tranche, SubmissionOrder)`.
  For most files this is the identity: probes of 40 files showed zero
  inversions in the published order. A few exports are written in other block
  orders. 20140101 starts mid-day, 20180401 begins with one unit across all
  48 periods, and the 2022 files are partly unit-major. The sort puts every
  sample in the same layout: period, then unit, then tranche, then revision.
  Within a unit and tranche the revisions are adjacent, which is how the
  regular files present them. The number of adjacent inversions in the
  source order is recorded per sample as `file_order_inversions`. The key
  must be unique, and each day must have energy offers in every period.
- The output is little-endian uint32, one file per day:
  `samples/<id>/energy_offer_tranche_megawatts_kw_u32/YYYYMMDD.bin`.

## Width honesty

Large thermal and hydro units offer well above 65.535 MW. In the probes,
Manapouri (MAN0) offers up to 730 MW, Benmore up to 443 MW, Clyde up to 364 MW,
and a Huntly unit 250 MW. In range probes, the share of kept values above
65,535 kW was:

- 2013-01: 13-16%
- 2017-07: 12%
- 2022-10: 7-13%

Zero tranches (unused tranches) make up 25-55% of values.

**Realized (118 samples, 7,619,075 values, 30,476,300 bytes):** 1,208,351
values (15.86%) exceed 65,535 kW. Per sample the share ranges from 6.9%
(20140901) to 34.5% (20221001). Per year: 2013 11.2%, 2014 9.9%, 2015 9.9%,
2016 9.4%, 2017 11.0%, 2018 12.9%, 2019 15.4%, 2020 22.1%, 2021 22.7%,
2022 28.5%. The maximum is 794,000 kW. 29.4% of values are zero, and 34.5% are
not whole MW, so the 1 kW tick is really used. Revisions: 2,354,870 rows are
`IsLatestYesNo = Y` and 5,264,205 are `N`. Re-sorting changed 16 of the 118
files: 20140101, 20141101, 20200801 and 2021-11..2022-02 have 1-2 adjacent
inversions; 20180401 has 87 and 2022-03..2022-10 have 121-147. The realized share
above 65,535 is recorded per sample in `samples.jsonl` and per year in
`filtered/.../build_stats.json`. Verify fails a sample that has no value
above 65,535. The manifest reports the realized overall share after the build.

## License and attribution

The data is under CC BY 4.0. The Electricity Authority copyright statement
(<https://www.ea.govt.nz/copyright-disclaimer-transparency/>, fetched
2026-12-23) says:

> Copyright material on this website is protected by copyright owned by the
> Electricity Authority on behalf of the Crown. Unless indicated otherwise for
> specific items or collections of content (either below or within specific
> items or collections), this copyright material is licensed for re-use under
> the Creative Commons Attribution (CC-BY) 4.0 international licence.

The statement excludes logos and trade marks, site design and imagery,
copyright works produced by a party other than the Authority, and MOSP
agreements. The listed examples of third-party works are letters, reports,
consultation submissions and responses to s46 information requests. The Offers
files are an EA-published market dataset, compiled from the offers that
generators must submit under the Electricity Industry Participation Code. The
EMI page shows no item-specific terms. The accepted EMI recipes
(`nz_emi_metered_reactive_power_net_kvarh_i32`,
`nz_emi_final_energy_nodal_price_cents_i32`) rely on the same basis. One
residual point remains: the offer contents originate with market
participants, though the Authority compiles and publishes them.

Credit: *Electricity Authority (Te Mana Hiko), Electricity Market Information
(EMI), BidsAndOffers/Offers, CC BY 4.0.*

## Novelty

- The recipe registry has no EMI BidsAndOffers dataset. The existing EMI
  recipes are nodal prices (i32 cents) and metered reactive energy (i32
  kVArh), which are different files and quantities.
- The only offer-quantity family is
  `aemo_nem_next_day_offer_sparse_maxavail_mw_u16`: an AEMO source, integer
  MW, 16-bit.
- `elexon_bmrs_bod_ccgt_offer_price_pence_i32` and
  `omie_mibel_dayahead_offer_curve_price_centi_i32` hold offer **prices**,
  not quantities.
- `tools/autocollect/gate.py` passed with no warnings on the built output
  (2026-12-23). The stream consists of
  per-unit plateaus repeated across revisions and periods, zero runs, and
  3-decimal kW lattice values.

## Files

- `sources.tsv`: the 118 pinned blobs (date, name, size, ETag, Last-Modified,
  URL).
- `discover.sh`: re-lists the container, following NextMarker paging, and
  diffs the result against `sources.tsv`. It is documentation, not part of
  the acceptance path.
- `download.sh`: resumable curl (`-C -`) with stall-based abort
  (`--speed-limit 1024 --speed-time 120`, no `--max-time`). It checks ETag
  and size per file. Once every file is fetched, it runs the full semantic
  validation on each one and writes `download_plan.tsv` with SHA-256 values.
- `build.sh` runs `scripts/emi_offers.py build`, after `selftest` runs on
  synthetic good and bad CSVs (including a scrambled-order file and a DST
  day).
- `verify.sh` runs `scripts/verify_offers.py`. It is an independent
  re-derivation: DictReader, Decimal, zoneinfo, grouped ordering. Its output
  is compared byte-for-byte with the samples. It also checks the index,
  manifest totals, floors, and SHA-256 against the plan. Its non-degeneracy
  checks per sample are: at least 50 distinct values, mode share below 95%
  (a warning at 80%), and at least one value above 65,535.
