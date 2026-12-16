# ENA PRJNA1286176 Ion Torrent S5 ZM flow-signal int16 development

## Outcome

Accepted `ena_prjna1286176_ion_s5_zm_flow_signal_i16`: native int16 Ion Torrent per-nucleotide-flow incorporation signals, taken from the original submitted Torrent Suite BaseCaller BAMs of NCBI BioProject PRJNA1286176 and served by ENA.

This is the first semiconductor (pH-sensing) sequencing material in the corpus. It shares the `sequencing_flowgram` measurement type with the accepted `ena_prjeb2065_454_sff_flowgrams_u16`, but the quantity differs:

| | Ion Torrent (this recipe) | Roche/454 (accepted) |
|---|---|---|
| detection | pH step per incorporation | light intensity |
| stored values | signed int16, 256 × base, even-only lattice | unsigned, 100 × base |
| 0-mer noise | negative values present | values ≥ 0 |
| flow order | non-cyclic, 850 flows | fixed 400-flow TACG cycle |
| read layout | ragged reads | fixed 400 values per read |

Strict v2 measured it STRONG. The nearest family overall is `tr_ood:m3d_iwr6843_hsi_adc_iq_i16` at fdist 0.4034, an mmWave radar ADC family rather than the 454 family. Its production gap is −0.04%.

## Source and rights

- Source: ENA submitted files of PRJNA1286176 (olive rhizosphere/root-endosphere 16S and ITS amplicons; Ion GeneStudio S5 Plus).
  - ENA lists 60 runs, of which 59 have a submitted BAM (42–903 MB, about 27 GB).
  - Files are fetched anonymously from `ftp.sra.ebi.ac.uk/vol1/srr/SRR343/`.
- Pinned objects: 10 whole BAMs, 710,447,362 bytes. Each is pinned in `sources.tsv` with ENA `submitted_bytes`, `submitted_md5` and `read_count`.
- License: INSDC open data policy and NCBI molecular-data policy.
  - INSDC resources "include raw sequence reads and alignments", and "INSDC Members exchange data and make exchanged data freely accessible without restrictive licensing as part of the scientific record".
  - NCBI "places no restrictions on the use or distribution of the data contained therein" and does not accept data with reuse restrictions.
  - Same basis as the accepted 454 SFF recipe.
- Safety: environmental soil/plant microbiome DNA, no human subjects. Header sample codes and server names are not emitted.

## Shape and conversion

Each Torrent Suite BAM is one IonCode barcode (one biological sample) of one Ion 530 chip run. It is the BaseCaller's output unit. A read carries `ZM:B:s`, a typed little-endian int16 array holding the normalised measured signal per nucleotide flow × 256.

One sample is the concatenation of every read's ZM array, in file order, with flows in flow order: a ragged [read, flow] matrix. A single read holds 81–850 values (per-file medians 384–716), which is below the median floor. Using the acquisition file as the record follows the accepted 454 SFF region-file and FCS event × channel precedents. The auxiliary series `ion_zm_read_flow_count_u16` (uint16 per-read ZM length) allows exact re-splitting and does not count toward acceptance.

The decoder is pure stdlib:

- strict BGZF: every block's CRC32 and ISIZE are checked, and the EOF block is required
- BAM record parse, then an aux-tag walk that must end exactly at the record end
- each read must have exactly one `ZM:B:s`; its payload is copied verbatim

No rescaling, filtering or imputation is applied. `ZP`, `ZA`, `ZF`, `ZB`, `ZC`, `ZG`, bases, qualities and names are excluded.

The build enforces per-file invariants:

- n_ref = 0
- every @PG is BaseCaller `5.16-6/2ccc1088`
- one sha256-pinned 850-flow FO across all read groups and files
- one KS matching `TCAG+barcode+GAT`
- one `s5/530/` PU
- PL `IONTORRENT`
- read count equal to ENA `read_count`

Selection is the 10 smallest submitted BAMs (42.5–89.5 MB), forced by the 1 GB primary cap: the 11th smallest file is already 142 MB. The files are 7 bacterial 16S barcodes (chip DAJB00575) and 3 fungal ITS barcodes (chip DAJB00568). Instrument, chip type, BaseCaller build, flow order, unit and lattice are identical across both groups; only the amplified locus differs.

## Accepted output

- Samples: 10, one per submitted BAM
- Reads: 767,953 (47,606–104,096 per file; all equal ENA `read_count`)
- Primary values: 375,410,460
- Primary bytes: 750,820,920
- Minimum sample: 22,355,700 values (SRR34395468, C7_RIZ_16S)
- Median sample: 41,074,888 values (gate)
- Maximum sample: 47,134,117 values (SRR34395458, C14_RIZ_16S)
- Value range: −368..3580; 1,632 distinct values overall; 0 odd values
- Negative (0-mer noise) fraction: 12.1–16.6% per file
- Auxiliary per-read lengths: 1,535,906 bytes (not counted)

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` → PASS, no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` myself and it passed.
  - The independent gzip-module decoder re-derives all 10 samples and the auxiliary arrays byte for byte.
  - Read counts, sha256, min/max, manifest totals and band structure are all consistent.
- **Bytes:** I decoded all samples with stdlib `array('h')` and split them into reads using the auxiliary lengths.
  - The mean of the first 8 flows is about [250, −9, 248, −12, −1, 244, −3, 236] in every file. That is the TCAG key signature over flows TACGTACG, which confirms the semantics and scale.
  - There are 0 duplicate ZM arrays per file and the top value (0) is only 3–4%.
  - zlib on a 4 MB prefix gives 1.66–1.72×.
  - int16 is the native B:s type, so nothing is widened.
- **Headers:** I read the C7_RIZ_16S and C4_RIZ_ITS headers with a separate gzip reader.
  - Both have 94–95 per-block read groups, the same PU prefix, BaseCaller VN, 850-flow FO and PL IONTORRENT, and n_ref 0.
- **Rights:** I fetched the INSDC policy page and the NCBI policies page myself; the quoted language is above.
  - The manifest's second quote ("no use restrictions or licensing requirements…") comes from the historic INSDC statement and is not on today's page. It is a citation detail.
- **Novelty:**
  - `novelty.py --url` on the project URL, the ftp path and the accession: no matches.
  - `--terms`: Ion Torrent matches nothing outside this recipe; "flowgram" matches only the 454 family and its downstream mirror.
  - `--type sequencing_flowgram`: only the 454 recipe; same instrument line 0, same archive 0.
- **Strict v2:** STRONG. No redundant series, no sibling clones, no fill or interleave warnings.
- **Non-blocking note:** the manifest and README describe ZM as "phase-corrected". Torrent Suite documentation reportedly calls ZM normalised signal that still includes phasing effects; the compressed 2-mer peak near 430–480 is consistent with that. I could not verify it against the documentation. The emitted bytes are unaffected.
