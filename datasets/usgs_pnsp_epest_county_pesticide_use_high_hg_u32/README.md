# USGS PNSP EPest county pesticide use, EPest-high, 1992-2012 (uint32 hectograms)

Estimated annual agricultural use of each pesticide active ingredient in each
county of the conterminous United States, from the USGS NAWQA Pesticide
National Synthesis Project (PNSP). The series is the **EPest-high** estimate
(`EPEST_HIGH_KG`, kg to 0.1 kg) from the 21 **final** annual county files,
1992-2012. Each value is stored as an exact integer number of **hectograms**
(kg x 10), little-endian `uint32`, in published row order. One sample holds
one annual file.

- Landing page: <https://water.usgs.gov/nawqa/pnsp/usage/maps/county-level/>
- Methods: <https://water.usgs.gov/nawqa/pnsp/usage/maps/about.php>
- Files: `https://water.usgs.gov/nawqa/pnsp/usage/maps/county-level/PesticideUseEstimates/EPest.county.estimates.<YEAR>.txt`,
  1992-2012, 233,690,392 bytes in total. URL, size, `Last-Modified` (26 Aug 2015) and ETag are pinned in
  `scripts/resources.tsv`.

## Provenance and method

For all states except California, USGS combines proprietary farm-survey
pesticide-use data, aggregated to USDA Crop Reporting Districts (CRDs), with
USDA county harvested-crop acreage. It computes median pesticide-by-crop
"EPest" rates per CRD and multiplies them by county crop acres. **EPest-high**
treats "surveyed CRD, no use reported for this crop" as missing and fills it
from neighbouring or regional CRDs. EPest-low sets those cases to zero.

- 1992-2007 files: USGS Data Series 752 (Stone, 2013), following the methods
  of Thelin and Stone (2013), USGS SIR 2013-5009.
- 2008-2012 files: USGS Data Series 907 (Baker and Stone, 2015). DS 907
  continues DS 752 with the same EPest-high/low methods, and updates the
  2008-2009 values and the earlier 2010-2011 preliminary values. The file
  timestamps match this split: 1992-2007 were posted 26 Aug 2015
  14:59-15:00 GMT, 2008-2012 at 15:22-15:23 GMT.

Both vintages use the same EPest-high method, unit (kg), 0.1 kg lattice and
file layout, so they form one family.

## What is kept and what is not

- **Kept:** `EPEST_HIGH_KG` of every row with a published HIGH value, outside
  California, in file order (compound alphabetical, then state FIPS, then
  county FIPS). Rows are never sorted or deduplicated.
- **California dropped** (`STATE_FIPS_CODE` = `06`). USGS takes California
  values directly from California Department of Pesticide Regulation use
  reports and appends them after the EPest estimation, with low = high. That
  is a different generation process. The full build confirms the CA rows sit
  on the same 0.1 kg lattice with low == high in every row (0 CA rows with
  low != high, `ca_rows_low_ne_high`), but the recipe drops them to keep a
  single process: 122,248 CA rows over 21 years (4,902-6,518 per year, about
  1.7%). Per-year counts are in `build_report.json`.
- **Blank HIGH skipped**, not zero-filled: no EPest-high estimate was
  published for that row. 1,276 rows over 21 years (13-137 per year) are
  skipped. Every one of them has a LOW value, nearly always tiny (1,207 are
  0.1 kg, 48 are 0.2 kg, the rest a few tenths), so they are counted as
  `blank_high_with_low_present`. No published zeros exist in the kept rows.
- **EPEST_LOW_KG not emitted.** It is a sibling estimate of the same quantity
  and is often blank.
- **Out of scope:** the 2013-2017 ScienceBase releases, the 2018-2019
  preliminary estimates, the archived 2013-2016 preliminary files and the
  2017-2018 no-California files. They come from a later release and method
  vintage, and seed-treatment estimates were discontinued from 2015.

## Conversion

The source prints kg with at most one decimal place and omits a trailing
`.0` (`882` means 882.0 kg). `build` parses each cell with `Decimal`, asserts
exponent >= -1 (at most one fractional digit), multiplies by 10 and asserts
the result is integral, non-negative and fits `uint32`. Any violation is
fatal. This is a lossless unit rescale (kg to hg) of a fixed-point decimal.
`verify` repeats the conversion with integer string arithmetic
(`int(whole)*10 + int(frac)`) and compares bytes.

**Why uint32 (measured on the full build):** values run from 1 hg to
85,135,196 hg (27 bits). 200,847 of 6,976,702 values (2.88%) exceed 65,535 hg
(6,553.5 kg). The per-year share above 65,535 is 2.21% at the lowest (2010) and
3.82% at the highest (1994), so every year needs more than 16 bits. The per-year
maximum is 22.5M-85.1M hg (25-27 bits). The bit-length histogram over all values
(bits: count) is broad, with its mode at 9 bits and a long tail:
1:267,606 2:301,790 3:353,032 4:409,856 5:470,060 6:532,652 7:583,811
8:616,859 9:619,882 10:591,205 11:536,753 12:465,287 13:381,637 14:292,532
15:210,125 16:142,768 17:91,221 18:55,636 19:33,047 20:14,084 21:4,521
22:1,358 23:543 24:311 25:110 26:15 27:1.
The extreme values are genuine EPest-high outputs, not parse artefacts. The
largest is METHYL BROMIDE, 1992, Yuma County AZ (04/027), 8,513,519.6 kg with a
blank LOW. Others are Florida fumigants and petroleum oil (e.g. 12/105). They
show that EPest-high gap-filling can give very large county values. Per-year
histograms are in `index/<id>/build_report.json`. `verify.sh` fails any year
with no value above 65,535.

## Realized scope

- 21 samples, one per year 1992-2012: 6,976,702 values, 27,906,808 bytes.
  Kept values per year run from 291,185 (1993) to 366,631 (2010), with a
  median of 330,571.
- 7,100,226 data rows read, 122,248 California rows dropped, 1,276 blank-HIGH
  rows skipped, 0 kept zeros.
- 290-389 compounds per year (the files contain fewer compounds than the
  459/423 USGS cites for all of DS 752/907, because not every compound is
  estimated in every year). 2,996-3,006 distinct non-California counties with kept values per year.
- 2,653,739 kept rows (38%) have a blank EPEST_LOW_KG, which is why LOW is not
  a usable sibling series.
- Row order: 0 within-compound state/county order violations and 0 compound
  re-entries in every year.
- Per-year median 154-470 hg, drifting down over time; 32,835-38,646
  distinct values per year; the most frequent value fills at most 4.9% of a
  sample.
- About 9% of source cells (619,764) are printed without a decimal point, the
  rest (6,356,938) with exactly one decimal.

## Rights

USGS copyrights and credits page
(<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>):
"USGS-authored or produced data and information are considered to be in the
U.S. Public Domain." The page also asks that proper credit be given. The
county estimates are USGS model outputs, published openly here and as DS 752
and DS 907 appendix tables. The proprietary inputs (Kynetec farm-survey
rates by CRD) are not redistributed. California inputs (CDPR) are excluded
anyway.

Cite: Stone, W.W., 2013, USGS Data Series 752; Baker, N.T., and Stone, W.W.,
2015, USGS Data Series 907 (doi:10.3133/ds907); Thelin, G.P., and Stone,
W.W., 2013, USGS SIR 2013-5009.

## Scripts

- `download.sh` runs the parser self-test. For each year it HEADs the URL and
  requires the pinned `Content-Length` and `Last-Modified`, then downloads
  with resumable `curl -C -` and `--speed-limit/--speed-time`. It checks the
  exact size and runs `epest.py validate`, a full semantic parse: exact
  header, 6 fields, year, FIPS shapes, lattice, range, and minimum scope of
  100k values, 200 compounds, 2,500 counties and at least one CA row. It
  records sha256 in `SHA256SUMS`.
- `build.sh` runs the self-test, then `epest.py build`. It writes the
  samples, `samples.jsonl` and `build_report.json`.
- `verify.sh` runs `verify_epest.py`, an independent re-derivation. It checks
  byte equality, index fields, the 21-year set, the identical CA and
  blank-HIGH policy (cross-checked against the build report counts), that no
  sample is constant, single-value fill < 80%, >= 1,000 distinct values and
  at least one value > 65,535 per year, the floors, the 1 GB cap, and the
  manifest `sample_count` and `total_size_bytes`.

Logs go to `${DATA_DIR:-.data}/logs/usgs_pnsp_epest_county_pesticide_use_high_hg_u32/`.
