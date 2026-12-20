# DANDI:000041 rat frontal-cortex spike waveform snippets (spikes x 8 sites x 32 samples), int16

One sample = one probe shank's complete `SpikeEventSeries` data array from one
recording session (1-3 shanks per session): `/processing/ecephys/SpikeWaveforms<k>/data` of the Buzsaki
lab's DANDI:000041 dataset (Watson, Levenstein, Greene, Gelinas, Buzsáki,
Neuron 2016). The NWB file describes it as "waveforms of all spikes detected
on shank k, from the .spk.k file". For each threshold-detected spike it holds
the high-pass-filtered extracellular voltage of the shank's 8 recording sites
over 32 consecutive samples around the detection trough. Values are native
int16 codes (volts = code x 3.814697265625e-07). They are inflated from the
HDF5 chunks and written unchanged in the native `[spike, channel, sample]` C
order, so each channel's 32-sample snippet is contiguous.

- Source: DANDI Archive dandiset 000041, published version `0.261104.0300`
  (DOI 10.48324/dandi.000041/0.261104.0300). 22 session NWB files from 11
  rats, 1.49-14.6 GB each.
- License: CC-BY-4.0. The version metadata says
  `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`.
  `download.sh` re-checks both on every run. The citation in `manifest.toml`
  is copied verbatim from the version's `citation` field.
- Output: 15 samples (15 shank arrays from 9 sessions, 6 rats),
  433,519,872 values = 867,039,744 bytes, in two primary series (see
  Homogeneity):
  - `spike_waveform_snippets_lattice4_i16`: 9 samples, 494,546,432 bytes;
  - `spike_waveform_snippets_lattice1_i16`: 6 samples, 372,493,312 bytes.
- Download: about 457 MB, all as HTTP byte ranges of the public S3 blobs:
  96 HDF5 metadata blocks of 64 KiB (6.3 MB) and 21 deflate chunks
  (450,886,856 bytes). Whole files are never fetched.

## Selection

The rule is, per session:

- eligible arrays are the 8-channel `SpikeWaveforms<k>/data` arrays with at
  least 10,000 spikes and a decoded size (spikes x 8 x 32 x 2 bytes) of at
  most 150,000,000 bytes;
- take the smallest eligible array;
- also take up to 2 more eligible arrays whose decoded size is at most
  60,000,000 bytes, smallest first.

A natural record is never split. The 60 MB limit on the extra arrays keeps the
total under 1 GB (867 MB) and limits how many sibling shanks of one recording
enter. 9 of the 22 sessions have an eligible array. Three of them get two extra
shanks: BWRat17-121912, BWRat18-020513 and BWRat19-032413. The other six have
no second eligible array of at most 60 MB: BWRat19-032513's next one is
68.5 MB and BWRat21-121813's is 94 MB, and BWRat20-101513, BWRat21-121613 and
Dino-061814 have only one eligible array. In the remaining 13 sessions, the
smallest 8-channel array of at least 10,000 spikes is 225 MB to 1.64 GB
decoded (one array alone exceeds the 1 GB cap in both Rizzo sessions), so
those sessions are excluded rather than truncated. The 10,000-spike floor
skips four nearly silent BWRat18-020513 shanks of 1,390-3,084 spikes.
`discover.sh` and `scripts/discover_lindi.py` reproduce the selection from the
LINDI indexes, and `spk.py load_selection` and `verify_spk.py` reject a
`selection.tsv` that breaks the rule or lists one (asset, shank) array twice. `selection.tsv` pins, per sample: the
series, asset id, path, subject, session, blob id, file size, DANDI etag,
sha2-256, shank, spike count, chunk rows, and each chunk's element offset,
file address and stored size, plus the exact SpikeEventSeries description.

| series | session | shank | spikes | decoded bytes | HDF5 chunks |
|---|---|---|---|---|---|
| lattice4 | BWRat17-121712 | 1 | 108,304 | 55,451,648 | 1 |
| lattice4 | BWRat17-121912 | 1 | 33,804 | 17,307,648 | 1 |
| lattice4 | BWRat17-121912 | 6 | 61,641 | 31,560,192 | 1 |
| lattice4 | BWRat17-121912 | 3 | 75,272 | 38,539,264 | 1 |
| lattice4 | BWRat18-020513 | 8 | 35,872 | 18,366,464 | 1 |
| lattice4 | BWRat18-020513 | 6 | 46,903 | 24,014,336 | 1 |
| lattice4 | BWRat18-020513 | 1 | 65,990 | 33,786,880 | 1 |
| lattice4 | BWRat20-101513 | 1 | 262,941 | 134,625,792 | 3 |
| lattice4 | BWRat21-121613 | 5 | 275,184 | 140,894,208 | 3 |
| lattice1 | BWRat19-032413 | 14 | 40,609 | 20,791,808 | 1 |
| lattice1 | BWRat19-032413 | 7 | 101,149 | 51,788,288 | 1 |
| lattice1 | BWRat19-032413 | 10 | 113,095 | 57,904,640 | 1 |
| lattice1 | BWRat19-032513 | 14 | 120,900 | 61,900,800 | 1 |
| lattice1 | BWRat21-121813 | 6 | 77,941 | 39,905,792 | 1 |
| lattice1 | Dino-061814 | 8 | 273,832 | 140,201,984 | 3 |

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, copied with its code unchanged (only the
docstring is edited) from `dandi_000013_whisker_base_angle_f64` /
`dandi_001201_link_utah_threshold_crossings_u8`. This recipe uses its v1
chunk-B-tree path. `scripts/spk.py` walks
`/ -> processing -> ecephys -> SpikeWaveforms<k> -> data` over cached 64 KiB
blocks. When it hits a block that is not cached yet, `download.sh` fetches the
block with curl and runs it again. The walk requires:

- the group to be a `core` `SpikeEventSeries` with the pinned description;
- `data` of shape (spikes, 8, 32), `H5T_STD_I16LE`, chunked as
  (min(spikes, 131072), 8, 32), with deflate level 4 as the only filter
  (no shuffle);
- `conversion` 3.814697265625e-07, `offset` 0.0, unit `volts`;
- a complete chunk grid along the spike axis, no skipped filters, and every
  chunk address and stored size equal to `selection.tsv`.

On 2026-12-20 the recipe's own walk gave the same 21 chunk addresses and
sizes as the third-party LINDI reference (`lindi.neurosift.org`). Shanks of
one file share that file's cached metadata blocks.

Each chunk is inflated with exact framing: the stream must terminate with no
trailing bytes, and the size must be exactly chunk_rows x 512 bytes. HDF5
stores the last chunk of a multi-chunk array at full size, so the rows past
the dataset extent must be all zero and are dropped. The chunks are then
concatenated along the spike axis.

The downloads come from the public, unsigned S3 blob URL that each asset
record lists in `contentUrl`. The API `/download/` URL is only a 302 redirect
to a presigned copy of the same object that expires after 6 h, so no signed
URL is ever pinned. Every 206 must carry `Content-Range` with the pinned file
size and the pinned ETag (= DANDI etag). The SHA-256 of every compressed chunk
is recorded in `range_sha256.tsv` and in the index. Chunk-level SHA-256 values
could not be pinned before the first full download, because fetching the
chunks is the download itself. Integrity rests on the ETag, the exact HDF5
addresses, zlib's adler32 and the exact inflated size.

## Homogeneity: two quantization regimes, two series

All 22 sessions share the lab, the processing chain (NDManager/klusters `.spk`
export), the conversion factor, the 32-sample window and the int16 dtype. The
quantization still differs by session. A survey of the first chunk of every
shank in all 22 files (2026-12-20, 64 KiB per shank) found:

- in 5 sessions (BWRat17-121712, BWRat17-121912, BWRat18-020513,
  BWRat20-101513 and BWRat21-121613), every code is a multiple of 4, an
  effective step of 1.53 uV;
- in the other 17 sessions, codes use every integer (step 0.38 uV).

A different tick lattice makes a different compression regime, so the
sessions are not mixed. `spike_waveform_snippets_lattice4_i16` holds all 5
lattice4 sessions (9 arrays). `spike_waveform_snippets_lattice1_i16` holds
the 4 full-resolution sessions that meet the selection rule (6 arrays). Both series have one
sample shape `[n, 8, 32]`; shanks with 1, 4, 7, 10 or 14 sites are never
selected. Inventory, build and verify re-check the lattice of every sample on
the full data.

Rare glitch codes off the x4 lattice occur in 6 of the 9 lattice4 arrays.
They always fall in 1 to 4 spikes per array, mostly at trough sample 15 or 16
across several channels. Their `x4_off_codes` counts (and shares of the array's
codes) are:

| array | x4_off_codes | share | spikes hit |
|---|---:|---:|---:|
| BWRat17-121712 shank 1 | 7 | 2.5e-7 | 1 (the last spike) |
| BWRat17-121912 shanks 1, 6, 3 | 0 | 0 | 0 |
| BWRat18-020513 shank 8 | 7 | 7.6e-7 | 1 |
| BWRat18-020513 shank 6 | 22 | 1.8e-6 | 2 (spikes 8502-8503) |
| BWRat18-020513 shank 1 | 6 | 3.6e-7 | 1 |
| BWRat20-101513 shank 1 | 11 | 1.6e-7 | 2 |
| BWRat21-121613 shank 5 | 21 | 3.0e-7 | 4 (incl. the last spike) |

The largest share is 1.8e-6. These are source glitches and are kept as stored.
The lattice4 policy allows at most 1e-5 off-lattice codes per sample, and every
index row records `x4_off_codes`. (An earlier revision of this README said "at
most 1.2e-7"; that was an arithmetic error. The share was already 7.6e-7 for
shank 8.) In BWRat18-020513 shank 6 one glitch code (-95) appears 4 times. For
that reason verify estimates the lattice step only from codes that recur more
than once per million values (and at least 3 times), and separately bounds the
off-lattice total at 1e-5.

Amplitude spread varies between sessions, as in the source. The probed RMS is
about 25-115 codes on most shanks, reaches 140-216 on some Templeton and
Dino-062014 shanks, and is 127-427 on every shank of BWRat21-121813. The unit and the lattice stay the same, so this is
natural variation and does not count as a scale change.

## Missing values and value policy

None. Every int16 code is a valid sample: there is no sentinel, fill value or
NaN. Inventory, build and verify all stop on:

- deflate errors, a wrong inflated size, or nonzero edge-chunk padding;
- lattice4 samples with more than 1e-5 of the codes off the x4 lattice;
- lattice1 samples whose odd-code share is outside 40-60% or whose
  off-x4 share is outside 65-85%;
- fewer than 200 distinct codes, or a constant channel over the first 2,000
  spikes;
- a channel-mean waveform whose minimum is outside samples 10-20 or is not
  negative (probed sessions trough at sample 15-16);
- a duplicate sample, or any layout or pin mismatch.

## Width honesty

The codes are native int16. On the 9 originally built arrays the full-data
range per array runs from -3,374..+2,344 (BWRat20-101513 shank 1) to
-19,186..+16,592 (Dino-061814 shank 8). Between 1.3% (BWRat18-020513 shank 8)
and 45.7% (BWRat21-121813 shank 6) of the values exceed |127|, so int8 cannot
hold them. The index records `abs_gt_127_fraction` for every sample. In the lattice4
series the two low bits are constant: that is the source's own quantization,
and dividing by 4 would be a local remap.

## Novelty (honest ranking)

This is a new quantity in a known modality (extracellular electrophysiology).
No recipe, registry entry or ledger entry uses DANDI:000041; the URL check
used a manual manifest grep, because `novelty.py` crashed on an unrelated
manifest URL in this session. The nearest local int16 families are
continuous voltage streams: `zenodo_open_ephys_continuous_i16` and
`ibl_bwm_npx1_ap_raw_chunk_i16`. The other neural families hold spike times
or amplitudes (`dandi_000021_allen_npx_unit_spike_times_f64`,
`dandi_ibl_bwm_spike_amplitudes_f64`, `ibl_bwm_pykilosort_spike_sample_index_u32`)
or binned counts (`dandi_001201_link_utah_threshold_crossings_u8`). Here every
32-value run is an event-aligned spike motif with a fixed trough position, and
runs repeat in 8-channel groups. That structure differs from a continuous
stream, but it may not separate the series enough in scale-invariant
features. The binding test is the Strict v2 gate. On the 15-sample build
(2026-12-20) it returned STRONG, with no redundant series, no sibling clones and
no fill or interleave warnings.

- lattice1 (best_bf 2.29, top op delta_int): nearest is the local
  `mimii_valve_6db_array_pcm_i16` (fdist 0.092, d_bf 0.110, c_top3 0.185).
  The features are close, but it fails the d_bf < 0.05 clone condition, so it
  is not a clone. This is the weakest novelty point of the recipe.
- lattice4 (best_bf 3.04): nearest is `rousettus_vocalization_pcm_i16`
  (fdist 0.48, d_bf 0.029, c_top3 0.143), then `back_pnccd_frame_i16`
  (fdist 0.49).

On the earlier 9-sample build the result was also STRONG (lattice1 vs mimii
fdist 0.092).

## Files

- `download.sh` runs the self-test, then the license, listing and asset
  checks, then the metadata rounds, then the chunk ranges, then `inventory`
  (value policy and chunk SHA-256s).
- `build.sh` runs the self-test, then `spk.py build`. That command re-runs
  check-metadata and meta-plan from the cache, and requires every chunk to
  match the SHA-256 recorded by the download. It writes
  `samples/<id>/<series>/<session>_shank<k>.bin`, `index/<id>/samples.jsonl`
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the self-test and then `scripts/verify_spk.py`. That script
  does its own walk, checks the chunk grid against `selection.tsv`,
  re-inflates with one-shot `zlib.decompress` and byte-compares every sample.
  It recomputes every index field with different code (memoryview casts, a
  gcd lattice test, `array.count`). It also checks the file set, duplicates,
  and the manifest's per-series `sample_count` and `total_size_bytes`.
- `scripts/selftest.py` builds a synthetic DANDI:000041-like HDF5 file byte
  by byte. It includes a two-shank case: two selected arrays of one file share
  one metadata-block cache, both decode paths must rebuild each array exactly,
  and `load_selection` must reject a repeated (asset, shank) pair. The main
  file has a decoy shank, a two-chunk deflate int16 array with a zero-padded
  edge chunk, and a v1 chunk B-tree. Both decode paths must reproduce it
  exactly for both lattices. An absent metadata block must be reported as
  missing. 19 corrupted variants must be rejected along the spk.py path,
  plus 5 more by `verify_spk.stats` alone. The variants include
  conversion, dtype, shape, filter, description, a moved pin, dirty padding,
  the lattice in both directions, constant data, trough position, a corrupt
  or short chunk, and the EOF.
- `discover.sh` / `scripts/discover_lindi.py` are documentation only. They
  re-derive the selection table from the LINDI indexes.
