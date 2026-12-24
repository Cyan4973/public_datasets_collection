# BCO-DMO 718403 MAGI 2015 LISST-Holo raw in-line holograms (uint8)

Raw 8-bit in-line (Gabor) digital holograms of marine particles, recorded by a
Sequoia LISST-Holo submersible holographic camera. The camera was in a tow fish
behind the Wave Glider AUV "Honey Badger" in the North Pacific subtropical gyre,
June to November 2015 (MAGI project, deployment 004). BCO-DMO dataset 718403,
version 1 (2018-01-05).

- Source: <https://www.bco-dmo.org/dataset/718403>
- Archive: `RAW.zip`, <https://datadocs.bco-dmo.org/dataset/718403/file/8XB0xvMuYp2MM4/RAW.zip>
  (12,256,385,706 bytes, ZIP64, 9,142 deflated `.pgm` members)
- License: **Creative Commons Attribution 4.0** (CC BY 4.0). The dataset page
  says "**License:** Creative Commons Attribution 4.0
  (https://creativecommons.org/licenses/by/4.0/)" and "Access: Unrestricted".
  `download.sh` checks the license line on every run.
- Citation: Villareal, T. A., Wilson, C. (2018). Holographic images from
  LISST-Holo system while deployed on the AUV Honey Badger (Wave Glider) during
  a deployment in the North Pacific gyre in 2015 (MAGI project). BCO-DMO.
  (Version 1) Version Date 2018-01-05. http://lod.bco-dmo.org/id/dataset/718403

## Material

The camera fires a collimated 658 nm laser beam through the open-water sample
volume. The CCD records the interference between the unscattered beam and the
light diffracted by particles: diatoms (Hemiaulus, Rhizosolenia), aggregates,
zooplankton and bubbles. The result is concentric fringe patterns over a
speckled mid-grey background. Frames are **not reconstructed**. The camera took
bursts of 15 frames in 5 s every 6 hours.

Each sample is one complete frame: 1200 rows × 1600 columns of uint8, row-major,
1,920,000 bytes.

## Selection (fixed before building)

1. Parse the ZIP64 central directory, whose SHA-256 is pinned. There are two
   duplicate members, `004-2427 copy.pgm` and `004-4225 copy.pgm`. They have
   the same CRC-32 and sizes as `004-2427.pgm` and `004-4225.pgm` and are
   dropped first. This leaves 9,140 canonical frames named `004-NNNN.pgm`, in
   central-directory order.
2. Slot `s` (0..228) covers canonical members `40s .. 40s+39`. The slot's frame
   is member `40s`.
3. If that frame is degenerate, the next members of the same window are tried in
   order. Degenerate means a pixel range (max − min) below 64, or one value
   covering more than 50 % of the pixels. These are laser-off or dark frames,
   for example the 004-7390..7397 and 004-7510..7524 bursts with max ≈ 15. A
   2026-12-23 scan of compressed sizes predicts all 229 slots filled, with a
   handful of fallbacks.

`filtered/<id>/selection.tsv` lists every candidate examined: emitted or rejected,
with its statistics.

## Conversion

For each candidate, `download.sh` range-fetches the member's byte span, from the
local header to the byte before the next local header. The request always goes
through the stable datadocs URL with `curl -L`: the presigned S3 redirect
expires after 1 h and is never reused or hard-coded: every request starts again
from the stable datadocs URL. (The `*.h` header dumps that `curl --dump-header`
leaves next to each cached span do record the 307 `location:` header, i.e. the
expired presigned URL; nothing reads it back.) Then:

- The local header is re-parsed with its own name and extra lengths. Name,
  method, flags and CRC-32 must match the central directory.
- The member is inflated with `zlib.decompressobj(-15)`. The length and CRC-32
  are checked.
- The header must be exactly `P5\n1600 1200 255\n`. The 1,920,000 pixel bytes
  follow it, then a 2,048-byte LISST-Holo trailer.
- The trailer is checked to be instrument metadata, never pixels: a uint32 LE
  Unix time from 2015, the serial `1493` at offset 182, and about 1,600 zero
  bytes. It is stripped. Its timestamp goes into the index as provenance.
- The pixel block is written verbatim.

`build.sh` re-derives the same selection from the cached spans, using local files
only. `verify.sh` runs a synthetic ZIP64 self-test (`scripts/selftest_zip.py`),
then an independent re-implementation (`scripts/holo_verify.py`). It
byte-compares every sample and checks the index fields, degeneracy, duplicates
and the manifest totals.

## Scope and size

- Realized (2026-12-23 build): 229 frames, 439,680,000 bytes of primary output.
  All 229 slots filled. 4 slots used a fallback member, and 24 degenerate
  candidates were rejected under the pinned rule.
- Per-frame statistics (from the realized `samples.jsonl`): the 228 frames
  other than slot 119 have min 12-47, max 144-255, mean 92.77-117.47 DN,
  101-229 distinct values, and a modal value covering 1.41-2.87 % of pixels.
  4 frames reach 255: slots 71, 102, 131 and 228 (004-3053, 004-4298,
  004-5463, 004-9363; trailer dates 2015-07-19, 2015-08-09, 2015-08-28,
  2015-11-02). One frame (slot 119, 004-4980) is partly dark: min 0, max 241,
  mean 33.2, modal share 21.35 %, 221 distinct values. It passes the pinned
  rule (range ≥ 64, mode ≤ 50 %) and is kept as real sensor output.
- Download: 318,550,591 bytes in `.data/downloads/<id>/` (`du -sb`: member
  spans and their header dumps, the 0.93 MB central directory, the 64 KiB tail
  and the dataset page). The download logs add about 0.1 MB under
  `.data/logs/<id>/`.

## Not used

- `holo.csv`: image metadata and manual cell counts.
- The `.jpg` thumbnails.
- LISST-Holo reconstructions.
- The PGM header and trailer bytes.

## Novelty notes

Nearest existing hologram family: `zenodo_offaxis_dhm_holograms_u8`, an
off-axis lab DHM of nanoparticles with a strong periodic carrier. This recipe is
an in-line, carrier-free field holocamera imaging natural plankton. Strict v2
on the full 229-frame build returned verdict OK, with no redundancy, sibling,
fill or interleave warnings. best_bf was 1.587 (top op `zl.delta_int`). The
nearest neighbour was
`imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8`: fdist 0.146 (just
under the 0.15 threshold), d_bf 0.131 and c_top3 0.133. Both of those exceed
their thresholds, so it is not a clone. The next nearest were the librivox MP3
global_gain u8 (fdist 0.175, d_bf 0.051), ambientcg AO maps (0.199) and the
DANDI miniscope raw frames (0.246). The DHM family was not among the 10
nearest.
