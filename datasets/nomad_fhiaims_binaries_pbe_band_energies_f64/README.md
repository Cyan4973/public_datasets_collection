# NOMAD FHI-aims PBE binary-compound band energies (float64)

Kohn-Sham band eigenvalues from the Bieniek/Carbogno FHI-aims numerical-precision
benchmark, as published in the NOMAD Repository & Archive (CC BY 4.0).
There is one sample per compound: the compound's full `band_structure_electronic`
tensor, flattened in segment, spin, k-point, band order and written as
little-endian float64. Values are in joules, as NOMAD serves them.

## Source and license

- API: `https://nomad-lab.eu/prod/v1/api/v1` (anonymous, public).
- Every entry and all six uploads report `license: "CC BY 4.0"`, `published: true` and
  `embargo_length: 0` (checked 2026-11-30). `download.sh` rejects any response
  whose `metadata.license` is not exactly `CC BY 4.0`.
- Cite NOMAD, the uploaders, and Carbogno et al., npj Comput. Mater. 8, 69 (2022).

## Scope and selection (`discover.sh`, `scripts/select_entries.py`)

`entries/query` with program FHI-aims, author Bjoern Bieniek, xc `GGA_X_PBE`, and
`band_structure_electronic` available returns 40,344 entries (keyset-paged,
2026-11-30). Mainfiles look like
`<tree>/<xc>/<grid>/<basis>/<relativity>/<kclass>/<ZZ_El>/output.out`.

- **Setting**: we keep only `binaries_unrelaxed/pbe/really_tight/tier1/atomic_zora/`
  (1,175 entries). Other grids and tiers, `zora`, LDA, the
  `binaries_unrelaxed_expanded_5pc` trees (the same compounds at a 5% expanded
  lattice) and the `monomers` trees are excluded.
- **`<kclass>` 2/4/8** is the SCF k-grid density class. For HLi the grids are
  4^3, 7^3 and 13^3; for C4Th4 the class-8 grid is 10^3. The three classes are the
  same compound at different convergence levels, and their eigenvalues differ only
  around the 4th significant digit. Keeping all three would mean near-duplicate
  samples, so we keep only class 8, the densest.
- **Duplicate uploads**: the same calculation appears as byte-identical copies in up
  to six uploads (five 2017 uploads plus a 2020 re-upload). We checked this for
  `2/01_H` (6 copies) and `8/79_Au` (3 copies), whose band energies hash identically.
  We keep the smallest `entry_id` for each mainfile.
- **Duplicate compounds**: element dirs `08_O` and `15_P` hold the same Cd4O4
  and In4P4 calculations as `48_Cd` and `49_In`, with byte-identical energies, so
  they are dropped.
- Result: **80 distinct binary compounds**, pinned in `entries.tsv`. That is the
  whole population for this setting. The candidate card's estimate of "about 800"
  counted the duplicate uploads and k-grid classes.

## Conversion

For each entry, `POST entries/{id}/archive/query` uses a field projection that
returns only metadata, the program, and segment energies. The checks are:

- identity, license, and FHI-aims version `071914`
- exactly one `band_structure_electronic`, located in the last calculation
- energies that are rectangular, finite, ascending within each k-point, and
  within a joule sanity window

Each value goes through `float()`, which is exact because the JSON holds the
shortest round-trip repr of the stored float64, and is then written with
`struct.pack('<d')`. No unit change is made: converting to eV would be a local
remap. Typical shape: 10 segments x 1 spin x 20 k-points x 20 to 240 bands, giving
4,000 to 48,000 values per sample.

The archive's `results.material.chemical_formula_reduced` is normalised
differently in older-processed archives (`HLi` versus the search index's
`H4Li4`). The formula label in `entries.tsv` therefore comes from the search
index, and the archive value is recorded as `archive_formula` in the index.

## Material character

The energies span deep 1s cores of heavy elements (about -1.2e5 eV) up to
conduction bands (+3 to +22 eV). Core levels are nearly dispersionless and
repeat across k-points; in probes, 20 to 50% of values were distinct and the
dominant value covered at most 5%. Bands ascend within each k-point. Verify
rejects a dominant value above 50%, more than 1% zeros (padding), and duplicate
payloads.

## Integrity

NOMAD JSON is not byte-stable across reprocessing, so integrity is pinned at the
decoded level: `entries.tsv` carries each entry's `value_count` and the SHA-256
of its emitted sample (`sample_sha256`), pinned from the 2026-11-30 build, and
`build.sh` and `verify.sh` both enforce them. `archives.sha256` records the
downloaded bytes locally (80 JSON files, 48,915,421 bytes on 2026-11-30).

Realized output: 80 samples, 2,097,260 float64 values, 16,778,080 bytes; each
sample has 3,840 to 54,400 values, with a median of 25,200.

## Scripts

- `discover.sh`: re-enumerates the query and checks the result against `entries.tsv`. It is documentation only and not needed for the build.
- `download.sh`: 80 sequential POSTs with retries and a 1 s delay. It is resumable and keeps only responses that validate.
- `build.sh`: works from local files only. It runs a parser self-test, then writes samples and `samples.jsonl`.
- `verify.sh`: re-derives every sample with independent code and compares the bytes, index, manifest totals and degeneracy rules.
