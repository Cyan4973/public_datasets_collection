# CEPII BACI HS17 exporter-year trade value and quantity float64 development

## Outcome

Accepted `cepii_baci_hs17_exporter_trade_value_quantity_f64` from the pinned CEPII BACI release V202601, HS17 nomenclature.

BACI is CEPII's reconciliation of the export and import declarations reported to UN Comtrade. It gives one annual flow per exporter, importer and HS 6-digit product, with a value in thousand USD and a quantity in metric tons.

The local corpus has no BACI, Comtrade-trade or bilateral trade-flow family, and neither does the downstream corpus. The closest local topic is `wiod2016_world_input_output_tables_f64`, which holds computed sector-by-sector input-output cells, a different material. The novelty label is `new_source`.

## Source and rights

- Source: `https://www.cepii.fr/DATA_DOWNLOAD/baci/data/BACI_HS17_V202601.zip`.
- Zip identity:
  - Size 794,583,540 B, ETag `"c77a9b19d68bdc1:0"`, Last-Modified 2026-01-22.
  - The central directory has 11 entries; its SHA-256 is `1699f02a3d9f37e86d3a807ce8d357f821c85317ade31acdfb924856d876c82e`.
- Members range-extracted. Offset, compressed size, uncompressed size and CRC-32 are pinned in `members.tsv`:
  - `BACI_HS17_Y2019_V202601.csv`: 100,037,104 B DEFLATE, 365,060,090 B CSV, CRC `c4e04c32`.
  - `BACI_HS17_Y2023_V202601.csv`: 104,272,449 B DEFLATE, 382,952,885 B CSV, CRC `e9299b01`.
  - `country_codes_V202601.csv`: 3,121 B. It only provides the ISO3 labels in the index.
- Bytes fetched: 204,312,674. The whole zip is never downloaded.
- License: Licence Ouverte / Etalab Open Licence 2.0.
  - The official BACI page states "Licence: Etalab 2.0" next to the download list ("This is the 202601 version ... HS17 (2017-2024)").
  - The licence permits reuse, redistribution and commercial use with attribution.
  - Citation: Gaulier and Zignago (2010), CEPII WP 2010-23, version 202601.
- Content: country-level aggregate statistics, with no personal or firm-level data.

## Shape and conversion

- **Natural record.** A natural record is one exporter-year: every flow of exporter `i` in year `t`, in file order (importer `j`, then product `k`). The CSV is sorted by `i`. A non-contiguous exporter block is fatal.
- **Small exporters.** Exporter-years with fewer than 1,000 flows are dropped, not merged: 48 of 226 in 2019 and 30 of 226 in 2023, about 0.17% of rows.
- **Value series.** `trade_value_kusd_f64` takes column `v`. Each token is converted with `float(token)` to binary64 and packed `<d`. `v` must be greater than 0; any malformed token is fatal.
- **Quantity series.** `trade_quantity_tonnes_f64` takes column `q`, converted the same way.
  - Tokens `''` and `NA` are missing and skipped: 257,132 rows (2.29%) in 2019 and 416,272 rows (3.53%) in 2023.
  - As a result, the `v` and `q` samples of an exporter-year are not row-aligned. The README and manifest say so.
  - `q` samples with fewer than 1,000 reported values are dropped: 2 in 2019 and 5 in 2023.
- **Lattice.** Both columns sit on the published 0.001 lattice, and 0 values are off it. The few tokens printed as float64 repr (for example `92.68299999999999`) keep their exact upstream double.
- **Width.** float64 is the faithful width: a 0.001 step over about 11 decades cannot be represented in float32.
- **Years.** All eight HS17 years would be about 1.45 GB of primary data, over the 1 GB cap. Two whole years (2019, 2023) with no row truncation form the bounded subset.

## Accepted output

| series | samples | values | bytes | min / median / max values per sample | value range |
|---|---|---|---|---|---|
| `trade_value_kusd_f64` | 374 | 22,951,751 | 183,614,008 | 1,051 / 16,843 / 572,153 | 0.001 to 96,739,864.129 |
| `trade_quantity_tonnes_f64` | 367 | 22,274,746 | 178,197,968 | 1,013 / 16,868 / 565,687 | 0.001 to 820,192,189.44 |

- Total: 741 primary samples, 45,226,497 values, 361,811,976 bytes.
- Rows parsed: 11,210,131 in 2019 and 11,781,215 in 2023.
- Exporters kept: 178 in 2019 and 196 in 2023.
- Strict v2 verdict: OK.
  - `v`: best bruteforce ratio 3.04, top operation `zl.tokenize_numeric_sorted`, production gap +1.76%. Nearest is `earthquake_usgs:eq_dmin_f64` at fdist 0.158.
  - `q`: best ratio 4.11, gap +3.14%. Nearest is `bbhf_axial_accel_sdev_f64` at fdist 0.179, d_bf 0.29.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself: VERIFY OK in about 60 s. It uses an independent io/csv parse, re-derives every sample's SHA-256, count, min/max and distinct count, and checks the index, the file set and the manifest totals.
- **Bytes against the source.**
  - I re-parsed the 2023 member with a separate stdlib script. The China (156) `v` and `q` arrays pack byte-identically to `y2023_e156.bin` in both series.
  - All seven flows with `q` above 1e8 t are physically plausible bulk flows:
    - iron ore, Australia and Brazil to China;
    - crude oil, Canada to the USA and UAE to Thailand;
    - coal;
    - water, China to Hong Kong (the 8.2e8 t maximum, consistent with the Dongjiang supply).
- **Sample statistics.** I unpacked 12 samples across both series and years, from the smallest to the largest.
  - All values are positive and finite and sit on the 0.001 lattice.
  - Distinct/count ratios run 0.35-0.88 (`v`) and 0.16-0.71 (`q`).
  - No two of the 741 samples share a SHA-256.
  - Every index row has `float_format=ieee754`.
- **Rights and units.**
  - I fetched the official BACI page; it shows "Licence: Etalab 2.0".
  - A 445-byte range probe of `Readme.txt` in the pinned zip confirms version 202601 and "Values in thousand USD and quantities in metric tons".
- **Novelty.**
  - The term search (baci, cepii, comtrade, bilateral, hs6, "trade flow") and the type/instrument/archive search match nothing comparable.
  - `novelty.py --url` crashed on an existing recipe's malformed URL, a tool issue. I grepped the corpus by hand instead: `cepii` appears in no `datasets/` manifest and no `attempts/` row, and no trade-flow family exists in the downstream 64-bit directories.
- **Scripts.** No credentials in any script. `build.sh` has no network I/O.
