# PacBio RS II PreBaseFrames uint16 development

## Outcome

Accepted `ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16`. It holds native uint16 PacBio RS II per-base inter-pulse durations (IPD) in 75 Hz camera frames. They are read from the original `bax.h5` basecaller files that NCBI SRA keeps for experiment SRX997815.

The family is distinct from the two accepted 8-bit polymerase-kinetics recipes:

- `zenodo_pacbio_sequel_subread_ipd_codecv1_u8` holds lossy Sequel CodecV1 IPD codes.
- `hprc_revio_fiberseq_hifi_pulse_width_u8` holds Revio pass-averaged pulse-width codes.

This recipe differs from both in instrument generation (RS II, 75 fps), source (NCBI SRA original-format HDF5) and representation (raw uncompanded frame counts with a saturating 16-bit tail). The quantity, IPD kinetics, already exists at 8 bits, so the novelty is `new_content_same_modality`. Strict v2 measured it STRONG: nearest family fdist 0.4283, against `nasa_pds_messenger_grs_hpge_gamma_spectra_u16`.

## Source and rights

- Source: NCBI SRA BioProject PRJNA281410 / SRP057274, experiment SRX997815.
  - Sample: *E. coli* O104:H4 str. C227-11, native DNA, 250 bp SMRTbell library.
  - Instrument: PacBio RS II, P5-C3 chemistry, 180-minute movies.
- Runs: SRR1980027 to SRR1980034, all 8 SMRT cells, public since 2015-04-18/19.
- Objects: the `p0.1.bax.h5` part of each cell.
  - Size: 3.58 to 5.57 GB each, 36.4 GB in total.
  - Location: served anonymously from `sra-pub-src-1` on S3 (access_type=anonymous, free_egress=worldwide).
  - Pins in `sources.tsv`: Content-Length, S3 ETag, SRA md5, hole count, PreBaseFrames length, selected-value total, chunk count and chunk-list sha256.
- License: NCBI/INSDC molecular data policy. "NCBI itself places no restrictions on the use or distribution of the data contained therein. Nor do we accept data when the submitter has requested restrictions on reuse or redistribution."
  - The page's caveat about third-party IP claims is disclosed in the manifest.
  - This is the same basis as the accepted ENA 454 SFF and Ion S5 recipes.
- Bacterial DNA, so there is no personal data.

## Shape and conversion

- **Natural record:** one ZMW polymerase read. The sample is the contiguous `PreBaseFrames[offset, offset+NumEvent)` slice, where offset is the cumulative `ZMW/NumEvent` over all 54,494 holes. `sum(NumEvent)` must equal the dataset length.
- **Selection per cell, in hole order:** `HoleStatus == 0`, `ZMWMetrics/Productivity == 1`, `NumEvent >= 1000`, first 1,500. Last selected hole numbers are 2,032 to 2,641.
- **Decoding:** PreBaseFrames is HDF5 uint16 LE, chunked at 16,384 elements, deflate. Chunks are found through the v1 chunk B-tree, inflated with zlib and copied unchanged. There is no rescaling, clipping or companding.
- **Value semantics:**
  - 0 means no whole frame separated the pulse from the previous one; these are 21.2% of values and genuine.
  - 65535 is uint16 saturation for very long pauses and is kept.
- **Excluded:** WidthInFrames, base calls, QV streams, parts p0.2/p0.3, and the other libraries and organisms of the BioProject.
- **Download:** `download.sh` fetches only HDF5 metadata blocks, ZMW tables and the 14,385 needed PreBaseFrames chunks as parallel curl byte ranges. That is 234,080,745 bytes cached, against 36.4 GB of whole files.

## Accepted output

- Primary samples: 12,000 (1,500 per cell x 8 cells)
- Primary values: 194,293,952
- Primary bytes: 388,587,904
- Sample length: min 1,002, p10 3,519, median 15,556.5, p90 29,648, max 45,937 values
- Values per cell: 18,725,719 to 27,903,990
- Global value distribution:
  - p50 5, p90 38, p99 407, p99.9 4,569, max 65,535
  - 30,825 distinct values; entropy 5.16 bits
- Special values:
  - zero fraction 0.2116 (0.170 to 0.229 per cell)
  - 1.44% of values above 255
  - 957 saturated 65535 values in 653 samples

Note: the README "Value notes" probe line ("About 5–6% of values exceed 255") comes from the scout's random-chunk probe and overstates the realized share, which is 1.44%. The upper byte is still genuinely used, up to 65,535.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** `verify.sh` re-run by me. It passed for all 8 runs: independent HDF5 walker, byte equality, value_count == NumEvent, sha256 and min/max, ≥10 distinct values per sample, zero fraction in [0.05, 0.5], manifest totals.
- **Self-test:** `scripts/selftest.py` in `/tmp` passed. It covers synthetic HDF5 with multi-level B-trees and interleaved chunks, and caught a tampered sample.
- **Build is local only:** `build.sh` reads only the local range cache. No credentials or network libraries appear in any script.
- **Decode without the builder's parsers:** for 3 samples each of SRR1980027 and SRR1980033, I scanned the cached byte ranges for zlib streams with no HDF5 walker. Each sample prefix sits at exactly `2*(value_offset mod 16384)` in a genuine 32,768-byte inflated chunk, and all 6 samples rebuild byte-exactly.
- **Units and meaning:**
  - The largest non-saturated per-read frame sum is 804,652 frames (178.8 min). None of 11,347 reads exceeds 180 min x 60 x 75 = 810,000 frames.
  - First values are 417 to 1,799 frames, the delay from movie start to the first pulse.
  - The 21% zeros fit IPD and not pulse width.
  - Every integer from 0 to 999 occurs, so these are raw counts and not a codec lattice.
- **Structure:** no duplicate sha256 values. Even and odd position means match, so nothing is interleaved. Saturation appears only inside long-pause neighbourhoods.
- **Rights:** I opened the NCBI policy page myself. The cached efetch confirms is_public=true, anonymous S3 URLs, and one experiment, sample and organism for all 8 runs.
- **Novelty:** `novelty.py` URL and terms, `--vocabulary`, and `--type/--instrument/--archive` show polymerase_kinetics only at 8 bits, and no same instrument line or archive.
