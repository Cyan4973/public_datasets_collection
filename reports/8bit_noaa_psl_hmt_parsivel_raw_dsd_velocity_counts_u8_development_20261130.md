# NOAA PSL HMT-West Parsivel raw velocity × diameter counts uint8 development

## Outcome

Accepted `noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8`. It is the corpus's first in-situ precipitation-microphysics family: native OTT Parsivel laser-disdrometer 32 × 32 fall-velocity × drop-diameter particle-count matrices, one 10-s telegram per record, from the whole NOAA PSL Hydrometeorology Testbed (HMT-West) raw archive.

No disdrometer, drop-size-distribution or hydrometeor size/velocity spectrum exists at any width, locally or downstream. Measured breadth (zlsim) is OK: the nearest family is the downstream `jrc_global_surface_water_occurrence_u8` at feature distance 0.06.

## Source and rights

- Source: https://downloads.psl.noaa.gov/psd2/data/realtime/DisdrometerParsivel/Raw/
- Scope: every hourly `*_raw.zip` under `ata/2007` (91), `bbd/2007` (174), `blu/2007` (137) and `blu/2008` (20), 422 files totalling 6,745,453 bytes.
- Pinning: each file's URL, exact size, Last-Modified and sha256 are in `sources.tsv`.
- Instruments: first-generation OTT Parsivel, SN 00213149 (ata), 00213141 (bbd) and 00213142 (blu). Each station has a single serial, and download.sh checks this.
- Excluded: `czc/2010`. It covers one day, is stored as bare `.txt` rather than zip, and comes from a different instrument (SN 00254841).
- License: US Government work. The PSL disclaimer (https://psl.noaa.gov/disclaimer/) says: "The information on government servers are in the public domain, unless specifically annotated otherwise, and may be used freely by the public". No annotation exists anywhere in the `realtime/DisdrometerParsivel/Raw/` tree. Acknowledgement is requested and is carried in the manifest citation.

## Shape and conversion

- Natural record: one station-hour telegram file. Each line is one 10-s telegram. The primary series is field 93 only: the last whitespace token, 1024 comma-separated integer counts, velocity-major with diameter as the fast index.
- Conversion: `int()` per token, stored as one uint8 each, records kept in file order. Sample shape is `[records, 32, 32]`.
- Width: field 93 natively allows 0-999. The build decodes all 422 hours first and aborts if any count exceeds 255. The global maximum is 181, so nothing was clipped and nothing was dropped by value.
- Not emitted: the scalar fields and the field 90/91 float lists.
- Logger behaviour: PSL's logger wrote only telegrams that saw at least one particle, so dry 10-s slots are absent rather than zero-filled. No record in the archive is all-zero, and every file's time prefix strictly increases.
- Dry-hour policy: hours with fewer than 30 logged records are dropped (209 of 422 hours, holding 1,204 of 56,468 records). The rule uses record counts only.

## Accepted output

- Pinned hours decoded: 422; emitted: 213 (ata 51, bbd 79, blu 83)
- Records: 55,264; particles counted: 5,490,043
- Primary values = bytes: 56,590,336
- Minimum sample: 30,720 values (30 records)
- Median sample: 365,568 values (357 records); 99 of the 213 samples are full 360-record hours
- Maximum sample: 368,640 values
- Value distribution: zero share 0.9678 pooled (per sample 0.837-0.999, median 0.984); 145 distinct values; maximum 181
- Aggregate SHA-256 of the samples concatenated in index order: `86d0a5fc2cc1d5b0939a36d7f9afd99cab64afec5251f6ad98abbda10b8b25f5`

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings. I ran `verify.sh`: `verify_ok samples=213 total_bytes=56590336`.
- **Local build:** `build.sh` and `verify.sh` touch only local files.
- **Byte equality:** I re-parsed all 213 source zips with my own stdlib script. Every record's field 93 equals the stored bytes.
- **Orientation:**
  - Fast-index classes 1-2 sum to exactly 0, matching Parsivel1's unused smallest diameter classes.
  - Mean velocity class rises from about 12 to 20 with diameter.
  - The matrix agrees with the instrument's own field-91 mean velocities.
- **Duplicates and concatenation:** there are no duplicate samples. Time prefixes are strictly monotone in every file. Repeated records are single-particle matrices only.
- **Fill warning (mode_share 0.9987, the largest of 6 sampled windows):** justified.
  - Field 93 has no sentinel, and every record contains at least one particle.
  - The zeros are genuine empty velocity/diameter bins off the terminal-velocity band, not no-data.
  - The data is still rich: 145 distinct values and about 1.8 M non-zero cells.
- **Population:** PSL's sibling `DisdrometerParsivel/Stats/` tree spans many stations and years, 2006-2026. I probed it, and it holds only 2-minute 1-D 32-bin diameter histograms, not the 32 × 32 raw matrix. Raw/ is therefore the whole raw-matrix population.
- **Rights:** I read the disclaimer text from the copy download.sh fetched. Probes of the directory listings found no restriction annotations.
- **Novelty:**
  - `novelty.py --url/--terms` matched only this candidate.
  - `--type/--instrument/--archive` returned 0/0/0.
  - The vocabulary has no comparable type.
- **Credentials:** none appear in any script.
