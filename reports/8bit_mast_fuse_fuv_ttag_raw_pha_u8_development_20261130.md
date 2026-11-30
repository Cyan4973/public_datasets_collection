# FUSE raw time-tag photon pulse-height uint8 development

## Outcome

Accepted `mast_fuse_fuv_ttag_raw_pha_u8`. Each sample is the full EVENTS-table PHA column of one FUSE (Far Ultraviolet Spectroscopic Explorer) detector-segment-1A raw time-tag exposure. PHA is the on-board 5-bit microchannel-plate charge-cloud amplitude (0-31), kept in photon arrival order.

This is the first use of the MAST FUSE archive. It differs from the accepted NICER families: `nasa_heasarc_nicer_detector_u8` holds detector addresses, and `nasa_heasarc_nicer_pi_i16` holds calibrated X-ray energy channels at 16 bits. It also differs from `mast_iue_swp_raw_image_u8` (camera frames) and `fermi_gbm_tte_nai_photon_arrival_times_f64` (arrival times only). Novelty kind: new source (a new quantity within the known photon-event-attribute modality). zlsim breadth: OK, nearest `downstream:material_roughness_u8` at 0.0593.

## Source and rights

- Source: `https://archive.stsci.edu/missions/fuse/data/<obs>/<obs><exp>1attagfraw.fit.gz` (OPUS-written raw TTAG files, archive Last-Modified 2013)
- Pinned files: 445; compressed bytes: 583,184,876. Each file is pinned by size, gzip CRC32/ISIZE, NEVENTS, ETag and Last-Modified in `sources.tsv`, and by SHA-256 in `download_plan.tsv` at download time.
- Format reference: FUSE Data Handbook, "The Science Data Files", Table 4.6. HDU 2 EVENTS holds TIME 1E, X 1I (0-16383), Y 1I (0-1023), PHA 1B (0-31).
- License: MAST Data Use Policy. It says: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." The only collections it lists as not public domain are the Digitized Sky Survey and Guide Star Catalogs 1/2. FUSE is not among them, and the mission ended in 2007, so no exclusive-access period applies. `download.sh` re-fetches the page and fails if this wording changes. This is the same rights basis as `mast_iue_swp_raw_image_u8`.

## Shape and conversion

- Selection (`discover.py`, run once):
  - 5,905 observation directories, minus the `m`/`s` calibration and sky-background programs, leave 4,493 science directories.
  - These are split in sorted order into 450 strata, taking the first qualifying segment-1A TTAG exposure in each.
  - 5 strata had only histogram-mode data, which gives 445 files.
- Homogeneity rule: `DET1HVAL` and `DET1HVAH` must both lie in 100-255, meaning operating HV for the whole exposure. Discovery replaced 34 earlier picks that were at the reduced level (70), off, ramping, or had a corrupt HV card.
- Conversion: gunzip with trailer checks, then validate the primary header (TELESCOP=FUSE, INSTRUME=FUV, FILETYPE='RAW PHOTON ADDRESS', INSTMODE=TTAG, DETECTOR=1A, EXP_STAT=0). Validate the EVENTS header (NAXIS1=9, the four TTYPE/TFORM pairs, no TSCAL4/TZERO4/TNULL4, NAXIS2=NEVENTS=pin). Then write byte 8 of each row unchanged, in stored order.
- Nothing is screened. Electronic stim pulses (about 1e4 per exposure at PHA 15/16, at edge X) and background events are kept, because the raw file does not flag them.

## Accepted output

- Primary samples: 445 (one per science observation)
- Primary values = bytes: 115,115,574
- Minimum / median / maximum sample: 12,098 / 108,668 / 3,191,164 values
- Years: 1999:30, 2000:85, 2001:73, 2002:57, 2003:55, 2004:50, 2005:6, 2006:60, 2007:29
- Targets: 419 distinct; programs: 295; apertures LWRS 404 / MDRS 36 / RFPT 3 / HIRS 2
- Per-sample distinct values: 30-32. Order-0 entropy 1.07-4.70 bits (median 4.09). Mode share 0.061-0.881 (median 0.154).
- Aggregate histogram: a gain curve peaking at PHA 8-10 (about 12.4M each). The PHA 15+16 stim spike holds 11.7M values (about 10%).

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge: exit 0 in 33 s. It re-inflates every file with streaming zlib, uses an independent card reader, unpacks every row with `struct >fhhB` and range-checks X/Y/PHA, then byte-compares all 445 samples. It found 0 TIME decreases.
- Bytes:
  - I scanned all 445 samples with stdlib Python for alphabet, entropy, mode share, distinct count and 15+16 share.
  - I decoded TIME/X/Y for i90409010011, d90432010011 and a13301260011. About 10.6k PHA-16 events per file sit at X < 1000 or > 15400, whatever the exposure length. In long exposures they are bunched in the first and last time deciles. This confirms they are genuine stim pulses, not a fill value.
  - The bright target a13301260011 shows a clean gain curve with almost no spike.
  - 23 of 445 short or faint exposures have a 15+16 share above 0.5 (maximum 0.885). These are natural raw records and are documented.
- Build locality: `build.py` reads only local downloads and the plan, with SHA/size/CRC enforcement.
- Rights: I fetched the MAST data-use page myself. The CC0 sentence is present, the restricted list is DSS/GSC only, and FUSE is absent.
- Personal data: no credentials in any script. PI-name cards are absent from `sources.tsv` and `samples.jsonl`.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries show no prior FUSE use. Same-type families are the NICER detector-address u8, NICER PI i16 and Fermi LAT f32 families, none of which is an MCP pulse-height stream.
