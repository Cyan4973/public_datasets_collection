# OpenNeuro ds004696 HAPwave: Mayo Clinic SEEG during single-pulse stimulation, native MEF 3.0 si4 counts (int32)

This recipe collects 24 whole stereo-EEG (depth-electrode) channel streams from
the CC0 Mayo Clinic HAPwave dataset (OpenNeuro ds004696 v1.0.1). There are 3
contacts for each of the 8 subjects, and each stream covers one complete
cortico-cortical evoked potential (CCEP) run of 51-88 min at 2048 Hz. Each
channel is stored upstream as a MEF 3.0 time series of signed 32-bit integers
(si4), compressed losslessly with RED. The recipe decodes RED exactly and writes
each channel's sample codes, unchanged, as one little-endian int32 sample.

- Series: `seeg_ccep_adc_counts_i32`, the only series, with role primary.
- Unit: 1 count = 0.2658386864277569 uV. This MEF `units_conversion_factor` is
  identical for every channel of every subject. The sign convention of the
  tmet native extrema varies by subject: inverted (maximum_native =
  -min(code)*ucf) for sub-01..07, direct for sub-08. The build resolves it per
  channel against the decoded samples and records it as `tmet_native_polarity`.
- Value semantics: in all 24 channels every value other than +131071 lies
  within -37,026..+37,025 (a symmetric 17-bit signal range of about
  +/-9.84 mV). +131071 is a discrete out-of-range (saturation/overflow) code
  written by the acquisition chain, not an amplitude. It is kept as stored.
- Realized output: 24 samples, 6.32-10.84 M values each, 807,089,844 bytes in
  total.
- Download: 81 pinned objects, 217,082,327 bytes.

## License

`dataset_description.json`, pinned by versionId and MD5, contains
`"License": "CC0"`. The dataset README says: "This dataset is made available
under the Public Domain Dedication and License CC v1.0" and links the CC0 URL.
It asks for citation of Ojeda Valencia et al. 2023 (J Neurosci,
doi:10.1523/JNEUROSCI.2201-22.2023) but states this is "not legally required".

## Selection

Run `scripts/discover.py select`, which `discover.sh` reproduces from metadata
only. For each subject:

1. Take the `channels.tsv` rows with `type == SEEG` and `status == good`. The
   counts are 162, 198, 181, 145, 160, 158, 186 and 199, for 1,389 in total.
2. Natural-sort them by electrode letters, then contact number.
3. Keep the channels whose `.tmet` native range exceeds int16
   (|extreme code| > 32767). That is 813 of the 1,389. For the selected
   channels this test is met mostly through the +131071 overflow code, which
   appears during stimulation. Even so, every selected channel also has real
   signal values beyond +/-32767 in the realized output (see below).
4. Take 3 channels at ranks `floor((2k+1)*n/6)`. This spreads the picks across
   different electrodes and avoids neighbouring contacts.

Scalp EEG (C3, CZ, F3...), ECG and bad channels are never fetched. No other MEF
dataset, such as ds004624, is mixed in. The selected channels and the pinned
objects are listed in `selection.tsv` and `files.tsv`.

The sample count follows from the natural record size. One whole channel is
26-43 MB of int32, so 24 channels (about 807 MB) is close to the most that fits
under the 1 GB cap without cutting records. Streams are never tiled or sharded.

## Decode and validation (`scripts/mef3_red.py`)

The decoder is pure standard-library Python and takes about 8-10 s per channel.

**Ported from meflib.** `RED_decode` and `RED_encode_exec` are ported from
msel-source/meflib `meflib.c`. `CRC_update` is the CRC-32 with the Koopman
polynomial (reflected 0xEB31D82E, start value 0xFFFFFFFF). The generated table
is asserted against `CRC_KOOPMAN32_KEY` in `meflib.h`.

**Self-tests.** `ds004696_mef.py selftest` runs in download, build and verify.
- 124 synthetic blocks must round-trip through the encoder port and the
  decoder.
- A flipped payload byte must fail the CRC.
- Lossy, encrypted and detrended headers must be rejected.

**Byte-exact check (author phase).** Real blocks from sub-01 RA1 (2048-sample
blocks) and sub-02 RA1 (about 10k-sample blocks) were decoded, then re-encoded
with the encoder port. The result reproduced the original `.tdat` blocks
byte-for-byte, including the statistics, payload, padding and CRC.

**Per-block checks:**
- The block CRC must match.
- Flag bits 1-2 must be clear (no encryption).
- `scale_factor` must be 1.0 and the detrend fields must be 0.
- The block must decode to exactly `number_of_samples` values.
- The difference stream must be consumed exactly (`difference_bytes`).
- The `.tidx` entry must match: file offset, start sample, sample count, block
  bytes, flags, maximum and minimum.

**Per-channel checks against `.tmet`:**
- fs is 2048, ucf is exact, and units are `microvolts`.
- `number_of_samples`, `number_of_blocks`, and the maximum block
  samples, bytes and difference bytes all match.
- There is exactly one discontinuity, which is the segment start.
- The native extrema match. Their sign convention varies by subject. It is
  inverted (`maximum_native = -min(code)*ucf`, `minimum_native = -max(code)*ucf`)
  for sub-01..07 and direct (`maximum_native = max(code)*ucf`) for sub-08. The
  build resolves it per channel against the decoded samples and records it as
  `tmet_native_polarity`. Verify re-derives it.

**Body CRC not enforced.** The `.tdat` universal-header `body_CRC` did not match
the CRC of the block stream on the probed channels, while every block CRC and
the tmet/tidx body CRCs did. It is reported per sample as
`tdat_body_crc_matches` and is not enforced. Integrity rests on the block CRCs,
the `.tidx` cross-checks and the pinned MD5s.

**Verify.** `verify.sh` parses `.tidx` and `.tmet` independently with plain
`struct` reads and checks the stored output for every block: count, maximum and
minimum. It then re-decodes every block from the `.tdat` and compares it
value-for-value. It also recomputes the SHA-256 and all index statistics,
including the overflow-code counts, and checks their totals against
`ingest_stats.json`. It fails if any value other than +131071 has
|v| > 65535. Finally it checks the manifest totals, the floors and the 1 GB
cap.

## Width honesty and caveats

- **What the values are.** In all 24 channels every value other than
  +131071 lies within -37,026..+37,025. That is a symmetric, continuous signal
  range of about +/-9.84 mV, i.e. 17-bit signed. No value lies in
  37,027..131,070 and none lies below -37,026; -131071 never occurs.
- **+131071 is an overflow code, not an amplitude.** It is a discrete
  out-of-range (saturation/overflow) code written by the acquisition and
  conversion chain. It appears 77,255 times in 23 of the 24 channels, during
  stimulation artifacts and amplifier saturation, in runs of up to 5,225
  samples. sub-04 LJ17 never has it. It is kept as stored and counted per
  sample (`values_at_overflow_code`). Build and verify fail if any other
  value has |v| > 65535.
- **Why int32.** The source container is si4, and int16 can hold neither the
  +/-37,026 signal extremes nor the overflow code. Bytes 2-3 of each value
  are sign extension, except for the overflow code.
- **Upper bytes are rarely used.** The bulk of every stream sits within a few
  thousand counts. Of 201,772,461 values, 94,752 (0.047 %) lie beyond
  +/-32767. Of those, 77,255 are the overflow code and 17,497 (0.0087 %) are
  real signal values. Every channel has some real beyond-int16 values, from 6
  in sub-04 LJ17 to 5,845 in sub-04 LX11. The index records, per sample,
  `values_beyond_int16`, `values_at_overflow_code`,
  `values_beyond_int16_excluding_overflow_code` and `max_abs_non_overflow`.
  The totals are in `ingest_stats.json`.
- **Artifacts are kept on purpose.** Stimulation artifacts are part of the
  paradigm and are kept unchanged.
- **tmet sign convention.** Only the sign convention of the tmet extrema
  differs for sub-08. The data has the same shape in all 8 subjects. The
  codes are emitted as stored.
- **Nearest existing families.** These are
  `openneuro_ds002778_biosemi_rest_eeg_counts_i32` (scalp BioSemi 24-bit counts
  with large DC offsets) and `openneuro_ds004212_things_meg_ctf_i32`. This
  recipe is intracranial, 2048 Hz, with a 0.266 uV lattice, no DC offset and
  stimulation bursts. The Strict v2 gate decides.

## Files

- `download.sh` fetches the 81 objects in `files.tsv` (`?versionId=`, `curl -C -`
  with a stall-based speed limit), checks size and MD5, and checks each file's
  semantics.
- `build.sh` runs the self-test, then MD5-checks the local files, decodes and
  validates them, and writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the independent checks described above.
- `discover.sh` regenerates `selection.tsv` and `files.tsv` from metadata. It
  needs about 22 MB of `.tmet` downloads and is not part of the acquisition
  path.
