# AusAEM (WA) 2020-21 Eastern Goldfields & East Yilgarn TEMPEST Airborne Electromagnetic Survey: HPRG-Corrected X/Z Secondary-Field Decay Windows (15 windows, fT) per Flight Line, Float32

- Candidate id: `ga_ausaem20_tempest_em_hprg_windows_f32`
- Width: float32
- Quantity: TEMPEST fixed-wing time-domain AEM receiver response: EMZ_HPRG and EMX_HPRG, 15 off-time window amplitudes in fT per 0.2 s fiducial (HPRG = height/pitch/roll/geometry corrected). Each row is one ground-conductivity transient decay curve.
- Source: https://ecat.ga.gov.au/geonetwork/srv/eng/catalog.search#/metadata/e0c85080-a1ab-4841-8bec-c0b060ca5809
- Resources: https://d28rz98at9flks.cloudfront.net/144621/144621_00_0.zip
- License: CC-BY-4.0
- License evidence: https://ecat.ga.gov.au/geonetwork/srv/api/records/e0c85080-a1ab-4841-8bec-c0b060ca5809/formatters/xml
- License quote: Creative Commons Attribution 4.0 International Licence (eCat 144621 ISO record legal constraints; the GA/GSWA release of 4 Feb 2021)
- Natural record: One survey flight line (the dfn 'Line' field): the fiducial x 15-window matrix of EMZ_HPRG and of EMX_HPRG (two primary series), fiducial-major and window-minor, with null rows (-999.999999) dropped.
- Estimated samples: 200
- Estimated primary values: 47,500,000
- Estimated download bytes: 530,000,000
- Estimated primary bytes: 190,000,000
- Decode path: Pure stdlib. The zip (4,537,897,542 B, Accept-Ranges) has a zip64 central directory. The members are AusAEM_20_Goldfields&Yilgarn_EM_data/Eastern_Goldfields_AusAEM2020-WA_Final_EM.dat (deflate, local header at offset 3209075008, 160,295,178 B compressed / 596,534,988 B) and East_Yilgarn_AusAEM2020-WA_Final_EM.dat (header at 3610999666, 370,093,605 B / 1,333,283,700 B), plus their .dfn files. download.sh range-GETs each member's local header and deflate stream with curl -C - and pins the sizes. build.sh uses zlib.decompressobj(-15) to stream-inflate. Rows are fixed-width ASCII with 114 whitespace tokens: tokens 0-35 scalars, 36-50 EMX_NonHPRG, 51-65 EMX_HPRG, 66-74 X misc, 75-89 EMZ_NonHPRG, 90-104 EMZ_HPRG, 105-113 Z misc. Group by Line, parse float('%12.6f') and write struct '<f'.
- Novelty kind: new_modality
- Measurement type: airborne_tem_decay
- Instrument line: CGG TEMPEST fixed-wing time-domain AEM
- Archive collection: ga_ecat_ausaem
- Novelty evidence: novelty.py --url on the cloudfront zip and --terms tempest ausaem: no matches in recipes, registry, ledger or downstream. No AEM / time-domain EM measurement type in --vocabulary. Read-only zlsim fingerprint pre-screen (zlsim.sample_features plus percentile_distance against all 1,046 32-bit library families; feature axis only), on 134,910 values from the first 8,994 rows: EMZ_HPRG nearest is downstream:h1_cpvtx_t._0 at 0.1019, then h1_pvtx_t at 0.1075 and sdd_feat at 0.1136. EMX_HPRG nearest is h1_cpvtx_t at 0.1116, then msd_feat_011 at 0.1276. Both are well past the 0.05 redundancy threshold and close to STRONG (0.12).
- Homogeneity: One system (CGG TEMPEST fixed-wing, 25 Hz base frequency, same 15-window gate set), one contractor and one processing flow (HPRG-corrected, final), one campaign (AusAEM WA 2020-21, two adjacent blocks), one unit (fT). Keep only the HPRG-corrected series, not the raw non-HPRG duplicate. X and Z are separate primary series. Tie lines and traverse lines have the same format and can stay, or the builder can restrict to traverse lines (Line < 9000000-style numbering).
- Risks: ASCII→f32 parse (precedent: KGS LAS and GRAV-D). The values are 6-decimal fixed and fit exactly within f32 precision at these magnitudes. Window amplitudes decay smoothly within a row, which compressors may exploit, but the pre-screen says the bytes are novel. Range download is ~530 MB of compressed members inside a 4.5 GB zip. The offsets must be pinned and the header's local extra-field length re-read at download time. Zip64 parsing was confirmed in the probe. Flight-line counts are estimated, not counted (the .dat was only partially inflated). Possible confusion with the sibling GA candidates below: this is a separate host and instrument.
- Probe evidence: HEAD: 200, Content-Length 4537897542, Accept-Ranges bytes. Remote central-directory listing via range GETs gave the member table above. The 1,143 B EM .dfn was inflated and lists 58 DEFN fields, including EMX_HPRG:15f12.6:UNIT=fT and EMZ_HPRG:15f12.6:UNIT=fT. Inflating the first 3 MB of the Eastern Goldfields EM.dat gave 10.96 MB of ASCII, 8,994 rows of 114 tokens (Line 2017001, Flight 80, 2020-10-30). EMZ windows range -0.0089 to 11.85 fT and decay monotonically per row.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_115442_938264.jsonl`).
