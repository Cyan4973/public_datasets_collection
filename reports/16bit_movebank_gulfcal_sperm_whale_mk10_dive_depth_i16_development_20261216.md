# Movebank Gulf of California sperm whale MK10 dive depth int16 development

## Outcome

Accepted `movebank_gulfcal_sperm_whale_mk10_dive_depth_i16`. It holds the 1-Hz barometric dive depth from every recovered Wildlife Computers MK10 (Advanced Dive Behavior, ADB) archival tag that was implanted in adult sperm whales (*Physeter macrocephalus*) in the central Gulf of California in 2007-2008.

The corpus has no dive-depth family at any width. The nearest family by quantity is `imos_atf_acoustic_tag_pressure_adc_u8`, which holds raw 8-bit pressure codes that Vemco acoustic transmitters on sharks send at irregular receiver detections. This recipe is a regular, archival, calibrated depth log in metres at 16 bits, with full dive-cycle structure. Same physical modality, new source, instrument and width, so the label is `new_content_same_modality`. The four accepted Movebank recipes (BAS GLS light u8, e-obs ACC u16, Intigeo wet count u8, Lotek activity u8) are other studies and sensors.

## Source and rights

- Package: Movebank Data Repository, handle 10255/move.940, doi:10.5441/001/1.rj857167. Irvine LM, Mate BR, Palacios DM, Follett TM (2019), supplement to Irvine et al. 2017, *Ecology and Evolution*, doi:10.1002/ece3.3322.
- Primary input: `Sperm whales Gulf of California 2007-2008-accessory.csv.zip`.
  - Bitstream `a5dc3831-4e4e-44b3-b02b-a7caa129af9e`, 46,329,250 bytes, MD5 `2076f8136d3e4c18c84ba221508fa939`.
  - One deflate CSV member, CRC32 `0x47ae8998`, 1,094,356,440 bytes uncompressed. It is streamed, never extracted.
- Pinned helpers: reference-data CSV (5,177 bytes, SHA-256 `f92c5329...3b32`) and README.txt (10,153 bytes, SHA-256 `1a1da179...f760`). The DSpace item and bundle JSON are re-checked on every download and build.
- License: CC0 1.0.
  - Item metadata: `dc.rights` = "CC0 1.0 Universal" and `dc.rights.uri` = http://creativecommons.org/publicdomain/zero/1.0/.
  - README: "This data file is licensed by the Creative Commons Zero (CC0 1.0) license."
  - The citation request is an academic norm, not a license condition.
- Population: the package abstract states that "27 ADB tags were deployed ... of which 10 were recovered for data download". Exactly those 10 deployments have rows in the accessory CSV. The other 17 reference deployments have none and are listed in `ingest_stats.json`.

## Shape and conversion

- Natural record: one tag deployment, keyed by (`tag-local-identifier`, `individual-local-identifier`). Its complete published `bar:barometric-depth` series forms the sample, in (timestamp, event-id) order.
- Tag MK10-00837 was reused on two different whales (2007 `4400837`, 2008 `4700837`). These are kept as separate deployments.
- Conversion: published integral decimal strings (`-64.0`) become `int`, written as little-endian int16. There is no scaling, offset correction, sign flip, smoothing, resampling or gap filling. A fractional or out-of-int16 value is fatal.
- Row policy: invisible, empty, out-of-window, malformed and duplicate-timestamp rows are dropped and counted. On this source the count is 0 for every rule.
- The set of 10 deployment keys is pinned exactly in both build and verify.
- The source sign convention is kept: negative below the surface. The near-surface readings carry the tag's uncorrected pressure-sensor offset and drift. That offset varies by tag and over a deployment, from about +6 m down to about -9 m; for example, 2008MX-MK10-10843 drifts from +2 to -9 m over 27 days. The README and manifest wording ("0..+5 m") understates this. The recorded value range is correct.

## Accepted output

- Samples: 10, one per recovered deployment
- Primary values: 6,354,370
- Primary bytes: 12,708,740
- Per-sample values: min 52,141 (14.5 h), median 431,641, max 2,309,161 (26.7 days)
- Value range: -1502..+9 m
- Distinct values per sample: 294 to 1,471
- Mode share per sample: 0.047 to 0.206 (no fill flag)
- Cadence: strictly 1 Hz, except 2007MX-MK10-05963, which has 4 unfilled gaps totalling 134 s (largest step 50 s)
- Rows dropped by any rule: 0
- Strict v2: STRONG. Nearest family `local:skadi_srtm_hgt` at fdist 0.409, best_bf 9.05, top op `zl.range_pack`, gap_pct 1.56. No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py staging/movebank_gulfcal_sperm_whale_mk10_dive_depth_i16`: PASS, no warnings.
- Ran `verify.sh` myself: PASS in 29 s.
  - It used an independent hand-parsed central directory, raw zlib inflate with CRC32 and size check, and a byte tokenizer.
  - It re-parsed 6,354,370 rows (0 malformed, 0 duplicates) and matched every sample byte, index statistic and manifest total.
- Confirmed that `build.sh` and `dive_depth.py` use only local files, that the scripts contain no credentials, and that `download.sh` is curl-only, resumable and checksum-pinned.
- Decoded all 10 samples with `struct`:
  - Deltas are small integers (about 50% zero, 99th percentile of |delta| 2-3 m/s, max 5-14 m/s). The one exception is a native 96 m tagging transient in the first 220 s of 05922.
  - The longest constant run is 47-90 s, so there is no interpolation or fill plateau.
  - Values are on an honest 1-m lattice (about 50/50 odd and even).
  - Dive counts are plausible: about 40 dives per day below -100 m, against the 42.6 per day reported in the abstract.
  - The first values of 00829 match the card's raw CSV probe.
  - The 11-bit range justifies int16.
- Opened `item.json` and `README.txt` myself and confirmed the CC0 statements and the DOI. Confirmed the abstract's "10 were recovered" statement, which explains the 10 of 27 population.
- Novelty:
  - `novelty.py --url` only matches the shared Movebank path patterns of other studies.
  - Term searches find no dive-depth family locally, in the registry or downstream.
  - `--type animal_dive_depth` and `--instrument` return 0 members.
- Homogeneity: one study, one species, one tag model (27/27 MK10 PAT), one column, one unit and lattice, one cadence.
