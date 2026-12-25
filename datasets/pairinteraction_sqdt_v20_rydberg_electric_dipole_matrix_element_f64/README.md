# pairinteraction database-sqdt v2.0: SQDT Rydberg electric-dipole matrix elements (float64)

The material is every stored nonzero **reduced** (Wigner–Eckart,
m-independent) electric-dipole matrix element `<n,l,j||d||n',l',j'>`, in atomic
units (e·a0), between fine-structure Rydberg states with principal quantum
number n ≤ 110. For Sr88_sqdt the states are LS-coupled singlet/triplet states
`|n,l,s,j>`. The states carry no magnetic quantum number m. pairinteraction
applies the m-dependent Wigner 3j factors at runtime, using the separately
distributed `misc_v2.0` Wigner table, which this recipe excludes. Each value is
a RydState Numerov radial integral (single-channel quantum defect theory with
species quantum defects) times the reduced angular factor. The release notes
give the scope (RydState v0.14.0) as "all states with principal quantum number
up to n = 110; all non-zero matrix elements between the states".

There is one complete operator table per species: Cs, H, K, Li, Na, Rb,
Sr88_ion and Sr88_sqdt. Each sample is column `val` of
`<species>_v2.0/matrix_elements_d.parquet` from the
[pairinteraction/database-sqdt v2.0 release](https://github.com/pairinteraction/database-sqdt/releases/tag/v2.0),
written in its native stored row order as raw little-endian IEEE-754 float64.

Evidence that the elements are reduced rather than m-resolved:

- The H d table has exactly 12,100 distinct state ids = 110², the number of
  `|n,l,j>` states with n ≤ 110. Rb has 12,088. Sr88_sqdt has 24,175, about
  2 × 110² (singlet plus triplet).
- The first H elements have magnitudes 1.054072 and 1.490682. These equal
  1.29097 a0 (`<1s|r|2p>`, reduced-mass corrected) times √(2/3) and √(4/3),
  the reduced factors `<s1/2||C1||p1/2>` and `<s1/2||C1||p3/2>`.

## Source and rights

- The repository license is MIT: `LICENSE.txt` at tag commit
  `6249b129ebe69a5b6291d8af34dd7d06b07e7c2d`, plus `license = "MIT"` in
  `pyproject.toml`. All three files are fetched and pinned by sha256.
- The README states that the database tables "are available through GitHub
  Releases". It also says that pushing a `v*.*` tag runs the repository's own
  `generate_database.yml` workflow, which builds every table and uploads the
  zips to that release. So the tables are artifacts of the MIT repository
  itself, not data hosted separately.
- Caveat: the MIT text is software-worded, and the repository has no separate
  data-license sentence.

## What is fetched

All offsets, sizes and CRC32 values are pinned in `resources.tsv`. They were
read from each zip's central directory. No zip uses Zip64. The local headers
carry 28-byte extra fields, while the central directory entries carry 24-byte
ones.

| species | zip bytes | d member deflate | d parquet |
|---|---:|---:|---:|
| Cs | 71,932,186 | 12,933,211 | 13,620,363 |
| H | 70,181,188 | 12,740,693 | 13,495,832 |
| K | 71,800,809 | 13,310,686 | 13,887,659 |
| Li | 70,219,506 | 12,800,709 | 13,524,416 |
| Na | 71,407,457 | 13,159,404 | 13,779,034 |
| Rb | 71,872,046 | 13,070,132 | 13,729,796 |
| Sr88_ion | 70,832,125 | 13,084,244 | 13,692,462 |
| Sr88_sqdt | 167,744,614 | 28,308,450 | 29,321,715 |

In total, `download.sh` fetches 119,414,126 range bytes, out of 666 MB of zips.

For each species, `download.sh`:

1. fetches the central directory and EOCD by explicit byte range (the CDN
   answers HTTP 501 to suffix ranges). It checks that `Content-Range` reports
   the pinned zip size and that the d entry still has the pinned
   CRC32, sizes and offset.
2. fetches the local header and deflate data of the d member. Resume is manual:
   each attempt requests the remaining range, and the response must be HTTP 206.
3. raw-inflates the member in memory, then checks the CRC32, the exact size,
   that the deflate stream ends exactly at the member end, PAR1 magic at both
   ends, and the footer schema (`id_initial`, `id_final` INT64 and `val`
   DOUBLE, all OPTIONAL). An invalid member is deleted.

## Build

`build.sh` runs local files only:

- It first runs two synthetic self-tests: the reused reader's own test, and
  `scripts/selftest_sqdt_d.py`. The second covers the zip slice, the inflate
  step, PLAIN+ZSTD v1, dictionary+RLE v1 and PLAIN+ZSTD v2 pages, the
  independent verifier, and corrupted-input rejection.
- It imports the repository's pure-stdlib parquet reader,
  `datasets/hf_guitarset_hexpickup_string_f0_contour_hz_f64/scripts/gsparquet.py`,
  rather than copying it.
- For every row group, it decodes the `val` column chunk with `max_def=1`.
  Any null, NaN or infinite value is fatal.
- It requires the decoded count to equal the footer `num_rows`.
- It writes `samples/<id>/sqdt_electric_dipole_matrix_element_au_f64/<species>.f64`.
- It writes `index/<id>/samples.jsonl`, with min/max taken from the stored
  float64 values and a sha256 per sample.

`verify.sh` re-derives every sample with its own thrift / page walker, which
copies PLAIN page bytes or dictionary entries without a float round trip. It
then:

- compares the result byte-for-byte with the sample files;
- re-checks the index fields, the sha256 values and the stored min/max;
- rejects non-finite values;
- requires the transpose-pair invariant: an even value count and
  |v[2k+1]| == |v[2k]| for every k;
- rejects degenerate samples: distinct fraction < 0.5, sign balance outside
  20–80 %, more than 5 % zeros, or a magnitude span under 10 binades;
- rejects duplicate species and cross-species median |x| spreads above 8x;
- checks that the manifest `sample_count` and `total_size_bytes` equal the
  realized output.

## Homogeneity

The series is one quantity, in one unit, from one generator (RydState SQDT,
release v2.0), and comes from one operator file per species. The sibling
operators (quadrupole `q`/`q0`, `o`, magnetic `mu`) are excluded to avoid
sibling series, as are the opaque state IDs.

**Row structure: transpose interleaving.** The source stores the full
Hermitian sparse matrix, and every row (i,f) is immediately followed by its
transpose (f,i), with val(f,i) = (−1)^(j−j')·val(i,f). So:

- every row pair (2k, 2k+1) is a transpose pair, in all 8 tables;
- the transpose value is equal in about 1/3 of pairs and sign-flipped in about
  2/3 (H 33.6 % / 66.4 %, Sr88_sqdt 28.5 % / 71.5 %);
- exactly half of the values are ± the previous value, and the fraction of
  distinct |x| is 0.500 (Sr88_sqdt 0.459).

The recipe keeps this native transpose-interleaved order as published.
`verify.sh` machine-checks it: the value count must be even and
|v[2k+1]| == |v[2k]| for every k. It prints the equal / sign-flipped split per
species and fails on any violation.

**Regimes.** Median |x| is 3.3–3.6 a.u. for H and the alkalis, 1.68 for
Sr88_ion and 1.98 for Sr88_sqdt. That is a shift of about one binade within a
33–43-binade distribution, so all 8 tables are kept as one regime. Magnitudes
grow with n along the stored order, and the high-n tails are nearly hydrogenic.
verify's 8x cross-species median check guards the regime claim.

**Cross-species redundancy (stated honestly).** The one-electron tables are
near-rescalings of each other in their high-l majority, because high-l
Rydberg states are almost hydrogenic and differ mainly by the reduced mass.
Aligning Li and H from the end of the table (the counts differ by 436 rows):

- 47.0 % of Li values equal H × 0.9995347 (the reduced-mass ratio) within
  1e-7 relative;
- 80.1 % agree within 1e-4, and 86.2 % within 1e-3;
- the rest are the low-l, quantum-defect-dominated elements, which differ
  substantially.

However, no two species share any exact float64 bit pattern, or even any
52-bit mantissa, across all 28 species pairs. So there are no exact or ×2^k
copies, and the values are not bit-level clones. Compressing two species
together with zlib (the first 500k values of each) is no smaller than
compressing them separately. Sr88_ion has the same row count as Rb. Its
maximum |x| (62,446) is about half the alkali maximum, which fits 1/Z scaling
for the doubly charged Sr2+ core, but it shares no mantissas with any other
species.

The pairinteraction/database-mqdt tables (multichannel QDT for Sr87, Sr88 and
Yb isotopes) come from a different generation process and are deliberately out
of scope.

## Scope

There are 8 samples, one per species table: all species in release v2.0.
Realized output: 24,561,974 values, 196,495,792 bytes (manifest totals match).

| species | values | median abs(x) | max abs(x) | positive | distinct |
|---|---:|---:|---:|---:|---:|
| Cs | 2,628,804 | 3.425 | 124,892 | 36.2 % | 83.2 % |
| H | 2,637,800 | 3.564 | 124,959 | 33.7 % | 83.2 % |
| K | 2,634,340 | 3.378 | 124,893 | 35.3 % | 83.2 % |
| Li | 2,637,364 | 3.476 | 124,901 | 34.2 % | 83.2 % |
| Na | 2,635,848 | 3.484 | 124,894 | 35.5 % | 83.2 % |
| Rb | 2,631,562 | 3.282 | 124,892 | 36.6 % | 83.2 % |
| Sr88_ion | 2,631,562 | 1.676 | 62,446 | 36.7 % | 83.2 % |
| Sr88_sqdt | 6,124,694 | 1.982 | 125,175 | 36.7 % | 81.7 % |

All pages are PLAIN DATA_PAGE v1 with ZSTD (no dictionaries), in 3 row groups
per species (6 for Sr88_sqdt). No nulls, NaN or zeros.

Cross-species redundancy and the transpose-pair structure are covered in
Homogeneity above. Every table holds the reduced matrix elements for all states
with n ≤ 110, so the tables have similar row counts (2.63–2.64M values;
Sr88_sqdt has about twice as many because it carries singlet and triplet
series).
