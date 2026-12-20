# ORFEO HPC BMC/IPMI CPU1 temperature uint8 development

## Outcome

Accepted `orfeo_hpc_ipmi_processor_temperature_c_u8`.

It holds the CPU (processor 1) package temperature that each node's baseboard management controller (BMC) reports over IPMI in the ORFEO production HPC datacenter (AREA Science Park / University of Trieste). The sensor is `Processor_1_Temp`, unit `C`, in native integer degrees Celsius, polled about once per second. One sample is one host's UTC day.

This family is distinct from the accepted `orfeo_hpc_net_interface_cumulative_bytes_recv_u64`. That recipe uses a different Zenodo record (19455362, the net table), a different quantity (cumulative NIC byte counters) and a different width (u64). No hardware or CPU temperature telemetry existed in the local or downstream corpus at any width. Novelty kind: new quantity within datacenter telemetry.

## Source and rights

- Original deposit: *HPC infrastructure measures dataset - ipmi_sensor table [6/13]*, Pasianotto, Cozzini, Tosato, Zenodo 2026, DOI 10.5281/zenodo.19454147. The 13-part index is 10.5281/zenodo.19468082.
- License: CC BY 4.0.
  - The DataCite `rightsList` says "Creative Commons Attribution 4.0 International", `rightsIdentifier` `cc-by-4.0`. `download.sh` re-checks this field and saves the JSON.
- Access: zenodo.org returns HTTP 403 to the collection network. The files come from the Hugging Face mirror `Zenodo-ML/HPC-Infrastructure-Measures-IPMI-Sensor-Table` at the pinned revision `8a0d205bec09c992d48d345e81e1f143021fe015`.
  - Each day file is pinned by its LFS SHA-256 and size.
  - The mirror card's YAML says `license: other`, but its body says "Original License: cc-by-4.0" with the legalcode URL, and it preserves the authors and the DOI.
  - The grant comes from the original deposit, as for the accepted ORFEO net-table sibling.
- Download: 965,592,451 B, nine Parquet files of 100–111 MB. They are parquet-cpp-arrow 17.0.0 exports from QuestDB, ZSTD-compressed and dictionary-encoded.

## Shape and conversion

- **Natural record:** one host's `Processor_1_Temp` timeline from one published UTC-day file. Days are every third day from 2026-03-02 to 2026-03-26, covering all seven weekdays.
- **Selection:**
  - Rows with `name == 'Processor_1_Temp'` and `unit == 'C'` (target name with another unit: 0 rows).
  - Null values dropped and counted: 0.
  - Rows stable-sorted per host by timestamp. Exact duplicate timestamps keep the first row: 87 dropped, all on 2026-03-05, with 0 value conflicts.
  - Host-days need at least 3,600 readings, and are dropped if one value fills 99% or more of them. 0 host-days were excluded.
- **Value check and cast:** every value must be an integer in 0..127, or the build fails; there is no clipping. The Parquet DOUBLE is cast exactly to `uint8`. Nothing is resampled or gap-filled. Gaps over 1.5 s are counted per sample.
- **Excluded host:** dgx002 reports `Processor_1_TEMP_CPU1`. It is excluded, not remapped: absent on 8 days and missing from the 2026-03-02 file.
- **Build path:** `scripts/ipmisel.py` selects rows by the dictionary index of the name column.
- **Verify path:** `scripts/verify_samples.py` decodes every row of every column with the generic `orfeopq.decode_chunk` and regroups independently.
- **Self-test:** a synthetic Parquet self-test cross-checks both paths.
- **Reader provenance:** `orfeopq.py` is the accepted sibling's reader plus a PLAIN DOUBLE decoder; the diff contains nothing else.

## Accepted output

- Source rows scanned: 1,439,227,057. Target rows: 46,501,479, which is 3.23%.
- Hosts: 60 on every day:
  - 23 Ceph storage nodes;
  - 7 EPYC, 13 Genoa, 2 fat and 4 thin compute nodes;
  - 4 GPU and 3 DGX nodes;
  - 3 Kubernetes dev nodes and the OnDemand portal.
- Primary samples: 540 (9 days × 60 hosts)
- Primary values and bytes: 46,501,392
- Sample size: minimum 7,124 values (genoa004 on 2026-03-26, a partial day), median 86,400, maximum 86,400 (413 samples at exactly 86,400).
- Value range: 26–96 °C. Distinct values per sample: median 13, maximum 59.
- Mode fraction per sample: 515 samples below 0.50 and 25 in 0.50–0.80; maximum 0.659, so 0 samples are at or above 0.80.
- Aggregate SHA-256 of the samples concatenated in index order: `f36146bf8578345925baa54fb8de8bf6831b07cf6c11e24d28e81ba318f21d0a`
- Strict v2: OK.
  - best_bf 38.29, top op `zl.delta_int`, gap_pct 2.77.
  - Nearest family: `local:covertype_uci:cov_col_55` at fdist 0.109, but d_bf 0.58 and c_top3 0.65, so it is not a clone.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself; exit 0 in 1 min 39 s. All 9 SHA-256s match, the selftest passes, and all 540 samples, every index field, the ingest stats and the manifest counts match the independent full-column re-derivation. build.sh uses only local files, and the Python scripts make no network calls.
- **Bytes:** I read all 540 samples with stdlib Python.
  - The delta histogram is 0: 96.2%, ±1: 3.1%, ±2: 0.42%. That shape fits a single sensor; mixed-in sensors (RPM, voltages, inlet temperatures) would break it.
  - Run lengths are multiples of 5, which matches the BMC refresh period under 1 Hz polling.
  - Timestamps carry sub-second offsets and never exceed 86,400 per day.
  - Per-class ranges are plausible: ceph 27–62 °C, genoa 59–92 °C.
- **Near-duplicates:** all SHA-256s are unique. Among 15,930 same-day host pairs, the highest same-index equality is 0.92, for identical idle Genoa nodes on a Saturday; only 3 pairs reach 0.9. Same host across days reaches at most 0.56.
- **Rights:** I read the saved DataCite JSON (cc-by-4.0, title, creators) and the pinned mirror README. I could not cross-check mirror checksums against Zenodo, because zenodo.org returned 403 to both curl and WebFetch. Rights rest on the DataCite record plus the SHA-pinned mirror, the same basis as the accepted sibling.
- **Novelty:**
  - `novelty.py` terms and URL fragments, `--type/--instrument/--archive` and `--vocabulary` show no hardware-temperature family at any width.
  - The same archive collection is shared only with the net-counter sibling.
  - The full-URL mode of `novelty.py` crashed on a pre-existing IPv6-URL bug, so I grepped the manifests directly instead.
- **Non-blocking README fix for a later hygiene pass:**
  - The "Selection rules" paragraph ("many idle hosts sit above 80% one-value fill") and the "Caveats" section ("may raise gate fill warnings at 80% or more"; "about 28-86 °C") are stale probe-time statements.
  - The realized output has 0 samples at or above 0.80 fill and spans 26–96 °C.
  - The README "Scope" section, the manifest and ingest_stats are accurate.
