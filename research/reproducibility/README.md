# TravelMemo research reproducibility package

This release accompanies the TravelMemo course research report. It preserves selected synthetic experimental inputs, intermediate results, rankings, answer/assessment outputs, reports and scripts, together with anonymized Tokyo rank observations. It is an evidence release, not a new independent experiment or a snapshot of the entire private application environment.

## Quick start

From the repository root, run:

```sh
python research/reproducibility/recompute.py
```

Python 3.10+; standard library only. The script verifies each published artifact against manifest.json, then recomputes the main synthetic and Tokyo ranking metrics, the two STS comparisons, and the final paired success counts. No model API key, network request or deployment is required. MRR uses the recorded ranks and counts missing ranks as zero; the synthetic test comparison uses the 2,400 single-answer questions, not all 3,000 questions.

## Provenance and boundaries

- manifest.json maps evidence IDs to relative source paths, release paths, SHA-256 hashes, byte sizes and redaction status. Source application commit is recorded separately from the evidence release commit.
- artifacts/closeout: synthetic corpus, evaluation and assistant records.
- artifacts/research-v2/next-stage/natural-recall: exploratory and paired experiment records, including semantic scoring and final confirmation. Retained historical scripts may depend on their original private project layout, model endpoint or environment; they are preserved as research evidence, not advertised as turnkey entry points.
- artifacts/evaluation-full and artifacts/evaluation-adjacency-final: de-identified rank observations for the Tokyo comparison and explicit adjacency diagnosis. These do not redistribute mobility trajectories or original query text. For the original public benchmark and its own conditions, see https://github.com/LaimoKarca/fuzzy-travel-recall-benchmark .
- The STS audit re-aggregates previously recorded AI judgments; it does not establish independent human validation. The paired confirmation uses 207 eligible cases, not a fresh independent holdout. Missing or unresolved judgments are not counted as success.
- Public materials were selected from the private research archive. Personal/private source data, deployment configuration, credentials, machine paths and other nonessential runtime materials are not released. Some text reports are redacted; their source and release hashes differ. The exclusion list documents the screened candidates not included here. It is not a complete listing of private files.
- External data, models and software remain subject to their original licenses and access conditions. This package does not grant rights to redistribute third-party datasets or model weights. Live model outputs cannot be guaranteed identical across model versions, providers or execution times.

The reproducibility script is a deterministic audit of released records. Full historical model execution, the complete private archive, and product deployment are outside this offline audit.
