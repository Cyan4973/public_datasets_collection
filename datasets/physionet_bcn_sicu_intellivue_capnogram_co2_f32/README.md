# Hospital Clínic de Barcelona SICU: Philips IntelliVue capnogram (CO2 waveform, float32 mmHg)

One native float32 series per ICU recording: the complete `CO2` waveform track
(airway CO2 partial pressure, mmHg, 62.5 Hz) recorded by Philips IntelliVue
bedside-monitor CO2 modules with VitalRecorder in the surgical ICU of Hospital
Clínic de Barcelona. Source: the PhysioNet project
[barcelona-sicu-signals 1.0.0](https://physionet.org/content/barcelona-sicu-signals/1.0.0/).

The signal is a capnogram. Each breath shows an inspiratory baseline (about
9-11 mmHg in these files), a fast upstroke, an expiratory plateau (typically
30-45 mmHg) and a downstroke. Disconnections and suction show up as episodes.

## Source and license

- PhysioNet open-access project, files at
  `https://physionet.org/files/barcelona-sicu-signals/1.0.0/` (anonymous HTTP,
  no credentialing).
- License: CC BY 4.0. `LICENSE.txt` is the full text of the "Creative Commons
  Attribution 4.0 International Public License". The project README says:
  "Creative Commons Attribution 4.0 International (CC BY 4.0). The data may be
  freely used, shared and adapted, provided appropriate credit is given."
  `download.sh` stores `LICENSE.txt`, checks it against `SHA256SUMS.txt`, and
  stops if it is not the CC BY 4.0 text.
- De-identification, from the project README: no absolute dates or times, no
  device or bed identifiers, no patient information, and k-anonymity control
  (k >= 10). Ethics approval: CEIm HCB/2026/0496.

## Selection (pinned in `sources.tsv`)

The dataset has 4,349 recordings (82 GB). Whole `.vital` files must be
downloaded, because ECG at 500 Hz dominates their bytes. `discover.sh` /
`scripts/discover.py` therefore resolve a bounded, reproducible subset. Run
on 2026-12-20, they reproduce `sources.tsv` byte for byte:

1. **Pool.** `metadata.json` sessions with `duration_minutes >= 60`,
   `n_waveform_tracks >= 3` and `file_size_mb <= 40`: 1,803 files.
2. **Header test.** A 16 KB range GET of each pool file, partially
   gunzipped. Every track-info packet sits at the start of the file: for all
   1,874 heads probed, the parsed track count equals `metadata.json
   n_tracks`. A file is kept if its head lists:
   - a track named `CO2` with rectype 1 (waveform), recfmt 1 (float32),
     62.5 Hz, gain 1, offset 0;
   - **and** a numeric track `AWAY_CO2_ET`.

   515 pool files have the CO2 waveform; 195 of them also have
   AWAY_CO2_ET. The AWAY_CO2_ET condition comes from probes. All 4 fully
   downloaded files without it (vitals_00650, 01206, 01211, 03033) had an
   all-zero CO2 track, meaning the module was present but not measuring. All
   3 files with it (00391, 01941, 03588) had a live capnogram.
3. **Spacing.** Sort the 195 by filename and take the 65 evenly spaced
   entries `keep[(2i+1)*195 // 130]`.

Result: 65 files, 1,192,132,246 bytes, about 266 h of nominal recording
time. Files range from 4.2 MB to 41.8 MB. Per file, `sources.tsv` pins:

- the exact byte size, from the nginx listing;
- the sha256, from the publisher's `SHA256SUMS.txt`;
- the CO2 track id, which varies per file (3 to 24);
- the duration and the waveform-track count.

## Decode (stdlib only, `scripts/vital_co2.py`)

The `.vital` format is a gzip stream: `"VITA"`, a u32 version (3), a u16
header length, the header, then packets `[u8 type][u32 len][payload]`.

- **Type 0 (trkinfo):** `u16 tid, u8 rectype, u8 recfmt`, length-prefixed
  name and unit, `f32 mindisp, f32 maxdisp, u32 color, f32 srate, f64 gain,
  f64 offset, ...`. The CO2 trkinfo must read: tid as pinned, rectype 1,
  recfmt 1, 62.5 Hz, gain 1, offset 0, unit mmHg.
- **Type 1 (rec):** `u16 infolen, f64 dt, u16 tid`. Data starts at
  `2 + infolen`; for a waveform it is `u32 num` followed by `num` float32 LE
  samples.

Packets of all tracks are interleaved. Only rec packets whose tid equals that
file's CO2 tid are kept. They are ordered by `dt` with a stable sort (file
order on ties). One packet is normally 16 samples (0.256 s). A packet whose
bytes equal an already kept packet with the same `dt` is skipped as an exact
re-emission. In vitals_00391 every CO2 packet appears twice, byte for byte.
Same-`dt` packets with different bytes would be kept and counted. A trailing
incomplete packet is ignored and counted.

The float32 samples are concatenated verbatim, with no gap filling,
resampling, scaling or rounding. Each recording becomes one raw
little-endian float32 file:
`samples/<id>/co2_capnogram_mmhg_f32/vitals_NNNNN_co2.bin`. Recordings are
never concatenated.

The builder streams the gzip in 1 MiB chunks and never writes an extracted
copy to disk. Its selftest builds a synthetic `.vital` stream and checks that
it decodes exactly. The stream includes two gzip members, other tracks, an
out-of-order packet, an exact duplicate packet and a truncated trailing
packet.

### Keep rule (re-derived by `verify.sh`)

A recording is emitted only if its CO2 series meets all of these:

- no non-finite values;
- at least 112,500 values (30 min at 62.5 Hz);
- at least 20 distinct values (drops all-zero and 2-level tracks);
- at least 5% of values at or above 20 mmHg (an expiratory plateau exists);
- the most frequent value below 80% of the sample (the fill guard).

Drops are listed by reason in `filtered/<id>/ingest_stats.json`. That file
also holds per-file packet counts, duplicate and out-of-order counts, value
range, plateau share, repeat share and the top lattice steps.

## Width honesty and lattice

The project README: "Waveform samples are stored as 32-bit floats in physical
units (e.g. mV for ECG, mmHg for pressures), so no gain/offset calibration is
needed to read them." The CO2 trkinfo declares recfmt 1 (float32), gain 1 and
offset 0, and the recipe copies the stored bits.

The values sit on the CO2 module's code-to-mmHg lattice. The 64 kept
recordings have 265-643 distinct values each. Three variants occur in the
realized build (dominant step from `ingest_stats.json`):

- a uniform step of 600/4095 = 0.14652 mmHg (35 recordings);
- alternating steps of 700/4095 = 0.17094 and 800/4095 = 0.19536 mmHg
  (27 recordings);
- a uniform step of 1000/4095 = 0.24420 mmHg (2 recordings: vitals_01329,
  vitals_04210).

All three cover the same mmHg range (0 to 97.68 mmHg) and the same
physiological regime. The lattice
is non-binary, and 0% of the values are float16-exact. Float32 in mmHg is
therefore the publisher's native, lossless physical-unit storage, not a local
widening. The recipe does not invent integer codes; that would be a remap.
The low cardinality and the roughly 30-85% consecutive repeats are real
properties of the material.

## Scripts

- `download.sh`:
  - Checks the `sources.tsv` sha256 and does a one-byte liveness GET.
  - Fetches and pins `SHA256SUMS.txt` (size and sha256), then `LICENSE.txt`,
    `README.md` and `metadata.json`, each checked against it.
  - Checks that every sha256 pinned in `sources.tsv` equals the publisher's
    entry.
  - Fetches the 65 files with 3 parallel workers using `curl -C -` into
    `.part` files, with `--speed-limit 1024 --speed-time 120` and no hard
    timeout.
  - Rejects a file unless its size, sha256, gzip VITA magic and header tracks
    (pinned CO2 waveform tid plus AWAY_CO2_ET) all match.
  - Writes `downloads/<id>/download_ledger.tsv`.
  - Re-runs resume partial files and keep verified ones.
- `build.sh`: runs the selftest, then decodes every file and writes the
  samples, `index/<id>/samples.jsonl` (min/max from the stored float32) and
  `filtered/<id>/ingest_stats.json`. It fails if fewer than 20 recordings
  are kept.
- `verify.sh` (`scripts/verify_co2.py`):
  - Re-decodes every file with a separate reader (`gzip.open` plus sequential
    packet reads) and checks its pinned size and sha256.
  - Re-applies the ordering, duplicate and keep rules.
  - Compares sample bytes and every index field, and checks drop counts,
    stray files, the median floor and the manifest `sample_count` /
    `total_size_bytes`.
- `discover.sh`: documents and reproduces the selection; it is not part of
  the acquisition path.

## Realized volume (build of 2026-12-20)

- Download: 1,193,865,780 B under `.data/*/<id>` (65 recordings,
  1,192,132,246 B, plus 1.7 MB of provenance files).
- Primary output: 64 samples, 55,811,712 float32 values, 223,246,848 B,
  about 249 h of CO2 waveform. Per-sample sizes range from 229,248 to
  2,323,392 values (61 min to 10.3 h).
- Dropped: 1 recording, vitals_00408 (`shorter_than_30min`: its CO2 track
  holds only 34,064 values, about 9 min). No recording was dropped as
  all-zero, low-cardinality, plateau-less or fill-dominated.
- Exact re-emitted packets: in 6 early files (vitals_00009, 00283, 00337,
  00368, 00388 and the dropped 00408) every CO2 packet appears twice, byte
  for byte. One copy is kept. No file has same-dt packets with differing
  bytes. vitals_03005 has 2 out-of-order packets, which are reordered by dt.
  No file has a truncated trailing packet.
- Coverage: values / (62.5 Hz x packet time span) is 0.96-1.00 per file.
  The gaps are short recorder or monitor pauses, left unfilled.
- The highest mode share is 0.617 (vitals_02724, a long flat baseline
  episode). It stays under the 0.8 fill guard.

## Not collected

AWAY_CO2_ET and AWAY_CO2_INSP_MIN (1 Hz numerics), AWP_WAV, FLOW_WAV, RESP,
ECG_WAV, PLETH, BP_WAV, EEG and ICP are not collected. This recipe is the
capnogram only.
