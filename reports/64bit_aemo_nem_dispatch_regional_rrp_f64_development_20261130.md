# AEMO NEM 5-minute dispatch Regional Reference Price float64 development

## Outcome

Accepted `aemo_nem_dispatch_regional_rrp_f64`. It holds the Australian National Electricity Market 5-minute dispatch Regional Reference Price (`DISPATCHPRICE.RRP`, AUD/MWh) for the five NEM regions, for every month that AEMO publishes as a per-table MMSDM archive (2015-01 to 2026-10).

RRP is the NEMDE dispatch LP's shadow price of energy at each regional reference node. It is bounded by an administered floor (-1000) and a cap that is indexed every financial year. It shows long negative midday runs (SA1, VIC1), hydro offer plateaus (TAS1), administered-cap periods and cap-level spikes. Neither the local nor the downstream corpus had an electricity market-price family. The nearest families are electricity load (`electricity_load_diagrams_uci`, downstream `elec_mt`), commodity and crypto prices (EIA petroleum, Binance), and physical grid signals (Fingrid frequency, PMU voltage). Novelty kind: new quantity from a new source.

## Source and rights

- Source: AEMO NEMweb MMSDM monthly archive, `MMSDM_YYYY_MM/MMSDM_Historical_Data_SQLLoader/DATA/`
  - 2015-01 to 2024-07: `PUBLIC_DVD_DISPATCHPRICE_YYYYMM010000.zip`
  - 2024-08 to 2026-10: `PUBLIC_ARCHIVE#DISPATCHPRICE#FILE01#YYYYMM010000.zip`
- Pinned resources: 142 zips, 263,188,566 bytes. Sizes and URLs are in `scripts/resources.tsv`, resolved by `discover.sh` from each month's listing.
- Integrity: nemweb publishes no checksums. `download.sh` therefore enforces:
  - the pinned size of each zip;
  - a full CRC check of the zip member;
  - the `DVD_DISPATCHPRICE` report header and the `I,DISPATCH,PRICE` column header;
  - at least 1,000 in-month rows;
  - the `END OF REPORT` footer.

  It then writes `SHA256SUMS`.
- Licence: AEMO Copyright Permissions. The judge confirmed the text from Wayback snapshot 20251228101817, because aemo.com.au is behind Cloudflare. AEMO Material is "any other material created by or on behalf of AEMO and made publicly available by AEMO". AEMO grants "general permission for anyone to use AEMO Material for any purpose, but only with accurate and appropriate attribution of the relevant AEMO Material and AEMO as its author." The manifest and README attribute AEMO.

## Shape and conversion

Each natural record is one NEM region's 5-minute RRP series within one monthly DISPATCHPRICE file: 8,064 to 8,928 values (28 to 31 days × 288 intervals). The conversion works as follows:

- Columns are keyed on the `I,DISPATCH,PRICE,<ver>` header. Schema versions 1 (75 months), 4 (40 months) and 5 (27 months) were seen.
- Only `D` rows with `INTERVENTION=0` are kept. Intervention reruns occur in 43 months, peaking at 27,255 rows in 2018-05, and are dropped.
- Rows are windowed to (month start, next month start] on the interval-ending SETTLEMENTDATE. This drops the 10,080 extra rows carried by the 2016-08 zip.
- Rows are deduped on (SETTLEMENTDATE, REGIONID); the greatest (LASTCHANGED, RUNNO) wins. No duplicates occurred.
- Each series is sorted by time. RRP text is parsed with `float()` and written as little-endian IEEE-754 binary64.

EEP, ROP and the FCAS prices in the same table are different quantities and are not emitted. 2009 to 2014 are excluded because nemweb publishes those years only as whole-month bundles of every MMS table.

## Accepted output

- Primary samples: 710 (142 months × 5 regions)
- Primary values: 6,223,680
- Primary bytes: 49,789,440
- Minimum sample: 8,064 values
- Median sample: 8,928 values
- Maximum sample: 8,928 values
- Missing 5-minute intervals: 0
- Value range: [-1000, 23200] AUD/MWh
  - 450,281 negative values; 233 at exactly -1000
  - 2,915 values at or above 10,000
- Distinct values per sample: 356 to 7,450. Largest single-value share: 23.7% (2015-03 TAS1 at 42.48)
- Aggregate decoded SHA-256 (samples concatenated in index order): `36ac62f043ae5494fb143762f36e380c16674a655e813407d944d46e7e70a014`
- Measured breadth (zlsim): OK. The nearest family is `appliances_energy_uci:appl_t6` at feature distance 0.0751, with compression loss 0.0288.

## Judge checks

- `python3 tools/autocollect/gate.py staging/aemo_nem_dispatch_regional_rrp_f64` passed with no warnings.
- The judge re-ran `verify.sh` successfully (`verify=ok samples=710 values=6223680 bytes=49789440 missing_intervals=0 worst_mode_fraction=0.2369`). The independent parser re-derives every sample byte for byte from the zips. `build.sh` reads only the local zips.
- Bytes were checked with stdlib `struct` over the whole corpus:
  - every value round-trips through `%.5f`, so all values sit on the 5-decimal lattice;
  - the floor and negative runs are present;
  - each financial year's maximum equals that year's NEM market price cap (13,500, 13,800, 14,000, 14,200, 14,500, 14,700, 15,000, 15,100, 15,500, 16,600, 17,500, 20,300, 23,200), which is strong evidence that the values are the genuine quantity;
  - no two samples share a SHA-256;
  - same-month regions match exactly on at most 5.7% of intervals (NSW1/SA1 in June 2022, during the administered price cap).
- f64 is the honest width: 5 decimals on values up to 23,200 need about 10 significant digits, beyond float32.
- The judge opened the licence page snapshot and confirmed the "any purpose with attribution" grant and its definition of AEMO Material. The scripts were read in full and contain no credentials.
- Novelty checks:
  - `novelty.py --url` on nemweb MMSDM, plus a broad term search (nemweb, aemo, dispatch price, electricity price, wholesale electricity, LMP, ercot, pjm, nordpool, entsoe, price cap): no hits apart from the generic "spot price" match on the EIA petroleum recipes.
  - `--type/--instrument/--archive`: 0/0/0.
  - The downstream 64bit listing has no electricity price family; `elec_mt` is UCI client load.
- The 2015 start was checked by probing the 2014 listing, which holds only `MMSDM_2014_MM.zip` bundles.
