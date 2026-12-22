# FMCSA Company Census MCS-150 annual mileage uint32 development

## Outcome

`fmcsa_company_census_mcs150_annual_mileage_u32` is accepted. It holds the annual vehicle miles each US motor carrier declared on Form MCS-150, as held in the FMCSA MCMIS Company Census File.

This is the first FMCSA or MCMIS material in the corpus. The nearest family by name is `dvsa_mot_test_odometer_mileage_u32`, which holds per-vehicle cumulative odometer readings taken at MOT tests. This recipe holds fleet-level annual mileage that companies declare themselves. It has its own structure:
- a 1-mile placeholder spike;
- round-number declarations (10,000, 20,000, 50,000 ...);
- a heavy tail up to about 4e9 miles.

Strict v2 measured it as OK. The nearest family is an HVCM waveform series, not DVSA: fdist 0.366, d_bf 0.37, c_top3 0.74. Transformer gap_pct is -8.11.

## Source and rights

- Source: Socrata view `az4n-8mr2` "Company Census File" on data.transportation.gov (FMCSA). The table is live and refreshed daily.
- Snapshot: rowsUpdatedAt 1797907549 (2026-12-22T02:45:49Z), the same at the start and end of the download. The census then had 4,546,995 rows.
- Rights: US Government work (17 U.S.C. 105).
  - The view metadata's Common Core block says `Rights: public` and `Publisher: Federal Motor Carrier Safety Administration`.
  - The DOT DCAT `data.json` entry says `accessLevel: public`.
  - No licenseId is declared, so public-domain status rests on federal authorship. 63 accepted recipes, including the NHTSA one, use the same basis.
  - `download.sh` re-checks these fields on every run.
- Privacy: only `dot_number` (for keyset paging, never emitted) and `mcs150_mileage` are requested. No names, phones or addresses.

## Shape and conversion

- Natural record: one census row per carrier. Samples are the disjoint partitions by `mcs150_mileage_year`, kept when the year field is exactly '2000'..'2025'. Each sample is in ascending USDOT-number order.
- Excluded groups, all logged in `year_groups.tsv`:
  - year '0': 1,990,546 rows; the judge's probe found 1,986,052 of them have mileage '0';
  - null year: 192,326 rows;
  - pre-2000 years: 18,791 rows;
  - 2026, in progress: 95,094 rows;
  - malformed year strings: 6,102 rows.
- Paging: keyset on `dot_number` with `$limit=50000`, never `$offset`. Per year, the server `count(*)` and `count(mcs150_mileage)` are taken before and after paging and must equal the fetched counts. A census-wide group table taken in the same run must also match.
- Conversion: `int(mcs150_mileage)` is packed as little-endian uint32.
  - 1 empty cell is skipped and counted.
  - 12 values at or above 2^32 (4.3e9-9.5e9 miles) are skipped and counted rather than widening the family to u64.
  - 0 and 1 are kept as filed.
- Build uses `csv.reader`. Verify uses a separate byte-level regex parser and compares bytes and sha256.

## Accepted output

- Primary samples: 26 (one per year, 2000-2025)
- Primary values: 2,244,123
- Primary bytes: 8,976,492
- Minimum sample: 19,399 values (2000)
- Median sample: 51,160.5 values
- Maximum sample: 370,983 values (2024)
- Distinct values per year: 3,698 to 89,222
- Value range: 0 to 4,025,546,446. 28.1% of values are at or above 2^16 and 2,442 are at or above 2^24.
- Largest single-value share: 36.8% (value 1, 2020). The 1 and 10,000 values together reach at most 43.1% of a year.
- Download: 38.5 MB of CSV pages
- Aggregate decoded SHA-256 (years concatenated in order): `7110fa3baafbcf73fea1619317c9cee91930f623694701d1927ff003526cbd38`

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-run by the judge; all 26 years OK, with byte-exact re-derivation and matching manifest totals.
- Bytes: decoded with `struct` over 8 years and then all 26. I checked quantiles, the share of values at or above each power of two, entropy (6.5-10.7 bits per value), top values and leading values. These are real heavy-tailed declarations, not a hollow 16-bit range, not a fill, not a concatenation. The year samples are disjoint because `dot_number` is unique.
- Scope: a SoQL probe showed that the excluded year-'0' and null-year groups are almost entirely mileage '0'. So the 2000-2025 partition takes the meaningful population.
- Rights: I opened `view_metadata.json` and probed `data.json` myself, and confirmed Rights=public, Publisher=FMCSA, accessLevel=public, no license tag. The scripts contain no credentials.
- Novelty: the term search and a manual grep of datasets/ and the registry found no FMCSA, MCMIS or az4n match, locally or downstream. The `novelty.py --url` mode crashes on a bracketed URL in another recipe; that is a tool bug, not part of this recipe.
- Caveat: the source is a live table. A rerun on another day yields slightly different counts, and `total_size_bytes` must then be updated, because verify enforces it and fails loudly.
