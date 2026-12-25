# EXFOR-2026 measured nuclear reaction cross sections in barns (float64)

Experimentally measured reaction cross sections σ, taken from the IAEA/NRDC
**EXFOR Master File EXFOR-2026** (file dated 2026-12-24). EXFOR is the
international library of experimental nuclear reaction data. Each sample is one EXFOR data subentry, meaning
one measured dataset from one experiment and publication. The sample holds the
values of the subentry's `DATA` column in barns, in stored row order (usually
incident energy), parsed from the reported decimal text to IEEE binary64 and
written little-endian.

## Source and license

- `https://nds.iaea.org/nrdc/exfor-master/exfor-2026/exfor-2026.zip`
  (381,829,280 bytes). It holds one deflate member, `exfor-2026.txt`
  (2,392,072,236 bytes, CRC-32 1989928544, first record `LIB 2026 20261224`).
- License: CC BY 4.0, quoted from the master-file page and the version-page
  script: "The EXFOR Master File is distributed under the terms of the CC BY
  4.0 license."
- Terms of use: indicate the version (EXFOR-2026) and cite N. Otuka et al.,
  Nucl. Data Sheets 120 (2014) 272, doi:10.1016/j.nds.2014.07.065. The
  official BibTeX is fetched as `citation-exfor.txt`.
- The download button sits behind a JavaScript "Agree" checkbox that only
  acknowledges these terms. The zip itself is a plain anonymous GET.

## Selection (one coherent quantity and unit)

A subentry is kept when all of the following hold:

- It is a data subentry (not `xxxxx001`) with exactly one `REACTION` keyword
  and no pointer in column 11.
- Its single coded reaction is `(<target>(<proj>,<process>)<product>,,SIG)`:
  a plain cross section with no branch, particle, modifier (RAW, REL, PAR,
  ...) or data-type (DERIV, CALC, ...) subfields, and no ratios or sums.
- `STATUS` carries neither SPSDD (superseded) nor CURVE (digitized from a
  figure), in the subentry or in SUBENT 001.
- No `COMMON` section of the subentry or of SUBENT 001 has a `DATA` heading.
- The DATA section has exactly one heading equal to `DATA` (not `DATA-CM`,
  `DATA-ERR` or `DATA-MIN`/`DATA-MAX`), and its unit is exactly `B`. Subentries
  in MB, MICRO-B or NO-DIM are excluded, not converted, so the data stays on one
  reported scale.
- The column has at least 1,000 non-blank values.
- Exact duplicate value vectors keep the first subentry.

Rejection counts by reason are written to
`filtered/<id>/ingest_stats.json`.

## Conversion

Each 11-character field is parsed as follows:

- Embedded blanks are removed.
- The mantissa takes an optional exponent, written either as E/D or as a bare
  signed suffix (`1.234+5` = 1.234E+5, `2.60 -04`).
- The result is converted with `float()`, which is correctly rounded.
- Blank fields are missing values and are skipped, never zero-filled.
- Zero and negative values (background-subtracted points) are kept.
- A subentry with a malformed number in the DATA column is skipped and
  counted.

The member is streamed through `zipfile` line by line and never extracted.

## Scripts

- `download.sh`: curl only, resumable (`-C -`, stall-based speed limit).
  - Validates the size, the single-member central-directory metadata (CRC and
    sizes), a full decompress-and-CRC pass, and the first record `LIB 2026`.
  - Fetches the license pages and checks their content, and checks the sha256
    of the citation BibTeX.
  - Checks the zip sha256 (aad8cc5f...6f30292). Upstream publishes none, so
    it was pinned from the first full download on 2026-12-25.
- `build.sh`: runs the parser self-test on synthetic EXFOR records, then
  `scripts/exfor_sig.py build`.
- `verify.sh`: `scripts/verify_exfor_sig.py`, a separately written parser.
  - Buffers subentries whole and converts numbers through `decimal.Decimal`.
  - Re-derives the selection and every value and compares them byte-for-byte.
  - Checks the index fields, min/max of the stored doubles, finiteness,
    non-constancy and the manifest totals.

## Novelty

This is the first experimental-measurement nuclear-data family in the corpus.
The related accepted families are all evaluated or processed libraries:

- `openmc_fendl32_neutron_reaction_xs_f64`: NJOY-processed pointwise doubles.
- `nea_jeff40_*`: ENDF covariance, emission and thermal scattering data.
- `github_mit_wmp_endfb71_multipole_curvefit_f64`: multipole fit
  coefficients.

EXFOR values are the raw measured layer: 2-6 reported significant digits with
counting scatter and some negative points.

## Realized scope (build of 2026-12-25)

- Parsed the whole file: 27,206 entries, 201,603 subentries, 172,628 DATA
  sections.
- Kept 639 subentries from 335 entries, covering 238 distinct reaction codes.
  That is 3,843,615 values, 30,748,920 bytes.
- Values per sample: minimum 1,000, median 3,982, p90 12,165, maximum 49,709.
- By area: 408 from area 1 (NNDC), 218 from area 2 (NEA DB), 5 from area 3
  and 8 from area 4. No letter-area (charged-particle or photonuclear)
  subentry qualifies, because those are almost all in MB or below 1,000
  points.
- By process: N,TOT 458, N,F 113, N,G 51, N,INL 9, N,A 4, N,ABS 2, N,EL 1,
  N,SCT 1.
- 2.3% of values are negative and 0.14% are zero. Global range is -32,719 to
  514,491 b.
- 238 blank DATA fields were skipped. No duplicate vectors were found.

## Caveats

- A few datasets are renormalized or re-analysed versions of the same
  experiment in other subentries. Only exact duplicates are removed.
- In practice the family is neutron-induced only and dominated by neutron
  total cross sections from time-of-flight measurements (72% of samples).
  It is all one quantity (σ in barns), but the reaction mix is not broad.
- The master file has a `DICTION ... ENDDICTION` block between area 4 and
  area A, which both parsers skip. The build fails if the file ends inside a
  DICTION or SUBENT block. The verifier asserts that all 27,206 entries were
  read.
- The 382 MB download yields 30.7 MB of kept values. No leaner
  bulk route exists.
