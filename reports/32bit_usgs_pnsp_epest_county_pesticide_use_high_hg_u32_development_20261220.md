# USGS PNSP EPest county pesticide use (EPest-high) uint32 development

## Outcome

Accepted `usgs_pnsp_epest_county_pesticide_use_high_hg_u32`. The series is the EPest-high estimate (`EPEST_HIGH_KG`) of annual agricultural use of one pesticide in one county, for every published non-California compound x county row. It covers all 21 final USGS NAWQA Pesticide National Synthesis Project county files, 1992-2012. Each value is stored as an exact integer number of hectograms (kg x 10) in little-endian uint32. Rows keep their published order (compound, state FIPS, county FIPS), and each annual file is one sample.

This is the first agricultural chemical-use family in the corpus, and the first from USGS PNSP. The closest local material is other county-level administrative tables: `census_cbp_county_naics_annual_payroll_kusd_u32` and `bls_qcew_county_quarterly_wages_i64`. Those measure payroll and wages from establishment records. This series is a modelled agronomic mass estimate on a 0.1 kg lattice, grouped by compound. Novelty kind: new source.

## Source and rights

- Source: `https://water.usgs.gov/nawqa/pnsp/usage/maps/county-level/PesticideUseEstimates/EPest.county.estimates.<YEAR>.txt`, 1992-2012.
- 21 tab-separated CRLF text files, 233,690,392 bytes in total, all Last-Modified 26 Aug 2015.
- USGS publishes no checksums. `scripts/resources.tsv` pins URL, size, Last-Modified and ETag. `download.sh` checks Content-Length and Last-Modified by HEAD, checks the exact size, and runs a full semantic parse. sha256 is recorded in `SHA256SUMS`.
- Vintages:
  - 1992-2007: USGS Data Series 752 (Stone, 2013), using the methods of Thelin and Stone (2013, SIR 2013-5009).
  - 2008-2012: USGS Data Series 907 (Baker and Stone, 2015).
  - Both use the same EPest-high method.
- Rights: USGS copyrights and credits page: "USGS-authored or produced data and information are considered to be in the U.S. Public Domain."
  - The county estimates are USGS model outputs.
  - The proprietary Kynetec Crop Reporting District survey rates are inputs only and are not redistributed.
  - Credit USGS when using the data.

## Shape and conversion

- **Natural record:** one published annual national file. The sample is its `EPEST_HIGH_KG` column in file order. Each compound block (median about 700-800 rows) is a spatially ordered, heavy-tailed sweep over the counties where that compound is estimated to be used.
- **Conversion:** the source prints kg with at most one decimal and omits a trailing `.0`.
  - The build uses `Decimal`, asserts exponent >= -1, multiplies by 10, and asserts the result is integral, non-negative and fits uint32. Any violation is fatal.
  - The verifier repeats the conversion independently with integer string arithmetic.
  - This is a lossless unit rescale of a fixed-point decimal. float32 kg could not hold values like 8,513,519.6 exactly.
- **Excluded:**
  - California rows (state FIPS 06). They are CDPR Pesticide Use Reports appended without further processing, with low == high in all 122,248 rows: a different generation process.
  - EPEST_LOW_KG, a sibling estimate that is blank in 38% of kept rows.
  - The 2013-2019 preliminary, ScienceBase and no-California releases, which are a different method and release vintage.
- **Missing values:** 1,276 rows with a blank HIGH (13-137 per year, all with a tiny LOW value) are skipped and counted, not zero-filled. No published zeros exist.

## Accepted output

- Primary series: `epest_high_hg_u32` (uint32, little-endian, native_numeric)
- Samples: 21, one per year 1992-2012
- Primary values: 6,976,702
- Primary bytes: 27,906,808
- Values per sample:
  - minimum: 291,185 (1993)
  - median: 330,571 (2003)
  - maximum: 366,631 (2010)
- Source data rows read: 7,100,226. California rows dropped: 122,248. Blank-HIGH rows skipped: 1,276.
- Value range: 1 hg to 85,135,196 hg (methyl bromide, Yuma County AZ, 1992). Per-year maxima run from 22,510,409 to 85,135,196 (25-27 bits).
- Per-year median: 154-470 hg, drifting gradually downward.
- Values above 65,535: 200,847 (2.88%). The per-year share is 2.21% (2010) to 3.82% (1994).
- Distinct values per year: 32,835-43,404. The most frequent value (1 hg) fills at most 4.93% of a sample.
- Compounds with kept values per year: 267-339. Counties per year: 2,996-3,006.
- Aggregate decoded SHA-256 (samples concatenated in year order): `bb81842a90b14f408769029a66810fe9f0a421d718cc6a7b1fa31afdb2c20131`
- Strict v2: OK.
  - Best brute-force ratio 2.707, top operation `zl.tokenize_numeric_sorted`, gap_pct -1.62.
  - Nearest family `tr_ood:sec_cns_ftd_quantity_u32`: fdist 0.242, d_bf 0.175, c_top3 0.281. Not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself; exit 0. `verify_epest.py` does not import `epest.py`. It re-parses with `splitlines`/`rsplit` and integer string arithmetic, and the repacked bytes are SHA-256 identical to the build for all 21 years. Its California and blank-HIGH counts match `build_report.json`.
- **Local only:** `build.sh`, `epest.py` and `verify_epest.py` contain no network calls. `sha256sum -c SHA256SUMS` is clean.
- **Bytes:** I inspected five years (1992, 1999, 2007, 2008, 2012) with `struct`.
  - The first values (9138, 38213, 18362, 8820) equal raw 2,4-D Alabama rows (913.8, 3821.3, 1836.2, 882 kg).
  - The 1992 maximum traces to the raw row `METHYL BROMIDE 1992 04 027 <blank> 8513519.6`.
  - Distributions are heavy-tailed. Last digits are near-uniform with a Benford tilt, so there is no coarser hidden lattice.
  - Byte 2 is nonzero in 2.2-3.8% of values and 126 values reach 25-27 bits. That is in line with accepted u32 count families (ENCODE Hi-C 1.2%, CBP payroll 6.4%), so this is not a hollow widened 16-bit series.
- **Near-duplicates and homogeneity:**
  - Consecutive years share an identical value on only 1.1-2.8% of matched compound x county keys.
  - There is no step at the DS 752 to DS 907 boundary (median 188 to 169 hg).
  - Row order has 0 violations and 0 compound re-entries.
  - HIGH < LOW occurs in 1.2-2.3% of rows that have both values, scattered across compounds. This is a property of the EPest model, not a column swap; HIGH is kept verbatim.
- **Rights:** I fetched the USGS copyrights page; its public-domain sentence covers USGS-produced data. The PNSP methods page confirms the proprietary survey data are inputs aggregated by USGS. The landing page lists all 21 files under the non-preliminary heading.
- **Novelty:** the stock `novelty.py` crashes on a malformed URL in another recipe, so I ran it through a `/tmp` wrapper.
  - The only URL match is this staging recipe.
  - `epest` term hits are substring false positives.
  - The type, instrument and archive breadth keys each have 0 matches.
- **README nits (non-blocking):**
  - The README gives "32,835-38,646 distinct values per year"; the realized range is 32,835-43,404 (1995 has 43,404).
  - Its "290-389 compounds per year" counts every compound in the files, California-only and blank-only rows included. Non-California compounds with kept values number 267-339.
