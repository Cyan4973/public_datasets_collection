# BioImage Archive S-BIAD1636 HydraHarp TCSPC photon microtime uint16 development

## Outcome

Accepted `bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16`: raw per-photon TCSPC microtimes from the FRET-FLIM data of BioImage Archive study S-BIAD1636 ("Root stem cell homeostasis in Arabidopsis involves cell-type-specific transcription factor complexes", Strotmann, García-Gómez, Stahl).

This is the first family in the corpus to store per-photon fluorescence-lifetime timing:

- The accepted `bia_sbiad2418_falcon_flim_lifetime_u16` holds vendor-computed per-pixel lifetime rasters from a different study and instrument (Leica FALCON).
- The existing `photon_event_times` families are absolute monotone time tags (X-ray, QKD and Bell-test u64/f64), not microtimes measured modulo a laser period.

## Source and rights

- Source: EMBL-EBI BioStudies FIRE, `https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/636/S-BIAD1636/`
- Study JSON: 21,891 bytes. Semantically validated each run for accession, DOI 10.6019/S-BIAD1636, the license and the instrument text.
- File list: `Study_component_1_file_list_final_2.json`, 1,208,485 bytes, 876 `_y.ptu` entries. The selection is re-derived from it and diffed on every run.
- PTU payload: 48 whole files, 1,308,423,184 bytes. Per-file size and SHA-256 are pinned in `scripts/selection.tsv`; a mismatch is fatal.
- License: CC BY 4.0. It is a study-level section attribute (`License = "CC BY 4.0"`, URL `https://creativecommons.org/licenses/by/4.0/legalcode`) and covers all files of the deposit.
- Material: transiently transformed *N. benthamiana* leaf nuclei. No personal data.

## Shape and conversion

The instrument is a Zeiss LSM780 with the PicoQuant upgrade: HydraHarp 400 in T3 mode, Tau-SPAD detectors, a 485 nm pulsed diode at 32 MHz and a 534/30 filter.

**Natural record and sample.** Each natural record is one SymPhoTime 64 PTU acquisition: a 256x256 scan of 40 frames over 36 s. A sample is the 15-bit `dtime` field, `(r>>10)&0x7FFF`, of every non-special T3 record (`r>>31 == 0`) on routing channel 0 (`(r>>25)&0x3F == 0`). Values are zero-extended to little-endian uint16 in arrival order.

**Not emitted:**
- overflow and line/frame marker records
- macrotimes
- routing channels 1-3

**Channel rule.** Channel 0 is a fixed hardware input: module 2, cable offset 320 ps, re-checked per file. In every probed file it is the largest channel and has an mVenus-like decay of about 3 ns. Channel 1 is a lower-count sibling with the same decay. The donor-detector label is inferred from decay and photon share; PTU headers carry no detector names.

**Selection.** Per `.sptw` session, the 2 smallest `_y.ptu` files of at least 10 MB, giving 24 sessions × 2 = 48 files of 19.0-35.0 MB. Files are never truncated. The `_r.ptu` acceptor files, which have unsynchronised uniform microtimes, are excluded.

## Accepted output

- Primary series: `hydraharp_t3_ch0_donor_photon_microtime_u16` (uint16 LE, native_numeric)
- Samples: 48
- Primary values: 127,382,984
- Primary bytes: 254,765,968
- Values per sample: minimum 1,778,051, median 2,602,193 (gate), maximum 3,761,961
- Global code range: 0-31,277 (laser period 31,250 ps)
- Distinct codes per sample: 25,188-28,204
- Order-0 entropy: 13.00-13.20 bits per sample
- Lag-1 autocorrelation: 0.002-0.039
- Decay peak: 1,750-2,450 ps (50 ps bins); peak/background (1 ns bins vs. the median 20-30 ns bin) 354-742; 97.9-98.7% of photons below 15 ns
- Strict v2: verdict OK. best_bf 1.2085 (`zl.range_pack`), gap_pct -0.02. Nearest family `tr_train:susy_met_mag` at fdist 0.2234, d_bf 0.074, c_top3 0.0741 (not a clone). No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0. Its independent decoder byte-matched all 48 samples, and the stored min/max and manifest totals were consistent.
- **Hashes and selection:**
  - I recomputed SHA-256 for all 48 local PTUs: 0 mismatches against `selection.tsv` and the download-log sums.
  - `discover_selection.py` re-derives `selection.tsv` byte-identically.
  - The download ran before the SHA pins were added (log shows `pinned=no`), but the pins are consistent.
- **Headers:** I parsed all 48 PTU headers with my own walker. They are identical in sync offset (77500), sync divider (8), binning (1), resolution (1e-12), input offsets (320/1270/160/910), CFD levels, SymPhoTime 2.1, 36 s acquisition time and 256x256 size. Sync rate is 32,000,040 or 32,000,080 Hz.
- **Divider and lattice:** the divider of 8 does not widen the dtime range (maximum about 31,277), so all samples share one period and one 1 ps lattice.
- **Completeness:** I counted markers in all 48 files: 10,240 line-start, 10,240 line-stop and 40 frame markers each. Every file is a complete acquisition, not an aborted scan.
- **Channels:** I decoded the raw channels of 4 files. Channel 0 is always the largest, with a decay of about 2.8-3.1 ns.
- **Width honesty:** parity is 0.50 and low-nibble entropy is 4.000 bits, so there are no widened or quantized codes. All 48 sample SHA-256s are unique.
- **Rights:** I read the CC BY 4.0 attribute in the local study JSON. Network access appears only in `download.sh`, and there are no credentials.
- **Novelty:** `novelty.py --terms`, `--vocabulary` and the `--type/--instrument/--archive` queries find no comparable family. `novelty.py --url` crashes in `urlparse` ("Invalid IPv6 URL") on an existing recipe URL. That is a tool bug, so I grepped manually for `S-BIAD1636` and `S-BIAD/636`; the only hit is this candidate.
- **Doc nits (non-blocking, worth correcting in a later touch):**
  - The manifest `semantic_meaning` says "Observed codes 1-31259" and the README says "codes 1–31274"; the realized range is 0–31,277.
  - The README peak/background claim of 440–740 is actually 354–742.
  - The index records the exact per-sample min/max.
- **Caveat:** the stream is near-i.i.d. draws from a decay-plus-background histogram and compresses only about 1.2x. It is genuine instrument material, and Strict v2 classifies it as novel.
