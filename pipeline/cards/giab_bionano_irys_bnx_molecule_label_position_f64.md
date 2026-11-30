# Genome in a Bottle Bionano Irys Nt.BspQI Raw Single-Molecule Optical Maps: Per-Molecule Label Positions (BNX 1.2, bp), Float64

- Candidate id: `giab_bionano_irys_bnx_molecule_label_position_f64`
- Width: float64
- Quantity: Base-pair position of each Nt.BspQI label along each imaged nanochannel-stretched DNA molecule (>=100-150 kb). Written to 0.1 bp; values reach ~1.2e6+, above which float32 cannot hold the 0.1 bp decimals.
- Source: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/BioNano/
- Resources: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/BioNano/GM24385.zip, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/BioNano/all.bnx, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/ChineseTrio/HG005_NA24631_son/BioNano/GM24631.zip, https://ftp-trace.ncbi.nlm.nih.gov/README.ftp
- License: LicenseRef-NCBI-Public-Data + GIAB open data, no embargo
- License evidence: https://ftp-trace.ncbi.nlm.nih.gov/README.ftp
- License quote: "NOTE: ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC." (the same evidence backs the accepted ncbi_geo_mm285_methylation_idat_mean_u16). The NIST GIAB FAQ adds: "All GIAB data is made available with no embargo on publications using the data".
- Natural record: One Irys run block (molecules sharing a RunId; 23 runs for HG002). Primary = that run's concatenated label-position lines in file order. Molecules are tiny (median 16 labels), so the acquisition run is the sample. Alternative: one sample per genome file.
- Estimated samples: 45
- Estimated primary values: 90,000,000
- Estimated download bytes: 435,000,000
- Estimated primary bytes: 730,000,000
- Decode path: Stream GM24385.zip and GM24631.zip with stdlib zipfile (deflated BNX). Read RunIds from the '# Run Data' rows. For each '0' molecule line (RunId is the last field), parse the next '1' line's tab-separated floats into array('d'), little-endian f64. The last value on each '1' line equals the molecule Length; document it or drop it.
- Novelty kind: new_modality
- Measurement type: optical_genome_map_label_positions
- Instrument line: Bionano Genomics Irys (Nt.BspQI nick-labelling, nanochannel imaging)
- Archive collection: ncbi_giab_ftp
- Novelty evidence: novelty.py --url (GIAB BioNano dir) --terms bionano bnx 'optical map' giab: no matches in any layer. It differs from the HPRC candidate in instrument (Irys vs Saphyr), chemistry (Nt.BspQI nick-labelling vs DLE-1), level (raw molecules vs consensus) and byte regime (values under ~2e6 with frequent resets vs runs up to 1e8).
- Homogeneity: Single Irys model, Nt.BspQI, Detect Molecules 2.0.1.5741, BNX 1.2, 0.1 bp lattice. HG002 alone is ~49M values (~394 MB). Add HG005 only if its header matches; HG003 plus HG004 would exceed 1 GB.
- Risks: (1) Rights are a policy statement, not a licence. (2) Width: ~99% of values would round-trip through float32. (3) Same modality as the HPRC candidate; build only if that one fails or bytes clearly differ. (4) Run-level grouping of tiny molecule records is a judgment call.
- Probe evidence: HG002 BioNano/ holds GM24385.zip (217M) and all.bnx (Content-Length 647,712,190). Also found: HG003 all.bnx 843M; HG004 934M; HG005 Molecules.bnx 558M with GM24631.zip 217M; NA12878 MtSinai all.bnx 461M. The zip central directory shows GM24385/all.bnx deflated from 647,712,190 to 217,529,375 bytes. Header: 'BNX File Version: 1.2' with 23 run rows. A 2 MB slice had 7,651 molecules, 151,964 values, max 1,212,873.7; scaled up, ~49.2M values for HG002. README.ftp contains the public-unrestricted sentence.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_115601_338127.jsonl`).
