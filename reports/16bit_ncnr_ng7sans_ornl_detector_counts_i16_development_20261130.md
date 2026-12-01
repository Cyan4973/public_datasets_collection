# NCNR NG7 SANS ORNL detector count frames int16 development

## Outcome

Accepted `ncnr_ng7sans_ornl_detector_counts_i16`. Each sample is one raw scattering measurement from the 128x128 ORNL position-sensitive area detector of the NIST Center for Neutron Research (NCNR) NG7 30-m small-angle neutron scattering (SANS) instrument. The detector words are emitted verbatim as little-endian int16 neutron counts.

This is the first small-angle scattering family in the corpus. Area-detector diffraction frames already exist: MicroED, ADSC X-ray, SPED and EMPAD. This family adds a neutron probe and a diffuse small-angle regime with a beam-stop shadow, so it is labelled `new_source`. zlsim measured it as OK, with the nearest family `empiar_10318_microed_diffraction_frames_u16` at distance 0.0795 (loss 0.063).

## Source and rights

- **Source:** the NCNR public raw-data server, https://www.ncnr.nist.gov/pub/ncnrdata/ng7sans/, DOI 10.18434/t4201b. Its JSON-LD listings report size and sha256 for each file.
- **Pinned files:** 8,617 VAX raw files (`.SA2_*`, 33,316 bytes each, 287,083,972 bytes in total).
  - They come from 440 experiments in 40 cycles, 200902 to 201511.
  - At most 20 evenly spaced files were taken per experiment.
  - Cycle 201203 is absent because its listing has no sha256 values.
- **License:** the NCNR Data Management Plan.
  - "Permission is granted to all for unrestricted use and distribution of all NCNR raw data", with the condition that the researchers and NCNR are acknowledged.
  - Proprietary-use and CRADA data are out of scope and are not on the public server.
- **Attribution:** experiments are credited by `<cycle>/<experiment>` and by run file name in `sources.tsv` and in the sample index.

## Shape and conversion

- **File layout:** a 514-byte header, then 16,401 little-endian I*2 words.
- **Marker removal:** the 17 VAX record-marker words, at index k % 1022 == 0, are dropped. This follows NCNR's Igor macro `SkipAndDecompressVAX`. All markers are zero in every file.
- **Output:** the remaining 16,384 words are written bit for bit as one 128x128 frame, x fastest.
- **Frame rule,** pinned and applied in this order:
  1. structure check;
  2. exclude any frame containing a negative word, since those are NCNR compression codes for counts above 32767;
  3. the header `RUN.DETCNT` must equal the word sum;
  4. exclude beam-stop X <= -5 cm (stop parked out: transmission and empty-beam runs);
  5. exclude totals below 16,384;
  6. exclude frames with more than 1,638 zero pixels;
  7. exclude exact duplicates.

## Accepted output

- Pinned files decoded: 8,617
- Exclusions:
  - beamstop_out: 2,318
  - low_total: 1,136
  - sparse: 1,362
  - compressed_code: 123
  - structure, detcnt_mismatch and duplicate_content: 0 each
- Primary samples: 3,678 frames of 128x128 int16 from 409 experiments in 39 cycles, at most 19 per experiment
- Primary values: 60,260,352
- Primary bytes: 120,520,704
- Frame maxima: 16 to 32,542 (median 1,349)
- Total counts per frame: 40,527 to 183,285,517 (median 1,044,435)
- Zero pixels per frame: median 17, maximum 1,634
- Aggregate SHA-256 of the samples, concatenated in index order: `ef2383bd1351a2b746a6c018b306a92a894421012c6c3c9bd837cc36cc6821ac`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. Its independent array-module decoder re-derives every decision and byte-compares all 3,678 samples.
- **Decode against NCNR source:** I fetched `NCNR_DataReadWrite.ipf` from sansigormacros/ncnrsansigormacros on GitHub.
  - The skip rule is `mod(ii+skip,1022)==0`, with data at `/S=514`.
  - realw[2] (DETCNT) is at byte 47 and realw[37] (beam-stop X) is at byte 368.
  - A literal port of the Igor loop matched 3 random samples byte for byte.
- **Bytes:**
  - Values over 400 random frames span bit-lengths 0 to 15, with zeros at 1.06%. No fill value dominates.
  - ASCII renders show centred beam-stop shadows and radial scattering, with no shear at segment boundaries.
  - Only 22 frames are close to Poisson-flat, and they still show the beam-stop shadow.
  - The hot corner pixels are ORNL edge pile-up, made of variable counts.
  - Between consecutive frames of one experiment, the median correlation is 0.43 and only 1.4% exceed 0.999, so there are no near-duplicates.
- **Homogeneity:** beam-stop X is bimodal, -25 to -5 cm when out of the beam and -2.2 to +1.3 cm when in it. All files carry detector type 'ORNL'.
- **Rights:** I read the NCNR Data Management Plan page myself; its grant covers raw data on the ncnrdata server. The scripts contain no credentials.
- **Novelty:** `novelty.py` (URL, terms, type, instrument, archive, vocabulary) found no other SANS, SAXS or neutron-scattering family, locally or downstream.
