# COD IUCrData SHELX HKLF-4 reflection intensity int32 development

## Outcome

Accepted `cod_iucrdata_shelx_hkl_intensity_centi_i32` from the Crystallography Open Database (COD) CIFs of every IUCrData entry. Each sample holds the unmerged, measured Fo^2 intensities of one small-molecule single-crystal X-ray experiment. They come from the raw SHELX `.hkl` file that COD embeds verbatim in each CIF as `_shelx_hkl_file`.

This family is distinct from the accepted `wwpdb_structure_factors_f32`, which holds merged protein structure-factor amplitudes F and their sigmas as float32 (9 samples). This recipe differs in three ways:
- **Source:** COD small-molecule structures rather than wwPDB macromolecular ones.
- **Quantity:** unmerged Fo^2, including symmetry-equivalent repeats and negative background-subtracted values.
- **Representation:** exact 0.01 fixed-point int32.

## Source and rights

- **Entry list:** `https://www.crystallography.net/cod/result.php?format=lst&journal=IUCrData`, fetched 2026-12-16. It is pinned in the recipe as `cod_iucrdata_ids.txt`: 1,588 ids (1542452..1577510), SHA-256 `3d093c792f5b758c22f7eab128a3b8ed8df3ce756f7af82bfb59739b0e4cbe2a`.
- **Files:** `https://www.crystallography.net/cod/<id>.cif`. All 1,588 were downloaded (1,175,708,471 bytes). Each payload must carry a matching svn `$URL` id and `data_` block. Per-file size, SHA-256 and svn revision are inventoried in `download_plan.tsv`.
- **License:** CC0 1.0. The COD home page states: "All data in the COD and the database itself are dedicated to the public domain and licensed under the CC0 License. Users of the data should acknowledge the original authors of the structural data." COD ids and svn revisions are kept in the sample index for attribution.

## Shape and conversion

One natural record is one COD entry, i.e. one CIF, one crystal structure and one diffraction experiment. The sample is the intensity column of the embedded HKLF-4 reflection list (columns 13-20, F8.2) in file order, which is the data-reduction sort order. The column stops at the `0 0 0` terminator, at the closing `;`, or at a stray CIF data-name artifact line.

Conversion is exact decimal text to an integer count of 0.01, `sign*(int*100+frac)`, packed `<i4`. h, k, l, sigma(Fo^2) and batch numbers are not emitted.

An entry is skipped whole when any of these holds:
- an intensity field is not strict 2-decimal text
- an index or sigma field is malformed
- the HKLF code is not exactly 4
- it has fewer than 1,000 reflections

Skip counts:

| Reason | Entries |
|---|---|
| No embedded hkl | 259 |
| Intensities not strict F8.2 (mostly CrysAlisPro floating-significance F8) | 245 |
| Not HKLF 4 | 36 |
| No HKLF instruction | 2 |
| Bad index field | 14 |
| Below 1,000 reflections | 4 |
| Duplicates | 0 |

Data-reduction software scales each file so that its strongest reflection fits F8.2. The per-file maximum is 9999.00 in 453 entries, 1000.00 in 367, 9999.99 in 86 and 99999.00 in 6. These are native values and are kept.

## Accepted output

| Measure | Value |
|---|---|
| Pinned ids | 1,588 |
| CIFs downloaded | 1,588 |
| Primary samples | 1,028 |
| Primary values | 29,154,905 |
| Primary bytes | 116,619,620 |
| Minimum sample | 1,281 values |
| Median sample | 18,806 values |
| Maximum sample | 353,543 values |
| Global stored range | -99,990 .. 9,999,900 (-999.90 .. 99,999.00) |

8.9% of values are negative and 7.4% fall outside the int16 range.

Strict v2 verdict: OK.
- Nearest family: `encode_rnaseq_star_bam_template_length_i32`, fdist 0.2689, d_bf 0.8%, c_top3 6%.
- Transformer gap_pct: -5.24%.
- The redundant, sibling-clone, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed in 53 s. It matched all 1,028 stored samples against an independent byte-regex re-derivation, and the eligible set equals the built set.
- **Local only:** build.sh and verify.sh read only local files.
- **Spot check:** my own minimal parser reproduced COD 1558379 (26,749 values), 1542936 (1,803) and 1574503 (86,571) byte-exactly from the raw CIF text.
- **Distributions:** I decoded all samples with `struct`.
  - The per-file maximum is hit by about one reflection, so it is a normalization target, not overload clipping.
  - The mode share is ≤ 8.7% (median 0.33%). The worst cases are files whose data reduction clamps negatives to 0.
  - The median per-file share outside int16 is 3.8%, so int32 is justified.
  - 5 files are entirely multiples of 10. This is native coarser precision on the same lattice.
- **Near-duplicates:** none. The 11 value-count collisions share ≤ 0.4% equal positions.
- **Block endings:** I inspected the 121 entries ending at the stray `_computing_structure_solution` artifact line and the 136 ending at a bare `;`. Genuine reflection lines precede the stop in each.
- **Homogeneity across scale conventions:** relative to each file's maximum, the distributions agree:
  - max-9999 files: median/max 0.0021, p90/max 0.025
  - max-1000 files: median/max 0.0028, p90/max 0.024

  The two conventions differ only by a per-file gain constant, so the series is one generation process.
- **Novelty:**
  - `novelty.py --url crystallography.net`: no URL matches.
  - `--type/--instrument/--archive`: 0 matches each.
  - Vocabulary: the only related family is `xtal_structure_factors` (`wwpdb_structure_factors_f32`).
  - Downstream 32-bit list: no reflection-intensity family.
- **Rights:** I opened the COD home page and confirmed the CC0 dedication covers all COD data. No downloaded CIF contains copyright or license text beyond COD's attribution notice. The scripts contain no credentials, and no personal data is emitted.
- **Residual notes:**
  - The per-CIF `sha256` in the manifest is empty, and per-file hashes are recorded only in the local `download_plan.tsv`. `wwpdb_structure_factors_f32` sets precedent for this. COD svn revisions may advance between runs.
  - The manifest's CIF resource note still describes the first partial run (1,582 of 1,588 fetched); the realized full download is recorded in the README.
