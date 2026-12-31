# Search quality: how Folia is measured

Folia's search decides which passages the Copilot, the agents and the claim checks get to see. If it
misses the right passage, everything built on top is wrong. This page says how good it is, how that
was measured, and what the numbers do not tell you.

## Results

Every document goes through Folia's real index and every question through the same `hybrid_search`
the app uses. "Version 1.0" is the search Folia shipped with before this work (hashed vectors and
rank fusion). "Text only" is the current search without a model. "Current" is the current search
with the local model that ships by default, EmbeddingGemma 2 (4-bit).

| Test set | Language | Measure | Version 1.0 | Text only | Current | Gain over 1.0 |
|---|---|---|---:|---:|---:|---:|
| SciFact, 300 claims over 5,183 abstracts | English | nDCG@10 | 0.534 | 0.686 | **0.837** | +0.303 (0.258 to 0.348) |
| | | recall@5 | 0.557 | 0.743 | **0.899** | |
| SciFact sample, 50 claims | Spanish questions, English papers | nDCG@10 | 0.145 | 0.305 | **0.790** | +0.645 (0.529 to 0.750) |
| | | recall@5 | 0.155 | 0.325 | **0.840** | |
| SCIDOCS sample, 50 titles | English | nDCG@10 | 0.273 | 0.337 | **0.392** | +0.119 (0.059 to 0.180) |
| | | recall@5 | 0.205 | 0.265 | **0.297** | |
| SCIDOCS sample, 50 titles | Spanish questions, English papers | nDCG@10 | 0.029 | 0.117 | **0.380** | +0.351 (0.285 to 0.413) |
| | | recall@5 | 0.028 | 0.091 | **0.273** | |
| QASPER test, 1,310 questions inside one paper | English | MRR | 0.419 | 0.464 | **0.621** | +0.202 |
| | | evidence found in 8,000 characters | 0.665 | 0.755 | **0.848** | +0.183 |

Ranges in brackets are 95 % bootstrap intervals of the paired difference per question.

- **nDCG@10** rewards putting relevant papers near the top of the first ten (1 is perfect).
- **recall@5** is the share of the relevant papers that appear among the first five.
- **MRR** is 1 when the first passage is the right one, 0.5 when it is the second, and so on.
- **Evidence found in 8,000 characters** is the share of the passages annotators marked as evidence
  that fit in the context an AI model receives. For an assistant that must answer from a paper, this
  is the number that matters most.

On a laptop processor (Ryzen 9 8945HS) a question takes about 55 to 85 ms. Indexing runs at 2 to 4
passages a second, so a paper of 40 passages takes 10 to 20 seconds, in the background.

## What changed

1. **A real bilingual embedding model.** Version 1.0 used vectors made by hashing words, which carry
   no meaning. The model runs on your computer, needs no key and sends nothing out.
2. **Scores are fused, not ranks.** Text and meaning scores are normalised and added with weights.
   Averaged over the tuning sets this gave an nDCG@10 of 0.56 against 0.52 for reciprocal rank
   fusion. Most of the difference is in Spanish (0.53 against 0.47).
3. **The weights depend on the language.** When the question and the paper are in different
   languages, matching words says little, so meaning counts for more.
4. **Passages keep their section and their real page.** On five real papers, 23.1 % of passages used
   to cite the wrong page. After the change none does.

## How the test was kept honest

- The passage size and the ranking weights were chosen on **NFCorpus, ClimateFEVER, NQ, HotpotQA and
  QASPER's development split**, whose papers are different from those of the QASPER test in the table.
- **QASPER's test split is the only row that nothing was compared on beforehand.** SciFact and SCIDOCS
  were not used to set any parameter, but their scores were visible while the five candidate models
  were compared, so their rows may be slightly optimistic.
- The final design was then run through Folia's own engine to fill the table.
- The app's own library is never opened; each run builds a throwaway one.

## Limits

- **SciFact is a popular public set.** The embedding model may have seen it during training, which
  would flatter its result there: it beat the other candidates by far more on SciFact than on
  SCIDOCS. QASPER is the more trustworthy confirmation, and the gain holds there.
- **Three rows have only 50 questions.** Their intervals are wide.
- **SCIDOCS stays hard.** It asks which papers are related given only a title, and even strong
  systems score low on it.
- Spanish questions are translations of the English ones (`lightonai/NanoBEIR-es`), over English
  papers. A mostly Spanish library has not been measured.
- The relevance label (`high`, `medium`, `low`) that agents see is calibrated on ClimateFEVER and
  NFCorpus.
  It says how close a passage is, not whether it supports a claim.

## The lighter model

Settings also offers Bekko a8m, a lighter model. It was measured on the same sets, with the same
method:

| Test set | Language | Measure | EmbeddingGemma 2 | Bekko a8m | Text only |
|---|---|---|---:|---:|---:|
| SciFact | English | nDCG@10 | **0.837** | 0.720 | 0.686 |
| SciFact sample | Spanish questions | nDCG@10 | **0.790** | 0.701 | 0.305 |
| SCIDOCS sample | English | nDCG@10 | **0.392** | 0.390 | 0.337 |
| SCIDOCS sample | Spanish questions | nDCG@10 | **0.380** | 0.335 | 0.117 |
| QASPER test | English | MRR | **0.621** | 0.555 | 0.464 |
| | | evidence found in 8,000 characters | **0.848** | 0.809 | 0.755 |

In these runs it indexed between 1.6 and 4.5 times faster than EmbeddingGemma 2. It suits an old
computer or a very large library, at the cost of some quality.

A reranker was tried and left out: on scientific questions it added one or two points, within the
noise of the test, in exchange for a slower search and a further 100 to 270 MB.

## Run it yourself

```bash
uv sync --project backend --extra dev
uv run --project backend python scripts/fetch-model.py --to ./models

# A few minutes. The same check that runs on every change; it fails if quality drops.
FOLIA_MODEL_DIR=./models uv run --project backend --with pyarrow \
  python -m backend.evals.retrieval --suite ci --provider local

# The full table. Hours on a processor; much faster with an NVIDIA card, onnxruntime-gpu and
# FOLIA_ONNX_PROVIDERS=CUDAExecutionProvider.
FOLIA_MODEL_DIR=./models uv run --project backend --with pyarrow \
  python -m backend.evals.retrieval --suite heldout --provider local --json results.json
```

Use `--provider none` to measure search without a model.
