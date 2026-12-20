# CEPII BACI V202601 HS17 exporter-year trade value and quantity (float64)

CEPII BACI reconciles the export and import declarations that countries report
to UN Comtrade into one annual flow per exporter, importer and HS 6-digit
product. This recipe takes the HS17 nomenclature of release V202601 (published
2026-01-22, Etalab Open Licence 2.0). It collects two years, 2019 and 2023, and
emits two primary float64 series:

| series | source column | unit | missing |
|---|---|---|---|
| `trade_value_kusd_f64` | `v` | thousand USD (FOB) | never missing; must be > 0 |
| `trade_quantity_tonnes_f64` | `q` | metric tons | `''`/`NA` (2.3% in 2019, 3.5% in 2023) skipped |

**Natural record:** each sample holds every flow of one exporter `i` in one
year, in file order (importer `j`, then product `k`). The file is sorted by
`i`, and each exporter must form one contiguous block (fatal otherwise).
Exporter-years with fewer than 1,000 flows are dropped, not merged. Sample
files are `y<year>_e<exporter code>.bin`. The index carries `year`,
`exporter_code`, `exporter_iso3` (from `country_codes_V202601.csv`),
`flow_rows`, `min`, `max`, `distinct_values` and `sha256`.

Rows with a missing `q` are skipped in the quantity series only. The value and
quantity samples of an exporter-year are therefore **not row-aligned**.

## Acquisition

The whole-release zip (794,583,540 B) is never downloaded. `download.sh`:

1. HEADs the zip and requires the pinned size and ETag `"c77a9b19d68bdc1:0"`.
   A new BACI release replaces this file, and the recipe then fails loudly.
2. Range-fetches the last 64 KiB, parses the EOCD (ZIP64-aware) and the
   central directory, and requires its SHA-256 and the pinned member table
   `members.tsv` (offset, sizes, CRC-32).
3. For each member, reads the local header to get the actual name and extra
   lengths. It then range-fetches exactly the DEFLATE bytes with manual resume:
   each retry continues from the bytes on disk, and every 206 response must
   carry the pinned ETag and the exact `Content-Range`.
4. Stream-inflates each member and checks the exact stream end, the CRC-32,
   the uncompressed size and the CSV header.

The download is about 204.4 MB (the two year members are 100.0 MB and
104.3 MB compressed).

## Build and verify

`build.sh` (`scripts/build_samples.py`) re-inflates the local `.deflate`
members, re-checking the CRCs, and parses `t,i,j,k,v,q`. Each token is
converted with `float(token)` to a little-endian binary64. Tokens must be plain
non-negative decimals. Some are printed with float64 repr noise, such as
`92.68299999999999`, and the exact upstream double is kept. Both columns sit
on a 0.001 lattice, and more than 0.01% of values off it is fatal.

`verify.sh` (`scripts/verify_samples.py`) re-parses through `io`/`csv`, a
different parse path, with the same missing-value policy. It re-derives every
sample's SHA-256, count, min/max (from the stored f64) and distinct count. The
set of sample files and the index must equal the re-derivation. It also
rejects constant samples and samples with fewer than 50 distinct values,
checks the 1,000-value median floor, and checks the manifest totals.

## Scope and caveats

- Only one nomenclature (HS17) and one release (V202601). HS revisions and
  releases are never mixed. Two years keep the output well under the cap
  without truncating rows.
- BACI values are CEPII estimates: Comtrade declarations reconciled with
  mirror flows, CIF/FOB adjusted, and quantities converted to tons. They form
  a pinned, published dataset, not a local transform.
- Nearest local families: `wiod2016_world_input_output_tables_f64`
  (full-mantissa computed IO cells) and the decimal-rounded f64 money families
  (`cfpb_hmda2023_lar_closing_costs_f64`,
  `nyc_tlc_yellow_taxi_meter_fare_distance_f64`).

## Realized output (build 2026-12-19)

| series | samples | values | bytes | median values/sample | min | max |
|---|---|---|---|---|---|---|
| `trade_value_kusd_f64` | 374 | 22,951,751 | 183,614,008 | 16,843 | 0.001 | 96,739,864.129 |
| `trade_quantity_tonnes_f64` | 367 | 22,274,746 | 178,197,968 | 16,868 | 0.001 | 820,192,189.44 |

2019: 11,210,131 rows; 178 of 226 exporters kept (48 had fewer than 1,000
flows); 2 q samples dropped for fewer than 1,000 reported quantities.
2023: 11,781,215 rows; 196 of 226 kept; 5 q samples dropped. No value in
either column is off the 0.001 lattice. Strict v2: no clone match and no
sibling clone. Best bruteforce ratios are 3.04 (v) and 4.11 (q), and the
nearest feature distances are 0.158 and 0.179.
