# FAOSTAT QCL national livestock stocks (head) uint32 development

## Outcome

Accepted `faostat_qcl_country_livestock_stocks_head_u32` from the pinned FAOSTAT
*Production: Crops and livestock products* (QCL) bulk release of 2025-12-31.

- Content: element 5111 **Stocks** in head (unit `An`), the national
  inventory of 10 live-animal species for every country and territory.
- Species: asses, buffalo, camels, cattle, goats, horses, mules and hinnies,
  other camelids, sheep, swine/pigs.
- Shape: one sample per FAOSTAT reference year, 1961-2024.

It is the first FAOSTAT material in the corpus. It is new as a source (FAOSTAT
bulk), but not as a modality: u32 official-statistics tables already exist
(magyp crop production, msha coal production, census CBP payroll). Livestock
heads already appear only as the modelled GLW4 f32 raster.

## Source and rights

- Source: `https://bulks-faostat.fao.org/production/Production_Crops_Livestock_E_All_Data_(Normalized).zip`
- Zip: 33,921,825 bytes, Last-Modified `Wed, 31 Dec 2025 11:33:28 GMT`.
- Zip SHA-256: `c5835418c18f9322e7decbd6800f93a216eaae3cdfa31acb08f0518c0c6d6853`
- Data member: `Production_Crops_Livestock_E_All_Data_(Normalized).csv`, CRC-32
  `0x4cca34d9`, 545,005,770 bytes uncompressed, 4,209,110 rows. It is
  streamed, never extracted.
- License: CC BY 4.0, under the FAO Database terms of use
  (<https://www.fao.org/contact-us/terms/db-terms-of-use/en/>). Datasets in FAO
  corporate statistical databases are CC BY 4.0, and Annex 1 lists FAOSTAT.
- Extra terms on top of CC BY 4.0:
  - no use for or with the promotion of a commercial enterprise
  - no implied FAO endorsement
  - no misrepresentation of the content
  - a fixed citation format
- The accepted `fao_wapor3_*` recipes rely on the same grant.

## Shape and conversion

The natural record is one FAOSTAT reference year: every country × species
Stocks cell published for that year, in file order (areas alphabetical, then
species alphabetical). Values appear in the CSV as `NNN.000000`. The fraction
is asserted to be zero and the range 0..2^32-1, and each value is written
unchanged as little-endian uint32.

Row policy, starting from 117,255 element-5111 rows:

| Rule | Rows |
|---|---|
| Drop aggregate items 1746 *Cattle and Buffaloes*, 1749 *Sheep and Goats* | 27,463 |
| Drop region/economic-group areas (Area Code ≥ 5000) | 17,276 |
| Drop empty Value / flag M | 552 |
| Drop China (351), the composite of mainland + HK + Macao + Taiwan (704/704 checked cells equal the sum within 0.5%) | 576 |
| Drop former states only in item-years where a successor reports | — |
| Keep | 71,388 |

Former-state rows kept in years with no successor: USSR 279, Yugoslav SFR 217,
Sudan (former) 357, Ethiopia PDR 256, Belgium-Luxembourg 220, Czechoslovakia
160, Serbia and Montenegro 84.

Excluded on purpose and never rescaled:

- element 5112 (`1000 An`: poultry, rabbits, rodents)
- element 5114 (`No`: beehives)

## Accepted output

- Primary samples: 64 (years 1961-2024)
- Primary values: 71,388
- Primary bytes: 285,552
- Values per sample: minimum 1,053, median 1,147.5, maximum 1,192
  - 1961-1991: 1,053-1,059 values per year (174-175 areas)
  - 1992 onward: 1,142-1,192 values per year
- Value range: 0 to 480,302,400 (China mainland Swine/pigs 2012, flag A)
- Zeros: 469
- Values above 65,535: 43,236; at or above 2^20: 20,935; at or above 2^24: 3,183
- Distinct values: 37,978 overall, 813-1,158 per year
- Flags: A 41,500, E 22,285, I 5,000, X 2,603
- Aggregate SHA-256 of samples concatenated in year order:
  `f21ea32751f55d149d364170cd6c7f53f2f4c8753c2e44bf107ee8da946e16a5`
- Strict v2: OK. best_bf 1.3964, top op `zl.field_lz`, gap_pct -0.01.
  The nearest family is `sec_submissions_largecap_bundle:sec_submission_size`
  at fdist 0.1933. No redundant series, sibling clones, fill warnings or
  interleave warnings.

Erratum: the README and builder summary say every year 1961-1991 has exactly
1,054 values. The index shows 1,053-1,059 (the median of those years is
1,054). This does not affect scope or floors.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: ran it myself and got `verify_ok` in 4.2 s.
  - It re-parses the CSV member with an anchored bytes regex (no `csv`
    module), re-applies the shared policy and compares all 64 samples byte
    for byte.
  - It also checks the index fields, duplicate keys, the China composite
    (704/704), the degeneracy floors and the manifest totals.
- `build.sh`: reads only the local zip under `.data/downloads`, after checking
  its size and SHA-256. No network access. The download log shows a cache hit,
  `sha256_pin=verified` and `semantic_ok`.
- Bytes: decoded all 64 samples with `struct`.
  - Leading digits follow Benford (1: 21,924 down to 9: 3,080).
  - log10 deciles span 0 to 8.68.
  - The most common value (1000) is 0.72% of the series.
  - About 60% of values use byte 2 and about 5% use the high byte, so the
    series is genuinely 32-bit.
- Year-to-year redundancy, measured on aligned cells re-read from the zip:
  - 15.3% of cells repeat the prior year's value: 36% of E-flagged
    estimates, 4.7% of official A values, about 5% from 2015 on.
  - The median absolute year-over-year change is 2.6%.
  - Years are correlated, but they are not near-duplicates, and no two
    samples share a hash.
- Rounding: 53% of 1961 values are multiples of 1,000, against 8% in 2024.
  This is a characteristic of national livestock statistics, not of the
  conversion.
- Interleaving: species are categories of one quantity in a long-format table
  (one Value column), not interleaved distinct components. Splitting per
  species would push every sample below the floor. Strict v2 raised no lag
  warning.
- Rights: fetched the FAO terms page myself and confirmed the CC BY 4.0
  statement and FAOSTAT in Annex 1.
  - The FAOSTAT metadata API returned HTTP 521.
  - The QCL catalog entry in `datasets_E.json` states no third-party
    restriction.
  - The scripts contain no credentials.
- Novelty:
  - `novelty.py --url` crashed on an existing recipe URL (urlparse "Invalid
    IPv6 URL", a known tool bug). A host-only query for
    `bulks-faostat.fao.org` returned nothing.
  - `--terms faostat` matched only this candidate and the rejected
    FAOSTAT forestry sibling.
  - `--type/--instrument/--archive` returned 0 matches.
  - The downstream `le-u32` listing has no FAO or livestock family.
- Volume: this is the full population of element 5111 `An`. It is smaller than
  the accepted magyp (610 KB) and msha (592 KB) tables but has more samples
  (64). It clears the 10,000-value floor 7× and the median floor without
  trimming. The download is modest (33.9 MB), so this is not a thin aggregate
  behind a huge download.
