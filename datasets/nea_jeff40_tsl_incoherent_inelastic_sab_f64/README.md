# JEFF-4.0 thermal scattering law: incoherent-inelastic S(alpha,beta), float64

This recipe collects the dimensionless thermal-neutron **incoherent-inelastic
scattering law S(alpha,beta)** (ENDF-6 MF7/MT4) from the JEFF-4.0 thermal
scattering law (TSL) sub-library of the OECD NEA Data Bank. One sample is one
element-in-material evaluation file (for example `tsl_H_H2O.jeff`,
`tsl_C_Graphite.jeff`, `tsl_Fe_Fe-alpha.jeff`). It holds the S table at that
file's **first tabulated temperature**, stored beta-major with alpha ascending
inside each beta, as little-endian IEEE-754 binary64.

## Source

- Record: <https://data.oecd-nea.org/records/scmva-nqh68>,
  DOI 10.82555/scmva-nqh68, "JEFF-4.0 Evaluated Data: thermal scattering law
  data", published 2025-06-18 by the JEFF project / OECD NEA.
- File: `JEFF40-Evaluations-TSL.zip`, 1,517,384,729 bytes, published md5
  `13d22cd59f83368885ab2d86300b470a`. It has 1029 entries: 898 `.jeff` ENDF-6
  files and 131 directories, 5.49 GB uncompressed.
- The record description reads: 84 materials (24 elemental, 60 compounds). The
  files come from the JEFF project (36 elements), ENDF/B-VIII.1 (31) and the
  NJOY+NCrystal library v1.3 (65), all in one release. No other library
  version is used. The JEFF-3.3 TSL record (`3nm84-46r21`) is neither combined
  nor used as a fallback.

### Archive layout and what is used

The zip listing was resolved during authoring from the portal's zip previewer
(`https://data.oecd-nea.org/records/scmva-nqh68/preview/JEFF40-Evaluations-TSL.zip`).
The InvenioRDM `container` API is not enabled, and the content endpoint ignores
Range requests.

- **128 top-level `tsl_<element>_<material>.jeff` files**, one evaluation per
  bound element in one material, each with all of its temperatures. These are
  the ones used. Their sorted names are pinned in
  `scripts/expected_top_level_members.txt` (sha256 `147b76ae…ac269`).
  `download.sh` and `build.sh` fail if the zip's top-level set differs.
- Subdirectories `tsl_PuO2/`, `tsl_ThO2/`, `tsl_UO2/` and `tsl_Zy4/` are
  excluded. They hold per-temperature directories (284 K … 1700 K), with one
  file per isotope per temperature (e.g. `tsl_UO2/1000K/tsl_U238_UO2_1000K.jeff`,
  `tsl_Zy4/284K/tsl_Sn112_Zy4_284K.jeff`), plus `tsl_Zy4/Burnup/…` variants.
  Using them would count one material many times, per temperature and per
  isotope (Sn112…Sn124 share one Zircaloy phonon spectrum).

## Selection and exclusions (build.py, re-derived by verify.py)

Members are processed in sorted name order. These rules are applied in order:

1. No MF7/MT4 section: excluded.
2. `LLN != 0`: excluded. The table stores ln S, not S. LLN is the L1 field of
   the B(n) LIST record.
3. `LASYM != 0`: excluded. These tables use the asymmetric S(alpha,beta) form
   over negative and positive beta, which is a different quantity from the
   symmetric form. LASYM is the N1 field of the MT4 HEAD record.
4. The S table is byte-identical to one already kept: excluded as a
   duplicate. JEFF-3.3 had Al-in-Al2O3 and O-in-Al2O3 sharing one table, and
   JEFF-4.0 repeats it (the only duplicate found).

Probing JEFF-3.3 (same format, same evaluators) showed that ortho/para H and
ortho/para D are LLN=1 and LASYM=1, so the four JEFF-4.0 ortho/para files are
expected to be excluded. Every exclusion and its reason is written to
`filtered/<id>/ingest_stats.json`.

## Conversion

`scripts/endf_tsl.py` is a pure standard-library ENDF-6 reader. For MF7/MT4 it
reads:

```
HEAD  ZA, AWR, 0, LAT, LASYM, 0
LIST  0, 0, LLN, 0, NI, NS / B(1..NI)           (skipped)
TAB2  beta interpolation, NB                     (skipped)
NB x  TAB1  T0, beta, LT, 0, NR, NP / interp / (alpha_i, S_i) x NP   -> keep S_i
      LT x LIST  T_k, beta, ... NP / S at other temperatures         (skipped)
```

Each 11-character field is parsed exactly. The ENDF exponent form without an
`E` (`1.904543+0`, `1.12329-11`, `1.04310-300`, `-1.2+3`), a space inside the
exponent (`1.26000+ 2`, seen in JEFF files), plain decimals (`2.01963312`),
Fortran `D`, and blank fields (ENDF: blank = 0, counted) are all handled. The
normalized decimal text is converted once with Python `float()` to binary64. No
float32 step, interpolation, rescaling or exponentiation is applied.

The values are kept exactly as tabulated. Exact zeros are kept as data, and so
are any negative values (none were seen in the probes). min and max in the
index are computed from the stored float64 values.

The "first tabulated temperature" is T0 as written in the file. It is not
always the lowest or the room temperature. Each sample's T0 is recorded in the
index (probed values include 20 K, 77 K, 283.6 K, 293.6 K and 296 K). Taking
only T0 makes a coherent, bounded subset. The other temperatures come from the
same model on the same grid, so they would add near-duplicate tables.

## Validation

- `download.sh` checks:
  - the record JSON: title, publication date, rights == `[cc-by-4.0]`, the
    single file key, size and md5
  - the zip's size and md5
  - the zip entry counts (1029 / 898 .jeff) and the pinned top-level list
  - a decode of one small member (`tsl_H_CH4-solid.jeff`) through the reader
  - it also logs the zip sha256 so it can be pinned.
- `build.sh` runs `scripts/selftest.py` first. The self-test checks both
  readers on synthetic ENDF files covering:
  - all the float forms above
  - signed zero
  - NR>1 interpolation tables and partial last lines
  - LT>0 extra-temperature records
  - a free-form tape-ID line
  - LLN/LASYM detection, a missing MT4 section, and truncation.
- `verify.sh` independently re-derives every sample from the zip. It uses a
  separate forward token reader and a regex float parser, sharing no code
  with the build. It then re-applies the selection policy and checks:
  - sample bytes, the index fields (counts, min/max, zero count, MAT, T0, NB,
    sha256) and the exclusion list
  - the floors, the 1 GB cap and the manifest `sample_count` and
    `total_size_bytes`
  - and rejects non-finite, constant or degenerate tables (fewer than 1000
    values or fewer than 100 distinct).

## Authoring probes (not used by the recipe)

- The parser was run on the 20 files of the JEFF-3.3 TSL archive and on the
  NJOY+NCrystal v1.3 Si file (`tsl-Si_sg227_Silicon-iel99.endf`, LEAPR
  `ilog=0`, `smin=1e-300`). Results:
  - tables from 7,992 to 298,662 values
  - alpha and beta strictly ascending everywhere
  - no blank fields
  - zero fraction from 0 to 74% per file (the low-temperature 20 K mesitylene
    and toluene tables are mostly zeros; NCrystal Si has 12%)
  - binary32-exact fraction from 0 to 74%, driven by the zeros
  - non-zero values down to 1.04e-300.
- Early Strict v2 check (`tools/autocollect/zlsim.py gate`) on those 16
  LLN=0/LASYM=0 tables:
  - verdict **OK** (not redundant)
  - nearest family `geoschem_gc1470_fullchem_restart_species_f64` at fdist
    0.253 (d_bf 0.22, c_top3 0.23)
  - production gap -8.4%, mode share 0.74.
- Size estimate for JEFF-4.0: the 128 top-level files total 4.52 GB of text,
  with roughly 8-20 temperatures each. The first-temperature S values should be
  about 20-40 M values, i.e. about 150-300 MB of float64. That is far below the
  1 GB cap.

## Realized build (2026-12-23)

- Zip sha256 `a42660bfc0b56966ee17b4ee605744410d0fa740c88f3e6906c0aa91cb951b5a`
  (md5 matched the record), now pinned in the manifest.
- 128 top-level members considered, **123 samples kept**, 26,167,363 float64
  values, **209,338,904 bytes**. Tables hold 5,600 to 555,770 values (median
  297,570).
- 5 exclusions:
  - `tsl_H_ortho-H`, `tsl_H_para-H`, `tsl_D_ortho-D` and `tsl_D_para-D`:
    LLN=1 (they are also LASYM=1)
  - `tsl_O_Al2O3`: byte-identical table to `tsl_Al_Al2O3`
  - no file lacked MT4, and no file was LASYM=1 with LLN=0.
- First temperatures used: 20 K (77 files, mostly the NJOY+NCrystal
  evaluations), 293.6 K (22), 77 K (7), 296 K (6), 773 K (3), 283.6 K (2),
  273.15 K (2), and 293, 1200, 100 and 22 K (1 each).
- Exact zeros make up 15.7% of all values. There are no negatives and no
  blank fields. The max is 1.32e12 (`tsl_Be_FLiBe`), and the lowest
  distinct/value ratio is 0.26 (`tsl_H_Mesitylene`, 20 K, 74% zeros).
- About 77 of the samples share the NCrystal 20 K grid shape (546-547 betas x
  545-546 alphas). They are different materials with different phonon spectra,
  not copies. The duplicate check found only one byte-identical pair.
- Strict v2 (`zlsim.py gate`) on the full output gave verdict **STRONG**:
  - nearest family at fdist 0.684 (ERCOT wind quantile forecasts)
  - no redundant series, no sibling clones, no fill or interleave warnings
  - mode share 0.28.

## Rights and attribution

The record's `metadata.rights` is exactly `cc-by-4.0` (Creative Commons
Attribution 4.0 International), and the zip is the record's only file. Cite:

> Joint Evaluated Fission and Fusion Project (2025). *JEFF-4.0 Evaluated Data:
> thermal scattering law data*. OECD Nuclear Energy Agency.
> https://doi.org/10.82555/scmva-nqh68

Some evaluations in the sub-library come from ENDF/B-VIII.1 (CSEWG) and from
the NJOY+NCrystal library (HighNESS project, European Spallation Source). They
are redistributed by the NEA under the record's license.
