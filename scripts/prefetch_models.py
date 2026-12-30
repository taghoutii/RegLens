"""Download exactly the model files the pipeline loads, and nothing else.

Usage (repository root, virtual environment active):
    python scripts/prefetch_models.py                       # both models
    python scripts/prefetch_models.py --model BAAI/bge-m3   # one of them
    python scripts/prefetch_models.py --verify              # also load them once

In the API image this runs as its own layer, before the source is copied, so a code change
does not re-download 4.6 GB.

Why an explicit file list, and why `hf_hub_download` rather than `snapshot_download`:

  `BGEM3FlagModel` and `FlagReranker` both call `snapshot_download` with no
  `allow_patterns` (FlagEmbedding/.../encoder_only/m3/runner.py:65), so they demand the
  whole repository. For `BAAI/bge-m3` that adds `onnx/model.onnx_data` (~2.27 GB of ONNX
  weights this pipeline never loads) and the README images; `transformers` 5.x then looks
  for `model.safetensors`, finds none on `main`, and follows the open conversion pull
  request `refs/pr/130` to fetch the same weights a second time. Left alone, a cold build
  moves well over 9 GB to use 4.6 GB.

  `huggingface_hub` checks a cached snapshot for completeness before serving it offline,
  which is why a partially filled snapshot raises `IncompleteSnapshotError` under
  `HF_HUB_OFFLINE=1`. That check reads the *cached tree listing*
  (`_snapshot_download.py:_raise_if_incomplete_snapshot`) and returns early when there is
  none: "If the tree listing is not cached we cannot tell, so we do nothing". Fetching
  file by file never caches a tree listing, so the check is skipped and the offline
  `snapshot_download` inside FlagEmbedding simply returns the folder. No placeholder files
  are needed - the zero-byte `onnx/*` stubs used while running locally are not required
  here and must not be shipped.

Set HF_HUB_OFFLINE=1 at runtime so FlagEmbedding resolves from this cache instead of
re-reading the repository on every start.

The spaCy models are not downloaded here: `en_core_web_md` and `fr_core_news_md` are pip
wheels in the `models` extra (pyproject.toml), installed into site-packages.
"""

import argparse
from pathlib import Path

from huggingface_hub import hf_hub_download

# Exactly what FlagEmbedding loads. Verified against a working cache: everything else in
# these repositories (README, images, .gitattributes, the whole onnx/ tree for bge-m3,
# assets/ for the reranker) is never opened by this pipeline.
MODELS: dict[str, list[str]] = {
    # Bi-encoder: dense + sparse. sparse_linear.pt and colbert_linear.pt are the heads
    # plain transformers does not carry; FlagEmbedding loads them beside the base weights.
    "BAAI/bge-m3": [
        "config.json",
        "pytorch_model.bin",
        "sentencepiece.bpe.model",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "sparse_linear.pt",
        "colbert_linear.pt",
    ],
    # Cross-encoder reranker. This repository does ship model.safetensors on main, so
    # there is no conversion pull request to follow.
    "BAAI/bge-reranker-v2-m3": [
        "config.json",
        "model.safetensors",
        "sentencepiece.bpe.model",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
    ],
}


def fetch(repo_id: str, files: list[str]) -> int:
    """Download each file of `repo_id`; return the bytes now on disk for it."""
    total = 0
    for name in files:
        path = Path(hf_hub_download(repo_id, name))
        size = path.stat().st_size
        total += size
        print(f"  {size / 1e6:>9.1f} MB  {name}")
    return total


def verify(repo_id: str) -> None:
    """Load the model once, so a missing file fails the build instead of the first query."""
    if repo_id == "BAAI/bge-m3":
        from FlagEmbedding import BGEM3FlagModel

        model = BGEM3FlagModel(repo_id, use_fp16=False, devices="cpu")
        out = model.encode(["warm-up"], batch_size=1, max_length=32,
                           return_dense=True, return_sparse=True,
                           return_colbert_vecs=False)  # fmt: skip
        print(f"  loaded: dense {len(out['dense_vecs'][0])} dims, "
              f"sparse {len(out['lexical_weights'][0])} terms")  # fmt: skip
    else:
        from FlagEmbedding import FlagReranker

        reranker = FlagReranker(repo_id, use_fp16=False, devices="cpu")
        score = reranker.compute_score([["warm-up", "warm-up"]], max_length=32)
        print(f"  loaded: score {score}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", action="append", choices=sorted(MODELS),
                        help="only this model (repeatable); default: all")  # fmt: skip
    parser.add_argument("--verify", action="store_true",
                        help="load each model once after downloading")  # fmt: skip
    args = parser.parse_args()

    repos = args.model or sorted(MODELS)
    grand_total = 0
    for repo_id in repos:
        print(repo_id)
        total = fetch(repo_id, MODELS[repo_id])
        grand_total += total
        print(f"  {total / 1e9:.2f} GB in {len(MODELS[repo_id])} files")
        if args.verify:
            verify(repo_id)
        print()

    print(f"total: {grand_total / 1e9:.2f} GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
