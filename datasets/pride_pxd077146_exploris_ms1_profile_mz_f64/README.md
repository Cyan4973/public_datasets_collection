# PRIDE PXD077146 Orbitrap Exploris 240 MS1 profile m/z (float64)

One sample per MS1 **profile** spectrum: the native float64 `m/z array`
(MS:1000514) exactly as stored (base64 + zlib) in ProteoWizard mzML, from two
whole LC-MS/MS runs of CC0 PRIDE project
[PXD077146](https://www.ebi.ac.uk/pride/archive/projects/PXD077146)
(Cryptococcus Wcp1-FLAG affinity purification, Thermo Orbitrap Exploris 240).

## Source and license

- PRIDE v3 project record: `"license" : "Creative Commons Public Domain (CC0)"`,
  instrument `orbitrap`, published 2026-05-16. `download.sh` re-fetches the record
  and fails unless the license value is exactly that string.
- Files: `https://ftp.pride.ebi.ac.uk/pride/data/archive/2026/05/PXD077146/`
  (anonymous HTTPS, range-capable). PRIDE publishes no checksums. Each run is
  pinned by its byte size (PRIDE files API) **and** by the SHA-1 that ProteoWizard
  embeds in the indexedmzML `<fileChecksum>`. `download.sh` recomputes that SHA-1
  over the file through the `<fileChecksum>` tag; the convention was checked on an
  existing ProteoWizard file. It also checks that every spectrum-index offset points
  at the matching `<spectrum>`.

| run | bytes | spectra | embedded SHA-1 |
|---|---|---|---|
| CJT_FLAG_PH5_1.mzML | 753,822,517 | 31,749 | 025b27dddd6fbde22312378ae2b9901c14cae4b2 |
| CJT_FLAG_PH7_1.mzML | 653,129,113 | 29,279 | 359600b186bd439f1a38d7505bcc0c412c98bb6c |

Selection: replicate 1 of the FLAG bait at each of the two pH conditions. The
project has 12 mzML runs: FLAG and mCherry baits × pH 5/7 × 3 replicates. The two
FLAG runs realize 792 MB of primary output; the mCherry runs are larger (~515 MB of
MS1 m/z each by the spectrum-index probe), so a third run would exceed the 1 GB cap.

## What is emitted

- Kept: ms level 1, `MS1 spectrum`, `positive scan`, `profile spectrum`,
  filter `FTMS + p NSI Full ms [350.0000-1800.0000]` (R = 60,000). Any MS1 spectrum
  that does not match is a fatal error, so the material stays one homogeneous
  regime.
- Skipped: all MS2 spectra (`FTMS + c ... hcd30`, centroid peak lists of
  float32-exact values). They are a different material.
- Dropped: intensity arrays. They are declared 64-bit but hold float32-exact widened
  detector counts (~50% zeros), so emitting them as f64 would be a gratuitous width
  mirror. They are decoded only to validate them.
- Array declarations must be exactly {64-bit float, zlib, m/z|intensity}. Numpress,
  32-bit, uncompressed or unknown accessions are fatal. Decoded length must equal
  `defaultArrayLength`, and m/z must be finite, inside [100, 2500] and strictly
  increasing.
- Output: `samples/<id>/exploris_ms1_profile_mz_f64/<condition>_spectrum_<index>.bin`,
  raw little-endian float64. The index rows also record source file, native id,
  spectrum index and scan start time (minutes).

## Is a profile m/z array just a coordinate axis?

It is the stored source field (the MS:1000514 m/z array of each profile spectrum),
not a locally generated axis. The Thermo profile export that msconvert writes keeps
only the FT sampling points that support signal, plus flanking zero-intensity
points. Each array is therefore runs of near-equally spaced points: spacing is about
1.94e-3 Th at m/z 346 and grows smoothly with m/z. These runs are separated by gaps
between signal regions, so each array encodes that scan's peak support.

Probe facts (97 MS1 spectra from the head and middle of CJT_FLAG_PH5_1):

- 0 of 1,058,638 values are float32-exact.
- Consecutive MS1 scans share **no** exact m/z value, because per-scan mass
  calibration shifts the whole grid (first values 346.51868, 346.51851, 346.51850,
  ...).
- Array length tracks the chromatography (2,500-25,500 points in the probe, with
  180-1,400 gaps per scan); see the realized distribution below.

The structure is still highly regular: delta-of-delta is near zero inside runs, and
windows recur at similar m/z in neighbouring scans. That regularity is the
compression-relevant signal. Build and verify fail if the median shared-value
fraction between consecutive scans exceeds 0.5 (a fixed-axis degeneracy) or if more
than 1% of the values are float32-exact.

## Realized build

| run | spectra | MS1 profile samples | m/z values |
|---|---|---|---|
| CJT_FLAG_PH5_1 | 31,749 | 11,005 | 52,935,603 |
| CJT_FLAG_PH7_1 | 29,279 | 12,476 | 46,108,371 |
| total | 61,028 (37,547 MS2 skipped) | **23,481** | 99,043,974 (792,351,792 B) |

- Values per sample: min 138, p10 387, p25 925, median 1,818, p75 6,222, p90 11,025,
  max 34,769. No empty MS1 spectra.
- Length follows the gradient. Loading/wash and late segments have few MS2 triggers, so
  MS1 cycles are fast and scans are short (hundreds to ~2,000 points; ~2,000 MS1 scans
  per 10 min). Mid-gradient (30-60 min) scans hold 10,000-22,000 points, with only
  ~250-1,100 MS1 scans per 10 min. Every scan is kept; there is no length filter.
- 0 of 99,043,974 values are float32-exact. The fraction of values shared exactly with
  the previous MS1 scan has median 0.0 and max 0.054. m/z range 346.516-1818.233.

## Breadth (Strict v2, full build)

`zlsim.py gate` on the realized output: verdict **OK**, not redundant, no sibling
clones. Own best_bf 2.64 (top op `zl.delta_int`), production gap -4.0%. Nearest
families:

| family | fdist | d_bf | c_top3 | clone? |
|---|---|---|---|---|
| metabolights_mtbls12824 centroid m/z f64 | 0.151 | 0.60 | 0.60 | no |
| dandi_000021 spike times f64 | 0.158 | 0.26 | 0.29 | no |
| tr_train:sao_sra0_sharded | 0.175 | 0.044 | 0.50 | no |

The 97-array probe, which over-represented gradient-start scans, gave best_bf 3.19.
The centroid m/z family compresses to 1.45, so the two m/z families differ in bytes.

## Scripts

- `download.sh`: license and size gates, a liveness range GET, then a resumable curl
  of each run (`-C -`, speed-limit/speed-time, no `--max-time`). On the `.part` file
  it runs `scripts/pride_ms1_profile.py validate`: size, embedded and recomputed
  SHA-1, index offsets, and a full regex-decoder pass applying the spectrum policy.
  Only then is the `.part` renamed. A `.part` that fails validation is kept, so a
  recipe fix does not refetch it.
- `build.sh`: runs the synthetic self-test, then extracts with the ElementTree
  decoder. Writes samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/spectrum_stats.json`.
- `verify.sh`: re-decodes with the independent line-streaming regex decoder and
  re-applies every check (floors, the 1 GB cap, constant series, duplicates, the
  float32-exact and fixed-axis guards). It then compares every index row, sample
  SHA-256, the directory listing and the manifest totals.
