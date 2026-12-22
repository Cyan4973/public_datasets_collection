# Helsinki-NLP OPUS-MT (University of Helsinki, Apache-2.0 / CC BY 4.0 per model card): SentencePiece Unigram Language-Model Piece Log-Probabilities (ModelProto.pieces[].score) of each model's source.spm tokenizer, in stored piece order (control pieces at 0.0, then strictly decreasing EM-fitted log-probs from about -3 to about -15), One opus-mt Model per Sample, Native Float32

- Candidate id: `hf_helsinki_opus_mt_spm_unigram_piece_score_f32`
- Width: float32
- Quantity: Unigram log-probability (natural-log, EM/Viterbi-fitted) of each subword piece in a SentencePiece unigram tokenizer model; protobuf fixed32 float field 'score' of each SentencePiece message
- Source: https://huggingface.co/Helsinki-NLP
- Resources: https://huggingface.co/api/models?author=Helsinki-NLP&limit=1000&cardData=true, https://huggingface.co/Helsinki-NLP/opus-mt-en-de/resolve/main/source.spm, https://huggingface.co/Helsinki-NLP/opus-mt-fi-en/resolve/main/source.spm, https://github.com/Helsinki-NLP/OPUS-MT-train
- License: Apache-2.0 (1,447 Helsinki-NLP repos) or CC BY 4.0 (114 repos), declared per repository in the model-card YAML 'license:' field. Keep only repos whose cardData license is apache-2.0 or cc-by-4.0 (4 have none and must be excluded).
- License evidence: https://huggingface.co/Helsinki-NLP/opus-mt-en-de/raw/main/README.md
- License quote: opus-mt-en-de card: YAML 'license: cc-by-4.0' and '**License:** CC-BY-4.0'. opus-mt-fi-en card: 'license: apache-2.0'.
- Natural record: One OPUS-MT model's source.spm SentencePiece unigram model file (one tokenizer = one fitted unigram LM). target.spm is a statistically identical sibling and is deliberately left out.
- Estimated samples: 1,338
- Estimated primary values: 55,000,000
- Estimated download bytes: 1,070,000,000
- Estimated primary bytes: 220,000,000
- Decode path: curl the source.spm per repo, pinned to a revision sha from the HF API. Pure-Python protobuf walk: top-level field 1 (wire type 2) = SentencePiece submessage; inside it, field 2 (wire type 5) = little-endian float32 score, field 1 = piece bytes (skip), field 3 = type varint. Emit the scores in stored order as LE float32 bytes, byte-identical to the file. I validated this parser on the first 300 KB of opus-mt-en-de source.spm (17,647 pieces decoded). A bounded subset (for example every 2nd model) is fine if the download must be smaller.
- Novelty kind: new_quantity
- Measurement type: tokenizer_unigram_log_probability
- Instrument line: SentencePiece unigram LM trainer (OPUS-MT-train / MarianNMT)
- Archive collection: huggingface.co/Helsinki-NLP
- Novelty evidence: novelty.py --terms sentencepiece opus-mt Helsinki-NLP finds no local recipe, registry, or ledger hit. The only downstream hit is tokens_t5_gutenberg (16-bit token-ID text stream, a different quantity). --type tokenizer_unigram_log_probability and --archive huggingface.co/Helsinki-NLP both return 0. The vocabulary has no tokenizer or LM-parameter type. token_frequency_counts holds integer n-gram counts (u64/u16), not fitted float log-probs. (novelty.py --url crashes with 'Invalid IPv6 URL' from a stored corpus URL, so URL novelty was checked via terms and grep of datasets/, attempts/ and pipeline/.)
- Homogeneity: Single generation process: the SentencePiece unigram trainer run by OPUS-MT-train on OPUS parallel data, one tokenizer per language pair, all native float32 scores. Each file holds 2-3 leading control pieces at 0.0 followed by a strictly decreasing sequence (0 increases seen in 17.6k parsed pieces); 17,444 distinct of 17,647, exponents 2^1-2^3. Vocab sizes vary (about 8k-64k pieces) but the regime is the same. Exclude the opus-mt-tc-* (Tatoeba Challenge, 185 repos) generation to keep one training pipeline.
- Risks: Strict v2: monotone smooth f32 sequences are unusual, but a feature-space neighbour among sorted or cumulative series cannot be ruled out before a build. The download is about 5x primary bytes, since piece strings make up most of each file. Two licenses across repos (both permissive): filter on cardData. Some multilingual repos (mul-en etc.) may share an spm; dedupe by sha256. user_defined/unknown pieces (type 2/3/4) carry score 0.0: keep them in stored order and document this.
- Probe evidence: HF API paging: 1,565 Helsinki-NLP repos, of which 1,338 are opus-mt-* (non-tc); license counts apache-2.0 1,447, cc-by-4.0 114, none 4. HEAD resolve/main/source.spm returns 307 then 200: en-de 768,489 B, fi-en 831,865 B, zh-en 804,677 B, mul-en 706,917 B, en-ROMANCE 779,155 B. A range GET of 300 KB of en-de parsed to scores [0,0,0,-3.1166,-3.2712,...], index 1000 = -9.1288, still decreasing at -12.26.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_203413_267368.jsonl`).
