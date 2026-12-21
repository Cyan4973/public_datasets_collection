# MSHA quarterly coal production uint32 development

## Outcome

Accepted `msha_mines_quarterly_coal_production_tons_u32`. It holds the quarterly coal production reported by every US coal-mine operator to the Mine Safety and Health Administration (Form 7000-2), per mine x extraction subunit x calendar quarter, for 2000-2025. Values are stored as native little-endian uint32, one sample per calendar year.

No MSHA source or mine-production family existed before, locally or downstream. The nearest modality is operator-reported hydrocarbon volume (`boem_ogora_completion_monthly_gas_volume_u32`), so this is a new source rather than a new modality.

The first judge round asked for a repair. Upstream emits CAL_YR 2000-2002 sorted by (MINE_ID, SUBUNIT_CD, CAL_QTR), but 2003-2026 in an unordered export order, so 3 samples carried mine-quarter block structure and 23 did not. The recipe now sorts every year by that upstream key. This is a no-op on 2000-2002 and gives all years the same serialization.

## Source and rights

- Source: MSHA Open Government Data, `https://arlweb.msha.gov/OpenGovernmentData/DataSets/MinesProdQuarterly.zip`
- Version built: Last-Modified Fri, 18 Dec 2026 09:16:42 GMT, ETag `"52f0d47ed08edd1:0"`
- Compressed bytes: 54,398,003; SHA-256 `c62ff5de1f61b27262ace887cec7d1cb3ddec6231308fd8d1711cc788a41c962` (recorded, not pinned)
- Member: `MinesProdQuarterly.txt`, 263,983,147 B, CRC32 `a0b2874e`, 2,784,773 data lines
- Field definition: `COAL_PRODUCTION|NUMBER|9|Quarterly coal production, in tons, reported by the operator for the applicable subunit. May be zero or null values.`
- License: US Government work, public domain (17 U.S.C. 105). The DOL copyright page says: "Materials created by the federal government are generally part of the public domain and may be used, reproduced and distributed without permission." The MSHA OGI page states no restrictive terms.

Upstream rewrites the zip weekly and publishes no checksum. Instead of a pin, `download.sh` validates the single member name, a full CRC inflate, the exact header, more than 2,000,000 lines, the full row policy on every line, and 1,500-12,000 kept rows per year. It also records the served headers and the local sha256.

## Shape and conversion

- Kept rows: COAL_METAL_IND `C` and extraction subunits 01 underground, 03 strip/quarry/open pit, 04 auger, 05 culm bank/refuse pile, 06 dredge, 12 other mining (no rows in this file), for CAL_YR 2000-2025.
- Dropped:
  - metal/non-metal rows (2,438,759), whose operators do not report production;
  - non-extraction coal subunits 02/17/30/99 (195,057 rows, 0 positive values in the whole file; blank in 2000-2002 and a structural 0 from 2003);
  - the partial year 2026 (2,057 rows).
- Each cell is stripped, parsed with `int()`, range-checked and stored unchanged. Non-integer, negative or overflowing values, unknown codes and duplicate coal keys are fatal.
- Each year's rows are sorted numerically by (MINE_ID, SUBUNIT_CD, CAL_QTR). The key is unique, so the order is total. The result is blocks of up to 4 consecutive quarter values per mine-subunit.
- `build_report.json` records per year whether file order already equalled key order (true only for 2000, 2001 and 2002) and the adjacent same-mine-subunit fraction before and after sorting (2003-2025: 0.000-0.002 before, 0.703-0.726 after).

## Accepted output

- Primary samples: 26 (CAL_YR 2000-2025)
- Primary values: 147,900
- Primary bytes: 591,600
- Values per sample: minimum 2,902 (2025), median 6,571, maximum 7,616 (2009)
- Kept rows by subunit: 01: 53,586; 03: 71,654; 04: 12,018; 05: 9,938; 06: 704
- Zero fraction: 0.390 overall, 0.265-0.526 per year (genuine idle quarters on extraction subunits)
- Values above 65,535: 35,145 (23.8%); per-year maximum from 16,198,237 (2022) to 31,354,008 (2010)
- Strict v2: STRONG. Nearest family `usda_rma_sobcov_county_crop_coverage_liability_usd_u32`, fdist 0.515, d_bf 0.218; best_bf 2.65 via `zl.sparse_num`; gap_pct -5.84

The output is small because it is the entire published US coal-mine population. The 54 MB download is mostly metal/non-metal rows that report no production.

## Judge checks

- `gate.py` PASS, no warnings. I ran `verify.sh` myself and it passed with the totals above.
- Byte re-derivation: with my own parser (`/tmp/autocollect/<id>/order.py`), I re-read the zip, applied the filter, sorted by numeric key, and compared all 26 `.bin` files: every one is identical. After sorting, mean nonzero |Δln| is 0.62-0.74 in every year; before sorting, 2003-2025 sat at 2.06-2.47. Adjacent same mine-subunit is 0.677-0.726 in every year.
- Value plausibility via struct:
  - last digits uniform (8.7k-10.0k each);
  - 0.3% of values ≥1,000 are multiples of 1,000;
  - log10 histogram peaks at 1e4 with a tail to 1e7;
  - 1,620-4,800 distinct values per year;
  - no constant samples and no fill above 80%.
- Width honesty: 18-30% of values per year use the upper 16 bits, so uint32 is honest.
- Non-extraction exclusion: I counted from the raw file that subunits 02/17/30/99 have 0 positive values.
- Rights: I fetched the DOL copyright page, the MSHA OGI page and the field definition file myself. No credentials in the scripts, and build/verify make no network calls.
- Novelty:
  - `novelty.py --terms` found only false positives (the ULMShare substring and EDGAR CH4 'coal mine');
  - breadth keys returned 0/0/0;
  - `--url` crashes on another recipe's malformed IPv6 URL; a manual grep for msha.gov, arlweb and MinesProd across datasets/, staging/, the registry and the ledger found only this candidate.
- Docs: no remaining 'published file order', 'never sorted' or 'no sorting' claims in the manifest, README, scripts or docstrings.
