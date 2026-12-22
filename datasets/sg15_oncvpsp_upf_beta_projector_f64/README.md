# SG15 ONCVPSP pseudopotential projectors (UPF PP_BETA) float64

This recipe collects the Kleinman-Bylander nonlocal projector functions
r*beta_i(r) of the SG15 library. SG15 is the Schlipf-Gygi set of optimized
norm-conserving Vanderbilt pseudopotentials, generated with D. R. Hamann's
ONCVPSP code. The recipe emits one little-endian float64 sample per element
pseudopotential (one UPF v2 document). The sample holds that pseudopotential's
PP_NONLOCAL/PP_BETA.1..n projector arrays, one after another in block order.

- Source: `http://quantum-simulation.org/potentials/sg15_oncv/sg15_oncv_upf_2020-02-06.tar.gz`
  (5,994,386 bytes, SHA-256
  `3f3bd74aa5d6e0b038218a6051bb99ed9469dc03d0f05b3ec8a523f0f7a7dff0`,
  Last-Modified 2020-02-06).
- License: CC BY-SA 4.0. The landing page says "The SG15 potentials are
  distributed under a Creative Commons Attribution-ShareAlike 4.0 license (CC
  BY-SA 4.0)". Every UPF file's PP_INFO repeats "This work is licensed under
  the Creative Commons Attribution-ShareAlike 4.0 International License"
  (Copyright 2015 The Regents of the University of California; the FR files
  add "Further modifications ... Copyright 2016 Peter Scherpelz").
  `download.sh` checks both statements, in every member.
- Citations: Schlipf & Gygi, CPC 196, 36 (2015); Scherpelz et al., JCTC 12,
  3523 (2016) for the fully-relativistic set; Hamann, PRB 88, 085117 (2013).

Run from the repository root:

```bash
bash staging/sg15_oncvpsp_upf_beta_projector_f64/download.sh
bash staging/sg15_oncvpsp_upf_beta_projector_f64/build.sh
bash staging/sg15_oncvpsp_upf_beta_projector_f64/verify.sh
```

## Quantity

UPF v2 stores beta_i(r) multiplied by r, in Rydberg atomic units, on the
linear radial mesh r_k = 0.01*k bohr. That mesh has 602 points, except
In_ONCV_PBE_FR-1.0, which has 600. Each projector starts at exactly 0.0 at r = 0
and is smooth inside its cutoff radius. Beyond the cutoff radius the source
file itself stores exact `0.0E+00` on the rest of the mesh. These zero tails
are stored source values, not padding added by the recipe. They make up about
59% of all values: per sample the fraction ranges from 40% to 80.7%, with a
median of 60%.

The zero tail does not always start exactly at the declared
`cutoff_radius_index`. Across the library its first index ranges from 160
points before that index to 6 points after it. The build requires a non-empty
exact-zero tail that starts no more than 16 points after `cutoff_radius_index`.

Values are 11-significant-digit Fortran E-format decimals, parsed once with
`float()` and packed as `<d`. Only one nonzero value in the whole output
round-trips through float32, so float64 is the native width.

## Selection rule (one file per element and relativistic treatment)

The tarball holds 219 files. They are version re-tunings of the same element:
SR 1.0 ×69, SR 1.1 ×17, SR 1.2 ×69, FR 1.0 ×52, FR 1.1 ×12. The recipe keeps the
**highest version per (element, SR/FR)**, so re-tunings are never mixed:

- 69 scalar-relativistic files, all version 1.2: Ag Al Ar As Au B Ba Be Bi Br C
  Ca Cd Cl Co Cr Cs Cu F Fe Ga Ge H He Hf Hg I In Ir K Kr La Li Mg Mn Mo N Na
  Nb Ne Ni O Os P Pb Pd Pt Rb Re Rh Ru S Sb Sc Se Si Sn Sr Ta Tc Te Ti Tl V W
  Xe Y Zn Zr.
- 64 fully-relativistic files. Version 1.1 for Ar As Cl I P S Sb Se Si Sn Te Xe
  (12); version 1.0 for the other 52: Ag Al Au B Br C Ca Cd Co Cr Cs Cu F Fe Ga
  Ge H He Hf Hg In Ir K Kr La Mg Mn Mo N Na Nb Ni O Os Pb Pd Pt Rb Re Rh Ru Sc
  Sr Ta Tc Ti Tl V W Y Zn Zr. No FR files exist for Ba, Be, Bi, Li or Ne.

The build writes the exact member list to
`.data/filtered/<id>/ingest_stats.json`. Each index row records
`source_member`, `element`, `relativistic`, `sr_fr`, `version`,
`number_of_proj`, `mesh_size`, `angular_momenta`, `cutoff_radius_index`,
`zero_tail_onset_index`, `zero_fraction` and `sha256`.

### Why SR and FR share one series

Both come from the same generator family (ONCVPSP 2.1.1, PBE, SG15 protocol),
the same UPF writer, and the same quantity, units and mesh. FR files carry
spin-orbit j = l ± 1/2 projector pairs, so they have more projectors per
element. Probed statistics are nearly identical:

| subset | samples | median zero fraction | median zlib-9 ratio | median xz ratio |
|---|---|---|---|---|
| SR | 69 | 0.600 | 2.57 | 2.66 |
| FR | 64 | 0.603 | 2.59 | 2.72 |

No FR projector array equals an SR one, and no nonzero FR value appears in the
SR file of the same element. The FR material is genuinely different numbers,
not a clone. If a reviewer prefers, the SR-only fallback (69 samples, 242,004
values) is a one-line change to the selection.

## Scope and realized output

- 133 samples, 615,224 float64 values, 4,921,792 bytes. This is the whole
  latest-version library; a larger population does not exist.
- Values per sample = number_of_proj × mesh_size: min 1,204 (H and He, 2
  projectors), median 3,612, max 8,428 (14-projector FR files).
- The two H files (SR 1.2 and FR 1.0) are 80.7% exact zeros, because the
  hydrogen cutoff radius is short. They are kept as natural records. Every
  other sample is at or below 76.6% (O SR 1.2); the lowest is 40.2% (Pb).

## Not emitted

PP_R (mesh), PP_LOCAL, PP_DIJ, PP_PSWFC, PP_RHOATOM and header scalars are not
emitted. PP_LOCAL, PP_PSWFC and PP_RHOATOM are dense, smooth f64 curves on the
same mesh and would be sibling series of a different regime. They are left out
deliberately, so the family stays a single quantity.

## Validation

- `download.sh`: exact size, SHA-256, `gzip -t`, 219 members named
  `<El>_ONCV_PBE[_FR]-1.x.upf`, each a `UPF version="2.0.1"` document with
  PP_NONLOCAL and the CC BY-SA 4.0 statement; the landing-page license text is
  checked too.
- `build.sh` (regex document parser): header element and relativistic flag
  match the file name; NC/PBE only; projector count = `number_of_proj`; tag
  order 1..n; `size` = mesh_size = token count. In the UPF writer's one-digit
  `index` field, projectors 10 and above appear as `index="*"`. That value is
  accepted only for those positions, and the tag number is authoritative. Also
  checked: finite values, beta(0) = 0, a non-empty exact-zero tail, and at
  least 100 distinct values per sample.
- `verify.sh`: an independent line-oriented parser re-derives every sample and
  compares it byte-for-byte. It also re-checks every index field, per-sample
  and aggregate SHA-256, manifest `sample_count`/`total_size_bytes`, the
  floors, and that no sample is constant.

The parsers were self-tested on a synthetic UPF covering multi-line and
single-line attributes, mixed `E`/`e` exponents, `index="*"`, and rejection
of size, license, index and tail violations.

## Build-phase results (2026-12-21)

- `build.sh` / `verify.sh`: 133 samples, 615,224 values, 4,921,792 bytes,
  median 3,612 values, aggregate SHA-256
  `714d962ef3ec264c8b253f09aa9ba2aef13de80f8153a43ecfbddb5ef21a0364`.
- `gate.py`: PASS with no warnings.
- Strict v2 (`strict_v2.py gate`): verdict STRONG, not redundant, no fill or
  interleave warning, sampled mode share 0.674. The nearest family is
  `neurovault_ibc_single_subject_zmap_f64` at fdist 0.597 (clone threshold
  0.15). Best depth-3 ratio is 2.95, with `zl.sparse_num` as the top op, and
  the production gap is -5.2%.
