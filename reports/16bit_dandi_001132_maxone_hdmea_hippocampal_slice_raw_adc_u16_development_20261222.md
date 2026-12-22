# DANDI:001132 MaxWell MaxOne HD-MEA raw ADC uint16 development

## Outcome

Accepted `dandi_001132_maxone_hdmea_hippocampal_slice_raw_adc_u16`. It holds raw extracellular voltage from a MaxWell MaxOne CMOS high-density microelectrode array under acute human hippocampal slices, kept as the chip's native 10-bit ADC codes, which the source stores as an NWB `UInt16` `ElectricalSeries`.

This is the corpus's first MaxWell or HD-MEA family. The existing 16-bit extracellular-ephys families come from other instruments and digitizations:

- `ibl_bwm_npx1_ap_raw_chunk_i16`: Neuropixels 1.0 AP, signed int16.
- `zenodo_open_ephys_continuous_i16`: Open Ephys/Intan.

This recipe covers an unsigned 10-bit lattice in which each electrode sits at its own DC baseline. The recipe reuses the pure-stdlib HDF5 reader of the accepted `dandi_000041_neocortical_sleep_spike_waveform_snippets_i16` unchanged, but shares no data with it.

## Source and rights

- Source: DANDI dandiset 001132, published immutable version `0.241130.1903`, "Multimodal evaluation of network activity and optogenetic interventions in human hippocampal slices" (Andrews, Geng, Voitiuk et al. 2024), doi:10.48324/dandi.001132/0.241130.1903.
- 69 NWB 2.7.0 assets, 192,373,252,150 bytes. 27 use conversion 1.573562599332945e-06 V/code and 42 use 6.29425039733178e-06.
- License: `spdx:CC-BY-4.0`, access `dandi:OpenAccess`. download.sh checks this against the version metadata on every run. Each of the 27 selected asset records is also OpenAccess and lists the unsigned public S3 blob as contentUrl.
- Pins per asset in `selection.tsv`: path, size, blob, DANDI etag, sha2-256, frames, channels, and address:stored size of chunks 0.0 and 0.1. Every 206 response must carry the pinned Content-Range total and ETag.
- Human tissue resected in epilepsy surgery, published de-identified. Only voltage arrays are emitted: no subject or session fields go into samples or the index.

## Shape and conversion

The natural record is one slice recording: `/acquisition/ElectricalSeries/data`, `[2,531,400–10,204,600 frames, 887–1009 channels]`, chunked `[78125, 64]`, deflate level 4, `<u2`. One fixed rule applies to every recording:

1. Take time-chunk row 0 x channel chunks 0–1, i.e. frames `[0, 78125)` (3.906 s) x electrode columns `[0, 128)`.
2. Range-fetch the two compressed chunks.
3. Inflate each to exactly 10,000,000 bytes.
4. Take column j of chunk k as electrode 64k+j, and write electrodes 0..127 back to back as little-endian uint16.

There is no scaling, offset removal or re-quantization.

The whole v1 chunk B-tree of each file is walked to validate a complete, duplicate-free grid. The walk also asserts:

- dtype, chunk shape and filter;
- conversion: high gain asserted, low gain explicitly rejected;
- offset 0, unit volts, rate 20 kHz.

The resolved chunk addresses must equal the pins.

## Accepted output

- Series: `maxone_hdmea_raw_adc_u16` (primary, native_numeric, uint16 LE)
- Samples: 27, one per high-gain recording, the entire high-gain population of the dandiset
- Sample size: 20,000,000 bytes = 10,000,000 values (128 x 78,125), every sample
- Primary values: 270,000,000
- Primary bytes: 540,000,000
- Code range: 134–576. Distinct codes per sample: 84–376. Max mode share: 0.0717. H0: 4.86–7.19 bits.
- Constant, rail and fill80 electrodes: 0 across all samples
- Download: 234,137,426 bytes in 932 range fetches: 54 chunks totalling 176,495,383 bytes, plus HDF5 metadata blocks
- Strict v2: OK. best_bf 7.97, top op `zl.delta_int`, gap_pct -0.06, nearest family `covertype_uci:cov_col_03` at fdist 0.362, no redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: self-test with 5 synthetic rejection cases, independent HDF5 re-walk, one-shot zlib, byte-lane de-interleave, byte equality and index recompute for all 27 samples. Result: `verify ok samples=27 bytes=540000000`. build.sh uses only local files; all network I/O is curl in download.sh.
- Bytes, read with stdlib `array('H')` over all 27 samples:
  - Per-electrode ranges are 14–96 codes and step RMS about 0.9–1.1 codes, while baselines differ by hundreds of codes. This confirms the frame-major to electrode-major de-interleave is correct.
  - The first 200 frames deviate ≤15 codes from the electrode median, so there is no startup transient.
  - Samples sub-10F-0, sub-10F-1, sub-11G-4, sub-12G-3 and sub-9E-7 each have 34–39 electrodes at baseline ~150–175. Their sd (~3.3 codes) and step RMS (~1.1) match the ~500-baseline electrodes. This is a DC offset within the same lattice and process, not a second regime.
  - Pairwise, at most 8.6% of positions hold equal values and full-window diff correlation is ~0, so there are no near-duplicates.
- Rights: I read the license myself from the cached version JSON and the live `/info/` endpoint: CC-BY-4.0 with 69 assets. No credentials in any script.
- Novelty:
  - `novelty.py --terms`: no match outside this candidate.
  - `--url` crashes on a malformed corpus URL, so URL and host matching was done by grepping manifests, registry, ledger and audit: no 001132, MaxWell or HD-MEA hits.
  - `--type/--instrument/--archive`: 2 same-type families (Neuropixels, Open Ephys), 0 same instrument, 0 same archive.
  - Downstream 16-bit families: no MEA.
  - Labelled `new_source`.
