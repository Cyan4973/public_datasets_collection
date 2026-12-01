# Movebank BAS/Biotrack solar-geolocator light-level uint8 development

## Outcome

Accepted `movebank_bas_gls_light_level_u8` after one repair cycle.

The family holds the raw light-level logs of British Antarctic Survey (BAS) / Biotrack MK-series solar geolocators worn by free-living birds. One sample is one deployment: one tag on one bird, from deployment to retrieval. The logger samples a photodiode every minute and stores the maximum over each recording interval on its native integer scale 0..64, which clips at 64 in daylight.

The first build bundled all deployments into one series that mixed 120, 300 and 600 s recording intervals. The judge requested a split, because the 2-min deployments carry about 2.4x the lzma bits per value of the others. The recipe now emits one primary series per interval.

Nothing comparable exists locally or downstream at any width. The nearest biologging families are e-obs acceleration (u16) and Lotek collar activity (u8). Measured breadth is OK.

## Source and rights

Three Movebank Data Repository (DSpace 7) packages, fetched anonymously:

| package | handle / DOI | light file | bytes | published MD5 | license |
|---|---|---|---|---|---|
| Red-backed shrikes (Pedersen et al. 2020) | 10255/move.1136, doi:10.5441/001/1.4bt7365c | light-levels.csv.zip | 41,118,193 | a3fcf351acc1d28fe32ed93be54f6c56 | CC0 1.0 |
| Red Knot NZ 2013 (Battley, Lisovski & Conklin 2024) | 10255/move.3104, doi:10.5441/001/1.328 | light-levels.csv | 78,043,472 | 2dda6c4b04ed7eeaf7fe70efa30e5ebc | CC BY 4.0 |
| Antarctic petrels (Descamps et al. 2016) | 10255/move.566, doi:10.5441/001/1.q4gn4q56 | light levels.csv.zip | 26,178,684 | d5ec9637be4f17c71b3a9f8034bc9bc1 | CC0 1.0 |

The reference-data CSVs and READMEs are pinned by size, MD5 and SHA-256. On every download, the license is re-checked from DSpace `dc.rights` / `dc.rights.uri` and from the README text. The recipe README carries the CC BY 4.0 attribution for Red Knot. The data are bird-borne light-sensor values only; no location field is emitted.

## Shape and conversion

- **Parsing:** the light tables are streamed with stdlib csv/zipfile, decoded as latin-1, with columns located by header name.
- **Row filter:** only `solar-geolocator-raw` rows are kept.
- **Maker filter:**
  - shrike: `British Antarctic Survey` tags, 30 tags; 1,616,421 Migrate Intigeo rows excluded
  - petrel: `Biotrack MK4083`, 23 tags; Lotek and Catnip tags excluded
  - knot: no maker column, so all 6 tags must pass the value-lattice test
- **Grouping and order:** rows are grouped by tag plus individual and sorted by (timestamp, event-id).
- **Deployment drops:** a deployment is dropped if it has any value off the 0..64 integer lattice, fewer than 1,000 values, never reaches 64, has one value above 90%, or has fewer than 16 distinct values. None were dropped.
- **Series assignment:** the realized modal step must be exactly 120, 300 or 600 s, and must equal the declared shrike duty-cycle where one exists. A deployment that fails this is dropped as `unsupported_interval` or `interval_mismatch`; none were.
- **Output:** each published integer is written as one byte. Gaps are not filled; non-modal steps are recorded in the index.

## Accepted output

| series | samples | values (= bytes) | min / median / max per sample | share 0 / 64 / 1..63 | max mode share |
|---|---|---|---|---|---|
| `gls_light_level_2min_u8` | 12 (shrike, BAS mk10/mk10s/mk12) | 3,017,718 | 212,399 / 245,025.5 / 288,831 | 46.4% / 40.7% / 13.0% | 0.561 |
| `gls_light_level_5min_u8` | 36 (7 shrike, 6 knot, 23 petrel) | 3,553,940 | 53,856 / 98,063 / 211,391 | 46.6% / 47.2% / 6.2% | 0.753 |
| `gls_light_level_10min_u8` | 11 (shrike, BAS mk10s) | 534,128 | 43,716 / 48,638 / 54,552 | 42.6% / 54.2% / 3.2% | 0.587 |
| total | 59 | 7,105,786 | median 98,207 | 46.2% / 45.0% / 8.8% | |

zlsim breadth: OK. The nearest family for each series:

| series | nearest family | feature distance | compression loss |
|---|---|---|---|
| 2-min | bam_read_mapq_u8 | 0.0595 | 0.010 |
| 5-min | bam_read_mapq_u8 | 0.0831 | 0.043 |
| 10-min | household power_kitchen | 0.0988 | 0.067 |

Several run-structured u8 families compress this material within 3% of its own compressor. Feature distance keeps every series novel.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: PASS. It used an independent split tokenizer, re-derived every byte and the modal step of every deployment, and checked the per-series manifest totals.
- Lattice: all 59 samples use exactly the 42-code BAS MK set (0..20, 22..60 in steps of 2, 64). That includes the 6 knot tags, so their attribution to the BAS/Biotrack design rests on this lattice evidence.
- Source step histogram: computed for every kept deployment from the source CSVs. Every non-modal step is ±1 s clock jitter (119/121, 299/301, 599/601 s), so there are no gaps or sub-interval records, and every shrike row's declared duty-cycle equals its realized step.
- Homogeneity within the 5-min series: the three studies match on lzma bytes per value (0.066 / 0.073 / 0.076) and transitions per value (0.065 / 0.071 / 0.078). The 2-min series (0.146 / 0.186) is now separate.
- Duplicates: no duplicate sha256, and 0 cross-sample collisions among 36,886 informative 288-value windows.
- Traces: printed and inspected. They show genuine night / twilight-ramp / daylight-saturation diel cycles with shading dips.
- Rights: opened item.json, bundles.json and README for each package. The CC0 and CC BY 4.0 grants cover each whole package, including the light bitstreams. No credentials in any script; no personal data.
- Novelty: `novelty.py --url`, `--terms`, `--type/--instrument/--archive` and `--vocabulary` found no same-type, same-instrument, term or downstream matches.
- Volume: a DSpace search found only 3 further CC0 'British Antarctic Survey geolocator' packages (Iberian shrikes, probably overlapping Pedersen 2020; puffins; elaenia). The 11–12 sample counts of the 2-min and 10-min series therefore reflect a limited source. Those packages could support a later extension recipe after their light scale is checked.
