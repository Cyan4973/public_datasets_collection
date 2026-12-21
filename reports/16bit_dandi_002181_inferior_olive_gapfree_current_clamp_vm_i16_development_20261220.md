# DANDI:002181 inferior-olive gap-free current-clamp Vm, int16: development report

## Outcome

Accepted `dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16` on the first judge pass, with no repair cycles.

Each sample is one complete gap-free Axon ABF2 recording: one whole-cell current-clamp session of one mouse inferior-olive neuron in an acute slice. The membrane-potential channel (ADC0, `Vm_1_prim` or `Vm_2_prim`, mV) is de-interleaved and its native int16 Digidata codes are written verbatim.

Comparison with existing families:
- The only other current-clamp membrane-potential family is `dandi_000020_patchseq_current_clamp_f32`: Allen MIES sweeps, float32, 50 kHz.
- The only other 16-bit intracellular family is `dataverse_yiqibu_voltage_clamp_current_i16`, which holds voltage-clamp membrane current.

This recipe adds continuous current-clamp Vm at the native 16-bit ADC code. That is new content in a known modality (intracellular ephys), not a new modality. Strict v2 measured STRONG.

## Source and rights

- **Source:** DANDI Archive dandiset 002181, "in vitro patch-clamp electrophysiology recordings of Inferior Olive neurons" (Nora Vrieler).
  - Status: draft version only, created 2026-12-18.
  - Contents: 2,319 assets totalling 187.7 GB, of which 331 are gap-free `.abf` files (13.27 GB).
- **License:** CC-BY-4.0.
  - The version record says `"license": ["spdx:CC-BY-4.0"]` and `"access": [{"status": "dandi:OpenAccess"}]`; I re-checked it live.
  - All 49 pinned asset records say `dandi:OpenAccess`.
- **Access:** anonymous downloads of the content-addressed blobs at `dandiarchive.s3.amazonaws.com/blobs/...`, each pinned by `dandi:sha2-256` and size in `selection.tsv`.
- **Download volume:** 1,120,142,848 bytes of ABF (two channels interleaved), plus about 150 KB of API JSON.
- **Draft caveat:** the dandiset is unpublished. If the depositor removes or replaces assets, the asset-record check in `download.sh` fails loudly. The bytes themselves cannot drift.

## Shape and conversion

- **Decode:** pure-stdlib ABF2 header parse.
  - The 18-entry section table starts at byte 76; the recipe reads the Protocol, ADC (128-byte entries) and Strings (SSCH) sections.
  - It then reads `Data.llNumEntries` int16 values from `uBlockIndex*512`. The data section ends exactly at EOF in all 49 files.
  - It takes `data[0::2]`, which is ADC0 = Vm, and writes it unchanged as little-endian int16.
- **ADC1 is not emitted.** It is `Im_k_sec`, the amplifier's current monitor of the injected command, i.e. a stimulus copy.
- **Pinned configuration**, enforced in download, build and verify:
  - ABF 2.6, nDataFormat 0, nOperationMode 3, 50 us interval, two ADCs;
  - protocol `dumperModeRecording_ch{1,2}_currentClamp.pro`;
  - fADCRange 10, lADCResolution 32768, fInstrumentScaleFactor 0.01 V/mV;
  - signal, programmable and telegraph gains all 1, offsets 0, telegraph filter 10 kHz;
  - result: 0.0305176 mV per code in every file.
- **Selection** (`discover.sh`, about 55 MB of probes): of 331 gap-free files, the following were left out.

| reason | files out |
|---|---:|
| dual-cell, four ADCs | 24 |
| three ADCs, mode 5 | 10 |
| listed as `nonrecordingblocks` in the experimenter's reading notes | 13 |
| rail codes in a probe window | 6 |
| Vm outside -85..-25 mV in 2 or more of 5 probe windows | 54 |
| shorter than 1 M values | 6 |
| longer than 30 M values (removes subject 20201228) | 9 |
| another passing file of the same subject was chosen | 160 |

  - From each of the remaining 49 subjects, the passing file closest to 5 M values was kept.
  - `excluded.tsv` records each excluded file and its reason.
- **Full-trace rules** in both build and verify:
  - at least 1 M values;
  - not constant;
  - at most 0.1% codes with |code| >= 32700;
  - at least 50 distinct codes;
  - no single code over 50% of the trace;
  - median within -85..-25 mV;
  - no duplicate traces.
- **Kept untrimmed, as disclosed in the README:** break-in transients and late deterioration.

## Accepted output

| series | samples | values | bytes | subjects |
|---|---:|---:|---:|---|
| current_clamp_vm_i16 | 49 | 279,966,720 | 559,933,440 | 49 mice, 2019-05-13 .. 2022-12-29 (16 on amplifier channel 1, 33 on channel 2) |

Per-sample statistics:
- Size: 1,642,496 to 16,686,080 values; the median is 5,079,040 values, about 4.2 min at 20 kHz.
- Code range: -4,503..+5,786. Rail count is 0 in every file.
- Distinct codes: 114 (sub-20191119, with blocker) to 7,690.
- H0: 5.49 to 10.30 bits.
- Delta entropy: 2.15 to 3.24 bits.
- Zero-delta share: 21% to 39%.

Share of values by membrane potential:
- 95.4% lie in -85..-25 mV.
- 2.2% lie above -10 mV. These are pre-break-in stretches at the start of some recordings: 2 Hz square current-pulse responses through the seal, up to about +160 mV, lasting 15-27 s. The worst sample is sub-20220116, at 14.2%.

Strict v2 (STRONG):
- best_bf 6.00 (`zl.range_pack`), gap_pct -0.22.
- Nearest family: `pangaea_simba_ice_mass_balance_thermistor_temp_i16` (fdist 0.528, d_bf 0.096, c_top3 0.117; not a clone).
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `python3 tools/autocollect/gate.py staging/<id>` myself. It passed with no warnings.
- **verify.sh:** I ran `bash staging/<id>/verify.sh` myself. It exited 0 and printed 49/49 `ok` lines.
  - Its summary line reads: samples=49, subjects=49, values=279966720, bytes=559933440, median_values=5079040.
  - It re-hashes the downloads, decodes headers on its own, byte-compares every sample, recomputes min/max and checks the manifest totals.
- **build.sh is local-only:** build.sh, verify.sh, io2181.py, abf2.py and verify_samples.py contain no curl or http calls. They read only `.data/downloads/<id>/`.
- **Independent header parse of all 49 ABFs** with my own struct code: identical configuration in every file (see above).
  - `nADCSamplingSeq` and `nADCPtoLChannelMap` put ADC0 first.
  - The Scope section is present; there are no Tag or SynchArray sections.
- **Independent decode:** my own `data[0::2]` equals the emitted sample byte for byte for 5 spread files: sub-20190513, sub-20191124, sub-20210426, sub-20220322 and sub-20221229.
  - Even entries are noisy Vm codes around -1300..-2000.
  - Odd entries are near-constant current-monitor codes.
  - So the interleave order is correct.
- **Signal character:** inspected waveforms show inferior-olive action potentials (rise to +31..+57 mV with the slow shoulder) and subthreshold humps, so this is genuine current-clamp Vm. The early high-voltage stretches show a 2 Hz pulse pattern typical of current pulses applied before break-in. They come from the same channel, unit and lattice and are a small share of the data, so I accept them as part of the natural record.
- **Duplicates:** a delta-window hash scan (68,370 windows, 256 steps each) found 0 windows shared across samples, and the whole-trace sha256 values are unique.
- **Rights:** live DANDI version record (CC-BY-4.0, OpenAccess) plus the 49 cached asset records (OpenAccess, pinned blob in contentUrl). No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashes on a malformed URL already in the corpus, so I grepped manifests, the registry and the ledger for `002181`: no prior entries.
  - Term search finds the 32-bit Allen current-clamp family and the 16-bit YIQIBU voltage-clamp family, plus their downstream mirrors.
  - `--type/--instrument/--archive` returns only the 32-bit recipe.
  - I labelled the novelty `new_content_same_modality` rather than the card's `new_quantity`.
- **Documentation nit (non-blocking):** the builder's summary claims the realized maximum is 12.4 M values. It is 16,686,080 (sub-20191124), which is the figure the README and manifest-derived range state.
