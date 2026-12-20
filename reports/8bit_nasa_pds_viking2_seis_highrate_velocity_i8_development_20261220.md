# Viking Lander 2 seismometer high-rate raw velocity int8 development

## Outcome

Accepted `nasa_pds_viking2_seis_highrate_velocity_i8` after one repair cycle. It holds the high-rate mode record of the Viking Lander 2 short-period seismometer: raw signed X-axis velocity readings at 20.2 samples/s, stored as native int8, one sample per contiguous acquisition session.

This family is distinct from the accepted `nasa_pds_viking2_seis_event_envelope_u8`. That recipe preserves the onboard, envelope-detected, unsigned 7-bit amplitude codes of event mode, at 1 value/s, from `vpds_event_*amp.csv`. This recipe preserves the raw, zero-centred velocity waveform of high-rate mode from `vpds_high_xdat.csv`. The files differ, no bytes overlap, and the Strict v2 feature distance between the two families is 1.15 to 1.23.

The repair cycle lowered the session minimum from 13 rows, which was just the 1,000-value floor, to 6 rows. Six rows is the scheduled nightly snapshot length. The change also aligned all scope text with the realized output. Sol coverage went from 62 sols to 412 sols (0-559).

## Source and rights

- Source: NASA PDS Geosciences Node, data set `VL2-M-SEIS-5-RDR-V1.0`, volume `VL_9020`, `data/vpds_high_xdat.csv`.
  - Size: 10,339,072 B, 47,361 rows × (6 tag fields + 83 readings).
  - MD5: `351585141d2a608d30d09501fef2d031`, cross-checked against `vl_9020_240503.md5`.
  - SHA-256: `973f33404bfe713000250b5a255365b5247668672be061ee9772e5609bdb0889`.
  - Companion files: the PDS3 label and the `vpds_high_xyzdat_format.txt` document ("7 bit signed integers ... 20.2 samples per second per channel").
- Citation: R. D. Lorenz, Y. Nakamura, J. Murphy, *Viking Seismometer Data Restoration and Meteorological Application*, PDS, 2016.
- Rights: public NASA PDS archive data from a NASA-led mission, restored under NASA MDAP grant NNX12AJ47G.
  - The manifest cites the NASA SMD science information policy, the same basis as 18 accepted recipes, including the same-volume sibling.
  - The NASA Science Data license page (science.data.nasa.gov/about/license) additionally licenses NASA-led mission data as CC0 unless a file is marked restrictively.
  - The label and format document carry only a citation request.

## Shape and conversion

- **Rows and fields:** each CSV row is one 4.11 s telemetry record of 83 readings. Fields 7-89 are written unchanged as two's-complement int8. There is no scaling, offset, differencing or remap, and only the X axis is collected; Y and Z are the same regime.
- **Sessions:** rows are kept in archive order and cut into sessions wherever the row-time step leaves 3.0-6.2 s, with `t = sol*88775.24 + h*3600 + m*60 + s` so local-midnight crossings stay continuous.
- **Dropped rows:** all-zero dropout rows are dropped and break the session. Exact duplicate rows (same time tag and readings) are dropped and are transparent to continuity.
- **Dropped sessions:** sessions under 6 rows, and sessions with mode share ≥ 0.90.
- **Source structure:** high-rate data come in onboard blocks of at most 90 rows (7,470 readings), separated by 17-23 s row-start steps. That block size is why samples cap at 7,470. After sol 59, most sols carry one 6-row snapshot near local 01:00.

## Accepted output

- Label rows parsed: 47,361 (0 malformed, 0 outside int8)
- Dropped: 108 all-zero dropout rows, 149 exact duplicates, 721 short sessions (1,284 rows), 18 near-constant sessions (330 rows)
- Primary samples: 1,079 (45,490 rows)
- Primary values / bytes: 3,775,670 / 3,775,670
- Minimum sample: 498 values (6 rows, 25.1 s)
- Median sample: 2,739 values (about 141 s)
- Maximum sample: 7,470 values (90 rows, 387.1 s); 94 full 90-row blocks
- Session-length mix: 362 six-row snapshots (284 starting in local hour 01)
- Sol coverage: 412 distinct sols, 0-559
- Byte share: 87% in sols 0-59 (647 samples)
- Readings outside 7-bit -64..63: 6,393 (0.17%), 137 at the rails, mostly in the sol 405-406 windy sessions
- Mode share per sample: median 0.21, max 0.886
- Aggregate decoded SHA-256 (samples in index order): `89df1736e112121d0e69061c98bb279d62e7b7a64318595803446020977be0e7`

## Judge checks

- **gate.py:** I ran it myself. It passed with no warnings: 3,775,670 values, 1,079 samples, median 2,739.
- **verify.sh:** I ran it myself. It passed (47,361 rows, 0 bad, 1,079 samples byte-identical) via an independent csv/array two-pass re-derivation. build.sh is local-only and no script contains credentials.
- **Bytes:** I decoded samples from every regime with `struct`.
  - Early daytime sessions: sd about 3.5.
  - Nightly snapshots: sd about 16, dominated by a large recurring ~4 s lander pulse.
  - Sol 406 windy sessions: sd up to 38, a smooth ±127 oscillation.
  - Lattice: every sample has gcd 1, all 256 values occur, and there is no wrap or ×2 artifact.
  - Duplicates: there are no duplicate samples. Repeated row payloads (1.3% of rows) are near-silent quiet rows, not tape re-reads.
  - Quietest session: its 0/1 floor keeps the record-synchronous blip at readings 21-24, so it is not fill.
- **Segmentation:** inside sessions, steps are 4-5 s (99.8%). After session ends they are 17-23 s, 8-9 s or about one sol. Rows recur every 4.293 s against a 4.109 s row length, so about 3.7 readings per row gap are unarchived. Row joins therefore carry a jump about 2× the within-row step. This is telemetry framing of one stream, matching the accepted envelope sibling's row concatenation; it is noted here rather than blocking.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` were run. `--url` crashed on an unrelated recipe's URL ("Invalid IPv6 URL", a tool bug), so I grepped manifests by hand: only the envelope sibling uses this volume, and it excludes `vpds_high_*`. Seismic waveforms at 8 bits already exist downstream (`seismic_waveform_u8`), so this is labelled `new_content_same_modality`.
- **Strict v2:** verdict OK. Nearest is BAM impact-echo i8 at fdist 0.353 (d_bf 0.58); production gap -4.85%. From the library vectors I computed fdist 0.922 to `seismic_waveform_u8` and 1.15/1.23 to the Viking envelope families. There are no redundant series, sibling clones, fill warnings or interleave warnings.
- **Rights:** I opened the SMD policy page and the NASA Science Data license page (CC0 for NASA-led missions) and checked the label for restrictive notices; there are none.
