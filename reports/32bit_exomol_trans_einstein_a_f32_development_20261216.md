# ExoMol .trans Einstein-A float32 development

## Outcome

Accepted `exomol_trans_einstein_a_f32`. It collects the per-transition
Einstein A spontaneous-emission coefficients of ExoMol molecular line lists.

This family is distinct from the two accepted ExoMol recipes.
`exomol_state_energy_levels_f64` keeps rovibronic state energy terms (cm^-1)
from `.states` files. `exomolop_taurex_r15000_molecular_xsec_f64` keeps binned
absorption cross-sections from HDF5 opacity files. This recipe reads the
`.trans` transition files, which no other recipe touches, and keeps their
Einstein-A column: a transition probability rate in s^-1. Novelty kind:
`new_quantity` from a known source.

## Source and rights

- Source: official ExoMol database tree `https://www.exomol.com/db/<mol>/<iso>/<dataset>/`
- Selection: the 77 one-per-molecule datasets of the accepted states recipe,
  restricted to those whose `.def.json` declares one transition file and
  10,000-5,000,000 transitions (46 datasets)
- Downloaded: 45 `.trans.bz2` files, 467,850,926 bytes, plus 46 `.def.json`
  files, 191,590 bytes. Exact sizes and SHA-256 of every file are pinned in
  `sources.tsv`. LaO BDL is not downloaded: its page lists two transition files.
- License: CC BY-SA 4.0. https://www.exomol.com/data/licence/ says: "All data
  in ExoMol is released under the Creative Commons Attribution-ShareAlike 4.0
  International (CC BY-SA 4.0) licence." No exceptions are listed. The derived
  samples stay under CC BY-SA. A DOI or citation note for each dataset is
  carried in `sources.tsv` and in every index row.

## Shape and conversion

Each natural record is one isotopologue line list's single `.trans` file. A
sample is the complete column 3 (A, s^-1, ES10.4 with 5 significant digits) of
that file, in native file order. Each token is parsed to binary64, rounded
once to IEEE-754 binary32 and written little-endian. State IDs and wavenumbers
are not emitted. Nothing is rescaled, sorted or deduplicated.

Whole datasets are excluded by pinned rules; rows are never dropped:

- `trans_count` (5): AlCl YNAT, AlF MoLLIST, CaH XAB, NaO NaOUCMe and OH MYTHOS.
  These are complete bzip2 streams that hold fewer records than their
  `.def.json` declares.
- `lattice` (6): CaCl, DCl HITRAN, KF, 6LiCl, 6LiF and S2 Gomez. These lists
  are printed with fewer significant digits and padded with zeros
  (q1 or q2 = 0.106 to 1.0).
- `zero_value+lattice` (3): CrH, FeH and TiH MoLLIST.
- `trans_file_count` (1): LaO BDL.

## Accepted output

- Datasets selected / downloaded / kept: 46 / 45 / 31
- Primary samples: 31
- Primary values: 29,589,254
- Primary bytes: 118,357,016
- Minimum sample: 14,817 values (CaF MoLLIST)
- Median sample: 559,227 values (ScO LPB)
- Maximum sample: 4,866,540 values (AlO ATP)
- Value range: 7.6086e-35 (CO 4thplus) to 6.1662e+08 (H2 ARLR) s^-1
- Values exactly representable in binary16 / bfloat16: 131,597 (0.445%) /
  32,125 (0.109%)
- Strict v2: STRONG (gap_pct −10.21, best_bf 1.726, nearest
  `tr_train:susy_cos_theta` at fdist 0.128, d_bf 20.3%; no clone, sibling,
  fill or interleave flags)

## Judge checks

- `gate.py`: PASS with no warnings; totals as above.
- `verify.sh`: re-run by the judge, exit 0. It independently re-decodes and
  re-parses every file, re-derives all 46 statuses, requires the stored bytes
  to be bit-identical to its own parse, and checks that every value formats
  back to its token with `%.4e`.
- Bytes: I unpacked all 31 samples with stdlib `array`/`struct`. All values
  are positive and finite. The mode share is at most 0.03% per sample and the
  distinct share is 0.17 to 0.98. About half of the steps are increasing, so
  the order is natural, not sorted. Exponents span 2^-114 to 2^29.
- Source agreement: I compared AlH AloHa, CP MoLLIST, ScO LPB and H2 ARLR
  (645k values) against `struct.pack('<f', float(token))` from the raw bz2
  lines. Mismatches: 0.
- Exclusions: I confirmed the CaH XAB and AlF MoLLIST record shortfalls with
  `bzcat | grep -c` and `bzip2 -t`. In `dataset_classification.tsv`, all kept
  datasets have |q_k| < 0.005.
- Rights: I fetched the ExoMol licence page live. No credentials appear in any
  script.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` found no
  comparable family locally, in the registry or downstream. A grep of
  `datasets/` for `exomol.com` matches only the two ExoMol recipes above,
  neither of which reads `.trans` files. `novelty.py --url` crashes on a
  malformed URL in an unrelated recipe; that is a tool bug, and I replaced it
  with the direct grep.
- Minor, not blocking: `representation_notes` gives the range as "about 1e-30
  to 1e+8", while the realized range is 7.6e-35 to 6.2e8.
