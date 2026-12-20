# PPTA DR3 pulsar TOA fractional-day float64 development

## Outcome

Accepted `csiro_ppta_dr3_pulsar_toa_frac_day_f64` from the Parkes Pulsar Timing
Array Third Data Release (Zic et al. 2023). It is the first pulsar-timing
time-of-arrival family in the corpus. Its primary series is the
fractional-day member of each TOA's two-part (integer MJD, fractional day)
representation, stored as IEEE-754 binary64.

It differs from the accepted pulsar/Parkes material, which is 16-bit Crab
baseband I/Q and 8-bit UWL search-mode filterbank planes. Those recipes hold
raw voltages and intensities; this one holds template-fitted pulse arrival
times. 64-bit timestamp modalities already exist (Fermi GBM TTE photon times
f64, HiSPARC trigger ns u64, MAVEN TT2000 i64), so the novelty is a new
quantity, not a new modality.

## Source and rights

- Source: CSIRO Data Access Portal, PPTA DR3 part 1 of 2, PID `csiro:59374`,
  API collection 59423, doi:10.25919/j4xr-wp05, published 2023-08-31, v2.
- Files: the 31 `ppta_dr3/toas_and_parameters/all/<PSR>.tim` files,
  43,833,596 bytes in total. DAP file id, size, sha256 and TOA count are pinned
  per file in `scripts/tim_files.tsv`.
- Licence: CC BY-SA 4.0. The collection JSON states "Creative Commons
  Attribution-ShareAlike 4.0 International Licence" (`/licences/1122` resolves
  to the CC BY-SA 4.0 legal code) and access "The metadata and files (if any)
  are available to the public." (`accessLevel=Public`, `dataRestricted=FALSE`).
  `download.sh` re-checks the licence, access, PID and DOI on every run.
  Share-alike and attribution are carried in the manifest and README.
- Exclusions: per the release README, `dr2/` and `uwl/` are subsets of
  `all/`. Part 2 (csiro:59381) has a byte-identical `toas_and_parameters/`
  tree. J1741+1351 has a `.par` but no `.tim`.

## Shape and conversion

Each natural record is one pulsar's combined TEMPO2 FORMAT 1 `.tim` file. TOA
lines keep their source order, so the sub-band TOAs of one observation stay
adjacent: clusters of 4 for PDFB/CPSR2 and 24–26 for UWL/Medusa.

The third column of each TOA line is an MJD token `NNNNN.<17 digits>`. The
builder parses it as `int(NNNNN)` into the auxiliary int32 series and
`float('0.' + digits)` into the primary binary64 series, little-endian. This
is exactly the plain-decimal branch of PINT's `pulsar_mjd._str_to_mjds`. Two
parts are needed because a single f64 MJD has an ulp of 2^-37 day (about
0.63 µs) at MJD 58000, which is coarser than the 0.06–0.3 µs TOA errors of the
best PPTA pulsars.

The upstream digits are the decimal print of an 80-bit long-double MJD.
111,899 of the 114,823 fractions are exact multiples of 2^-48 day, the
fraction ulp at a 16-bit integer part, so binary64 recovers the upstream
binary value. The remaining 2,924 values are all below 0.0625, where the
binary64 ulp keeps the 17-digit decimal rounding. They occur uniformly across
all 10 backends.

The frequency, uncertainty, archive-filename and flag columns are not
emitted. The `all/` set has one commented (excluded) TOA line, and its only
directives are `FORMAT 1` and `MODE 1`.

## Accepted output

- Source files validated: 31 (43,833,596 bytes)
- Primary samples: 31
- Primary values: 114,823
- Primary bytes: 918,584
- Minimum sample: 385 values (J1832-0836)
- Median sample: 3,306 values (J1730-2304)
- Maximum sample: 11,637 values (J0437-4715)
- Value range: 0.000009 – 0.999889 day fraction. Every value is distinct
  within its sample, and none is float32-exact.
- Auxiliary `toa_mjd_int_i32`: 459,292 bytes, MJD 53040–59645, excluded from
  the floors.
- Strict v2: STRONG. The nearest family is
  `local:hprc_bionano_saphyr_dle1_cmap_label_position_f64` (fdist 0.2766,
  d_bf 5.2%, c_top3 17.4%). The best brute-force operation is
  `zl.divide_by_gcd` at 2.17x, and gap_pct is -16.29. There are no redundant
  series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings.
- I re-ran `verify.sh` myself: verify=ok. The verifier re-parses
  independently and proves with exact rational arithmetic that each stored
  double is the nearest binary64 to its decimal. It also checks the integer
  MJDs, the index fields and hashes, and the manifest totals.
- `build.sh` reads only local files. `download.log` shows
  `download_check=ok files=31 toas=114823` against the pinned sha256 values.
- I decoded all 31 samples with `struct`. I checked ranges, the decile
  histogram, cluster structure, mantissa trailing zeros, the 2^-48 lattice by
  `Fraction` denominator, off-lattice magnitude by backend, and float32
  exactness. I found nothing degenerate and no proxies.
- I confirmed the conversion is identical to PINT's tim-string parser
  (`_str_to_mjds`) by reading the PINT source.
- I read the DAP collection JSON and licence 1122 myself. The scripts contain
  no credentials, and the data contains no personal information.
- Novelty: type, instrument and archive queries all return 0. Term matches
  are limited to the 8/16-bit Parkes and Crab material. `novelty.py --url`
  crashes on an unrelated malformed corpus URL, so I grepped the manifests for
  `data.csiro.au` instead.
- Volume: 31 files are the entire DR3 TOA population; growing it would mean
  mixing in other PTAs, sites and digit lattices. The family is small, about
  0.9 MB, but it clears every protocol floor at natural record boundaries.
- Cosmetic nit, not blocking: the auxiliary series' `semantic_meaning` says
  "53041..59645", but the realized minimum is MJD 53040 (2004-02-05).
