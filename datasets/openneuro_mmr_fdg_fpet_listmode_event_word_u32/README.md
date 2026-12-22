# Biograph mMR FDG fPET raw listmode: PETLINK coincidence event words (uint32)

This recipe takes the raw PET listmode streams of **OpenNeuro ds003397,
"Monash DaCRA fPET-fMRI"**: 15 healthy participants, each scanned for 90 min
of simultaneous BOLD-fMRI and [18F]FDG functional PET on the Siemens
**Biograph mMR** at Monash Biomedical Imaging. The 15 are split into three
radiotracer administration groups of 5: bolus (B, sub-01..05), constant
infusion (I, sub-06..10) and bolus plus infusion (BI, sub-11..15). Each sample
holds the **coincidence event words** of one acquisition, unchanged and in
arrival order, as raw little-endian `uint32`. The words come from a fixed
16 MiB window that starts at byte 4 GiB of the acquisition's `listmode.bf`.

## Licence and credit

The dataset's `dataset_description.json` declares `"License": "CC0"`.
`download.sh` and `build.sh` both check this field, and also check
`Name = "Monash DaCRA fPET-fMRI"`. Please cite Jamadar et al. (2021), *Monash
DaCRA fPET-fMRI*, bioRxiv https://doi.org/10.1101/2021.08.02.454708, and the
dataset (doi:10.18112/openneuro.ds003397.v1.2.3).

## What the values are

`listmode.bf` is a flat stream of 32-bit PETLINK words. The format is stated
in the Interfile header embedded in each `listmode.dcm`: `%SMS-MI header name
space:=PETLINK bin address`, `%LM event and tag words format (bits):=32`.

| bits | event word (bit 31 = 0) | tag word (bit 31 = 1) |
|---|---|---|
| 31 | 0 | 1 |
| 30 | 1 = prompt, 0 = delayed coincidence | tag class (bits 31-29): 100 elapsed ms, 101 singles/dead-time, 110 gantry, 111 control |
| 0-29 | span-1 sinogram bin address | payload (e.g. ms counter, bits 0-28) |

Bin address = `plane * (344*252) + view * 344 + radial`. There are 344 radial
projections, 252 views, and 4084 planes (64 rings, axial compression 1,
maximum ring difference 60, 121 segments). This gives 354,033,792 bins. The
header must state each of these numbers before any data is used. Delayed
words therefore fall in [0, 3.54e8) and prompt words in
[2^30, 2^30 + 3.54e8). The top byte is 0x00-0x15 or 0x40-0x55, and the low
three bytes are spread almost evenly. The prompt addresses follow the FDG
distribution of the head (sinogram tracks), and the delayed addresses follow
the singles pattern of the detector blocks.

Only event words are emitted, unchanged. Keeping the prompt flag inside the
word preserves the native machine word; splitting it off would be a local
remap. The same choice was made in the accepted raw detector-event families
`isis_sans2d_neutron_event_pixel_id_u32` and
`empiar_13527_falcon4i_eer_electron_event_index_u32`. Tag words (about 0.1%
of the window at this offset, almost all 1 ms time tags) are not emitted. They
are counted per class in the index, which also records the first and last ms
tag of each window.

## Why this window

- The full files are 11.8-25.3 GB each (258 GB in total), so each sample is a
  bounded byte range of one acquisition. This is the same pattern as the BAM
  prefix recipes. One window per acquisition, nothing sharded.
- The window is the same for every acquisition: offset 4,294,967,296 bytes
  (word aligned), length 16,777,216 bytes (4,194,304 words).
- File starts are unsuitable. Up to 73% of the first 64 KB are 0xF control
  tags, and the infusion groups start at a very low count rate. At 4 GiB the
  scans are 15-50 min in (ms tags 0.92 M-2.99 M). Probes there gave
  prompt fractions of 0.707-0.758 and 0.07-0.15% tag words for all 15
  acquisitions, so all three administration groups sit in the same count-rate
  regime.
- Each window covers about 3-6 s of acquisition at about 0.7-1.4 M words/s.

## Scope decisions

- **ds003382 ("Monash vis-fPET-fMRI": same scanner, lab and word format, 10
  listmode files) is excluded.** Its files are 1.4-4.2 GB, so most cannot hold
  the common 4 GiB window. It also behaves differently. Probes at 256 MiB and
  1 GiB showed a 2-10x lower count rate, prompt fractions of 0.84-0.89 against
  0.65-0.82 in ds003397, and about 1.2% tag words. In three of its files the
  ms clock does not start at zero. Following the screener's instruction for
  that case, the recipe is restricted to ds003397.
- ds002898 (the Monash resting-state fPET) publishes no listmode.
- That leaves 15 samples. This is the complete listmode population of
  ds003397.

## Validation

- `download.sh` fetches `dataset_description.json` and, for each acquisition,
  its `listmode.dcm` and `listmode.json`. sub-11 has no json upstream, so its
  DICOM Interfile alone is used. Each file's size and MD5 must match the S3
  ETag pinned in `scripts/pins.tsv`. The Interfile must then state: model
  Biograph_mMR and PET_LISTMODE, FDG / F-18, CoincidenceList, 32-bit words,
  1 ms time tags, span 1, 344 x 252, a segment table summing to 4084, no TOF,
  and `%total listmode word counts` x 4 equal to the pinned `.bf` size.
- Windows are fetched with `Range` plus `If-Match: "<pinned multipart ETag>"`.
  The response must be a 206 whose `Content-Range` is exactly
  `bytes A-B/<pinned size>`. A cut transfer resumes from the missing tail, and
  a changed object fails with HTTP 412.
- Each window must then pass these checks, in download, build and verify
  alike: at least 3.9 M event words, every address < 354,033,792, prompt
  fraction in [0.55, 0.90], and strictly increasing ms tags. Any failure is
  fatal, with no fallback.
- `verify.sh` re-derives every sample with an independent implementation and
  compares bytes. It checks sinogram coverage (at least 300/344 radial bins,
  all 252 views, at least 4000/4084 planes) and rejects degenerate streams.
  It also checks the floors, the index fields and the manifest totals.
- The build runs a self-test on synthetic words and a synthetic Interfile
  header before it uses any real data.

## Files

- `discover.sh`: how `scripts/pins.tsv` was resolved (S3 listing plus the
  `group` column of participants.tsv). It is not run by the pipeline.
- `download.sh`, `build.sh`, `verify.sh`: the standard contract. They honour
  `DATA_DIR` and write logs to `$DATA_DIR/logs/<id>/`.
- `scripts/mmr_lm.py`: header and window checks, and the build.
  `scripts/verify_lm.py`: independent verification.

Expected download: 15 x 16 MiB windows (251,658,240 bytes) plus about 1.5 MB
of headers. Expected primary output: about 251 MB, i.e. 15 samples of about
4.19 M values each.
