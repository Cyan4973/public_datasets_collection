# DANDI:001132 MaxWell MaxOne HD-MEA raw ADC windows (human hippocampal slices), uint16

Raw extracellular voltage from a **MaxWell MaxOne CMOS high-density
microelectrode array** (HD-MEA) under acute human hippocampal slices, as the
chip's native **10-bit ADC codes** stored by the source as an NWB `UInt16`
`ElectricalSeries` (20 kHz). Source: DANDI dandiset
[001132, version 0.241130.1903](https://dandiarchive.org/dandiset/001132/0.241130.1903)
(Andrews, Geng, Voitiuk et al. 2024, "Multimodal evaluation of network
activity and optogenetic interventions in human hippocampal slices"),
license **CC BY 4.0**.

## What is collected

- One primary series, `maxone_hdmea_raw_adc_u16`: 27 samples, one per
  recording, each `128 electrodes x 78,125 frames` of little-endian uint16,
  electrode-major (each electrode's 3.906 s trace contiguous). 20,000,000 bytes
  per sample, 540,000,000 bytes in total.
- volts = code x 1.573562599332945e-06 (offset 0). Codes observed in the probes
  span about 155-575; each electrode has its own baseline and a noise excursion
  of roughly 15-100 codes.

### Natural record and the fixed window

The natural record is one slice recording (one NWB file,
`acquisition/ElectricalSeries/data`, shape `[2.5-10.2 M frames, 887-1009
channels]`, about 5-20 GB raw), which is far too large to collect whole. Every
sample therefore uses **one fixed rule**: the file's own first HDF5 time-chunk
row x its first two channel chunks, that is frames `[0, 78125)` x electrode
columns `[0, 128)` (HDF5 chunks `0.0` and `0.1`; the chunk shape is
`[78125, 64]`). This is a **bounded leading window of one natural recording**,
cut at the source's own chunk boundaries. It is not sliced further, and no
recording contributes more than one window.

### Homogeneity

The dandiset mixes two gain settings: 27 recordings at 1.573562599332945e-06
V/code and 42 at 6.29425039733178e-06 V/code. Only the 27 high-gain recordings
are used. They are all of them, from subject prefixes sub-9E, sub-10F, sub-11G
and sub-12G. Every file's HDF5 `conversion` attribute is re-read
and asserted by `download.sh`/`build.sh` (meta-plan) and again by `verify.sh`.
The low-gain value is rejected explicitly. Also asserted for every file: dtype
`<u2`, chunk shape `[78125, 64]`, deflate level 4 as the only filter,
`starting_time` rate 20000.0 Hz, offset 0, unit volts. Other MaxWell dandisets
(001603, 001747; 6.294 uV/code) are not mixed in.

### Electrode quality

No electrode is dropped. For every sample the index lists
`constant_electrodes`, `rail_electrodes` (min code 0 or max 1023) and
`fill80_electrodes` (one code covers >= 80% of the trace). The six recordings
probed on 2026-12-22 had none of these. A sample is fatal only when it is
degenerate: one code covers >= 80% of the sample, more than 64 of the 128
electrodes are constant or touch a rail, fewer than 20 distinct codes, or a code
is above 1023.

### Excluded metadata (human tissue)

The tissue was resected in epilepsy surgery. DANDI publishes it de-identified,
under CC BY 4.0 and OpenAccess. This recipe emits **only voltage arrays**. The
NWB subject and session metadata (age, sex, species, session start time and
description, institution) is never fetched into samples or the index, and the
recipe checks do not read participant fields from the asset records. DANDI
asset ids and public asset paths appear only as bookkeeping.

## Pipeline

- `download.sh`:
  1. Runs the synthetic self-test.
  2. Fetches the version metadata, the 69-asset listing and the 27 asset
     records, and checks license, access, path, size, blob, etag, sha256 and
     contentUrl against `selection.tsv`.
  3. Walks each NWB file's HDF5 metadata through cached 64 KiB byte ranges of
     the public S3 blob. The walk covers the superblock, root, `acquisition`,
     `ElectricalSeries`, `data`, `starting_time` and the **complete** v1 chunk
     B-tree. It validates the full chunk grid and requires the chunk `0.0`/`0.1`
     addresses to equal the pins.
  4. Fetches the 54 chunks (176,495,383 bytes) with exact byte ranges. Each
     206 response must carry the pinned Content-Range total and ETag.
  5. Inflates every chunk, which must give exactly 10,000,000 bytes, applies
     the value policy, and records per-chunk SHA-256 values.
- `build.sh`: re-checks metadata, the layout and the chunk SHA-256 values. It
  then inflates, de-interleaves the 64 columns of each chunk, and writes the
  128 traces back to back. The index is `index/<id>/samples.jsonl`.
- `verify.sh`: an independent re-walk, a one-shot `zlib.decompress`, a
  byte-lane de-interleave, byte equality with every sample, recomputation of
  every index field, and checks of the file set and the manifest counts and
  bytes.
- `discover.sh` / `scripts/discover_lindi.py` (documentation only) show how
  `selection.tsv` was resolved. They tally the gain from the third-party LINDI
  indexes (lindi.neurosift.org) and read their chunk offsets. The download never
  uses LINDI: every offset is re-derived from the file's own B-tree. For asset
  1f3c9771 the B-tree walk was checked on 2026-12-22 and matched LINDI
  (528-chunk grid, chunk 0.0 at 10384 / 3,669,209 bytes).

`scripts/nwb_hdf5.py` and `scripts/range_lib.sh` are copied from the accepted
`dandi_000041_neocortical_sleep_spike_waveform_snippets_i16` recipe (code
unchanged).

Expected download: about 232 MB, made of the 176.5 MB of chunks plus about
850 metadata blocks (about 56 MB), because the whole chunk B-tree is walked.

## Citation

Andrews, John P.; Geng, Jinghui; Voitiuk, Kateryna; et al. (2024)
Multimodal evaluation of network activity and optogenetic interventions in
human hippocampal slices (Version 0.241130.1903) [Data set]. DANDI archive.
https://doi.org/10.48324/dandi.001132/0.241130.1903 (full author list in
`manifest.toml`).
