# ExoMol Molecular Line-List Einstein A Coefficients (float32)

Status: built and verified. 31 of the 46 selected datasets are kept:
29,589,254 float32 values, 118,357,016 bytes. Statuses and per-file SHA-256
are pinned in `sources.tsv`.

## What is collected

[ExoMol](https://www.exomol.com/) publishes computed and empirically refined
molecular line lists for hot astrophysical atmospheres. Each isotopologue
dataset has a `.trans` file with one record per rovibronic transition:
`upper_state_ID lower_state_ID A [wavenumber]`. Column 3 is the **Einstein A
coefficient** (spontaneous-emission rate, s^-1). It is printed as ES10.4
(`%10.4e`): five significant digits and a two-digit exponent, e.g.
`3.7737e-19`. Values span roughly 1e-30 to 1e+8 s^-1.

One sample is the complete A column of one molecule's selected dataset, in
native file order. Each token is parsed to the nearest binary64, rounded to
IEEE-754 binary32 and written little-endian. Five significant digits need more
than 16 mantissa bits, and the range needs an 8-bit exponent, so float32 is
the narrowest format that holds every token at its printed precision. The
f16/bf16 guard in `verify.sh` measures this. Nothing is rescaled,
log-transformed, sorted or deduplicated. State IDs and the wavenumber column
are not emitted.

Relation to existing recipes: `exomol_state_energy_levels_f64` collects the
energy column of the **.states** files (cm^-1, F12.6), and
`exomolop_taurex_r15000_molecular_xsec_f64` collects binned cross-sections
from HDF5 opacity files. Neither reads `.trans` files. Einstein A is a
different quantity, from different files, in a different print format and at
a different width.

## Selection

1. `candidates.tsv` holds the 77 datasets chosen by the accepted
   `exomol_state_energy_levels_f64` recipe (copied from its `sources.tsv`).
   That recipe takes, per molecule, the first dataset in `exomol.all`
   (version 20260605) master order whose `.def` declares 1,000-5,000,000
   states. Reusing that selection keeps one dataset per molecule and avoids
   isotopologue near-duplicates.
2. Keep datasets whose `.def.json` declares exactly **one** transition file
   and 10,000-5,000,000 transitions. 46 datasets remain, with 43,950,877
   declared transitions. Molecules with larger or multi-file transition sets
   are left out, which bounds the download to about 468 MB.
3. Resolve each transition file from the dataset's ExoMol HTML page. 45 pages
   list exactly one `.trans.bz2`; AsH3 CYT18's file carries a
   `__00000-07000` range suffix. LaO BDL lists two files (A-X and B-X)
   although its `.def.json` declares one, so it is pinned
   `exclude:trans_file_count` and not downloaded.

`discover.sh` documents this resolution. It makes metadata requests only and
is not part of the download/build/verify contract. `sources.tsv` pins, per
dataset: version, transition count, DOI or citation note, transition-file
URL, exact size and Last-Modified, `.def.json` size and SHA-256, and the
expected status.

## Homogeneity and integrity rules (whole-dataset exclusion)

Every kept sample must be the same regime: one quantity in one unit (s^-1),
on a uniform 5-significant-digit decimal lattice, from a self-consistent
file. Datasets are excluded whole, never trimmed:

- `trans_count`: the decoded non-blank record count differs from the
  `.def.json` `number_of_transitions`.
- `row_format`: a record does not have 3 or 4 fields, or its state IDs are
  not integers.
- `zero_value`: any A equals zero. Old MoLLIST lists (TiH, CrH, FeH) print
  `0.0000E+00`. Zeros are not flushed, dropped or replaced.
- `token_format`: an A token does not match `[1-9].dddd[eE][+-]dd`, e.g.
  `nan`, a negative value, or a different number of decimals. Upper- and
  lower-case `e` are both ES10.4 output and are accepted.
- `f32_range`: a positive A lies below the float32 normal minimum
  (1.1755e-38) or above float32 max.
- `lattice`: on a 5-significant-digit lattice, the share of tokens whose
  four-digit fraction ends in at least k zeros is p_k = 10^-k. With c_k such
  tokens out of n, the implied coarse-token share is
  q_k = (c_k/n - p_k)/(1 - p_k). A dataset is excluded if, for any
  k = 1, 2, 3, q_k > 0.02 + 5 sqrt(p_k(1-p_k)/n)/(1-p_k). This is the rule of
  the states recipe, applied to the four-digit fraction. It catches lists
  computed or rounded to 2-4 significant digits and padded with zeros. First
  probes show trailing-zero shares of ~1.00 for LiF/LiCl MoLLIST, S2 Gomez
  and HCl HITRAN, and 0.39 for KF MoLLIST, against ~0.10 for genuine
  5-digit lists.

### Realized classification (pinned)

| status | datasets |
|---|---|
| keep (31) | AlH AloHa, AlO ATP, AsH3 CYT18, BeH Darby-Lewis, BT AX, CaF MoLLIST, CH MoLLIST, CH+ PYT, CO 4thplus, CP MoLLIST, CS JnK, H2 ARLR, KCl Barton, KH Khan, LiH CLT, MgH XAB, NaCl Barton, NaH Rivlin, NH 2kNigHt, NiH BYOT, NO XABC, NO+ NOPE, NS SNaSH, PH LaTY, PN PaiN, PO POPS, ScH LYT, ScO LPB, SH GYT, SiH SiGHTLY, SiS UCTY |
| exclude:trans_count (5) | AlCl YNAT (4,128,813 records vs 4,722,048 declared), AlF MoLLIST (20,245 vs 40,490), CaH XAB (217,685 vs 293,151), NaO NaOUCMe (4,255,242 vs 4,726,283), OH MYTHOS (1,680,422 vs 1,685,102). The record counts were checked against `bzcat \| wc -l` and `bzip2 -t`: the files are complete bzip2 streams that hold fewer records than their `.def.json` declares. |
| exclude:lattice (6) | CaCl MoLLIST-CaCl (q2 = 0.106), DCl HITRAN-HCl (q1 = 0.99), KF MoLLIST (q1 = 0.33), 6LiCl and 6LiF MoLLIST (q1 = q2 = 1.0), S2 Gomez (q1 = 1.0) |
| exclude:zero_value+lattice (3) | CrH, FeH and TiH MoLLIST (2, 4,896 and 23,727 exact zeros) |
| exclude:trans_file_count (1) | LaO BDL (not downloaded) |

The kept samples range from 14,817 values (CaF MoLLIST) to 4,866,540 (AlO
ATP). Excluded files are still downloaded, so that `build.sh` and `verify.sh`
can re-derive every exclusion from local data. Downloading all 45 files costs
about 468 MB, against 118 MB of output.

`build.sh` writes the statistics of every dataset to
`filtered/<id>/dataset_classification.tsv`. It fails if a realized status
differs from the pinned `expected_status`; the value `pending` is used only
before the first build.

## Verification

`verify.sh` runs `scripts/verify_trans.py`, which does not import the build
helper. It:

- re-decodes every file with `bz2.open` and parses each token with an
  integer mantissa/exponent parser;
- re-derives every status;
- requires each stored float32 to equal the float32 rounding of the
  correctly rounded binary64 token value, and to format back to its token
  with `%.4e`;
- checks per-sample counts against `.def.json`, positivity, non-constancy,
  and index fields, including min/max computed from the stored float32;
- checks the manifest totals and the floors;
- runs the f16/bf16 recoverability guard: the share of values exactly
  representable in binary16 or bfloat16 must be at most 5% overall and 50% in
  any one dataset. A first probe on AlH AloHa gives 0.7% and 0.3%.

## License and attribution

All ExoMol data is released under CC BY-SA 4.0
(<https://www.exomol.com/data/licence/>): "All data in ExoMol is released
under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA
4.0) licence." The samples are derived material and stay under CC BY-SA 4.0.
Cite Tennyson et al. 2024 (the ExoMol database release) and each kept
dataset's line-list paper. Its DOI comes from the `.def.json`. Where that DOI
is missing (CO 4thplus, NO+ NOPE) or truncated (HCl HITRAN-HCl), the
citation note from the ExoMol dataset page is used. Both are carried in
`sources.tsv` and in every sample-index row.

## Running

```
bash staging/exomol_trans_einstein_a_f32/download.sh   # ~468 MB, resumable
bash staging/exomol_trans_einstein_a_f32/build.sh
bash staging/exomol_trans_einstein_a_f32/verify.sh
```

All three support `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/exomol_trans_einstein_a_f32/`.
