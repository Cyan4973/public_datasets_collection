# NCBI SRA PRJNA281410 — PacBio RS II per-base inter-pulse frames (PreBaseFrames), uint16

Raw PacBio RS II polymerase kinetics: for every base the RS II primary
analysis called in a zero-mode waveguide (ZMW), the number of 75 Hz camera
frames between the end of the previous pulse and the start of that base's
pulse (inter-pulse duration, IPD). Read straight from the native
`/PulseData/BaseCalls/PreBaseFrames` uint16 dataset of the original
`bax.h5` files that NCBI SRA keeps for each run. One sample = one ZMW
polymerase read.

## Scope

- Experiment SRX997815 of BioProject PRJNA281410 (Fang lab, Mount Sinai):
  *E. coli* O104:H4 str. C227-11, native DNA, 250 bp SMRTbell library,
  P5-C3 chemistry, PacBio RS II, 180-minute movies.
- All 8 SMRT cells of that experiment: SRR1980027 … SRR1980034. For each
  cell, the `p0.1.bax.h5` part (holes 0–54,493 of the cell's 3 parts).
- Per cell, the first 1,500 ZMWs in hole order with `HoleStatus == 0`
  (SEQUENCING), `ZMWMetrics/Productivity == 1` (productive, single
  polymerase) and `NumEvent >= 1000`. Last selected hole numbers are
  2,032–2,641.
- Realized: 12,000 samples, 194,293,952 values, 388,587,904 bytes. Per-ZMW
  lengths span 1,002 to 45,937 base calls (median 15,557; p10 3,519,
  p90 29,648).
- Excluded on purpose: the 20 kb libraries, *H. pylori* and other organisms of
  the same BioProject (different library or genome); parts p0.2/p0.3;
  `WidthInFrames` (sibling kinetics stream) and all base/QV streams.

## Why byte ranges

Each part is 3.6–5.6 GB (36.4 GB for the 8 parts) and stores ~13
interleaved per-base streams. `download.sh` never fetches whole files:

1. efetch XML: each pinned run must be a RUN of SRX997815 listing the pinned
   file, size, SRA md5 and anonymous `sra-pub-src-1` URL.
2. HEAD: Content-Length and S3 ETag must match `sources.tsv`.
3. Iterative range loop: `scripts/bax_plan.py need` walks the HDF5 file
   (superblock v0, v1 object headers + continuation blocks, symbol-table
   groups, v1 chunk B-trees) from the local cache `ranges/<offset>_<len>.bin`.
   When bytes are missing it writes a curl config (one `url`/`range`/`output`
   group per range, contiguous chunks coalesced up to 8 MiB) and curl fetches
   them in parallel (`--retry 10`, stall-based `--speed-limit/--speed-time`).
   `commit` keeps only exact-size ranges. This takes 7–9 rounds per part: metadata
   (64 KiB blocks), then the ZMW tables (NumEvent, HoleStatus, HoleNumber,
   Productivity; chunked, 1024 per chunk), then the PreBaseFrames chunks.
4. When everything is present, every selected chunk must inflate to 16,384
   uint16 and the selected value total, chunk count and chunk-list sha256
   must equal the pins. The resulting `plan.json` is written.

Expected download: ~245 MB (217,975,129 bytes of PreBaseFrames chunks for
14,385 chunks plus ~26 MB of metadata blocks).

## Conversion

PreBaseFrames is HDF5 fixed-point uint16 LE, 1-D, chunked 16,384 elements,
deflate. Per-ZMW offsets are the cumulative `ZMW/NumEvent` over **all** holes
(non-sequencing holes included). Checked: `sum(NumEvent)` equals the dataset
length. Each selected slice is copied unchanged to
`samples/<id>/prebaseframes_u16/<run>_hole<NNNNN>.bin`.

## Value notes

- Probed: median 5–6 frames, p99 ~600–2,000, maximum 65,535
  (uint16 saturation for long pauses, kept as-is). About 5–6% of values exceed
  255, so the upper byte is used.
- ~21–24% zeros: the RS II basecaller stores 0 when no whole camera frame
  separates a pulse from the previous one (fast incorporations / adjacent
  pulses at 13.3 ms frame resolution). They are genuine stored values.
- Samples cover the whole polymerase read, including any low-quality
  start/end outside the HQ region. Productivity == 1 removes empty and
  multi-loaded ZMWs. In probes, Productivity 0 ZMWs had ~1.8k mostly-noise
  events, against ~13k median for productive ones.

## Novelty

The nearest local families are `zenodo_pacbio_sequel_subread_ipd_codecv1_u8`
(Sequel BAM `ip` tag, lossy 8-bit CodecV1 codes) and
`hprc_revio_fiberseq_hifi_pulse_width_u8` (Revio pulse width, 8-bit). This
recipe adds a different instrument generation (RS II, 75 fps), the raw
uncompanded frame counts with a 16-bit tail, and a new source (NCBI SRA
original-format HDF5). `novelty.py` found no URL or term hits at 16 bits.

## Rights

NCBI policy (https://www.ncbi.nlm.nih.gov/home/about/policies/): "NCBI
itself places no restrictions on the use or distribution of the data
contained therein. Nor do we accept data when the submitter has requested
restrictions on reuse or redistribution." The same page notes that NCBI
cannot grant permission over third-party IP claims. The INSDC policy (no use
restrictions on sequence data records) gives the same basis as the accepted
ENA 454 SFF recipe. Bacterial DNA, no personal data.

## Files

- `sources.tsv`: the 8 pinned parts (URL, size, ETag, SRA md5, hole count,
  PreBaseFrames length, selection/chunk pins).
- `scripts/h5range.py`: HDF5 subset reader over the sparse range cache.
- `scripts/bax_plan.py`: ZMW selection, range planner, curl config writer.
- `scripts/check_sources.py`: efetch and HEAD validation.
- `scripts/build_samples.py`: local-only slicing and index writer.
- `scripts/verify_samples.py`: independent HDF5 walker and equality checks
  (shares no code with the build path).
- `scripts/selftest.py <scratch-dir>`: synthetic end-to-end test. A minimal
  HDF5 writer with multi-level chunk B-trees, a continuation block,
  interleaved chunks and deflate feeds the planner loop, build and verify,
  and checks that a tampered sample is caught.

Pins were resolved on 2026-12-16 from efetch, S3 HEAD responses and a
metadata-only planner run (`bax_plan.py need --metadata-only`), which
stops once the chunk list is known.
