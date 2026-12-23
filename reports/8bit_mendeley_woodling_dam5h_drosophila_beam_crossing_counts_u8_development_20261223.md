# TriKinetics DAM5H Drosophila beam-crossing counts uint8 development

## Outcome

Accepted `mendeley_woodling_dam5h_drosophila_beam_crossing_counts_u8`. It covers all 24 monitor files of the Woodling et al. DAM5H deposit on Mendeley Data (8633hm46p5 version 1).

Each sample is one fly: the native per-minute `CT` count of one tube over the whole recorded run. `CT` is the total number of infrared beam interruptions over the tube's 4 beams, as written by DAMSystem3.

The corpus has no other insect-locomotor or beam-break family. The closest local family is the Movebank Lotek collar activity counts, which come from a different sensor (collar accelerometer) and a different organism (wildebeest). This is therefore a new source of animal-activity counts, not a new modality.

## Source and rights

- **Source:** Mendeley Data 8633hm46p5 v1, *Sex- and strain-dependent effects of ageing on sleep and activity patterns in Drosophila*. Nathan Woodling, University of Glasgow, published 2024-01-02, doi:10.17632/8633hm46p5.1.
- **Download:** the official public-api bulk zip. It answers with a 302 redirect to a presigned S3 object that is valid for 300 s; download.sh re-resolves the redirect on every resumed attempt.
- **Zip:** 36,008,716 bytes.
  - Pinned in the recipe: the sha256 of the central-directory and EOCD tail (`18745002…1015`), plus the CRC32, compressed size, uncompressed size and offset of all 29 members.
  - Whole-file sha256 logged by download.sh: `808fce763c6e50eaa0078cc82c6a6b3dc8d3d13754b5a4e19550e84e15a71ff5`.
- **Licence:** CC BY 4.0. The API record declares `data_licence` short_name 'CC BY 4.0' (url http://creativecommons.org/licenses/by/4.0) for the whole deposit, and identifies no third-party content.
  - download.sh re-validates id, version, DOI, title, the DAM5H method text and the licence on every run.
  - Attribution and the changes made are recorded in the manifest.

## Shape and conversion

- **Natural record:** one DAM5H tube channel, i.e. one individually housed fly in a 65 mm tube. The sample is that fly's complete series of CT rows in stored minute order.
- **Kept:** only `CT` rows, channel fields 10-41. Each decimal count is written unchanged as one uint8; a value above 255 is fatal.
- **Excluded:**
  - the C1-C4 single-beam rows (siblings whose sum is CT);
  - the CBOE rows (a different quantity);
  - the pre-recording `Ct` rows (status 24 and 51).
- **Metadata:** genotype, age and sex from All_Monitor_Info.csv go into the index only.
- **Not used as sample boundaries:** the 2-day analysis windows.
- **Channel filter:** channels with fewer than 10 non-zero minutes would be dropped; none was.
- **Known upstream quirk:** the 8 w1118 files open mid-record, so their first CT minute (index 2) has no C1-C4 rows. That CT value is native and is kept. verify.sh skips the sum cross-check only for that leading minute, and only when all four C rows are absent. It logs those minutes: exactly 8.

## Accepted output

- **Monitors:** 24 of 24 (Canton-S 2-9, w1118 2-9, Dahomey 5-12); channels 32 of 32 per monitor.
- **Primary samples:** 768.
- **Primary values and bytes:** 4,255,616.
- **Sample lengths:** Canton-S 5,540; w1118 5,507; Dahomey 5,576 or 5,577 minutes (about 3.8 days). Median 5,540.
- **Gaps:** 0; missing minutes: 0; channels dropped: 0.
- **Value range:** 0..149, overall zero fraction 0.412, per-sample zero fraction 0.04-0.98, at least 11 distinct values per sample.
- **Aggregate decoded SHA-256** (samples in index order): `7df1debc15a88ac2bfc6d0193dbb3b906ec40539144df7baa65439d6ce2284ee`.
- **Strict v2:** STRONG.
  - Nearest family: `local:usda_fia_p2veg_subplot_structure_cover_pct_u8` at fdist 0.42 (d_bf 0.21, c_top3 0.23).
  - Best ratio 2.09, top operation zl.sparse_num, production gap -0.91%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh`, re-run by me:
  - selftest ok;
  - verify ok, 768 samples and 4,255,616 bytes, byte-compared against parser B and the separate raw-zlib reader;
  - CT = C1+C2+C3+C4 held for every minute except the 8 logged leading w1118 minutes.
- build.sh and verify.sh read only local files; network access happens only in download.sh (curl). No credentials anywhere.
- **Bytes**, inspected with stdlib Python:
  - All 768 lengths match the index.
  - The value histogram is zero-heavy and decays smoothly to 149.
  - Example runs show sleep bouts (long zero runs) between bursts of 10-50 counts.
  - The 768 digests are unique.
  - Within a monitor, the highest cross-channel correlation is 0.63 and the median is 0.20.
- **The value-15 excess** (2.8% against about 1.2% for neighbouring values; 48 samples above 5%): I traced it in the raw rows. Every CT=15 minute decomposes as (15,0,0,0) or (0,0,0,15), meaning one end beam (food side or cotton side) fires 15 times per minute. This is a native instrument or behaviour signature, not a conversion artefact, and I accept it as recorded.
- **Rights:** I opened the locally fetched API record. CC BY 4.0 covers the deposit, the uploader is the author, and the record identifies no third-party content.
- **Novelty:**
  - novelty.py `--terms` and `--type/--instrument/--archive` find no comparable family: 0 same-type, 0 same-instrument.
  - Downstream `transformer/source_data/u8` has no activity family.
  - `novelty.py --url` crashed inside the tool (an unrelated manifest URL raises 'Invalid IPv6 URL'), so I grepped datasets/, attempts/, reports/ and the ledger instead: 8633hm46p5 and DAM5H appear only in this candidate's ledger row.
- **Homogeneity:** one instrument model, one lab protocol, one count scale and one quantity. Strain, age and sex are biological covariates, not regime changes.
- **Volume:** the whole published population is taken. The 36 MB download is mostly the excluded C1-C4 and CBOE text, so this is not a thin aggregate behind a huge download.
- **Advisory (tooling, outside this recipe):** `tools/autocollect/novelty.py --url` aborts on a malformed URL in some existing manifest and should be made robust.
