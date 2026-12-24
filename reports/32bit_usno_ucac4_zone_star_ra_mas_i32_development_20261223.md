# UCAC4 zone-file star right ascension int32 development

## Outcome

Accepted `usno_ucac4_zone_star_ra_mas_i32`. Each sample is the native int32 J2000/ICRS right ascension column, in milliarcseconds, of one whole declination-zone file of the Fourth US Naval Observatory CCD Astrograph Catalog (UCAC4; Zacharias et al. 2013, AJ 145, 44; CDS catalogue I/322A).

This is the first integer catalogue-position family in the corpus. The only other star-catalogue families are `gaia_dr3_astrometry_f32` (float32 parallax and proper motions, no RA) and `hyg_star_photometry_i16`. No UCAC, USNO or VizieR source exists locally or downstream.

## Source and rights

- Source: CfA VizieR mirror of CDS I/322A, `https://vizier.cfa.harvard.edu/ftp/cats/I/322A/UCAC4/u4b/`. The CDS primary is kept as a fallback; it returned 404 on 2026-12-23.
- Zone files: 100 files, z = 5 + 9k for k = 0..99, totalling 984,227,634 bytes.
  - Each file's exact size and published md5 are pinned in `sources.tsv`.
  - The published `md5sum.txt` (35,149 bytes, 900 entries) is sha256-pinned: `db532670…b234`.
- Documentation: `ucac4doc.txt` (94,310 bytes), sha256-pinned: `88f35583…0956`.
- Rights:
  - UCAC4 was compiled and released by US Naval Observatory staff, so it is a US federal work with no US copyright (17 U.S.C. 105).
  - The pinned documentation states "The UCAC4 comes free of charge." and `download.sh` re-checks that sentence.
  - There is no explicit Creative Commons text. The same US-government basis is used by many accepted recipes.

## Shape and conversion

- Format: each UCAC4 zone covers 0.2° of declination. The file is a flat array of 78-byte records in PC (little-endian) byte order, sorted by RA (ucac4doc §5a).
- Decoding: `build.sh` decodes each record with `struct '<ii70x'` and keeps only `ra` (bytes 1-4, I*4, mas), copied bit for bit as int32 LE.
- One sample is one whole zone file, in file order. Nothing is sharded, concatenated or reordered.
- Excluded: SPD, magnitudes, proper motions, flags and IDs are not emitted. SPD is used only to check that every star lies in its zone band.
- Fatal checks in download, build and verify:
  - file size is a multiple of 78
  - pinned size and md5 match
  - RA is in [0, 1,296,000,000)
  - RA never decreases along the file
  - SPD is in [(z-1)·720000, z·720000)
  - the column is not constant
- Independent verification: `verify.sh` rebuilds the column by byte-strided slicing and byte-compares it with the sample. It also checks every index field and the manifest totals.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 100 (zones z005 .. z896) |
| Primary values | 12,618,303 |
| Primary bytes | 50,473,212 |
| Minimum sample | 1,496 values (z896, north cap) |
| Median sample | 133,349.5 values |
| Maximum sample | 276,602 values (z302) |
| Download | 984,357,093 bytes (zones plus md5 list plus documentation) |

- Aggregate sha256 of the samples in zone order: `b0e517c6e96e4508abe8d76e6ec4aa0db41637ca2e9d59e7cfde5659fb76688f`
- Strict v2 (measured by the driver), verdict OK:
  - best_bf 2.169, top operation `zl.delta_int`, gap −0.68%
  - nearest family is `wikimedia_dewiki_article_revision_timestamp_s_u32`: fdist 0.287, d_bf 0.23, not a clone
  - 4DN Hi-C pair positions compress almost the same (d_bf 0.002) but differ in features (fdist 0.344)
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` re-run, PASS with no warnings.
- **Verify:** `verify.sh` re-run, `verify_summary=ok` with the totals above.
- **Bytes:** inspected with stdlib `struct` on 9 zones.
  - RA spans 0 to 360° in every zone, up to 1,295,994,284, so all 4 bytes are used.
  - There are 0 negative gaps. Duplicate RAs are rare: 169 of 276,602 in z302.
  - Median gaps range from 886 mas (z302) to about 578k mas (z896).
- **Record layout:** I decoded the full 78-byte record with the documented Fortran layout.
  - magm and maga are about 12-16 mag; JHK is plausible, with 20000 as the missing-2MASS sentinel.
  - dec falls inside each zone band.
  - This confirms both alignment and endianness.
- **Independent decode:** an independent struct decode of z005, z302, z455 and z896 matches the sample bytes exactly.
- **Natural structure:** z302 (dec ≈ −29.8°) has per-10° RA counts from 632 to 77,426. The peak is at RA 260-280°, where the Galactic centre lies, so the density structure is real and the series is not degenerate.
- **Rights:** I read ucac4doc.txt line 150 ("The UCAC4 comes free of charge.") and the I/322A ReadMe, which has no restrictive terms. The CDS licence page was unreachable (CDS returned 404). No registry row rejects on federal-work grounds. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` found no UCAC, USNO or VizieR matches; the only `322a` hits are hash substrings.
  - `novelty.py --url` crashes on a malformed URL in an existing recipe, a tool bug, so URL checks were done by grep.
  - `--type`, `--instrument` and `--archive` find only Gaia (float32, no RA) and HYG (16-bit).
- **Homogeneity:** one quantity, unit, lattice, producer and ordering rule.
- **Volume:** the download-to-output ratio of about 20× is inherent to the interleaved record format. The kept signal is large (50 MB, 12.6M values) and the subset is bounded at 100 of 900 zones.
