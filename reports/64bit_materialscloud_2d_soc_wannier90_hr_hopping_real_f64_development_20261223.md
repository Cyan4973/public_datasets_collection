# Materials Cloud 2D SOC Wannier90 Hamiltonian real-part float64 development

## Outcome

Accepted `materialscloud_2d_soc_wannier90_hr_hopping_real_f64` from the immutable Materials Cloud Archive record `rfcdy-wcy32`.

This is the corpus's first maximally-localized-Wannier-function tight-binding Hamiltonian family. The closest accepted relative is `suitesparse_parsec_dft_hamiltonian_values_f64`, the stored nonzeros of real-space finite-difference Kohn-Sham matrices. That is a different basis, a different generating process and a different byte regime. Here the data are dense orbital-pair hoppings H_mn(R) that decay exponentially over Wigner-Seitz shells and are printed on a 1e-6 eV lattice. Strict v2 does not place PARSEC as the nearest neighbour.

## Source and rights

- Source: Materials Cloud Archive record rfcdy-wcy32, J. Zhou, S. Poncé, J.-C. Charlier, *High-throughput calculations of spin Hall conductivity in non-magnetic 2D materials*, doi:10.24435/materialscloud:yv-h7, published 2026-06-18.
- Resource: `Data.7z`, 408,780,659 bytes, md5 `1d261e780f092b8c7c1f2e051855c798` as listed by the record API. It is one solid LZMA2 folder (32 MiB dictionary) that unpacks to 4,966,991,395 bytes, with an LZMA1-encoded header, 3,963 entries and 3,332 streams.
- License: CC BY 4.0. The record API's `metadata.rights` is `[cc-by-4.0]` and `access.files` is `public` with no embargo; this record-level grant covers Data.7z. `download.sh` re-checks the rights field and the pinned size and md5 on every run.

## Shape and conversion

- Natural record: one material's complete `Data/Wannier_Hamiltonians/{insulators|metals}/<formula>_<spacegroup>/aiida_hr.dat`. The data block has num_wann² × nrpts rows `R1 R2 R3 m n Re Im`.
- Primary series `wannier90_hr_real_ev_f64`: `float(token[5])` of every data row, in stored order (R blocks, then n slow and m fast), written as little-endian IEEE-754 binary64. Values sit on Wannier90's F12.6 1e-6 eV print lattice, and `-0.000000` is kept as -0.0.
- Excluded: Im (a separate statistical regime, which would also push the total past 1 GB), R, m, n, the Wigner-Seitz degeneracies, every other file in each material folder, and `Top_materials/`, which contains no hr.dat.
- Decode: a pure-stdlib 7z reader streams the solid folder through `lzma.LZMADecompressor(FORMAT_RAW)`, holds one member in memory at a time and checks each member's CRC32; nothing is extracted to disk. Each file is validated structurally: header; 1/ndegen weights summing to an integer k-grid; row and token counts; (m,n) order; R constant within each block and unique across blocks.
- Native redundancy: Hermiticity makes Re H_nm(−R) = Re H_mn(R) exactly, so about half of each file mirrors the other half. This is native to the hr.dat format and is kept unchanged.

## Accepted output

- Samples: 426 (216 insulators, 210 metals); every hr.dat in the archive is used.
- Primary values: 94,386,056
- Primary bytes: 755,088,448
- Minimum sample: 7,744 values (K_P4|mmm, num_wann 8)
- Median sample: 193,600 values
- Maximum sample: 692,224 values
- num_wann 8–70 (all even, as expected for SOC); nrpts 25–841; k-grids 100–256 points
- Global range: −29.085334 to 10.053211 eV
- Zeros: 9.75% overall (insulators 8.7%, metals 10.7%), of which 4.87% of all values are −0.0
- Aggregate SHA-256 of the per-sample SHA-256s: `cddccb4937e1773a23a5e20ca3226058f23d7d1f81743890dac53adace6aeb3f`

Build and the independent byte-for-byte verify each completed in about 1.5 min against the pinned archive.

## Judge checks

- `gate.py` PASS, no warnings.
- Ran `verify.sh` myself: `verify=ok` on 426 samples, with every sample re-derived byte for byte by the separate line-by-line parser.
- Extraction check: extracted `insulators/Ag2I2_P4|nmm/aiida_hr.dat` with bsdtar (libarchive), not the recipe's 7z reader. Size is 9,680,675 B, and the column-6 floats are bitwise identical to all 193,600 sample values. None of them is off the 1e-6 lattice, and every Hermitian pair matches exactly (max difference 0).
- Distribution checks on 9 samples spread across the set:
  - |v| median is 2e-6 to 4e-4 eV, and 0.4–2% of values are ≥ 0.1 eV.
  - Distinct values per sample: 2,215 to 8,817.
  - zlib ratios: 2.5 to 5.0×.
  - The top values are 0, ±1e-6 and ±2e-6, which is physical decay.
  - The highest-zero samples, up to 67%, are large-nrpts or Cu/Ni-oxide materials; the mode share is 18%, below the fill threshold.
- Integrity: no duplicate sha256s, and no material appears in both classes.
- The archive header lists exactly 426 `*hr.dat` members, so the claimed scope is realized.
- Rights: confirmed live from the record API (`cc-by-4.0`, files public, Data.7z md5 matches). There are no credentials in any script, and `build.sh`/`verify.sh` do no network I/O.
- Novelty: `novelty.py --url` crashes on an existing corpus URL ("Invalid IPv6 URL"; this is a tool bug, and the scout hit it too). A terms-only search (wannier, tight-binding, hopping, hamiltonian) and the type/instrument/archive queries find no comparable family locally or downstream; the only Hamiltonian kin is PARSEC. Strict v2 measured OK: nearest `tr_ood:gia_vertical_displacement_f64` at fdist 0.1835, d_bf 1.1%, gap +1.6%. The redundant, sibling, fill and interleave lists are empty.
- Width: storing F12.6 decimal text as f64 is the native double rounded only by printing, and follows the accepted `exomol_state_energy_levels_f64` precedent. The data are not widened integer codes.
