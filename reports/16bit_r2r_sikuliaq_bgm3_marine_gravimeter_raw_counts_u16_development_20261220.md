# R/V Sikuliaq BGM-3 marine gravimeter raw counts uint16 development

## Outcome

Accepted `r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16`. The recipe keeps native 1 Hz raw sensor counts from the Bell BGM-3 forced-feedback marine gravimeter (S/N 222) aboard R/V Sikuliaq. They come from the Rolling Deck to Repository (R2R) raw underway gravimeter filesets.

Each count is proportional to total vertical specific force, that is, gravity plus ship heave acceleration. The material therefore shows two states of one sensor:
- in port, a fixed level held within a few counts;
- underway, wave-driven oscillation of hundreds to thousands of counts at swell periods.

Novelty is labelled **new content in a known modality**:
- Raw gravimeter feedback counts already exist at 32 bits: `earthscope_sg_igets_superconducting_gravimeter_lgz_counts_i32`, a land instrument with a tide-dominated signal.
- Marine gravity exists only as a processed free-air anomaly product: `ncei_trackline_usgov_shipboard_freeair_gravity_i16`.

This is the first raw marine-gravimeter stream and the second R2R source, after the Sally Ride winch recipe.

## Source and rights

- **Source:** R2R BagIt fileset bags at `https://service.rvdata.us/data/cruise/<cruise>/fileset/<id>`, which answers 303 to the R2R Globus HTTPS endpoint. Access is anonymous.
- **Selection:** the R2R API lists 140 Sikuliaq Bell BGM-3 raw filesets (format 100051, `Bell BGM-3 rawdata`). Their licenses split as follows:
  - 112 Public Domain Mark 1.0;
  - 2 CC0 1.0;
  - 22 CC BY-NC-SA 3.0 US (excluded);
  - 4 unreachable at discovery (excluded).

  Of the 114 eligible bags, ordered by cruise id, every second one is pinned. That gives 57 bags from SKQ201402S to SKQ202313S.
- **Download:** 555,809,678 tar.gz bytes, holding 1,023 daily logs and 4.42 GB of text, which are streamed and never extracted.
- **Integrity:**
  - the exact Content-Length of each bag;
  - the tag-manifest md5s;
  - the size and md5 of every payload member, pinned in `files.tsv` from each bag's `file-info.txt` and `manifest-md5.txt`.
- **License:** each bag's `bag-info.txt` declares `R2R-License: Creative Commons - Public Domain Mark 1.0` (55 bags) or `... CC0 1.0 Universal` (2 bags). `download.sh` re-checks this line before and after each fetch, and `verify.sh` re-checks it in every local bag. Fileset DOIs (`doi:10.7284/<fileset_id>`) are cited as R2R requests.

## Shape and conversion

- **Natural record:** one daily log, `data/grav_bgm3_222.YYYYMMDDThhmmZ`. It has a `#` header that names the sensor (`Gravimeter BGM-3, Serial Number: 222`) and the parameter line. Data lines look like `grav_bgm3_222<TAB>ISO-time<TAB>04:CCCCCC SS`.
- **Primary series:** the 6-digit Raw_Counts value `CCCCCC`, converted int → uint16 LE in file order. There is no resampling, gap filling, clipping or de-duplication.
- **Auxiliary series:** the 2-digit status `SS` (00 good, 01 platform issue, 02 sensor issue, 03 both), stored as aligned uint8 that does not count toward floors.
- **File-level drop rules:**
  - fewer than 1,000 records;
  - any prefix other than `04`;
  - any count above 65,535;
  - more than 1% malformed lines;
  - constant counts.

  Only the first rule fired, dropping 2 files: SKQ201705S 20170423T2350Z (569 records) and SKQ202217T 20221214T0000Z (21 records).
- **Build statistics:** 0 malformed lines, 0 backward time steps, 1,621 recorded zero counts (kept), and 995,341 records (1.2%) with a non-zero status (kept).

## Accepted output

| Item | Value |
|---|---|
| Members decoded / kept / dropped | 1,023 / 1,021 / 2 |
| Cruises (samples per cruise) | 57 (4-45) |
| Primary values | 83,384,961 |
| Primary bytes | 166,769,922 |
| Minimum sample | 1,416 values |
| Median sample | 86,400 values |
| Maximum sample | 87,908 values |
| Value range | 0 to 54,600 counts (bulk 20,000-30,000) |
| Distinct values per sample | 19 to 23,108 (median 5,826) |
| Auxiliary status series | 1,021 samples, 83,384,961 bytes |

- Aggregate SHA-256 over the per-sample SHA-256 values, in index order: `2202de36f53fe6a2911f67fcc8883d88c8ff4a1db4f3e76676e760d40a8e13ca`
- Strict v2: **OK**.
  - Nearest family: `local:empiar_10994_sbfsem_bsed_slices_u16` (fdist 0.1875, d_bf 0.069, c_top3 0.070; not a clone).
  - Own best_bf 1.416, top op `zl.range_pack`, gap_pct -1.1.
  - Family mode share 0.026.

## Judge checks

- **Gate:** I ran `gate.py` myself. PASS with no warnings.
- **verify.sh:** I ran it myself: exit 0 in 6m34s, with 1,023 members checked. It re-derived all 1,021 primary and 1,021 auxiliary samples byte for byte with its independent regex-free parser. It also checked index fields, sha256, stored min/max, alignment, floors, the absence of duplicates or degenerate samples, and the manifest totals.
- **Local-only build:** `build.sh` streams the local bags with tarfile `r|gz` and does no network I/O.
- **Bytes, inspected with stdlib `struct`/`array('H')`:**
  - Distribution: unimodal around 24-26k. Per-sample standard deviation runs from 1.0 (port days) to 5,430 (heavy seas), median 895. Entropy is 5.9-13.0 bits and zlib ratio 1.10-2.38x.
  - Source match: I parsed the source text of SKQ202204S 20220308 myself, and it equals the stored sample.
  - Values above 40k (59 samples) are short spikes on rough-weather days.
  - Zeros appear inside sensor-fault stretches that the source flags with status 01.
  - 1,021 distinct sha256 values and 1,021 distinct 64-value prefixes, so there are no near-duplicates.
- **Repeated logger records:** a full scan of all 83.4M source lines found 15,217 lines (0.018%, in 21 files) that exactly repeat the previous line, with identical timestamp, value and status, in bursts of about 50-200. No timestamp repeats with a different value. These repeats, not a faster logging rate, explain the days above 86,400 records; the builder's summary misattributes it. They are kept under the declared no-de-duplication policy, which is negligible here.
- **Homogeneity:** every file asserts the S/N 222 sensor header and the `04` prefix. The API confirms one device (format 100051) on one vessel. Other ships' BGM-3 meters are excluded.
- **Rights:** I read `bag-info.txt` in the local SKQ202204S bag myself (PDM 1.0); verify.sh enforces the license line for all 57 bags. The rvdata.us page footer copyright covers the website, not the filesets. The scripts contain no credentials, and no personal data is emitted (bag-info contact names are never read into output).
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` find no marine-gravimeter count family locally, in the registry, in the ledger or downstream. The `--url` mode crashes on an unrelated manifest URL, a known tool bug.
- **Minor notes (not blocking):**
  - The manifest says observed values are "about 15,000-35,000". The realized range is 0-54,600, with rare tails above 40k.
  - The README does not mention the 0.018% repeated logger lines.
