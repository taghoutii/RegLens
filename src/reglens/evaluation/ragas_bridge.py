"""Ragas on top of the project's own components.

`RagasLLM` sends every Ragas prompt through the shared OpenRouter client, so Ragas calls
get the same timeout, retry rules, cache, call log and budget as every other call.
Ragas's own retry loop is set to a single attempt: retries happen in the client only.
Temperature is always the configured one (0), whatever Ragas asks for.
"""

import asyncio
from typing import Any

from langchain_core.outputs import Generation, LLMResult
from langchain_core.prompt_values import PromptValue
from ragas.embeddings.base import BaseRagasEmbeddings
from ragas.llms.base import BaseRagasLLM
from ragas.run_config import RunConfig

from reglens.generation.openrouter import OpenRouterClient
from reglens.ingestion.embedding import ChunkEncoder


class RagasLLM(BaseRagasLLM):
    def __init__(self, client: OpenRouterClient, *, model: str, temperature: float,
                 reasoning_effort: str | None, max_tokens: int = 2048,
                 providers: list[str] | None = None) -> None:  # fmt: skip
        super().__init__(run_config=RunConfig(max_retries=1))
        self.client = client
        self.model = model
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.providers = providers

    def set_run_config(self, run_config: RunConfig) -> None:
        run_config.max_retries = 1  # the client retries; Ragas must not retry again
        self.run_config = run_config

    async def agenerate_text(self, prompt: PromptValue, n: int = 1,
                             temperature: float | None = None, stop: list[str] | None = None,
                             callbacks: Any = None) -> LLMResult:  # fmt: skip
        body = OpenRouterClient.body(
            model=self.model, messages=[{"role": "user", "content": prompt.to_string()}],
            temperature=self.temperature, max_tokens=self.max_tokens,
            providers=self.providers, reasoning_effort=self.reasoning_effort,
        )  # fmt: skip
        completion = await self.client.chat(body)
        return LLMResult(generations=[[Generation(text=completion.text)] * n])

    def generate_text(
        self,
        prompt: PromptValue,
        n: int = 1,
        temperature: float = 0.01,
        stop: list[str] | None = None,
        callbacks: Any = None,
    ) -> LLMResult:
        return asyncio.run(self.agenerate_text(prompt, n, temperature, stop, callbacks))

    def is_finished(self, response: LLMResult) -> bool:
        return True


class RagasEmbeddings(BaseRagasEmbeddings):
    """The local bge-m3 dense vectors, for the Ragas metrics that compare texts."""

    def __init__(self, encoder: ChunkEncoder) -> None:
        super().__init__()
        self.encoder = encoder
        self.run_config = RunConfig(max_retries=1)

    def embed_query(self, text: str) -> list[float]:
        return self.encoder.encode_query(text)[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.encoder.encode_query(t)[0] for t in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return self.embed_query(text)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed_documents(texts)
