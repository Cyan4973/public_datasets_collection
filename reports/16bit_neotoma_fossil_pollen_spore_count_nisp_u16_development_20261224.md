# Neotoma fossil pollen and spore count (NISP) uint16 development

## Outcome

Accepted `neotoma_fossil_pollen_spore_count_nisp_u16`: raw fossil pollen and spore counts from the Neotoma Paleoecology Database API v2.0. Each value is a number of identified specimens (NISP): how many grains of one taxon a palynologist counted under the light microscope in one sediment level of a lake, bog or marsh core. One sample is one Neotoma dataset of type `pollen`, the published count table of one collection unit (usually one core).

The family is new to the corpus as a source and as a quantity. The only nearby recipe is `meteoswiss_ogd_pollen_hourly_airborne_concentration_u16`: hourly airborne grains/m³ from automatic traps, a different instrument, quantity and generation process, and not a Strict v2 neighbour. Taxon-abundance tallies already exist elsewhere (USGS BBS bird counts u8, 10x UMI counts u16), so the novelty is labelled `new_source`, not `new_modality`.

## Source and rights

- Source: Neotoma API v2.0. `GET /v2.0/data/datasets?datasettype=pollen&limit=10000` gives the list, used for drift reporting only. `GET /v2.0/data/downloads/<datasetid>` gives one JSON per dataset.
- Pin: `pollen_dataset_ids.tsv`, 6,973 `pollen` datasetids as of 2026-12-24 (sha256 `7943dc4f590a39306861042df39431079b0231b2aa872ffff3650d12e9d21b95`).
- Download: 6,973 of 6,973 payloads stored, 0 gaps, 74,034,836 gzip bytes. A per-dataset decoded-JSON sha256 is in `download_manifest.tsv`.
- License: CC BY 4.0. The Neotoma Data Use and Embargo Policy says: "All data available through the Neotoma Paleoecology Database are free to use with attribution under a CC BY 4.0 license". Constituent databases may not violate that license, and Appendix 2 adds only citation preferences (e.g. Fyfe et al. 2009 for EPD/ALPADABA).
- Attribution: required at three levels (Neotoma, constituent database, dataset). `build.sh` writes `filtered/<id>/attribution.tsv` with the constituent database, PI, DOIs, site and collection unit of every emitted dataset.
- Access: anonymous, no key. Embargoed datasets are not served.

## Shape and conversion

- **Record walk:** `data[0].site.collectionunit.dataset.samples[]` (levels) in served order, then `datum[]` in served order.
- **Filter:**
  - A datum is kept when units is `NISP`, element is `pollen`, `spore` or `pollen/spore`, ecologicalgroup is not `LABO`, and value is not null.
  - LABO rows (Lycopodium/Eucalyptus marker spikes, sample quantity) are excluded, as are colony, ascospore and cyst elements, charcoal, and all non-NISP units.
- **Write:** values go out unchanged with `struct.pack('<%dH')`.
- **Whole-dataset skips:**
  - any non-integer value (the 0.5 half-grain convention): 535
  - any value above 65535: 7
  - fewer than 1,000 kept values: 3,924
  - byte-identical table under a lower datasetid: 16
- **Order:** the API serves each level's taxa ascending by value. Every sample is therefore a down-core sequence of short sorted ramps (about 29 values per level). Taxon identity is not emitted. The order is kept as served, not re-sorted.
- **Level order:**
  - 1,946 of the 2,491 emitted datasets serve levels in strictly ascending depth.
  - The other 545 keep the API's level order, which has depth inversions (a few are fully shuffled, e.g. dataset 52020).
  - The README's "by depth in every probe" describes only the probes.

## Accepted output

- Pinned datasets: 6,973; payloads parsed: 6,973.
- Primary samples: 2,491 (European 1,593, North American 470, Latin American 131, African 104, Alpine 83, Indo-Pacific 60, other 50).
- Primary values: 6,015,338.
- Primary bytes: 12,030,676.
- Values per sample: minimum 1,000, median 1,811, maximum 30,127.
- Value range: 0 to 52,736 (Isoetes, dataset 506).
- 87,747 values (1.46%) exceed 255; 2,066 of 2,491 samples have a maximum above 255.
- Zeros: 52,128 (0.87%), all from 22 dense uploads that record explicit zero counts.
- Aggregate SHA-256 of the samples concatenated in index order: `2490b1ffadd52e26ef1043d8113d2b0a484350db8f29c85abdec9c5c016962a8`.
- Strict v2: STRONG.
  - Nearest family: `tr_ood:inspirehep_author_count_u16` at fdist 0.509, d_bf 0.29.
  - Best ratio 4.37; the production compressor is 15.5% below it.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings. `verify.sh` PASS when I re-ran it: 2,491 samples verified, 16 duplicates dropped, emitted set equals the re-derived qualifying set.
- **Local-only build:** `build_nisp.py` and `verify_nisp.py` contain no network code. The download log shows 6,973 stored and 0 gaps. A grep found no credentials.
- **Counts, not concentrations:** I decoded every sample with struct. Most values are small: 30% are exactly 1 and per-sample medians are 2-5. Per-level grain sums have a 5th-95th percentile of 220-1,577, which matches pollen sums, not concentrations.
- **Large values:** values of 5,000 or more appear in 84 datasets and are Sphagnum, Isoetes, Pediastrum and similar super-abundant aquatic or peat palynomorphs.
- **Sorted order:** raw JSON (dataset 12) shows the API sorting each level by value. In every sample, the number of descents is at most levels - 1.
- **Filter composition:** kept values are TRSH 44%, UPHE 39%, VACR 6.5%, AQVP 4.3%, UNID 3.3%, fungal plus algal spores about 0.9%. Only 181 kept rows across 4 datasets have "exotic" in the name, and those are exotic taxa, not markers.
- **Near-duplicates:** a 10-gram overlap scan found about 12 near-duplicate pairs, about 0.45% of values. Examples: Gorgo Basso uploaded in both ALPADABA and EPD; the Moossee and Burgäschisee cores extended in later high-resolution versions. These are distinct DOIs, the share is negligible, and it was not worth a repair.
- **Rights:** I fetched the policy page myself and confirmed the CC BY 4.0 sentence, the CC deed link, and that Appendix 2 is citation-only.
- **Novelty:** the term check matches only the MeteoSwiss airborne-pollen recipe. `--type`, `--instrument` and `--archive` find 0 matches. `novelty.py --url` crashes inside urlparse on some corpus URL; a manual grep of manifests, the registry and candidates finds no Neotoma recipe.
