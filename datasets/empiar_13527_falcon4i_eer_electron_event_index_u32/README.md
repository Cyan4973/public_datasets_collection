# EMPIAR-13527 Falcon 4i EER Movies: Per-Frame Electron Event Sensor Addresses UInt32

Per-frame electron event lists decoded from the Thermo Fisher Falcon 4i
Electron-Event-Representation (EER) movies of
[EMPIAR-13527](https://www.ebi.ac.uk/empiar/EMPIAR-13527/) (rabbit aldolase,
laser-phase-plate TEM, Laser-OFF dataset A1). Each sample is one EER hardware
frame: the ascending sensor addresses `row*4096 + column` of every electron the
detector registered in that frame, as raw little-endian uint32.

- Series: `falcon4i_eer_event_index_u32` (primary, `native_numeric`, uint32 LE)
- Samples: 194 = 97 movies x 2 fixed frames (pages floor(n/3), floor(2n/3);
  639 and 1278 of 1,917), 317,327-391,534 events (1.27-1.57 MB) each, 280,007,236 bytes in total
- Download: 136.8 MB of HTTP byte ranges (36,529,980 B of tails, 100,254,968 B of frames) (the IFD tail of each movie and
  the two selected frames), out of 89.5 GB of movies

## Licence

CC0-1.0. The EMPIAR FAQ (<https://www.ebi.ac.uk/empiar/faq>) states: "All data
in EMPIAR is freely and publicly available to the global community under the
CC0 license". `download.sh` fetches the FAQ and fails if that sentence
disappears (the check used by the accepted `empiar_10017_*` recipe). Cite DOI
10.6019/EMPIAR-13527 as good practice.

## Source and scope

EMPIAR-13527 (released 2026-07-10) has one imageset, `data/A1_off`:
"Unaligned Multi-frame eer and mdoc files", 97 EER movies, 4096x4096,
0.94 A pixels. The movies come from two sessions on the same microscope and
detector (6 on 2025-08-19 `*_Aldolase_tuesday.eer`, 91 on 2025-08-21
`*_aldolase_thursday_*.eer`). The page-0 acquisition XML of every movie,
pinned in `scripts/eer_movies.tsv` by `discover.sh`, says Falcon 4i (camera
EF-Falcon, S/N 23-17-A3L-KNT), 4096x4096 sensor, 1,917 frames, 6.23 s
exposure for all 97 (movie mean dose rate 7.1-9.1 e/px/s, total dose
44.2-56.6 e/px). The API's `frames_per_image` 16384 and `voxel_type` UNSIGNED BYTE are
generic placeholders and are ignored; the IFD count is authoritative.

Only the Laser-OFF A1 movies are used. The Laser-ON condition and the sibling
entries (EMPIAR-13525..13535, other specimens or conditions) are excluded so
the family stays one detector, one specimen, one dose regime. From every movie
two fixed pages are decoded in full. Two frames per movie gives 280 MB of
primary output, which is plenty for downstream sub-sampling, and spreads the
samples over all 97 exposures instead of taking many correlated frames of a
few movies.

## EER layout

Each movie is a little-endian BigTIFF (`II`, magic 43). All IFDs sit at the
end of the file and frames are stored in reverse order (page 0 last). Every
page has 256/257 = 4096, 259 = 65001 (EER 7-bit code), 262 = 1, 274 = 2,
278 = 4096, one strip (273 LONG8 / 279), and private tag 65002 pointing at a
~370-byte per-frame XML stored directly before the strip (e.g. `dose`
0.020090 e/pixel, `frameID`, `rleCodeLength` 7, `nrOfSubPixelPerDirection` 2,
`pixelFormat` EerEncoding). Page 0 also carries tag 65001, the 845-byte
acquisition XML, stored just before the IFD region.

`download.sh` therefore fetches per movie one range from the acquisition XML
to end of file (about 376.6 KB), parses the IFD chain, and then one range per
selected page covering its frame XML and strip (about 0.5 MB).

## Decode

The strip is one little-endian bit string read LSB first:

```
pos = 0
repeat:
    r = next 7 bits; pos += r
    if pos >= 4096*4096: stop          # must land exactly on 2^24
    if r == 127: continue               # run continuation
    s = next 4 bits                     # 2x2 sub-pixel code (not emitted)
    emit pos; pos += 1
```

followed by zero padding to a 16-byte boundary. On the first probe frame
(page 1 of `2025-08-21_17.28.43_aldolase_thursday_186-129.eer`), the decode
lands exactly on 2^24 after 3,892,746 of 3,892,864 bits, the last 118 bits are
zero, 337,058 events are emitted against the frame XML's dose of 0.020090
e/px (0.020090 x 2^24 = 337,056), and the 16 sub-pixel codes are uniform to
within 5 %. The rule is identical to RELION's 7-bit EER decoder
(`3dem/relion` `src/renderEER.cpp`: `n_pix += p; if (n_pix >= total_pixels)
break; if (p == 127) continue; ... positions[n_electron] = n_pix; n_pix++`;
compression 65001 selects `rle_bits = 7`, 65002 selects 8), which then renders
each event at `x = pos & 4095`, `y = pos >> 12`, i.e. the emitted value is the
event address RELION itself stores.
`scripts/eer_events.py selftest` round-trips a reference encoder over edge
cases: events at 0 and 2^24-1, zero runs, runs of exactly 127/254, a terminal
run of exactly 127, sparse and dense frames, plus truncated and overshooting
streams that must be rejected. `verify.sh` re-decodes every frame with a second,
independent bit-string decoder.

## Validation (download, build and verify)

- Content-Range total = pinned file size, ETag = pin (when returned),
  acquisition XML SHA-256 = pin, exact byte length of every range
- IFD chain has numberOfFrames pages, every page compression 65001 (65002 or
  anything else is fatal), 4096x4096, one strip, frame XML just before strip
- Frame XML: V1, rleCodeLength 7, 2 sub-pixels per direction, EerEncoding,
  frameID = page
- Decode lands exactly on 2^24, fewer than 128 unconsumed bits, all zero
- |events - dose x 2^24| <= 12; 150k-900k events; events / (totalDose/n x 2^24)
  in 0.60-1.00 (about 0.81 observed: the XML totalDose is a calibrated dose,
  the frame dose counts detected events)
- Each sub-pixel code within 10 % of uniform; at most 64 empty sensor rows;
  no duplicate payload
- Once `scripts/eer_frame_sha256.tsv` is recorded (build writes the table to
  `$DATA_DIR/filtered/<id>/eer_frame_sha256.tsv` from the first verified
  download), every frame byte range must match its SHA-256. The semantic
  checks alone cannot catch a bit flip that moves an event by a few pixels or
  that hits a sub-pixel code.

## What the values look like

Strictly increasing uint32 in 0..16,777,215 (the upper byte is always zero),
317k-392k values per frame, with Poisson spacing (mean 42.8-52.9,
geometric-like distribution) modulated by the specimen, the gain pattern and
dead pixels. Every frame restarts near 0. These are the detector's native
event addresses; the run lengths of the transport code are not emitted, and no
gap stream is produced.

## Novelty and risks

No local or downstream recipe holds EER data or any per-electron event list
(`novelty.py` finds no EER/electron-event family; the EMPIAR recipes are a K2
counting movie u8, a Falcon II integrated micrograph f32, EMPAD diffraction
f32, MicroED u16, SBF-SEM slices and RELION Euler angles, all dense rasters or
tables). The main risk is Strict v2: a sorted uint32 address stream may sit
near other sorted ID or position streams (GBIF keys, genomic positions,
sparse-matrix indices). The per-frame restart and the very regular Poisson gap
law differ from those, but the gate decides; the data will not be reshaped to
dodge it.

## Files

- `discover.sh`: metadata-only pin resolution (3 small ranges per movie); on 2026-12-16 the first
  12 movies were resolved by it and the remaining 85 by the same per-movie
  steps in 4 parallel workers, because ftp.ebi.ac.uk refused about half of the
  connections (proxy 503 `connection_refused`) and sequential probing was slow
- `scripts/eer_movies.tsv`: the 97 pinned movies
- `scripts/eer_frame_sha256.tsv`: per-frame range SHA-256 (194 rows, recorded
  from the first verified download on 2026-12-16; now enforced by download,
  build and verify)
- `scripts/eer_events.py`: decoder, validators, build, verify, self-test
- `download.sh`, `build.sh`, `verify.sh`: protocol scripts; logs under
  `$DATA_DIR/logs/empiar_13527_falcon4i_eer_electron_event_index_u32/`
