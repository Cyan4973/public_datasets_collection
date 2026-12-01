# DARPA Invisible Headlights broadband-SWIR raw frames uint16 development

## Outcome

Accepted `darpa_ih_bbswir_ingaas_frames_u16`: raw 12-bit digital counts from the vehicle-mounted broadband short-wave-infrared (BBSWIR) camera of the DARPA Invisible Headlights off-road dataset, April 2021 campaign (`IHTest_202104_DistStA`). Each sample is one mid-sequence camera frame of one collect, stored as native little-endian uint16.

This is a new source and spectral band within the known 16-bit camera-frame modality. It is not a new modality, because the local corpus already has visible/NIR CMOS frames (`tumvi_euroc_1024_cam_frames_u16`), LWIR thermal (`zenodo_flir_vue_iceberg_thermal_u16`) and UAV NIR raw frames (`cirad_cocoa_p4m_nir_raw_frames_u16`). The driver's zlsim measurement gives OK: the nearest family is `nasa_heasarc_batse_cont_counts_i16` at distance 0.0763 with compression loss 0.234, so no existing family is compression-equivalent.

## Source and rights

- Source: AWS Open Data bucket `s3://ihdataset-01` (us-east-2), managed by Kitware. The objects were last modified 2024-05-02.
- Scope: 45,941 keys under `IHTest_202104_DistStA/`, of which 388 are BBSWIR `.raw`/`.hdr` pairs in 29 Path folders (369 distinct Path/Step scenes).
- Pinning: each object is pinned by key, size and S3 ETag in `scripts/selection.tsv`. `download.sh` checks the status, ETag and `Content-Range` of every response against those pins.
- License: CC BY 4.0 plus Distribution Statement A ("Approved for public release. Distribution is unlimited."). The text is in the AWS registry entry `datasets/darpa-invisible-headlights.yaml`, which covers ARN `arn:aws:s3:::ihdataset-01`, and is repeated under "Attribution" on <https://www.kitware.com/darpa-headlights-dataset/>.
- Citation: Yellin et al., WACV 2024, as the registry requests.

## Shape and conversion

Each collect is an ENVI Standard pair. The header declares `samples = 1280`, `lines = 1024`, `data type = 12`, `interleave = BSQ`, `byte order = 0` and `header offset = 0`, and the object size equals bands × 2,621,440.

- **Natural record:** one camera frame, which is one BSQ band.
- **Which frame:** for each selected collect the recipe range-reads exactly band `k = bands//2` and writes it unchanged as row-major (y, x) LE uint16. That is 1,310,720 values per sample. Within a collect, consecutive frames differ only by temporal noise, so one frame per collect is the right granularity.

Selection (`scripts/discover.py`, documentation only):
- One collect per (Path, Step), the lowest passing Collect number.
- Only collects on the native dense 12-bit code lattice are kept. Excluded:
  - digitally gained collects, with code gaps of about 2, 3.4 or 25–30 DN;
  - saturated collects, with more than 1% of pixels at 4095;
  - dark or flat collects.

`build.sh` re-applies full-frame tests on local files only:
- more than 2% of pixels at 4095
- more than 1% zeros
- a mode above 20%
- p99−p1 below 20 DN
- dense occupancy below 0.90

On this build it skipped nothing.

The sensor is undocumented upstream: the headers say `sensor type = Unknown`. "InGaAs" in the dataset ID is the usual BBSWIR detector technology and is not confirmed by the source. The 12-bit depth is inferred from the data, which clip at 4095 and never exceed 0x0FFF.

## Accepted output

- Frames selected: 169. Frames emitted: 169. Skipped: 0.
- Path folders: 20. Frames per Path: 24→28, 15→25, 17→21, 19→17, 29→15, 2→14, 31→11, 35→10, 9→8, 10→8, 16→2, 34→2, and 1 each in Paths 0, 1, 13, 18, 21, 23, 25, 37.
- Primary values: 221,511,680. Primary bytes: 443,023,360. Every sample is 1,310,720 values (2,621,440 B).
- Download: 443.2 MB of frame ranges plus 234 KB of headers, out of 111.9 GB of source objects.
- Value range: 0–4095. Per-frame p1 176–1087, p99 230–3547, median of medians 717. Distinct codes per frame 144–3805.
- Fill and saturation: largest mode fraction 0.038. 67 frames contain some 4095 pixels, at most 0.05% of a frame. 13 frames contain 1–5 zero-valued pixels each (dead pixels). The recipe's manifest and README say 15; the index shows 13.
- Aggregate SHA-256 of the samples concatenated in index order: `a52fe16278b924064416808cc141a5a8c9a9167331d26fad439dac53998d6ab4`

**Diversity caveat.** The upstream documentation says that "some paths were collected without moving the vehicle for an extended period of time". Path31 Steps 14–24 (11 frames) are one stationary view under fading light: mean signal falls from about 1780 to about 300 DN, and the header descriptions name `Path31_Step0_Collect15..25`. Path35 Steps 10–13 (4 frames) and Path24 Steps 25–26 (2 frames) are also static.

These are independent captures, not copies. Linear-fit residuals are 23–42 DN and no pixel is identical between frames. At thumbnail correlation r>0.98 the 169 frames form 155 distinct views; the median pairwise correlation is 0.03.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it from `/tmp/autocollect/<id>/`; exit 0, `verified frames=169 skipped=0 paths=20 primary_bytes=443023360`.
- `build.sh`: confirmed it uses only `.data/downloads/<id>/`. The download log shows `semantic_check=ok` for 169 headers and frames.
- Bytes, on 20 frames (one per Path) with stdlib `array`/`struct`:
  - bitwise OR is 0x03ff to 0x0fff;
  - LSB parity is 0.50 and the low two bits are evenly spread at 0.25;
  - dark pedestal is about 180–200 DN;
  - no telemetry in the first or last rows;
  - order-0 entropy 7.5–11.1 bits, delta entropy 5.7–8.6 bits, zlib ratio 0.50–0.76.
- Lattice, on all 169 frames: histogram comb index 0.92–1.35 (Poisson-like) and code coverage in [p1,p99] of at least 0.9988, so no gained or rescaled frames are mixed in.
- Duplicates: no duplicate payload sha256 or raw ETags. Thumbnail-correlation clustering over all 14,196 pairs found the static groups described above. Path35 frames whose headers name Path34 files are not Path34 scenes (r ≈ 0).
- Rights: I fetched the registry YAML and the Kitware page myself. Both state CC BY 4.0 plus Distribution Statement A for the bucket. No credentials appear in any script.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries returned no prior DARPA IH or SWIR-camera family, locally or downstream. zlsim OK, nearest 0.0763.
