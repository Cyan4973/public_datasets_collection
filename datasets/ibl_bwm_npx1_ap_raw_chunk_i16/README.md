# IBL Brain-Wide Map raw Neuropixels 1.0 AP-band voltage (int16)

Raw SpikeGLX action-potential-band voltage from 22 Neuropixels 1.0 probe
insertions recorded by 11 International Brain Laboratory (IBL) labs. Each
sample is one native 1-s mtscomp chunk (384 sites x 30,000 samples, int16) from
the middle of one insertion's recording.

## Source and license

- Bucket: `ibl-brain-wide-map-public` (AWS Open Data, us-east-1, anonymous
  HTTPS at `https://ibl-brain-wide-map-public.s3.amazonaws.com/`).
- License: the AWS Open Data Registry entry
  (<https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ibl-brain-wide-map.yaml>)
  says `License: CC-BY 4.0` for "Project data in public bucket,
  arn:aws:s3:::ibl-brain-wide-map-public". Cite International Brain
  Laboratory et al., *A brain-wide map of neural activity during complex
  behaviour*, Nature 2025, doi:10.1038/s41586-025-09235-0.
- Material: mouse extracellular electrophysiology. No human or personal data.

## Material

SpikeGLX writes each Neuropixels probe's AP band (hardware high-pass, 30 kHz) as
interleaved int16 frames of 385 channels: 384 recording sites plus one digital
sync word. On Neuropixels 1.0 the ADC is 10-bit, so values span [-512, 511].
At gain 500 with a +/-0.6 V range, one code is 2.34 uV. IBL stores each
recording compressed with [mtscomp](https://github.com/int-brain-lab/mtscomp):

- `.ap.cbin` holds one independent zlib stream per chunk of 30,000 samples (1 s).
- `.ap.ch` is a JSON chunk table (`chunk_offsets`, `chunk_bounds`,
  `do_time_diff`, `chunk_order`, ...).
- `.ap.meta` is the SpikeGLX metadata.

Inside a chunk, the int16 buffer is channel-major (`chunk_order: "F"`). Each
channel block stores its first sample followed by successive differences
(`do_time_diff: true`).

## Why one chunk per insertion (bounded subset, protocol rule 7)

The natural record is one insertion's AP recording, about 1 to 1.7 h long. The
22 selected cbins weigh 30.7 to 57.4 GB each, 928 GB in total, far above the
1 GB cap. The bounded unit is the format's own independently decodable block:
one mtscomp chunk. We take exactly one chunk per insertion, at a fixed relative
position (`k = n_chunks // 2`, the middle of the recording, never the possibly
short last chunk), and never several chunks from one recording. So every sample
comes from a different insertion and animal. Only that chunk's bytes are
fetched, about 8 to 10.6 MB per insertion.

## Insertion selection (`scripts/discover.py`, `sources.tsv`)

The selection is deterministic. Listings use S3 `list-type=2` with delimiters
and never a full-lab listing:

1. Labs come from the prefixes under `data/`, sorted. `registration/` and
   `resources/` are excluded.
2. Subjects are taken in sorted order. Each subject's keys are listed with
   `delimiter=/raw_ephys_data/`, so each session with raw ephys collapses to one
   prefix.
3. Sessions are visited newest date first. Only `raw_ephys_data/probe00/` is
   used, and it must hold exactly one `ap.cbin`, `ap.ch` and `ap.meta`.
4. Gates on `.meta`:
   - `typeThis=imec`
   - `imDatPrb_type=0` (Neuropixels 1.0; the probe part numbers are
     PRB_1_4_0480_1 and its commercial variant PRB_1_4_0480_1_C)
   - `nSavedChans=385`, `snsApLfSy=384,0,1`
   - `imSampRate` within 1 Hz of 30 kHz (IBL stores calibrated rates such as
     30000.39 Hz)
   - `imAiRangeMax=0.6`
   - imroTbl header `(0,384)` and AP gain 500 on all 384 rows
5. Gates on `.ch`:
   - zlib, int16, 385 channels, time-diff only, chunk order F, version 1.0
   - last offset equals the cbin size
   - total samples x 770 equals the meta `fileSizeBytes`
   - chunk `n_chunks // 2` spans exactly 30,000 samples
6. The first qualifying session of each subject is taken. Each lab stops at two
   subjects.

Result: 22 insertions, 2 per lab, from angelakilab, churchlandlab_ucla,
cortexlab, danlab, hausserlab, hoferlab, mainenlab, mrsicflogellab,
steinmetzlab, wittenlab and zadorlab, recorded 2019-12 to 2023-08.
churchlandlab yields none: its metas predate the `imDatPrb_type` key, so they
fail the strict probe-type gate. Many sessions in the bucket publish only the
`.ch`/`.meta` without a cbin; those are skipped. `discover_20261216.log` records
every skip and reject. `sources.tsv` pins for each insertion:

- the exact object keys and sizes
- the `.ch`/`.meta` SHA-256
- the whole-file `sha1_compressed` (absent from the two cortexlab `.ch` files)
- the chunk index and byte/sample ranges
- the probe part and serial number

The bucket's sessions are IBL standardized-rig recordings. The rule does not
check membership in the 2025 BWM release list (the parquet caches are not
stdlib-decodable), so some picks, e.g. the wittenlab `dop_*` subjects, may
belong to other IBL projects on the same rig and probe line.

## Scripts

- `download.sh`:
  1. runs the decoder self-test and a one-byte liveness GET
  2. fetches each `.meta` and `.ch` and checks their sizes and SHA-256
  3. range-GETs exactly `[chunk_offsets[k], chunk_offsets[k+1])`
  4. validates the chunk with `ibl_ap.py validate-download`: sidecar gates and
     the pinned chunk table, exact compressed length, exact inflated length
     385 x 30000 x 2, every reconstructed neural value inside [-512, 511], and
     at most 38 constant sites

  A failing payload is deleted and the run aborts. The script writes
  `chunk_sha256.tsv`. Expected download: 197,011,239 bytes.
- `build.sh`: works from local files only. It inflates each chunk, takes the
  per-channel running sum, drops channel 384 (sync) and writes
  `samples/ibl_bwm_npx1_ap_raw_chunk_i16/ibl_npx1_ap_band_voltage_i16/<lab>__<subject>__<date>__<number>__probe00_chunkNNNNN.bin`
  (384 x 30000 int16, little-endian, channel-major) plus
  `index/ibl_bwm_npx1_ap_raw_chunk_i16/samples.jsonl`.
- `verify.sh`: works independently of the build path. It re-inflates with a
  streaming decompressor, unpacks with `struct`, and checks that each stored
  site's first differences reproduce the source diff stream exactly (the
  inverse of the build). It also checks the 10-bit range, sizes, index fields,
  SHA-256 and non-degeneracy, and that no sample payload is duplicated and no
  subject repeats. It expects 22 samples and 506,880,000 bytes.

All three scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/ibl_bwm_npx1_ap_raw_chunk_i16/`. The decoder is pure-stdlib
Python (`zlib`, `array`, `itertools`, `struct`). Its self-test runs a synthetic
mtscomp round trip and checks that out-of-lattice values, corrupt streams, C
order and bad metas are rejected.

## Output

| series | samples | values/sample | bytes |
| --- | --- | --- | --- |
| `ibl_npx1_ap_band_voltage_i16` (primary, native int16) | 22 | 11,520,000 | 506,880,000 |

Caveats:

- Site 191 is the Neuropixels 1.0 internal reference site and is near-flat
  (about -39..-5 in the probed session). It is kept native.
- The channel-major layout is the mtscomp storage order, not SpikeGLX's
  time-interleaved `.bin` order.
- The LF band is a different regime (2.5 kHz, gain 250) and is excluded.
