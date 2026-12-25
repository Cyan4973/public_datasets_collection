# EPA TRI Basic Data Files stack air release float64 development

## Outcome

Accepted `epa_tri_basic_stack_air_release_lbs_f64` from the US EPA Toxics
Release Inventory (TRI, EPCRA section 313) Basic Data Files. The national
files cover reporting years 1987-2024.

This is the first TRI family in the corpus. It differs from the accepted EPA
pound families `pudl_epacems_hourly_unit_so2_mass_lbs_f64` and
`pudl_epamats_hourly_unit_mercury_mass_lbs_f64`:

- Those are measured hourly time series from single power-plant units.
- This family is a cross-section of annual release estimates, self-reported
  by facilities for each chemical. It is very heavy-tailed (0.001 lb to
  110,000,000 lb), has range codes and round numbers, and sits on an exact
  0.001-lb decimal lattice.

## Source and rights

- Page: https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present
  ("Includes reporting forms processed as of: October 21, 2026")
- Files: `https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/<YEAR>_US/csv`,
  38 national CSVs, 2,535,876,385 bytes, 3,220,270 records.
- Pinning: the server ignores Range, sends no Content-Length, and returns
  HTTP 500 for HEAD. EPA also republishes past years when facilities revise
  their submissions. So per-file size and sha256 are recorded in
  `observed_files.tsv` but are not enforced. Each file is validated by
  structure instead:
  - exact pinned 127-column header (`scripts/header.txt`)
  - 127 fields per record
  - YEAR equal to the requested year
  - FORM TYPE in {R, A} and UNIT in {Pounds, Grams}
  - at least 40,000 records, a trailing newline, and not a JSON/HTML body
- License: the EPA Data License page (https://edg.epa.gov/EPA_Data_License.html)
  says: "Unless otherwise specified, all data produced by the U.S EPA is by
  default in the public domain and is not subject to domestic copyright
  protection under 17 U.S.C. § 105". It points to the US Public Domain label.
  The TRI page carries no overriding terms, and TRI data are public by
  statute (EPCRA 313).

## Shape and conversion

- Natural record: one national TRI Basic Data File for one reporting year.
  Each row is one facility-chemical form and holds a single scalar. The
  published row order mixes states and chemicals, so a year file is not a
  concatenation of state files.
- Field: `53. 5.2 - STACK AIR`, found by header name. Only rows with
  `50. FORM TYPE` = `R` and `51. UNIT OF MEASURE` = `Pounds` are kept, in
  file order.
- Excluded:
  - 306,160 Form A certification rows (from 1995 on). In 1995, 2010 and 2022
    every Form A row prints 0.000 or blank in all release columns, so they
    would be placeholder zeros.
  - 26,352 Form R rows in Grams (dioxin and dioxin-like compounds, a
    different unit). There are 1-2 a year in 1998-1999, then about 700-1,340
    a year from 2000.
- Conversion: decimal text goes through `float()` and is packed as
  little-endian IEEE-754 float64. Every kept value must match the
  non-negative 3-decimal lattice, or the build fails. No blank cells occur on
  kept rows.
- Range-code conventions are kept as published:
  - 1987-1989: 250 (1-499 lb) and 750 (500-999 lb).
  - From 1990: 5, 250 and 750.
- Width: 9.8% of all values are not exact in float32. The share is 2.4% in
  2000 and rises to 24.4% in 2024. Reporting years 1987-1990 are entirely
  whole pounds, and 1991-1999 are almost so (see the correction below).

## Accepted output

- Samples: 38, one per reporting year from 1987 to 2024
- Primary values: 2,887,758
- Primary bytes: 23,102,064
- Minimum sample: 64,626 values (1997)
- Median sample: 73,384.5 values
- Maximum sample: 88,635 values (1989)
- Reported zeros: 1,101,325 (38.1%). By year: 49.2% in 1987, 34.3% in 1999,
  and 35-37.5% from 2000 to 2024.
- Distinct values per year: 9,697-14,946
- Yearly maxima: 110,000,000 lb (1989) falling to 6,663,826 lb (2024)
- Strict v2: OK. Nearest family is
  `nasa_power_precip_prectotcorr_f64` at fdist 0.3164. best_bf 9.138, top op
  `zl.divide_by_gcd`, Transformer gap -4.23%. No redundant series, sibling
  clones, fill warnings or interleave warnings.

### Correction to recipe text

The README and the manifest `representation_notes` say that all 1987-1999
values are integers and all are exact in float32. This is not strictly true:

- 1987-1990 are fully integer.
- 1991-1999 have 2-33 fractional values per year, for example 0.04, 4.81 and
  34909.19 (80 in total).
- 1987 and 1989 each contain one integer of 2^24 or more that is not exactly
  representable in float32.

The difference is under 0.05% of values in any year and does not affect the
material.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, run by the judge: PASS in 53 s. It is a separate
  re-derivation with csv.DictReader + decimal.Decimal and gives byte-exact
  equality for all 38 samples, plus matching index and manifest totals.
- build.sh and verify.sh make no network calls; build reads only
  `.data/downloads/<id>/`.
- Bytes, inspected with `struct '<d'` on 1987, 1990, 1999, 2000, 2012 and
  2024:
  - values are finite and non-negative, with exponents 1013-1049;
  - the top values are range codes and round numbers;
  - leading values are interleaved across states and chemicals, with no
    sorted runs and no concatenation.
- Form A placeholders were confirmed by scanning columns 52-66 in 1995, 2010
  and 2022.
- Homogeneity: per-year xz ratios drift smoothly: 7.81 (1987), 7.01 (1990),
  5.97 (1999), 5.84 (2000), 5.02 (2024). Value entropy is 7.63 bits in 1999
  and 7.69 bits in 2000. There is no break at the 1990 range-code change or
  at the 2000 decimal change, so the full 1987-2024 population is one regime
  with gradual drift. Cutting years would be arbitrary.
- Rights: the judge fetched the EPA Data License page and the TRI Basic Data
  Files page directly.
- Novelty:
  - `novelty.py` terms and type/instrument/archive checks show no prior TRI
    material locally, in the registry, or downstream.
  - `novelty.py --url` crashes inside the tool (urlparse "Invalid IPv6 URL").
    In its place, the judge grepped `datasets/*.toml`, the registry and the
    ledger for data.epa.gov, efservice, mv_tri_basic and toxics-release, and
    found no hits outside this candidate.
