# FUSE FUV raw time-tag photon pulse heights, segment 1A (uint8)

Per-photon pulse-height amplitudes (PHA, 5-bit, 0-31) recorded by detector
segment 1A of the Far Ultraviolet Spectroscopic Explorer (FUSE, 1999-2007).
Each sample is the complete PHA column of one raw time-tag (TTAG) exposure,
in photon arrival order.

- Source: MAST FUSE archive, `https://archive.stsci.edu/missions/fuse/data/<obs>/<obs><exp>1attagfraw.fit.gz`
- Format reference: FUSE Data Handbook, "The Science Data Files", Table 4.6
  (<https://archive.stsci.edu/fuse/DH_Final/Science_Data_Files.html>):
  HDU 2 photon event list with TIME (float), X (short, 0-16383),
  Y (short, 0-1023), PHA (byte, 0-31).
- License: MAST Data Use Policy (<https://archive.stsci.edu/publishing/data-use>):
  "Most data hosted at MAST are in the public domain. Per NASA policy, they are
  licensed under CC0 and therefore do not have restrictions on use." The only
  collections it lists as not public domain are the Digitized Sky Survey and the
  Guide Star Catalogs (community HLSPs are CC BY 4.0). FUSE is none of these.
  `download.sh` re-checks the page.

## Selection

`discover.py` (run once, 2026-11-30; output pinned in `sources.tsv`):

1. List the 5,905 observation directories of `/missions/fuse/data/`.
2. Drop programs prefixed `m` (calibration, maintenance, detector
   characterisation) and `s` (sky background, science verification), as
   classified by the Data Handbook, Tables 4.2-4.4. 4,493 directories remain
   (A-I guest-investigator cycles, P/Q PI team, U re-observations, X early
   release, Z project scientist / observatory programs).
3. Split them in sorted order into 450 equal strata. In each stratum, walk
   forward to the first directory with a segment-1A raw TTAG file that passes
   the header probe: a 32 KiB range GET inflated to the primary and EVENTS
   headers, and an 8-byte suffix GET for the gzip CRC32/ISIZE. Take the lowest
   qualifying exposure number in that directory, so there is at most one
   exposure per observation.
4. 5 strata had only histogram-mode data. 445 files were selected. No file
   failed the 5,000-event minimum.
5. Segment 1A must be at operating high voltage for the whole exposure. Both
   `DET1HVAL` and `DET1HVAH` (the minimum and maximum detector-1 MCP-A HV bias
   settings during the exposure) must be in 100-255. Science settings are
   127-164, 70 is the reduced (SAA/safe) level, and 0-1 means off. The rule
   was tightened in two steps:
   - The first download attempt rejected `b03203010011` (DET1HVAL=0,
     DET1HVAH=1), whose PHA stream held only the values 15 and 16. A rule of
     DET1HVAL >= 64 was added.
   - The first build then found 12 exposures held at the reduced level the
     whole time (70/70, 69/70). Their streams are 73-99.7% a single value
     (PHA 15 or 16): electronic stim pulses at fixed X near 0 and 16383,
     Y ~ 768, with almost no photons. 20 more exposures ramped from 70 to full
     HV (mixing both regimes), one sat at 93-116, and one had a corrupt HV
     card (DET1HVAL=16777216, DET1HVAH=0).
   With the current rule, discovery skipped 113 exposures in total. Exactly
   those 34 picks were replaced, each by a later exposure in the same
   observation or by the next directory in its stratum.

Realized pins: 445 files, 583,184,876 compressed bytes, 115,115,574 events
(12,098 to 3,191,164 per file, median 108,668). Coverage spans 1999-2007,
with 2005 thin (6 files), probably because of the December 2004 reaction-wheel
failure and reduced-HV operation afterwards. There are 419 distinct targets.
Apertures: LWRS 404, MDRS 36, RFPT 3, HIRS 2.

## Conversion

Gunzip, check the pinned CRC32/ISIZE, and parse the FITS primary header and
the EVENTS BINTABLE header. The required keywords are listed in
`scripts/fuse_ttag.py`: TTAG mode, detector 1A, `EXP_STAT = 0`, DET1HVAL and DET1HVAH in 100-255, 9-byte rows
`TIME 1E / X 1I / Y 1I / PHA 1B`, and `NAXIS2 = NEVENTS`. Byte 8 of each row
is written unchanged, in stored order, to
`samples/<id>/fuse_1a_ttag_raw_pha_u8/<file stem>.bin`.

Nothing is screened. Stim-pulse events, background events and events outside
the aperture are kept, because the raw file does not flag them, and CALFUSE
PHA, burst and SAA screening is not applied. Electronic stim pulses add about
10,000-12,000 events per exposure at PHA 15/16, at fixed X near 0 and 16383
and Y ~ 768. They are a small share of long or bright exposures but can be
most of a short, faint one: the highest mode share is 0.88, for i90409010011,
a 130 s snapshot. TIME, X and Y are not emitted.
X/Y would be a different family.

`verify.sh` is independent of the build code. It inflates with a streaming
decompressor, parses headers with its own card reader, and unpacks every row
with `struct` (`>fhhB`), checking the documented X/Y/PHA ranges. It then
byte-compares each sample and checks the index, the totals, degeneracy
(at least 20 distinct values, mode share at most 0.95), duplicate streams and
year coverage. It also reports any TIME decreases.

## Caveats

- Only 5 of 8 bits are used. Successive values are nearly independent
  (low-entropy gain-curve draws with a persistent spike at PHA 15/16), so the
  breadth gate decides novelty.
- The PHA distribution drifts over the mission as MCP gain sags and high
  voltage is raised. This is one instrument in one mode and is kept as a
  single family on purpose.
- Extraction ratio: about 5 compressed bytes are downloaded per kept byte.
- FITS headers contain PI names. They are never copied to outputs.
