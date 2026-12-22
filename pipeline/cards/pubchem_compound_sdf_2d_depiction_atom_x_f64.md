# PubChem Compound CURRENT-Full SDF 2-D Structure Depiction Coordinates (NCBI PubChem, OEChem 2D layout): Per-Atom Layout X Coordinate (bond-length units, exact 1e-4 decimal lattice, heavily repeated hexagonal/ring motif values), Every Atom of Every Compound in CID Order, Leading 8 MiB (complete records) of One 500,000-CID SDF Shard per Sample, Float64

- Candidate id: `pubchem_compound_sdf_2d_depiction_atom_x_f64`
- Width: float64
- Quantity: 2-D depiction x coordinate of every atom in the canonical PubChem 2-D layout of each compound. The value comes from the V2000 atom-block columns 1-10. Text has 4 decimals; it is parsed to float64. z is identically 0, and y is dropped to keep one homogeneous component.
- Source: https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF/
- Resources: https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF/, https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF/Compound_025000001_025500000.sdf.gz, https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/README
- License: LicenseRef-NCBI-No-Restrictions (the NCBI FTP fair-use disclaimer). The 2-D layout is computed by PubChem, not submitter-asserted.
- License evidence: https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/README
- License quote: Therefore, NCBI itself places no restrictions on the use or distribution of the data contained therein.
- Natural record: One PubChem Compound CURRENT-Full SDF shard (a 500,000-CID range file of 60 MB to 1.2 GB). The sample is a pinned leading 8 MiB byte range of the gzip stream, cut at the last complete '$$$$' record. That bounded-prefix pattern was accepted for the PubChem CID-Mass recipe (640 MiB leading range) and for the lczero and gnomAD range fetches.
- Estimated samples: 40
- Estimated primary values: 20,000,000
- Estimated download bytes: 336,000,000
- Estimated primary bytes: 160,000,000
- Decode path: curl -r 0-8388607 on each of about 40 evenly spaced shards, pinning sha256 of the range. Python zlib.decompressobj(31) handles the truncated gzip; drop the trailing partial record. Split on '$$$$', read the atom count from the counts line, take float(line[0:10]) per atom line, and pack '<d'. Pure stdlib.
- Novelty kind: new_modality
- Measurement type: molecular_2d_depiction_coordinates
- Instrument line: pubchem_oechem_2d_structure_layout
- Archive collection: ncbi_pubchem_compound_sdf
- Novelty evidence: Neither novelty.py --terms (CURRENT-Full) nor a manual grep finds a recipe that decodes Compound SDF atom blocks. The CURRENT-Full path is only mentioned, as a naming convention, in the README of pubchem_cid_monoisotopic_mass_f64, which reads a different file (Compound/Extras/CID-Mass). No vocabulary type covers 2-D chemical depiction layouts. The closest are game_level_vertex_coordinates and cad_brep_geometry, both different processes.
- Homogeneity: One quantity (2-D layout x), one layout engine and release, one exact 1e-4 lattice. The layout uses unit bond length, so ring and chain geometry repeats a small set of offsets (0.5, 0.866, ...). That gives low cardinality and heavy motif reuse within and across compounds. Each sample takes the leading complete records of one shard.
- Risks: 1) Same database as candidate pubchem3d_omega_conformer_atom_x_f64 and the accepted PubChem mass recipe. The files and quantity differ (2-D drawing layout versus 3-D conformer geometry versus computed mass), but a judge may weigh source diversity. Build this one only if the 3-D family is accepted, or treat them as alternatives. 2) Genuineness: depiction coordinates are a computed drawing layout. They are a stable machine-facing artifact in the canonical record, but less physical than conformer geometry. 3) Rule 8, as for the 3-D candidate: records are small, so samples are shard prefixes. 4) Width honesty: 4-decimal lattice values, f32-exact share near 0, about 3e5 levels.
- Probe evidence: The directory lists 359 shard files (60 MB to 1.2 GB). A one-byte range GET with -L on Compound_170000001_170500000.sdf.gz returned 206. A 400 KB range of Compound_025000001_025500000.sdf.gz decompressed to 409 records and 25,266 x values: only 7,980 distinct, range 0.0 to 28.86. The packed f64 compressed 3.73x with zlib-9 and 5.25x with xz, much more structured than the 3-D conformer x (2.0x / 2.56x).

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_64bit/scout.20261222_124210_846821.jsonl`).
