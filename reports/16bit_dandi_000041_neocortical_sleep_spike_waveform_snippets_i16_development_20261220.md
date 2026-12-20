# DANDI:000041 rat neocortical spike waveform snippets, int16: development report

## Outcome

Accepted `dandi_000041_neocortical_sleep_spike_waveform_snippets_i16` after one repair cycle.

Each sample is one probe shank's complete `SpikeEventSeries` data array. The source describes it as "waveforms of all spikes detected on shank k, from the .spk.k file". For each detected spike it holds 8 recording sites × 32 samples of high-pass-filtered extracellular voltage around the detection trough.

The recipe is distinct from the existing extracellular-ephys int16 families:
- `ibl_bwm_npx1_ap_raw_chunk_i16` and `zenodo_open_ephys_continuous_i16` are continuous voltage streams. Here every 32-value run is an event-aligned spike motif with its trough at sample 15-16.
- `zenodo_npx_opto_templates_f32` holds Kilosort mean templates at float32. These are individual detected events at the native int16 ADC code.

The novelty is new content in a known modality (extracellular voltage), not a new modality. Strict v2 measured STRONG.

## Source and rights

- Source: DANDI Archive dandiset 000041, published version `0.261104.0300` (DOI 10.48324/dandi.000041/0.261104.0300).
  - Title: "Network Homeostasis and State Dynamics of Neocortical Sleep" (Watson, Levenstein, Greene, Gelinas, Buzsáki).
  - Contents: 22 NWB files from 11 rats, 149.5 GB in total.
- License: CC-BY-4.0. The version metadata says `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`. I re-checked both live on the API.
- Access: anonymous HTTP byte ranges on the public `dandiarchive.s3.amazonaws.com/blobs/...` contentUrl of each asset. Every 206 response is checked for `Content-Range` with the pinned file size and for the pinned ETag. Whole files are never fetched.
- Download volume: 457,021,205 bytes.
  - 21 deflate chunks: 450,886,856 bytes.
  - 96 HDF5 metadata blocks: 6,134,349 bytes.
  - The manifest says 457,178,312 because it counts every block at a full 64 KiB, though blocks at file ends are shorter.

## Shape and conversion

- Path: `/processing/ecephys/SpikeWaveforms<k>/data`.
- Pinned properties: `H5T_STD_I16LE`, shape `(spikes, 8, 32)`, chunk `(min(spikes, 131072), 8, 32)`, deflate level 4 as the only filter, conversion 3.814697265625e-07 V, offset 0, unit volts, and the exact SpikeEventSeries description.
- Decode: a pure-stdlib HDF5 walk using `nwb_hdf5.py`, which is code-identical to the accepted dandi_000013 and dandi_001201 readers.
- Steps:
  - inflate each chunk with exact framing to chunk_rows × 512 bytes;
  - drop the HDF5 edge-chunk padding, which must be zero;
  - concatenate along the spike axis;
  - write the codes unchanged in native C order.
- Selection rule, per session:
  - eligible arrays are 8-channel arrays with at least 10,000 spikes and at most 150 MB decoded;
  - take the smallest eligible array;
  - add up to 2 more eligible arrays of at most 60 MB each, smallest first.
- Result: 9 of 22 sessions qualify. In the other 13, the smallest eligible array is 225 MB to 1.64 GB, and natural records are not split.
- The two series separate the source's two quantization regimes:
  - in 5 sessions every code is a multiple of 4;
  - in 17 sessions the codes are full resolution.
- In 6 of 9 lattice4 arrays, rare off-lattice glitch codes are kept as stored. They are confined to 1-4 spikes per array, the largest share is 1.8e-6, and they are bounded at 1e-5.

## Accepted output

| series | samples | values | bytes | sessions |
|---|---:|---:|---:|---|
| spike_waveform_snippets_lattice4_i16 | 9 | 247,273,216 | 494,546,432 | BWRat17-121712, BWRat17-121912 (×3), BWRat18-020513 (×3), BWRat20-101513, BWRat21-121613 |
| spike_waveform_snippets_lattice1_i16 | 6 | 186,246,656 | 372,493,312 | BWRat19-032413 (×3), BWRat19-032513, BWRat21-121813, Dino-061814 |
| **total** | **15** | **433,519,872** | **867,039,744** | 9 sessions, 6 rats |

- Sample sizes: 17,307,648 to 140,894,208 bytes; the median sample has 19,952,896 values.
- Per-array ranges: −1,016..+2,196 (BWRat18-020513 shank 1) up to −19,186..+16,592 (Dino-061814 shank 8).
- Distinct codes per array: 512 to 5,870.
- H0: 5.23 to 9.47 bits.
- Share of values above |127|: 1.3% to 45.7%.
- Zero share: 0.5% to 9.3%.
- Strict v2: STRONG.
  - lattice4: best_bf 3.04, nearest `rousettus_vocalization_pcm_i16` (fdist 0.48).
  - lattice1: best_bf 2.29, nearest `mimii_valve_6db_array_pcm_i16` (fdist 0.092, d_bf 0.110, c_top3 0.185; not a clone).
  - There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I ran `python3 tools/autocollect/gate.py staging/<id>` myself. It passed with no warnings.
- **verify.sh:** I ran `bash staging/<id>/verify.sh` myself. It exited 0. The selftest rejection cases failed as intended, all 15 samples were byte-compared against an independent re-assembly, every index field was recomputed, and the manifest totals matched.
- **build.sh is local-only:** it reads only `.data/downloads/<id>/`. No Python script does network I/O.
- **Independent decode:** I fetched the LINDI index for asset 7bfa9a69 (Dino-061814).
  - Its SpikeWaveforms8 zarray reads `<i2 [273832,8,32]`, zlib level 4, conversion 3.814697265625e-07.
  - Its chunk offsets [8611008492, 38673007], [8649681499, 39760241] and [8689441740, 3798439] equal `selection.tsv`.
  - I inflated the 3 chunk files with my own stdlib script, checking eof, no trailing data, exact size and zero padding. The result equals `Dino-061814_shank8.bin` byte for byte.
- **Byte inspection of all 15 samples:**
  - The [spike, channel, sample] layout is confirmed: mean |delta| is 11-44 inside snippets and 30-205 at snippet boundaries.
  - The channel-mean trough is negative at sample 15-16.
  - No duplicate spike records occur, and no all-zero snippets.
  - The lattice4 arrays are ≡0 mod 4. I located the glitch codes myself: 7/0/0/0/6/22/7/11/21, in 1-4 spikes per array, matching the README.
  - The lattice1 residues are uniform.
  - BWRat21-121813 is about 5x louder (RMS ≈230 codes), but its trough width matches the other arrays. I treat it as natural amplitude variation with the same unit and lattice.
- **Rights:** I checked the cached and the live DANDI version metadata (CC-BY-4.0, OpenAccess). The scripts contain no credentials.
- **Novelty:** `novelty.py --url` for dandisets/000041 and dandiarchive.org/dandiset/000041 finds nothing. Term hits are unrelated (NAIF SPK, OOI SPKIR, EM2040 snippet). `--type/--instrument/--archive` return 0. The vocabulary shows extracellular_ephys at 16-bit only as continuous streams. I labelled the novelty `new_content_same_modality` rather than the card's `new_quantity`.
- **Documentation nit (non-blocking):** the manifest's `session_nwb_blobs.size_bytes` (457,178,312) counts every metadata block at a full 64 KiB. The fetched total is 457,021,205.
