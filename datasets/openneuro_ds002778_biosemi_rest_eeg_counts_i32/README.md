# OpenNeuro ds002778 BioSemi Raw 24-bit Resting-State Scalp EEG Counts (Int32)

This recipe collects 44 resting-state scalp EEG recordings from OpenNeuro
`ds002778` ("UC San Diego Resting State EEG Data from Patients with
Parkinson's Disease", v1.0.4, DOI `10.18112/openneuro.ds002778.v1.0.4`).
They were recorded with a BioSemi ActiveTwo amplifier and stored as BDF. Each
recording becomes one sample: the raw 24-bit ADC counts of its 32 scalp
electrodes, sign-extended to little-endian int32 and stored channel-major.

## Source and license

- `dataset_description.json` declares `"License": "CC0"`. `download.sh`
  fetches a pinned object version (MD5 `9c11d5ae…`) and checks License, Name
  and DOI before fetching any signal data. `build.sh` checks them again.
- All objects come from the anonymous public bucket
  `https://s3.amazonaws.com/openneuro.org/ds002778/`. Every request carries a
  pinned `?versionId=`.
- The dataset README asks users to email the curator before publishing
  clinical analyses and to cite the listed papers. This is a courtesy request,
  not a license term; the README itself says the data are freely available.
  The citations are in `manifest.toml`.

## Selection: 44 of 46 recordings

The bucket holds 46 `.bdf` files (571,309,056 bytes): 16 healthy controls
(`ses-hc`) and 15 PD patients recorded on and off medication (`ses-on`,
`ses-off`). `discover.sh` lists the object versions and range-fetches only
the 10,752-byte header of each file. It reproduces `selection.tsv` exactly.

- **44 native files** share one layout: version `24BIT`, 41 signals
  (`Fp1..Cz`, `EXG1..EXG8`, `Status`), 512 samples per 1-s record, digital
  range -8388608..8388607, physical range -262144..262143 uV, prefilter
  `HP: DC; LP: 104 Hz`.
- **2 re-exports are excluded**: `sub-pd6/ses-on` (289 s) and
  `sub-pd16/ses-on` (187 s). Another writer saved them with an empty version
  field, a `Startdate 22-Apr-2020` header, digital range -32768..32767 and
  per-channel physical scaling, so they hold rescaled 16-bit values inside a
  24-bit container. A probe record decoded to Fp1 8459..24214 and a Status
  channel stuck at -32768. That is a different representation, so
  `selection.tsv` marks both `exclude_16bit_reexport` and they are never
  downloaded.

PD on, PD off and control sessions use the same amplifier, montage, filter and
scale, so they form one regime. Kept: 16 hc, 13 PD ses-on and 15 PD ses-off
recordings, 181–292 s each (8,588 one-second records in total), 541,310,976
download bytes.

## Decode

BDF layout: a 10,752-byte header (256 + 41 × 256), then `n_records` records of
41 × 512 × 3 = 62,976 bytes. Within a record the samples are grouped by
signal: all 512 samples of signal 0, then all of signal 1, and so on. Each
sample is a 3-byte little-endian two's-complement integer.

Every kept file must match the pinned layout exactly; any deviation is
fatal, and channels are never re-mapped. The checks:

- `n_records` must equal the pinned value (`-1` is an error).
- File size must equal `10752 + n_records × 62976`.
- All 41 labels must match in order.
- All signals must have 512 samples per record.
- The 32 scalp channels must have the pinned transducer, unit, ranges,
  prefilter and the `MON` reserved tag.

For each scalp channel `c` (0..31) the build gathers the 1,536-byte block at
`10752 + r*62976 + c*1536` for every record `r`. It sign-extends every 3-byte
value to 4 bytes with byte-slice assignment and a 256-entry translate table
for the sign byte (no per-sample Python arithmetic), then writes the 32
channel streams one after another.

Output element `c*(512*R) + t` is channel `c` (`Fp1..Cz` order) at sample `t`:
a C-order `[32, 512*R]` int32 matrix per recording, written to
`samples/openneuro_ds002778_biosemi_rest_eeg_counts_i32/biosemi_scalp_eeg_counts_i32/<sub>_<ses>_task-rest_eeg_32ch_i32le.bin`.

`EXG1..EXG8` (external bipolar electrodes) and `Status` (the trigger and
status word) are excluded and appear in no series.

The values are not rescaled, re-referenced, filtered or offset-corrected.
1 count = 524287/16777215 uV ≈ 31.25 nV. Recordings are unreferenced (CMS/DRL)
and DC-coupled, so each electrode sits on a large DC offset. Measured over the
built output (44 recordings x 32 channels), the per-channel whole-recording
means range from -849,513 to +865,730 counts (median -50,590), the overall
value range is -865,363..870,161, and 89.46% of all values (125,872,533 of
140,705,792) lie outside the int16 range. No channel is railed (no value at
-8388608 or 8388607) and none is flat. The EEG modulation on top spans hundreds
to thousands of counts (typically 5k-25k distinct values per channel).

The index stores, for each sample, the per-channel DC offsets (the mean over
the whole recording, `channel_dc_offset_counts`) together with each channel's
min, max, distinct-value count, longest flat run and railed-sample count.

## Flags, missing values, degeneracy

BDF has no missing-value sentinel, and every sample is kept.

- **Kept and flagged**: channels that touch the digital rails (-8388608 or
  8388607) or are constant. They are listed in `railed_channels` /
  `flat_channels`.
- **Fatal** (in build and verify alike): a recording whose 32 channels are all
  constant, one where fewer than 16 channels span at least 200 counts, and
  duplicate payloads.

## Verification

`verify.sh` does not import the build module. It:

- re-hashes every source;
- re-parses the headers with struct-based field reads;
- compares every sample's int32 bytes 0–2 against the source 3-byte groups,
  gathered record by record, and checks that byte 3 is the sign extension;
- decodes 4,096 seeded random positions per sample with
  `int.from_bytes(signed=True)` and compares them;
- recomputes per-channel min/max/mean/railed/flat values against the index;
- checks sha256s, duplicates and degeneracy;
- reconciles `sample_count` / `total_size_bytes` with the manifest.

A synthetic end-to-end run (real headers, random bodies, an injected railed
and flat channel, a 1-byte tamper) passed build and verify, and verify caught
the tamper.

## Scope

- 44 samples
- 140,705,792 int32 values
- 562,823,168 bytes
- median about 3.1M values (12.5 MB) per sample

## Files

- `selection.tsv`: all 46 recordings with key, versionId, size, MD5,
  n_records and decision.
- `discover.sh`: metadata-only reproduction of `selection.tsv`.
- `download.sh`, `build.sh`, `verify.sh`: the acquisition path.
- `scripts/biosemi_bdf.py`: header checker, decoder, build and selftest.
- `scripts/verify_biosemi.py`: the independent verifier.
