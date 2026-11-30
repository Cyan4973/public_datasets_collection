# AEMO NEM 5-minute dispatch Regional Reference Prices (float64)

Data source: **Australian Energy Market Operator (AEMO)**, MMS Data Model
monthly archive (MMSDM), table `DISPATCHPRICE`, published at
<https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/>.
AEMO is the author of this material. It is used under AEMO's general copyright
permission, which allows any purpose with attribution (see Licence below).

## What is collected

`DISPATCHPRICE.RRP` is the Regional Reference Price (AUD/MWh) that the NEM
Dispatch Engine (NEMDE) produces every 5 minutes for each of the five NEM
regions (NSW1, QLD1, SA1, TAS1, VIC1). It is the LP market-clearing shadow
price at the regional reference node. It is published with up to 5 decimals
and is bounded by the market price floor (-1000 AUD/MWh, constant over the
period) and the annually indexed market price cap. It has long negative-price
runs (SA1, VIC1 at midday) and occasional cap-level spikes.

- One sample = one region × one calendar month: the 5-minute RRP series for
  that region, in dispatch-interval order. That is 8,064 to 8,928 values (28 to 31 days ×
  288 intervals).
- Scope: 142 months, **2015-01 through 2026-10**, × 5 regions = 710 samples,
  about 6.22 M values, about 49.8 MB if no intervals are missing.
- Why 2015-01: it is the first month that nemweb publishes as an
  extracted per-table `DATA/` directory. 2009 to 2014 exist only as whole-month
  bundle zips of every MMS table, and are out of scope.
- 2026-10 is the latest month published at authoring time (2026-11-30).

Dispatch has run every 5 minutes for the whole period. The October 2021
five-minute-settlement reform changed *settlement* (which used to average
six dispatch prices per 30-minute trading interval), not the dispatch price
itself. The series is one quantity from one process throughout.

## Conversion

1. `download.sh` fetches the 142 pinned monthly zips listed in
   `scripts/resources.tsv`, and checks each one's listed size. It
   then runs `scripts/validate_zip.py`, which requires one CSV member named
   after the zip, a full CRC check, the `DVD_DISPATCHPRICE` report header, an
   `I,DISPATCH,PRICE` header with SETTLEMENTDATE/REGIONID/INTERVENTION/RRP,
   at least 1,000 in-month rows, and the `END OF REPORT` footer. Downloads
   are resumable (`curl -C -`, stall-based abort, no hard time limit). The
   script writes `SHA256SUMS` after the run.
   - 2015-01 to 2024-07 files are named `PUBLIC_DVD_DISPATCHPRICE_YYYYMM010000.zip`.
   - 2024-08 to 2026-10 files are named
     `PUBLIC_ARCHIVE#DISPATCHPRICE#FILE01#YYYYMM010000.zip`, with `#`
     URL-encoded. They are stored locally with `#` replaced by `_`.
   - Every month has exactly one DISPATCHPRICE part.
   - `discover.sh` documents how the names were resolved: it parses each
     month's `DATA/` listing and keeps only the exact `DISPATCHPRICE` table,
     never `PREDISPATCHPRICE*`.
2. `build.sh` (`scripts/aemo_rrp.py`) streams each CSV and works as follows:
   - Columns are keyed on the latest `I,DISPATCH,PRICE,<version>` header,
     never on fixed positions. Versions 1, 4 and 5 were seen during probing.
   - It keeps `D` rows with `INTERVENTION = 0`. Intervention pricing reruns
     would otherwise duplicate intervals.
   - It keeps rows whose interval-ending SETTLEMENTDATE falls in
     (month start, next month start].
   - It dedupes on (SETTLEMENTDATE, REGIONID). Identical duplicates collapse.
     For conflicting duplicates, the greatest (LASTCHANGED, RUNNO) wins, and
     both cases are counted.
   - It sorts by SETTLEMENTDATE, parses `float(RRP)` from the text, and writes
     little-endian float64 (`'<d'`) to
     `samples/<id>/aemo_nem_dispatch_rrp_f64/YYYYMM_REGION.bin`.
3. Missing 5-minute intervals are **reported, not filled**:
   - each index row carries `expected_intervals`, `missing_intervals` and the
     first and last SETTLEMENTDATE;
   - `filtered/<id>/ingest_stats.json` lists the first missing timestamps for
     each sample, plus intervention, duplicate and out-of-window counts.
   - A blank or non-finite RRP is fatal.
4. `verify.sh` (`scripts/verify_rrp.py`) re-derives every sample with a
   separate parser: its own quote-aware splitter and integer-minute time
   arithmetic. It then checks:
   - every sample matches the re-derivation byte for byte;
   - every index field is correct, with min/max taken from the stored doubles;
   - coverage is complete (142 × 5 samples);
   - all values are finite and within [-1000, 30000];
   - every sample has at least 1,000 values;
   - no sample is degenerate (fewer than 50 distinct values, or one value
     filling more than 90% of the sample);
   - the manifest's `sample_count` and `total_size_bytes` match.

Only RRP is primary. EEP, ROP and the FCAS RAISE*/LOWER* prices in the same
table are different quantities and are not emitted.

## Points to note

- Realized build (2026-11-30): 710 samples, 6,223,680 values, 49,789,440
  bytes, **zero missing 5-minute intervals** in every region-month. Values
  span [-1000, 23200] AUD/MWh.
  - Intervention reruns (INTERVENTION=1) appear mainly from 2017 to 2020 (up
    to 27,255 rows in 2018-05) and are dropped. The INTERVENTION=0 series is
    complete in every month.
  - `PUBLIC_DVD_DISPATCHPRICE_201608010000.zip` carries 10,080 extra rows
    (7 days × 288 × 5 regions) whose SETTLEMENTDATE falls outside 2016-08.
    The month window drops them. Every in-window interval of 2016-08 is
    still present. No duplicates or conflicting duplicates were
    found anywhere.
  - The most repetitive sample is 2015-03 TAS1: 23.7% of its intervals sit
    at 42.48 AUD/MWh, a Tasmanian price plateau. The fewest distinct values
    are in 2016-01 TAS1, with 356.

- The values are 5-decimal fixed-point text decoded to binary64. The low
  mantissa bits therefore look like those of other decimal-derived f64
  prices.
- Administered-price periods (APCFLAG) and the June 2022 market suspension
  (MARKETSUSPENDEDFLAG) are kept as published. RRP is the published dispatch
  price in those intervals as well.
- The market price cap is indexed every financial year, so the upper bound
  moves slowly over the period. The floor and the 5-decimal lattice do not
  change.

## Licence

AEMO Copyright Permissions,
<https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions>.
The page answers 403 to scripted clients, so the text was read from Wayback
snapshot `20251228101817`:

> In addition to the uses permitted under copyright laws, AEMO confirms its
> general permission for anyone to use AEMO Material for any purpose, but only
> with accurate and appropriate attribution of the relevant AEMO Material and
> AEMO as its author. You do not need to obtain specific permission to use
> AEMO Material in this way.

## Run

```bash
bash staging/aemo_nem_dispatch_regional_rrp_f64/download.sh   # ~263 MB, 142 files
bash staging/aemo_nem_dispatch_regional_rrp_f64/build.sh
bash staging/aemo_nem_dispatch_regional_rrp_f64/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`). They log to
`$DATA_DIR/logs/aemo_nem_dispatch_regional_rrp_f64/`.
