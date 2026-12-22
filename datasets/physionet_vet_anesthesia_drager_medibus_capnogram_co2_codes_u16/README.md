# Veterinary anesthesia (PhysioNet): Dräger Atlan A350 MedibusX capnogram, native uint16 codes

One native uint16 series per record file. Each series is the complete
`CO2` waveform track (airway CO2 partial pressure, 50 Hz) that VitalRecorder
logged from a Dräger Atlan A350 anesthesia workstation over the MedibusX
protocol, during general anesthesia of dogs and cats. Source: the PhysioNet
project
[veterinary-vitals-anesthesia 1.0.0](https://physionet.org/content/veterinary-vitals-anesthesia/1.0.0/)
(released October 2026).

The signal is a capnogram. Each breath shows an inspiratory baseline near
0-1 mmHg, an upstroke, an expiratory plateau (typically 25-42 mmHg) and a
downstroke. The values are stored as integer codes:
`mmHg = code x 120/4095` (gain 0.029304029 mmHg per code, offset 0).

## Source and license

- PhysioNet open-access project, files at
  `https://physionet.org/files/veterinary-vitals-anesthesia/1.0.0/`
  (anonymous HTTP, no credentialing; redirects to PhysioNet's open S3 bucket).
- License: CC BY 4.0. `LICENSE.txt` (sha256 `9a78e7f2…0b35fb2`, listed in
  `SHA256SUMS.txt`) is the full text of the "Creative Commons Attribution 4.0
  International Public License". `download.sh` stores it, checks it against
  `SHA256SUMS.txt`, and stops if it is not the CC BY 4.0 text.
- Subjects: 226 anesthetic cases (191 dogs, 35 cats) from a veterinary
  hospital in Seoul, January-September 2026. All timestamps are shifted so
  each case starts at 2000-01-01 00:00:00 UTC, and animal identifiers are not
  released (project README). No human data.

## Selection (pinned in `sources.tsv`)

The project has 241 `.vital` record files (684,849,963 B). The publisher's
`track_inventory.csv` lists every track of every file. The MedibusX `CO2`
waveform exists in 58 files:

- **50.0 Hz: 42 files.** These are the files this recipe collects.
  - Case groups: 5-x: 3, 6-x: 2, 7-x: 4, 8-x: 30, 9-x: 3.
  - Size: 139,240,628 B, 4,142 min of nominal record time.
- **62.5 Hz: 16 files (all 5-x cases).** These are excluded.
  - The sampling rate differs.
  - The storage pattern also differs. A probe of 5-22-3 showed bursts of
    about 10 s every 15 s, a coverage of about 28%.
  - Mixing the two groups would bundle two regimes.

`discover.sh` / `scripts/discover.py` rebuild `sources.tsv` byte for byte
from `track_inventory.csv`, `record_manifest.csv`, `SHA256SUMS.txt` and the
nginx listing of `vital/`. The selection filter is
`device == MedibusX, track == MedibusX/CO2, type == wave, srate_hz == 50.0, unit == mmHg`.
Rows are sorted by filename. Each row pins:

- the exact byte size;
- the publisher's sha256;
- the case id, the segment index and the number of segments in the case;
- the record duration.

`download.sh` re-derives the selection from the pinned publisher CSVs and
requires it to equal `sources.tsv`.

The `Infinity` patient monitor carries no `CO2` track in any file. The
recipe still matches the device by name, because other devices could carry
a `CO2` track.

## Decode (stdlib only, `scripts/vital_co2u16.py`)

A `.vital` file is one gzip stream: `"VITA"`, a u32 version (3), a u16
header length, the header, then packets `[u8 type][u32 len][payload]`. In
these files, all devinfo and trkinfo packets come in the first ~3.4 KB of the
decompressed stream. After them, the rec packets are grouped by track rather
than interleaved by time.

- **Type 9 (devinfo):** `u32 did`, then a length-prefixed type name and an
  optional name and port. The device label is the name, or the type name when
  the name is empty. In the probes, the label `MedibusX` had did 1, 2 or 3,
  depending on the file.
- **Type 0 (trkinfo):**
  - Layout: `u16 tid, u8 rectype, u8 recfmt`, name, unit,
    `f32 mindisp, f32 maxdisp, u32 color, f32 srate, f64 gain, f64 offset,
    u8 montype, u32 did`.
  - The file must have exactly one track named `CO2` whose `did` maps to
    `MedibusX`.
  - That track must read: rectype 1 (wave), recfmt 6 (u16), srate 50.0, gain
    120/4095 (within 1e-12), offset 0, unit mmHg. Its tid varies per file
    (probes: 1, 26, 28, 32, 33, 35, 38, 39, 42).
- **Type 1 (rec):** `u16 infolen, f64 dt, u16 tid`. Data starts at
  `2 + infolen`: `u32 num`, then `num` little-endian u16 codes. All probed
  CO2 packets hold 30 codes (0.6 s).
- **Type 6 (cmd):** a track-order command at the end of the file. It is
  ignored.

Only rec packets with the MedibusX CO2 tid are kept. They are ordered by
`dt` with a stable sort (file order on ties). A packet whose bytes equal an
already kept packet with the same `dt` is skipped as an exact re-emission
(the barcelona-sicu recipe hit this case). Same-`dt` packets with different
bytes are kept and counted. A trailing incomplete packet is ignored and
counted.

The u16 codes are concatenated verbatim, with no gap filling, resampling,
scaling or rounding. Held repeats are native and are not deduplicated. Each
record file becomes one raw little-endian uint16 file:
`samples/<id>/co2_capnogram_code_u16/<file stem>_co2.bin`.

Some cases are split over several files (8-8-1/8-8-2, 8-15-1/8-15-2,
8-26-1/8-26-2). Each file is its own sample: the recipe never concatenates
files. The case id and segment index are kept in the index.

The selftest builds a synthetic `.vital` stream and checks that it decodes
exactly. The stream includes:

- two gzip members;
- a decoy `CO2` float32 track on another device;
- an out-of-order packet, an exact duplicate, a same-`dt` packet with
  different bytes, and a truncated trailing packet;
- negative cases: a missing MedibusX device and a 62.5 Hz track, which must
  both be rejected.

### Burst structure and gap policy (important)

The MedibusX CO2 wave is not continuous in these files. The workstation
link delivers it in **bursts** of contiguous 0.6 s packets, each about
6-12 s long (5-23 packets), separated by gaps of about 90-100 s. In 8
full probe files, coverage (values divided by 50 Hz x the CO2 track span) is
0.079-0.164. A sample is therefore a time-ordered concatenation of short
capnogram snippets, and every burst boundary is a discontinuity. The gaps are
recorded data absence. The recipe neither fills them nor emits timestamps.
`ingest_stats.json` reports `bursts`, `span_seconds` and `coverage` for each
file.

Because of this, the realized volume is about 8% of what the file durations
suggest. Over the 40 kept files, coverage is 0.073-0.120 (median 0.080), with
6-131 bursts per file (2,536 in total).

### Keep rule (re-derived by `verify.sh`)

A record file is emitted only if its CO2 series meets all of these:

- at least 1,500 values (30 s of waveform);
- at least 20 distinct codes;
- at least 5% of codes at or above 683 (20.015 mmHg), meaning an expiratory
  plateau exists;
- the most frequent code below 80% of the sample (the fill guard).

In the probes, the short second segments 8-15-2 (810 values, all code 7) and
8-8-2 (1,650 values, all code 20) are constant, meaning the sensor was idle,
and are dropped. The full build drops exactly these two files and keeps 40.
The kept files have 323-1,016 distinct codes (median 650), plateau shares
(codes >= 683) of 0.20-0.61, mode shares of 0.035-0.29 (median 0.070), zero
shares of at most 0.003, and 0.29-0.70 consecutive held repeats
(value-weighted 0.52). No out-of-order, exactly duplicated, same-dt-different
or truncated packets were found in the 42 files.

## Width honesty

VitalRecorder stores this track as recfmt 6, unsigned 16-bit, with
`gain = 120/4095` and `offset = 0`. Readers such as the `vitaldb` package
convert to mmHg with `code x gain + offset`. The recipe emits the stored
codes unchanged; converting them to float would be a widening. Observed codes
span 0..2456 (0-72 mmHg; per-file maxima 1,001-2,456), within the 12-bit
120 mmHg scale. Consecutive
distinct codes are usually 2-3 apart, because the module's resolution is
coarser than the code lattice.

## Scripts

- `download.sh`:
  - Checks the `sources.tsv` sha256 and does a one-byte liveness GET.
  - Pins `SHA256SUMS.txt` (size and sha256), then fetches `LICENSE.txt`,
    `README.md`, `track_inventory.csv` and `record_manifest.csv`, each
    checked against it.
  - Checks the license text and re-derives the selection.
  - Fetches the 42 files with 3 parallel workers using `curl -C -` into
    `.part` files, with `--speed-limit 1024 --speed-time 120` and no hard
    timeout.
  - Rejects a file unless its size, sha256, gzip VITA magic and header (one
    MedibusX CO2 track with the pinned trkinfo) all check out.
  - Writes `downloads/<id>/download_ledger.tsv`, which includes each file's
    CO2 tid.
- `build.sh`: runs the selftest, then decodes every file and writes the
  samples, `index/<id>/samples.jsonl` (min/max from the stored codes) and
  `filtered/<id>/ingest_stats.json`. It fails if fewer than 20 files are
  kept.
- `verify.sh` (`scripts/verify_co2u16.py`):
  - Re-decodes every file with a separate reader (`gzip.open` plus
    sequential packet reads) and checks its size and sha256.
  - Re-applies the device match, ordering, duplicate and keep rules.
  - Compares sample bytes and index fields, and checks drop counts, stray
    files, the median floor and the manifest totals.
- `discover.sh`: documents and reproduces the selection; it is not part of
  the acquisition path.

## Expected volume

- Download: 139,240,628 B of `.vital` files plus about 279 KB of index and
  provenance files.
- Primary output (realized): 40 samples (one per kept `.vital` file; the
  split cases 8-15-1, 8-26-1/8-26-2 and 8-8-1 contribute one sample per file),
  968,130 uint16 values, 1,936,260 B. Per-sample value counts are
  2,040-54,690 (median 23,385). That is 1.4% of the 139 MB download.

## Nearest families

- `physionet_bcn_sicu_intellivue_capnogram_co2_f32` (accepted) is the same
  modality: a capnogram of human ICU patients from a Philips IntelliVue
  monitor, stored as physical float32 at 62.5 Hz. This recipe differs in
  instrument (Dräger Atlan MedibusX), species (dogs and cats), storage
  (native 12-bit-scale uint16 codes rather than floats) and structure (bursts).
- `vitaldb_solar8000_etco2_mmhg_u8` is an end-tidal CO2 numeric trend, not a
  waveform.
- A builder-side run of `zlsim.py gate` (Strict v2, build of 2026-12-21)
  returned verdict STRONG. The nearest neighbour was
  `wa_fuelwatch_station_daily_ulp_price_u16` at fdist 0.4175 (threshold 0.15).
  There were no fill, interleave or sibling-clone warnings, and the series
  mode share is 0.093.

## Not collected

The following are not collected: MedibusX AWP (airway pressure wave),
ETCO2/INCO2/RR_CO2 numerics and other workstation numerics, SNUADCM
ART/ECG_II/PLETH waveforms, Infinity monitor numerics, and the 62.5 Hz CO2
group. This recipe is the 50 Hz MedibusX capnogram only.
