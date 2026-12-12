"""Search the index from the command line and show what each stage returns.

Usage (repository root, virtual environment active, `docker compose up -d`):
    python scripts/demo_search.py "When must a major ICT incident be notified?"
    python scripts/demo_search.py "délai de notification" --lang fr --type regulation
    python scripts/demo_search.py "exit plan" --mode sparse --k 5
    python scripts/demo_search.py "failed authentication attempts" --rerank
    python scripts/demo_search.py --interactive --rerank   # type questions; empty line quits

Modes: dense, sparse, or hybrid (dense top-20 + sparse top-20 fused with RRF). With
--rerank (hybrid only), the hybrid list and the bge-reranker-v2-m3 order are shown side
by side, with each chunk's move. The time of every stage is printed.
"""

import argparse
import sys
import time

from reglens.config import get_settings
from reglens.ingestion.chunking import article_number
from reglens.retrieval.retriever import Retriever
from reglens.retrieval.search import DOC_TYPES, Hit

SNIPPET = 200


def where(hit: Hit) -> str:
    p = hit.payload
    if p.get("type_doc") == "regulations":
        article = article_number(hit.parent_id)
        return f"{p.get('reglement')} art. {article}" if article else str(p.get("reglement"))
    return str(p.get("type_doc"))


def snippet(hit: Hit) -> str:
    return " ".join(str(hit.payload["text"]).split())[:SNIPPET]


def print_list(hits: list[Hit]) -> None:
    for rank, h in enumerate(hits, 1):
        print(f"{rank:>3}  {h.score:7.4f}  {h.parent_id:<45} {where(h):<22} {h.payload['langue']}")
        print(f"     {snippet(h)}")


def print_side_by_side(before: list[Hit], after: list[Hit], k: int) -> None:
    was = {h.chunk_id: r for r, h in enumerate(before, 1)}
    print(f"{'#':>3}  {'hybrid (RRF)':<45}  |  {'reranked':<45} {'score':>6}  move")
    for rank in range(1, k + 1):
        left = before[rank - 1].parent_id if rank <= len(before) else ""
        if rank > len(after):
            print(f"{rank:>3}  {left:<45}  |")
            continue
        h = after[rank - 1]
        moved = was[h.chunk_id] - rank
        move = f"up {moved}" if moved > 0 else f"down {-moved}" if moved < 0 else "="
        print(f"{rank:>3}  {left:<45}  |  {h.parent_id:<45} {h.score:6.3f}  {move}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question", nargs="?")
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="load the models once, then ask questions until an empty line",
    )
    parser.add_argument("--lang", choices=["en", "fr"])
    parser.add_argument("--type", choices=sorted(DOC_TYPES), dest="doc_type")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--mode", choices=["dense", "sparse", "hybrid"], default="hybrid")
    parser.add_argument("--rerank", action="store_true", help="rerank the hybrid list")
    args = parser.parse_args()
    if args.rerank and args.mode != "hybrid":
        parser.error("--rerank applies to --mode hybrid")

    if not args.question and not args.interactive:
        parser.error("give a question or --interactive")

    settings = get_settings()
    t0 = time.perf_counter()
    retriever = Retriever(settings, rerank=args.rerank)
    print(f"models loaded in {time.perf_counter() - t0:.1f} s")
    if args.question:
        show(retriever, args.question, args)
    while args.interactive:
        try:
            question = input("\nQuestion (empty line to quit): ").strip()
        except EOFError:
            break
        if not question:
            break
        show(retriever, question, args)
    return 0


def show(retriever: Retriever, question: str, args: argparse.Namespace) -> None:
    result = retriever.search(question, mode=args.mode, k=args.k, rerank=args.rerank,
                              langue=args.lang, doc_type=args.doc_type)  # fmt: skip
    filters = ", ".join(f"{n}={v}" for n, v in (("lang", args.lang), ("type", args.doc_type))
                        if v) or "none"  # fmt: skip
    print(f"\nQuestion: {question}\nMode: {args.mode}{' + rerank' if args.rerank else ''}"
          f" | filters: {filters} | k={args.k}\n")  # fmt: skip
    if result.before_rerank is not None:
        print_side_by_side(result.before_rerank, result.hits, args.k)
        print("\nReranked chunks:")
    print_list(result.hits)
    stages = " | ".join(f"{s} {v:.0f} ms" for s, v in result.ms.items())
    print(f"\nTime: {stages} | total {sum(result.ms.values()):.0f} ms")


if __name__ == "__main__":
    sys.exit(main())
