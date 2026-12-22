# IMAGE FUV WIC K0 raw pixel frames (int16)

Native `CDF_INT2` `WIC_PIXELS` frames from NASA IMAGE's Far Ultraviolet
Wideband Imaging Camera (WIC), key-parameter product `im_k0_wic`
(SPDF/CDAWeb, DOI 10.48322/ckgq-x390). Each sample is one ~2-minute
(124 s) spin snapshot: a 256x256 stored raster of raw camera digital
words, imaging Earth's auroral oval and dayglow in the N2 LBH band
(140-190 nm) from high elliptical orbit.

## Scope

- 18 whole daily CDFs, three per year, from July 2000 to October 2005
  (the mission ended in December 2005): 20000710, 20000905, 20001101, 20010414,
  20010815, 20011229, 20020305, 20020630, 20021230, 20030703, 20030919,
  20031231, 20040313, 20040624, 20040921, 20050115, 20050710, 20051001.
- From each day, 160 eligible snapshots evenly spaced over the day
  (consecutive kept frames are about 3 spins apart). The output is
  2,880 frames x 131,072 bytes = 377,487,360 bytes.
- The download is 1,223,936,194 bytes (18 files). Whole files are fetched so
  that each can be checked against its pinned S3 ETag.
- Only WIC is used. The IMAGE SI-12, SI-13 and EUV imagers are different
  regimes and are not mixed in.

## Source and license

- Files: NASA HDRL anonymous S3 mirror of SPDF
  (`gov-nasa-hdrl-data1/spdf/cdaweb/data/image/fuv/wic_k0/<year>/`), which
  the product's SPASE record lists as a HelioCloud access point. The origin
  host `spdf.gsfc.nasa.gov` timed out through the collection proxy.
- License: CC0-1.0. The SPASE record
  `spase://NASA/DisplayData/IMAGE/FUV/WIC/PT124S` puts AccessRights Open and
  Rights CC0-1.0 inside the product's own AccessInformation blocks (the SPDF
  CDF access with ProductKey IM_K0_WIC, HAPI, HelioCloud), with the note
  "CC0 1.0 Universal is the Creative Commons license applicable to all
  publicly available NASA Heliophysics data products". DataCite
  10.48322/ckgq-x390 also lists `cc0-1.0`. The CDF `Rules_of_use` attribute
  is empty. Acknowledge the PI (S. B. Mende, UC Berkeley SSL) and SPDF.

## Format and decode

The files are single-file, uncompressed CDF v2.6 (magic `CDF26002 0000FFFF`)
in network byte order. Every variable is an rVariable (25 rVars, no
zVariables), with rDimSizes 256x256 at GDR+60. `scripts/cdf26r.py` is a
pure-stdlib reader that walks CDR -> GDR -> rVDR chain -> VXR tree (nested
and chained VXRs) -> VVRs:

- The CDF library pre-allocates VVR blocks past the last written record. For
  example, a 12-record file has a VVR sized for records 1..255. The reader
  checks that the allocation fits and then clips at MaxRec.
- Compressed CDFs, CPR/CVVR records and sparse records are hard errors. None
  occur in the probed files.

`scripts/selftest_cdf26r.py` runs at the start of `build.sh` and checks the
reader on synthetic rVariable CDFs.

Conversion: each selected record of 131,072 bytes is unpacked as 65,536
big-endian int16 values in stored row-major order and written as
little-endian int16. Nothing is cropped, rescaled or reordered.

## Eligibility rule

A record is eligible only if it passes all of these checks. `selection.tsv`
gives reject counts per file.

| Check | Reason |
|---|---|
| `HV_MCP >= 1000 V` | Whole days (e.g. 20011004, 20020402, 20021002, 20030327) and short ramps at day edges have the MCP high voltage off (0-10 V) or ramping (~314-333 V). Those frames are dark bias frames (median ~400-500, max ~650), a different regime. |
| `DATA_QUAL == 1` | This is the only value found in all probed records from 2000 to 2005. The rule keeps it as a guard. |
| EPOCH inside the file's UTC day and strictly increasing | |
| No negative pixel | No -32768 (FILLVAL) was found in any of the 18 days. All negatives are small clusters (1-59 px per frame, values -21,000..-32,767) inside the brightest dayglow, next to pixels at ~30,000-32,700: int16 wraparound of over-range values. Such frames are dropped whole, which slightly under-samples the brightest dayglow frames (e.g. 243/540 records of 20000710, 170/596 of 20000905, 0-66 on most later days). |
| No all-zero row | Telemetry losses appear as all-zero blocks of 16 rows, not as FILLVAL. This check also drops all-zero frames and the April-May 2000 commissioning frames, which alternate between half frames. |
| At least 256 distinct values | Rejects degenerate frames. |

## Notes for review

- **Zero wedge.** Every stored frame has a fixed zero wedge on the left edge,
  about 11 columns wide at the top and 4 at the bottom (~1,930 px, ~3%).
  It lies outside the camera field and is kept as part of the native layout.
  The build output shows the wedge in every frame from 2000-11-01 on (2,560
  frames with min 0). The 2000-07-10 and 2000-09-05 frames (320) have no
  zero wedge (frame minimum ~450-545), so the masking of that region in
  ground processing seems to start in late 2000. Pixel values are the same
  raw digital words in both cases.
- **Values above VALIDMAX.** The CDF declares VALIDMAX 16384, and the card
  described the data as "14-bit", but bright dayglow frames go above it:
  some frames have hundreds of pixels between 16,384 and ~32,700. I
  inspected these pixels and they are spatially smooth, continuing their
  neighbours (e.g. rows of 20,000-22,000 next to 19,000). That is real
  signal, not bit errors, so they are kept. Only negative values are treated
  as invalid: they are wrapped over-range pixels (see the eligibility table).
- **Value distribution.** Typical frames have an offset/background of a few
  hundred DN and a median of ~300-700 on night-side views. Frames dominated
  by the dayside disk have medians of ~5,000-9,000.
- **Strict v2.** `zlsim.py gate` on the full build output (2,880 frames):
  verdict OK, best_bf 1.909 (top op zl.sparse_num), gap -1.32%. Nearest
  family `canoe_ouster_os1_128_ambient_nir_u16` (fdist 0.274, d_bf 0.20),
  then `em300_d_range_u16` (fdist 0.283). No clone, no sibling clone. The
  TRACE/IRIS/HMI i16 frame families were not among the 10 nearest.
- **Auxiliary data.** EPOCH, HV_MCP and the source record number are kept per
  sample in `samples.jsonl` (no auxiliary series files).

## Scripts

- `discover.sh`: re-lists the bucket and re-checks the pins in `sources.tsv`
  (metadata only). It also records why these days were chosen.
- `download.sh`: resumable `curl -C -` with stall detection. It checks size,
  S3 ETag (single-part MD5 or multipart MD5 with 8 MiB parts) and CDF magic,
  then runs `wic_k0.py validate`, which does a full structural parse and
  requires at least 80 eligible frames per file.
- `build.sh`: runs the self-test, then `wic_k0.py build`. It writes the
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/selection.tsv`.
- `verify.sh`: runs `verify_wic.py`, which has its own re-implementation of
  the rule and the pick. It byte-compares every sample against the CDF and
  checks the index fields, duplicates, degeneracy, floors and manifest totals.
