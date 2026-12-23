# PhysioNet MICRO standstill: Qualisys head-marker Z (float64, mm)

Vertical position of the reflective marker on each participant's head,
recorded at 100 Hz by a Qualisys optical motion-capture system while groups
of people stood as still as possible for 6 minutes (University of Oslo
fourMs/RITMO "MICRO" standstill experiments).

| Release | Sessions | Participant markers | Frames per session | Protocol |
|---|---|---|---|---|
| music-motion-2012 1.0 (DOI 10.13026/4h9d-gf10) | nmA..nmH (8) | 77 (s1..s12) | 35,601-36,001 | 3 min silence, then 3 min music |
| music-motion-2015 1.0 (DOI 10.13026/dfv0-sb95) | NM0001..NM0012 (12) | 108 (S1..S12) | 36,000 | 60 s segments of silence / meditation / salsa / EDM |

License: CC BY 4.0 for both projects ("Anyone can access the files, as long
as they conform to the terms of the specified license"). The pinned
LICENSE.txt (CC BY 4.0 legal code) is fetched from both releases, and both
landing pages are saved as evidence.

## Output

One primary series, `micro_head_marker_z_mm_f64`. Each sample is one
participant's head-marker Z column over a whole session, in frame order,
as raw little-endian IEEE-754 float64:
`samples/<id>/micro_head_marker_z_mm_f64/<year>_<session>_<marker>.bin`.
The realized build has 184 samples (76 from 2012, 108 from 2015) of
35,601-36,001 values (median 36,000, about 288 KB) each: 6,613,376 values and
52,907,008 bytes in total. Details are in `filtered/<id>/ingest_stats.json`.

Values are QTM 3-decimal text (0.001 mm lattice) parsed to the nearest double.
Each trace is a near-constant head height (about 1.46-2.01 m) with micromotion
of a few mm on top: sway, breathing and slow drift.

## What is excluded and why

- **Reference markers**: the 2012 `static` tripod marker and the 2015
  `Corner1`..`Corner4` room markers. They do not move, so they are a
  different regime. Any other unexpected marker name is fatal.
- **X and Y**: horizontal room-placement axes. They form a symmetric sibling
  pair of the same micromotion and would be clone series. Only Z (vertical)
  is emitted.
- **Gaps**: QTM writes a lost-marker frame as `0.000` on X, Y and Z. Range
  probes showed this in the nmB `static` marker and in participant nmG `s2`
  near the end of its recording. A participant marker-session with any frame
  where Z == 0.0 is excluded whole. Nothing is interpolated, trimmed or
  filled. Exclusions are listed in `ingest_stats.json` with gap count,
  longest run and first/last gap frame. The full build found exactly one gappy
  participant marker-session: nmG `s2`, whose last 6,151 frames
  (29,750-35,900) are a single contiguous 0.000 run.
- Demographics, questionnaires, audio, images and code are never downloaded.

## Scripts

- `download.sh`: curl (resumable, stall-bounded) of 2 x SHA256SUMS.txt,
  2 x LICENSE.txt and the 20 TSVs (222,324,738 bytes), all pinned by size and
  SHA-256 in `scripts/micro_pins.py`, plus the two landing pages (checked for
  the license and instrument sentences). `scripts/micro_download_check.py`
  then checks the SHA256SUMS entries against the pins, and the full QTM
  layout and row count of every file.
- `build.sh` → `scripts/micro_build.py`: QTM parser `scripts/micro_qtm.py`
  (header keys in order, MARKER_NAMES equal to the pin, column-name row equal
  to MARKER_NAMES x XYZ, exactly NO_OF_FRAMES rows of `-?digits.ddd` tokens,
  columns located by name). Applies the keep rule and writes samples, the
  index and ingest stats. Self-tests on synthetic QTM text first.
- `verify.sh` → `scripts/micro_verify.py`: an independent byte-level parser
  with an exact `n/1000` decimal parser (self-tested equal to `float()`). It
  re-derives every sample and compares bytes, index fields (stats computed
  from the stored doubles), the excluded list, manifest totals, stray files,
  payload uniqueness, floors and a head-height sanity range.

## Notes and caveats

- The 2012 page mentions 13 Oqus cameras; the TSV headers say
  `NO_OF_CAMERAS 9`. This is not relevant to the payload.
- Width honesty: float64 holds the nearest double of a 3-decimal text value
  (precedent: the gaitpdb vGRF and other decimal-text f64 families). An
  integer micrometre remap would be a local re-encoding.
- The sister candidate `physionet_body_sway_music_vr_bertec_cop_ap_f64`
  (Bertec force-plate centre of pressure) is also a quiet-standing signal,
  but it comes from a different instrument, lattice and quantity.
