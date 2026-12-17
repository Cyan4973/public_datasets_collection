# COD IUCrData SHELX HKLF-4 reflection intensities (int32, 0.01 units)

Unmerged measured single-crystal X-ray reflection intensities (Fo^2) taken
from the raw SHELX `.hkl` files that IUCrData authors deposit and that the
Crystallography Open Database (COD) embeds verbatim in each CIF as the
`_shelx_hkl_file` text field. One sample = one COD entry = one diffraction
experiment.

## Source and license

- Entry list: `https://www.crystallography.net/cod/result.php?format=lst&journal=IUCrData`,
  fetched 2026-12-16 and pinned as `cod_iucrdata_ids.txt` (1,588 ids,
  SHA-256 `3d093c79...e4cbe2a`). `download.sh` checks the pin and never
  re-queries, so reruns are deterministic.
- Files: `https://www.crystallography.net/cod/<id>.cif`.
- License: CC0. From the COD home page: "All data in the COD and the database
  itself are dedicated to the public domain and licensed under the CC0
  License. Users of the data should acknowledge the original authors of the
  structural data." The index keeps every COD id for attribution.

## Scripts

- `download.sh` checks that the server is up (64-byte range GET), then runs
  `scripts/fetch_cif.sh` over the pinned ids with 3 workers. Each request:
  - waits at least 1 s first (`COD_MIN_DELAY`; worker count set by `COD_WORKERS`);
  - is retried up to 10 times with exponential backoff (5 s to 300 s);
    ids that still fail (the host/proxy has bursts of TLS handshake errors)
    get up to 4 sequential recovery passes after 5-20 min cooldowns;
  - is skipped if a valid file is already present;
  - is accepted only as a COD CIF whose svn `$URL` header and `data_` name
    match the id, ending in a newline, with no HTML error page.

  Three 404s mark an id as unavailable. `download.sh` then writes
  `download_plan.tsv` (size, SHA-256 and COD svn revision per file). It
  enforces `sources.tsv` when that pin exists, and fails if any fetch failed
  (rerun to resume) or if fewer than 1,500 CIFs arrived.
- `build.sh` runs `scripts/build_samples.py` with the parser
  `scripts/cod_shelx_hkl.py` (pure stdlib), in this order:
  1. Check the COD identity and that the journal is `IUCrData`.
  2. Require exactly one `_shelx_hkl_file` field, opened by `;` on the next
     non-blank line.
  3. Require the HKLF instruction outside the block (from `_shelx_res_file`)
     to be exactly `HKLF 4`. HKLF 5 twin files are skipped.
  4. Read the reflection lines in the fixed columns `3I4,2F8.2[,I4]`. Stop at
     `0 0 0`, at the closing `;`, or at a stray CIF data-name line. Some
     entries carry duplicated `_computing_structure_solution` lines where the
     terminator should be; this is a COD/IUCr tooling artifact.
  5. Every intensity field (columns 13-20) must match
     `^ *-?[0-9]*\.[0-9]{2}$`. One field with `*`, fewer decimals, or a
     malformed index or sigma skips the whole entry, so lattices never mix.
  6. Skip entries with fewer than 1,000 reflections, fewer than 10 distinct
     values, or a byte-identical payload of an earlier id.

  The conversion is exact text-to-int (`sign*(int*100+frac)`), packed as
  `<i4`. Skip reasons go to `filtered/<id>/entries.tsv` and totals to
  `build_summary.json`.
- `verify.sh` runs `scripts/verify_samples.py`, an independent byte-regex
  parser that does not import the build parser. It re-classifies every
  downloaded CIF and re-derives values as `int(round(float(field)*100))`.
  It checks:
  - stored values, min/max, hashes and index typing;
  - that the built set equals the independently eligible set (minus exact
    duplicates);
  - the floors (≥100 samples, median ≥1,000 values), the 1 GB cap, and the
    manifest `sample_count`/`total_size_bytes`.

## Content notes

- Only the intensity is emitted. h, k, l (coordinate helpers), sigma (a
  correlated sibling) and batch numbers are left out.
- Values keep file order, which is the data-reduction sort order (often
  grouped by run/frame or by hkl). They are not a smooth series.
- The scale differs per dataset. Data-reduction programs scale each file so
  its strongest reflection fits F8.2, and the per-file maximum is often a clip
  value such as 9999.00, 9999.99 or 1000.00 (stored as 999900, 999999,
  100000). These are native values and are kept. Negative intensities are
  real background-subtracted measurements.
- Probe of 6 entries: 3,076 to 33,431 reflections each, minimum −573.24.
  About 5% of values exceed the i16 range in centi units.
- Realized (build of 2026-12-17, all 1,588 CIFs present, 1,175,708,471 bytes
  downloaded): 1,028 samples, 29,154,905 values, 116,619,620 bytes; 1,281 to
  353,543 reflections per entry (median 18,806). Global range −999.90 to
  99,999.00 (−99,990 .. 9,999,900 stored). 8.9% of values are negative and
  7.4% exceed the i16 range. The per-file maximum is a clip value in most
  entries: 9999.00 (453 entries), 1000.00 (367), 9999.99 (86), 99999.00 (6).
  COD offers no leaner hkl-only endpoint.
- Skip counts: 259 no embedded hkl, 245 intensities not strict F8.2 (mostly
  CrysAlisPro-style floating-significance F8 such as `553735.`, `15.0927` or
  `-29.080`, and fields that run together), 36 not HKLF 4, 2 no HKLF line,
  14 bad index field, 4 below 1,000 reflections, 0 duplicates. The 14 are
  9 entries with no `0 0 0` terminator and no closing `;`, so the SHELX
  `.res` text (`TITL ...`) runs on inside the hkl field, and 5 entries with
  misaligned 3I4 columns. Both parsers skip these entries; the build parser
  does not try to recover them.
- The `0 0 0` terminator is detected before the 28-column length check,
  because some writers emit a short terminator line (`   0   0   0    0.0
  0.0`, 27 columns), for example COD 1548786.
- `sample_count`/`total_size_bytes` in `manifest.toml` are filled in from the
  realized build.

Nearest existing family: `wwpdb_structure_factors_f32`, which holds merged
protein structure-factor amplitudes F as float32. This recipe differs in
source (COD/IUCr small molecules), quantity (unmerged Fo^2, with negatives
and repeats) and representation (exact 0.01 fixed-point int32).
