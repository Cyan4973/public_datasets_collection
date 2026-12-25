# CFC26 ARIS 1800 sonar frames: raw echo-intensity plane (uint8)

Native 8-bit echo intensities from Sound Metrics ARIS 1800 acoustic cameras in
96-beam mode, watching salmon fish passage at three river sites. The frames
come from the Caltech Fish Counting 2026 benchmark (CFC26, CaltechDATA
[c4y7r-zrc03](https://data.caltech.edu/records/c4y7r-zrc03),
doi:10.22002/c4y7r-zrc03, CC BY 4.0). Each sample is one sonar frame in native
polar geometry: H range samples (1172-1260; Dungeness 1172-1185, Chemainus
1236-1237, Elwha 1238-1260) x 96 beams, row-major as stored.

- Series `aris1800_raw_echo_frame_u8`: primary, `uint8`, one sample per frame.
- Sites: Dungeness (WA, Mar-Apr 2022, 5 clips), Chemainus (BC, Oct 2023),
  Elwha (WA, 2018 season). These are the CFC26 sites where every clip is
  `camera_type = ARIS1800_96`.
- Selection: every 3rd frame (source frame index % 3 == 0).

## Realized scope

1405 samples, 166,270,272 bytes, 100 clips. No frame was skipped for metadata
mismatch, degeneracy or duplication (`filtered/<id>/ingest_stats.json`).

| site | frames | clips | source recordings | dates | H |
|---|---:|---:|---|---|---|
| Dungeness | 270 | 5 | 5 of the 6 in metadata (the 2022-02-23 one has no frames in the tar) | 2022-03-05 to 2022-04-14 | 1172-1185 |
| Chemainus | 302 | 20 sub-clips | 11 of the 12 recordings | 17 and 19 Oct 2023 | 1236-1237 |
| Elwha | 833 | 75 | 70 of the 208 hourly recordings | 2018-07-09 to 2018-07-30 | 1238-1260 |

Acquisition settings of the recordings used, from their metadata JSONs:

| site | window start | window length | range-sample spacing | frame rate | median modal code |
|---|---|---|---|---|---:|
| Dungeness | 1.42 m | 20.16-20.23 m | 1.71-1.72 cm | 5.26-5.27 Hz | 68 |
| Chemainus | 0.68 m | 11.78 m | 0.95 cm | 3.0 Hz | 33 |
| Elwha | 0.67-0.68 m | 14.36-14.62 m | 1.16-1.18 cm | 7.51 Hz | 119 |

Gain/TVG settings differ by site, so intensity levels differ on the same 8-bit
ARIS DN scale. Elwha has about 0.5 % saturated 255s. Frames use about 190-255
distinct codes (per-site medians 204, 212 and 234).

## Source and access

The record JSON gives the licence (`metadata.rights = cc-by-4.0`) and file
sizes. Its download links redirect (302) to the Open Storage Network bucket
`https://caltech1.osn.mghpcc.org/cfc26`, which the record description also
advertises. Access is anonymous HTTPS only.

| resource | bytes | how |
|---|---:|---|
| `record.json` (API) | ~35,500 | GET; rights and sizes checked |
| `metadata.tar.gz` | 1,157,457 | GET; MD5 `e88c0b6b...` from the record |
| `frames_unwarped_3_channel_dungeness.tar` | 182,169,600 | whole, resumable; MD5 = single-part ETag `2e80b83d...` |
| `chemainus.tar` | 24 x 8,388,608 | range GETs with `If-Match` ETag `d2c20d11...-697` |
| `elwha.tar` | 72 x 8,388,608 | range GETs with `If-Match` ETag `30e11e49...-4871` |

The expected download is about 988.7 MB. The unwarped tars of Chemainus
(3.65 GB) and Elwha (25.5 GB) are too large to fetch whole. A prefix would
cover only 2-3 of their clips. Instead, 8 MiB windows are spread evenly over
each archive at offsets `floor(floor(k * size / N) / 512) * 512`. The plan is
pinned in `scripts/windows.tsv`, and every script checks it against the
computed plan. `windows.tsv` also holds the sha256 of every window, taken
from the first download. Download, build and verify enforce these pins.

## Format and the channel question

The tars are GNU format (`ustar  ` magic). Each clip has a directory entry,
and every frame member is preceded by a `././@LongLink` entry. Members are
`<site>/<clip>/<clip>_<6-digit frame>.png`, 8-bit RGB (colour type 2),
non-interlaced. Most rows use Paeth, some use Sub and Up.

CFC26 only says the frames are "a derived 3-channel representation
constructed from raw sonar frames". The layout is the CFC22 Baseline++ one,
from `CFC/convert.py` in github.com/visipedia/caltech-fish-counting:

- R = `frames[i] / 255` written back as uint8, i.e. the raw frame. In float32
  this round-trips all 256 codes exactly (checked).
- G = 5x5 Gaussian blur, minus the clip-mean blurred frame, divided by the
  clip's max |value|, mapped to (x + 1) / 2 x 255, so it centres on 127.
- B = |G[t+1] - G[t]|.

The author probe confirmed this on 11 consecutive Dungeness pairs: B[t]
equals |G[t+1] - G[t]| within 1 on 100.0 % of pixels (correlation 0.998). The
naive test "B = |R[t] - R[t-1]|" fails (correlation 0.08), as expected,
because B is built from blurred, normalised frames. The build repeats the
identity check on the first kept frame of every clip in every unit, and fails
if fewer than 99 % of pixels match or mean(G) falls outside [100, 155]. Only R
is emitted. G and B are derived visualisation planes.

The raster is the native grid. For every used recording the metadata has
`unwarped_shape[0] == samplesperbeam` and `framesize == samplesperbeam x 96`,
so the PNG raster is the native ARIS beam x sample grid with no range
resampling.

## Build

`build.sh` (local files only) runs the self-test, then the download checks,
then:

1. Walk each unit's tar headers. The Dungeness tar is walked whole and must
   end on the end-of-archive blocks. Each window resyncs on its first valid
   LongLink or directory header and stops at the first member that is not
   completely inside the window, so the truncated tail is dropped. Only
   typeflags `5`, `L` and `0` are accepted.
2. Keep members with frame index % 3 == 0.
3. Match the clip to its metadata JSON. Require `camera_type = ARIS1800_96`,
   PNG width 96 and height = `unwarped_shape[0]`, within 1000-1400.
4. Decode the PNG strictly, keeping channel 0 only. Write it unchanged to
   `samples/<id>/aris1800_raw_echo_frame_u8/<site>/<clip>/<frame>.u8`.
5. Skip and list frames with fewer than 16 distinct codes, a modal code above
   90 %, or an R plane that duplicates an earlier one. If more than 5 % of
   candidates are skipped, the build fails.

Skipped frames, per-unit counts and channel-check results go to
`filtered/<id>/ingest_stats.json`. The index has one row per sample: the
standard fields plus `sample_shape`, site, clip, frame index, metadata stem,
tar member name, absolute member offset, min, max and sha256.

## Verify

`verify.sh` runs the self-test, then re-walks every unit and re-derives the
selection. It decodes each selected PNG with an independent full-RGB
flat-buffer decoder (not `cfc_png.py`), takes the R plane and byte-compares
it with the sample. It also checks every index field, the sample tree against
the index, all three sites present, at least 30 clips, the median sample
size, code diversity, and the manifest `sample_count` and `total_size_bytes`.

## Caveats

- Consecutive frames are strongly correlated (3.0-7.5 Hz). Taking every 3rd
  frame in short windows still leaves neighbouring kept frames similar. The
  spread over many windows (many clips and recording hours) is the main
  source of diversity.
- Range-window length varies by site and recording, so H varies (1172-1260: Dungeness
  1172-1185, Chemainus 1236-1237, Elwha 1238-1260).
  Beam count, instrument model and generation process are fixed.
- That R holds the native ARIS codes, unmodified, is inferred from the
  published CFC22 conversion code and the B/G identity. CFC26 does not
  document its export beyond "derived 3-channel representation".
