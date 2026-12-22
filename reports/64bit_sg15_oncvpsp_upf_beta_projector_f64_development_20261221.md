# SG15 ONCVPSP pseudopotential projector float64 development

## Outcome

Accepted `sg15_oncvpsp_upf_beta_projector_f64` from the official SG15 ONCV
pseudopotential library (Schlipf-Gygi, quantum-simulation.org, UPF tarball
dated 2020-02-06).

This is the corpus's first family of atomic pseudopotential radial functions.
It is distinct from `suitesparse_parsec_dft_hamiltonian_values_f64`, which
holds assembled real-space Kohn-Sham matrix values. It is also distinct from
`molssi_bse_gaussian_basis_exponents_coefficients_f64`, which holds Gaussian
basis parameters. Each sample holds the Kleinman-Bylander nonlocal projector
functions r·β_i(r) of one element pseudopotential on its linear radial mesh.

## Source and rights

- Source: `http://quantum-simulation.org/potentials/sg15_oncv/sg15_oncv_upf_2020-02-06.tar.gz`
- Bytes: 5,994,386
- SHA-256: `3f3bd74aa5d6e0b038218a6051bb99ed9469dc03d0f05b3ec8a523f0f7a7dff0`
  (the host is plain http, so integrity rests on the size and hash pin)
- Members: 219 UPF v2.0.1 documents (SR 1.0 ×69, SR 1.1 ×17, SR 1.2 ×69,
  FR 1.0 ×52, FR 1.1 ×12)
- License: CC BY-SA 4.0. The landing page states "The SG15 potentials are
  distributed under a Creative Commons Attribution-ShareAlike 4.0 license
  (CC BY-SA 4.0)". Every file's PP_INFO repeats "Copyright 2015 The Regents of
  the University of California. This work is licensed under the Creative
  Commons Attribution-ShareAlike 4.0 International License". The FR files add
  "Further modifications of these files are Copyright 2016 Peter Scherpelz".
  `download.sh` checks the landing-page statement and the per-file statement in
  all 219 members.
- Citations: Schlipf & Gygi, CPC 196, 36 (2015); Scherpelz et al., JCTC 12,
  3523 (2016); Hamann, PRB 88, 085117 (2013).

## Shape and conversion

Each natural record is one element pseudopotential (one UPF document). A
sample is that document's PP_NONLOCAL/PP_BETA.1..n arrays, concatenated whole
in block order: number_of_proj × mesh_size values on r_k = 0.01·k bohr (602
points; 600 for In FR). Each 11-significant-digit Fortran E-format token is
parsed once with `float()` and written as little-endian IEEE-754 float64.
Beyond each channel's cutoff the source stores literal `0.0000000000E+00`
tokens on the rest of the mesh, and these are kept as stored.

Selection keeps the highest version per (element, SR/FR): all 69 SR files at
1.2, and 64 FR files (52 at 1.0, 12 at 1.1). Re-tunings of the same element are
never mixed. PP_R, PP_LOCAL, PP_DIJ, PP_PSWFC, PP_RHOATOM and header scalars are
not emitted. Element, flag, version, angular momenta, cutoff indices and zero
fraction go in the sample index only.

## Accepted output

- Source files validated: 219; selected: 133 (69 SR + 64 FR)
- Primary samples: 133
- Primary values: 615,224
- Primary bytes: 4,921,792
- Minimum sample: 1,204 values (H, He)
- Median sample: 3,612 values
- Maximum sample: 8,428 values (14-projector FR files)
- Overall exact-zero fraction: 0.586 (per sample 0.402–0.807)
- Aggregate SHA-256:
  `714d962ef3ec264c8b253f09aa9ba2aef13de80f8153a43ecfbddb5ef21a0364`
- Strict v2: STRONG. Nearest family `neurovault_ibc_single_subject_zmap_f64`
  at fdist 0.597 (d_bf 0.064, c_top3 0.169). Best depth-3 ratio 2.95 with top op
  `zl.sparse_num`; production gap -5.21%.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: I re-ran it myself (exit 0). It reproduces all 133 samples byte
  for byte with an independent line-oriented parser, matching the aggregate
  hash, index fields and manifest totals.
- Third-parser cross-check: my own `find`/`split` parser over the tarball
  reproduced `Au_ONCV_PBE_FR-1.0`, `Cs_ONCV_PBE-1.2` and `Xe_ONCV_PBE_FR-1.1`
  byte for byte.
- Raw source: the Si PP_BETA.1 tail tokens are the literal string
  `0.0000000000E+00`, so the zeros are source values, not padding. The
  `index="*"` overflow for PP_BETA.10 shows up in the Au FR source as
  described.
- Values (inspected with `struct`):
  - r·β(0)=0, and the l=0 projectors are linear near the origin.
  - Absolute maximum 1.32–2.30 across the library.
  - Biased exponents 995–1024.
  - 1 of 254,522 nonzero values is float32-exact, so float64 is honest.
  - 133/133 unique sample hashes and zero duplicate projector arrays across
    the library.
  - Projectors are concatenated whole, never interleaved.
- SR vs FR homogeneity:
  - Median zero fraction 0.600 vs 0.601, median zlib-9 ratio 2.57 vs 2.58,
    same amplitude range.
  - Si SR vs FR projector 1 has relative L2 difference 1.415, so FR is not a
    copy of SR.
  - Some FR f-channel j-pairs differ by only 2–3%. That is a real physical
    feature of small spin-orbit splitting inside one record, and their f64
    bits differ.
- Rights: I read the landing page and the PP_INFO blocks of H SR and Au FR
  myself. CC BY-SA 4.0 is the license; the corpus already holds 41 accepted
  CC-BY-SA-4.0 manifests. `build.sh` uses only local files, and no script
  contains credentials.
- Novelty:
  - `novelty.py --terms` matches only PARSEC Hamiltonian values (a different
    quantity) and an unrelated image set; there are no downstream matches.
  - `--url` crashes on a malformed URL in another recipe, so I grepped the
    host by hand: quantum-simulation.org appears only in this candidate's
    ledger row.
  - `--type`/`--instrument`/`--archive` all return 0.
- Volume: this is the whole latest-version population, from a 6.0 MB download
  to 4.9 MB kept, about 60x the value floor. The accepted
  `molssi_bse_gaussian_basis_exponents_coefficients_f64` (6.7 MB, 147 samples)
  is comparable.
