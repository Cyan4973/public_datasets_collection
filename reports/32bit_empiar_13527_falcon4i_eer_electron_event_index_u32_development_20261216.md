# EMPIAR-13527 Falcon 4i EER electron event address uint32 development

## Outcome

Accepted `empiar_13527_falcon4i_eer_electron_event_index_u32`, the first family in the corpus of per-electron detector event lists. Each sample is one Thermo Fisher Falcon 4i EER hardware frame. It holds the sensor addresses `row*4096 + column` of every electron the detector registered in that frame, ascending in decode order, stored as native little-endian uint32.

The family is distinct from the accepted EMPIAR recipes, which are dense rasters or tables:
- `empiar_10511_k2_counting_movie_frames_u8`
- `empiar_10017_falcon_integrated_micrograph_f32`
- `empiar_13137_empad_ptychography_diffraction_f32`
- `empiar_10318_microed_diffraction_frames_u16`
- the SBF-SEM slice recipes
- `empiar_relion_refine3d_particle_euler_angles_f64`

It is also distinct from the accepted sorted detector-index family `pride_pxd087434_timstof_ms1_tof_index_u32`, which comes from a different instrument, lattice and density.

## Source and rights

- Source: EMPIAR-13527 (rabbit aldolase, laser-phase-plate TEM, Laser-OFF dataset A1), DOI 10.6019/EMPIAR-13527, released 2026-07-10. It has one imageset, `data/A1_off`, with 97 EER movies totalling 89.5 GB.
- Host: `https://ftp.ebi.ac.uk/empiar/world_availability/13527/data/A1_off/eer/` (anonymous HTTPS byte ranges).
- Pins: `scripts/eer_movies.tsv` holds per-movie size, ETag, first-IFD offset, and acquisition-XML offset, length and SHA-256. `scripts/eer_frame_sha256.tsv` holds the SHA-256 of each of the 194 frame byte ranges. Download, build and verify all enforce both tables.
- License: CC0 1.0. The EMPIAR FAQ states "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"; `download.sh` fetches the FAQ and fails if that sentence disappears. The accepted `empiar_10017` recipe pins the same evidence.

## Shape and conversion

- Container: each movie is a little-endian BigTIFF with all IFDs at the end of the file. Every page is one EER frame: 4096x4096, compression 65001, one strip, and a per-frame XML (tag 65002) stored directly before the strip.
- Download: per movie, one range from the acquisition XML to end of file (about 376.6 KB of IFD chain), then one range per selected page covering its frame XML and strip (about 0.5 MB).
- Decode: the strip is read as one LSB-first bit string.
  - Take a 7-bit run `r` and add it to `pos`; stop at 2^24, which must be hit exactly.
  - If `r` is 127, the run continues.
  - Otherwise skip the 4-bit sub-pixel code, emit `pos`, then add 1 to `pos`.
  - This is the RELION `renderEER` rule for 65001.
- Emitted values: the event addresses only. The sub-pixel codes are validated but not emitted, and no gap stream is produced.
- Selection: pages floor(n/3) and floor(2n/3) of every movie, which is 639 and 1278 for n = 1,917.
- Fatal checks on every frame:
  - compression 65001 on all pages, and the IFD count equals numberOfFrames;
  - the frame XML says V1, rleCodeLength 7, 2 sub-pixels per direction, and frameID = page;
  - the decode lands exactly on 2^24 with fewer than 128 zero padding bits;
  - |events − dose × 2^24| ≤ 12;
  - the detected fraction is within 0.60–1.00;
  - each sub-pixel code is within 10 % of uniform;
  - at most 64 empty rows.

## Accepted output

- Movies: 97 (6 from the 2025-08-19 session, 91 from 2025-08-21); 1,917 frames each, 6.23 s exposure, 7.1–9.1 e/px/s
- Primary samples: 194 (97 × pages 639 and 1278)
- Primary values: 70,001,809
- Primary bytes: 280,007,236
- Events per frame: 317,327 to 391,534 (verify median 367,423; gate median 367,264)
- Mean address spacing: 42.84–52.86 px; maximum gap 4,495; at most 2 empty sensor rows
- Frame dose: 0.018914–0.023337 e/px; detected fraction 0.78151–0.83598
- Download: 36,529,980 B of IFD tails plus 100,254,968 B of frame ranges (136.8 MB)
- Strict v2: OK. best_bf 4.61 with `zl.delta_int`, gap_pct −0.47. Nearest family is `arxiv_cs_lg_published_at_u32` (fdist 0.2865, d_bf 0.487, c_top3 0.488). No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** exit 0. Selftest passed, every frame was re-decoded and byte-compared, and 194/194 frames passed the independent bit-string decoder. The summary equals the manifest count and size.
- **Own decoder:** a fresh big-integer decoder (in `/tmp`) on two frames reproduced the stored samples byte for byte. One is 2025-08-19 17.13.08 page 1278: 337,167 events against a dose × 2^24 of 337,172, with 57 zero padding bits. The other is 2025-08-21 186-98 page 639: 328,569 against 328,565, with 115 zero padding bits.
- **Values (struct, 6 samples across both sessions and pages):**
  - strictly ascending within 0..16,777,214; the top byte is always 0 and byte 2 is fully used, so u32 is the honest minimum width;
  - per-row event counts have a Poisson spread;
  - gap = 1 is about 40x rarer than a geometric law predicts, a real detector clustering effect;
  - the two frames of one movie overlap only at the chance level, so they are not near-duplicates;
  - all 194 payload hashes are unique.
- **Locality and credentials:** build.sh and verify.sh read only local files, and no script contains credentials.
- **License:** the CC0 sentence appears in the downloaded FAQ.
- **Novelty:** `novelty.py` (run as a patched scratch copy, because the repo copy crashes on a malformed URL in another recipe) found no EER or electron-event family locally, in the registry, the ledger or downstream. Type and instrument lookups return 0 members. I label it `new_quantity` because sorted detector-index shapes already exist at 32 bits.
- **README claims:** every numeric claim in the README matches the index.
