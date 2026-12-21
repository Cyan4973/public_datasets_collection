# DANDI:002181 inferior-olive gap-free current-clamp Vm (native int16)

Raw signed 16-bit Digidata ADC codes of the membrane-potential channel from
whole-cell current-clamp recordings of mouse inferior-olive neurons in acute
brain slices (Smith lab ABF recordings in Nora Vrieler's dandiset). Each sample
is one complete gap-free Axon ABF2 file: a continuous 20 kHz recording of one
neuron, de-interleaved to the primary Vm channel and copied verbatim.

- Source: <https://dandiarchive.org/dandiset/002181> (draft, created 2026-12-18)
- License: CC-BY-4.0, `dandi:OpenAccess` (API version record and every asset record)
- Output: 49 samples (one per subject/mouse, 2019-2022), 279,966,720 int16
  values, 559,933,440 bytes; median 5.09 M values (about 4.2 minutes) per
  sample, range 1.64 M to 16.7 M values
- Download: 1,120,142,848 bytes of `.abf` (two channels interleaved, so about
  2x the primary output) plus about 150 KB of API JSON

## Material

| property | value |
| --- | --- |
| amplifier / digitiser | MultiClamp (telegraph instrument 24) into a Digidata, Clampex 10, ABF 2.6 |
| acquisition | gap-free (nOperationMode 3), 50 us interval (20 kHz), int16 |
| channels in file | ADC0 `Vm_k_prim` (mV, scale 0.01 V/mV), ADC1 `Im_k_sec` (pA, 0.0005 V/pA) |
| emitted | ADC0 only: `data[2k]` |
| lattice | 10 V / 32768 / 0.01 = 0.0305176 mV per code, offset 0, in every file |
| filter | telegraphed lowpass 10 kHz in every file |
| protocol | `dumperModeRecording_ch1_currentClamp.pro` (16 files) or `..._ch2_...` (33 files) |

Typical codes are about -1300 to -2000 (-40 to -60 mV). Inferior-olive neurons
show subthreshold oscillations, spikes and slow drift. Some traces include the
break-in transient at the start or deterioration of the cell at the end. These
are part of the natural record and are not trimmed. The second ADC is the
amplifier's current monitor, a copy of the injected command, so it is not
emitted.

## Selection (discover.sh, run 2026-12-20)

`discover.sh` used small probes only (about 55 MB): the asset listing, 16 KiB
headers of all 331 gap-free files, the 47 `*_rawdata_readingnotes.json` files,
and five 32 KiB data windows (at 5/25/50/75/95 % of the data section) of every
header-passing file. `scripts/discover.py select` then wrote `selection.tsv`
and `excluded.tsv`:

| step | files out | reason |
| --- | ---: | --- |
| header | 24 | dual-cell four-ADC files |
| header | 10 | three-ADC mode-5 (TTL-triggered) files |
| reading notes | 13 | listed in a cell's `nonrecordingblocks` |
| probe | 6 | rail codes (\|code\| >= 32700) in a window |
| probe | 54 | Vm outside -85..-25 mV in 2 or more of 5 windows (no seal, lost cell) |
| length | 6 | under 1 M Vm values (50 s) |
| size outlier | 9 | over 30 M Vm values (one subject, 20201228, had only such a file) |
| one per subject | 160 | another passing file of the same subject was chosen |

All 297 files that pass the header step have exactly the same configuration:
int16, mode 3, 50 us, two ADCs, the same names and units, and the same gain
chain (`fADCRange` 10, `lADCResolution` 32768, `fInstrumentScaleFactor` 0.01,
`fSignalGain` 1, `fADCProgrammableGain` 1, `fTelegraphAdditGain` 1, offsets 0,
filter 10 kHz). So the gain filter excludes nothing beyond the header step.
For each of the 49 subjects, the kept file is the passing file whose length is
closest to 5,000,000 Vm values. This takes one subject's material per sample,
in place of one long session, and keeps the primary output near 0.56 GB.

## Scripts

- `download.sh`: fetches the version record and the 49 asset records. It
  checks the license, access and the pinned sha256/size/path/blob of each
  asset. It then fetches each blob with resumable curl (`-C -`, stall-based
  abort), checks size and sha256 and re-checks the ABF2 header with
  `io2181.py check-file`.
- `build.sh`: self-test (synthetic ABF2 file with section table at byte 76,
  Strings-section units lookup, de-interleave, quality rules). It re-checks
  metadata, then emits one sample per file with `io2181.py build`. The build
  fails if a pinned file breaks any full-trace rule: shorter than 1 M values,
  constant, more than 0.1 % rail codes, fewer than 50 distinct codes, one code
  covering over 50 % of the trace, or median Vm outside -85..-25 mV.
- `verify.sh`: `verify_samples.py` decodes the headers on its own, re-hashes
  each download and re-derives the Vm channel. It compares sample bytes
  exactly and re-applies the same trace rules. It also checks index fields,
  min/max, uniqueness, one sample per subject and the manifest totals.
- `discover.sh` / `scripts/discover.py`: documentation of how the selection
  was resolved. Neither download nor build runs it.

## Caveats

- The dandiset is an unpublished draft. Blobs are content-addressed and
  sha256-pinned, so bytes cannot drift. If the depositor removes or replaces
  assets, the asset-record check fails loudly.
- The probe pre-screen looks at five short windows, not whole traces. The
  full-trace rules in build/verify are the real gate.
- Nearest local families: `dataverse_yiqibu_voltage_clamp_current_i16`
  (voltage-clamp membrane current, ABF1, 10 kHz, different lab and quantity)
  and `dandi_000020_patchseq_current_clamp_f32` (current clamp, float32 MIES
  sweeps). No local 16-bit current-clamp Vm family exists.
