# MetaboLights MTBLS13213 infant-urine 1H NMR processed 1-D spectrum int32 development

## Outcome

Accepted `metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32`. The data are the Bruker TopSpin processed 1-D real spectra (`pdata/1/1r`) of all 1,620 infant urine samples in MetaboLights study MTBLS13213 (ELICIT trial, Tanzania).

This is the first processed 1-D frequency-domain NMR spectrum family in the corpus, local or downstream. The existing NMR families are time-domain FIDs (`nmrxiv_p62_bruker_800mhz_fid_i32`, `nmrxiv_p90_bruker_1h_fid_f64`, downstream `bruker800_*_fid_i32`) and 2-D processed `2rr` spectra (`nmrxiv_p156_bruker_2d_processed_2rr_i32`, downstream `hsqc_edited_phase_2rr_i32` and `cosy_magnitude_2rr_i32`). The modality (TopSpin int32 processed spectra) is known, so the novelty is labeled new content in the same modality.

## Source and rights

- Source: EMBL-EBI MetaboLights public study MTBLS13213, `FILES/RAW_FILES/Seasonality_upload/<id>.zip`, one Bruker experiment folder per urine sample (1,620 archives, 1,245,841,576 bytes).
- Sample list: the `Free Induction Decay Data File` column of `a_MTBLS13213_NMR___metabolite_profiling.txt` (1,620 rows, all `noesygppr1d`). The directory listing has 1,622 entries; the extra two are not used.
- Pinning: `members.tsv` (SHA-256 `fac55c5a317858c2680df1565e11cdd155f8df405fa6dfc8abb769567654f8ab`) records, per archive, its size and ETag, two byte ranges, and the central-directory CRC32 and sizes of `1r`, `procs` and `acqus`.
- License: CC0 1.0. `i_Investigation.txt` contains `Comment[License]<TAB>CC0 1.0 Universal` (Study Public Release Date 2025-10-30), and `download.sh` re-checks that exact line on every run.
- Privacy: de-identified infant urine spectra from a published, publicly released trial. Only the numeric `1r` and the numeric ZIP id are kept; no sample metadata is copied.

## Shape and conversion

Each natural record is one urine sample's processed `1r`: 65,536 int32 values in descending chemical-shift order, spanning about 14.71 to −5.13 ppm (SW_p 13,888.9 Hz at 700.13 MHz).

Per sample, `download.sh` range-fetches:
- the local records from `1r` through `procs` (~194 KB);
- the `acqus` record (~2.4 KB).

The member is inflated as raw DEFLATE and its CRC32 and size are checked. Its values are written unchanged as little-endian int32. `NC_proc` (10 to 16; histogram 137/811/383/167/97/24/1) is stored in the index only, following the P156 `2rr` precedent. `1i`, `fid` and the parameter files are not emitted.

Selection rule, applied in download, build and verify:
- procs: `SI=65536`, `DTYPP=0`, `BYTORDP=0`;
- acqus: `PULPROG=<noesygppr1d>`, `SOLVENT=<urine>`, `700.0 ≤ SFO1 ≤ 700.3`.

All 1,620 samples pass and `excluded.tsv` is empty.

## Accepted output

- Primary series: `urine_noesy_1r_i32` (one series)
- Primary samples: 1,620, each 65,536 values / 262,144 bytes
- Primary values: 106,168,320
- Primary bytes: 424,673,280
- Download: 318,379,969 bytes of byte ranges, out of 1.25 GB of archives
- Global range: −580,890,146 to 601,815,327
- Distinct values per spectrum: 17,894 to 61,977
- Median fraction of values with |x| ≥ 2^16: 0.392
- max|x| bit length: 28 bits (109 samples), 29 (1,452), 30 (59)
- Aggregate SHA-256 of the samples concatenated in numeric-id order: `8f09d4c8af12120027bc10a0abad94a0fb33a6ad6e4a133b2eca435628342f96`
- Strict v2: OK.
  - Own best_bf 1.669 (top op `zl.delta_int`); gap −0.77%.
  - Nearest by features: tr_ood `hsqc_edited_phase_2rr_i32` (fdist 0.120, d_bf 0.137, c_top3 0.20).
  - Redundant, sibling-clone, fill and interleave lists are all empty.

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings. I re-ran `verify.sh` and it passed: an independent parser re-derives all 1,620 samples byte-for-byte from the ranges and re-checks the index fields and manifest totals. `build.sh` and its Python have no network calls.
- **Spot decode:** I inflated sample 24250 from its range file with my own script; the result is identical to the emitted sample.
- **Bytes:** I read eight samples with `struct`:
  - the residual-water dip sits at index ~32770 (about 4.8 ppm) in every one;
  - metabolite peaks appear off-centre;
  - about 28% of values are negative;
  - baseline-edge sd is 2.5e3 to 4.4e4 and max|x| uses 29 bits.

  Population statistics come from the index.
- **Duplicates:** all 1,620 SHA-256s are unique. Consecutive-pair baseline-noise correlation has median 0.00 and max 0.083. An all-pairs 128-bit noise-sign signature check gives a minimum Hamming distance of 36/128, which is chance level, so there are no reprocessed duplicates. Assay sample names are 1,620 distinct numeric IDs with no QC or pool entries.
- **Homogeneity:** I parsed procs and acqus for all 1,620 samples.
  - Single values for: instrument, probe, pulse program, solvent, TD, NS, DS, RG, DECIM, SI, SW_p, LB, WDW, PHC1, FT_mod, DTYPP, BYTORDP.
  - Per-sample variation only in PHC0, OFFSET referencing, the SFO1 sub-ppm drift and NC_proc.
- **Rights:** I read the CC0 line in the downloaded `i_Investigation.txt`; its SHA matches the authoring copy. The live WS study JSON shows the study as PUBLIC, released 2025-10. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` matched only this candidate.
  - `--url` crashes on an unrelated bracketed URL in another recipe (a tooling bug). A manual grep of `datasets/`, `attempts/` and `pipeline/` for MTBLS13213 found nothing else.
  - `--type nmr_1d_processed_spectrum` and `--instrument` return 0. `--archive ebi_metabolights` returns only mass-spectrometry recipes.
  - The 32-bit downstream listing has no 1-D `1r` family.
- **Nit, not blocking:** the manifest says "baseline-corrected" but `BC_mod=0`. The varying ABSF1/ABSF2 values suggest TopSpin's `abs` may have been run, so this could not be confirmed either way.
