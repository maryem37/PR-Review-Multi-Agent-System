"""Injectable embedding contract; provider selection stays outside this package."""

from collections.abc import Sequence
import math
from typing import Protocol


VECTOR_DIMENSIONS = 256


class Embedder(Protocol):
    def embed(self, text: str) -> Sequence[float]: ...


def vector_literal(embedder: Embedder, text: str) -> str:
    vector = tuple(float(value) for value in embedder.embed(text))
    if len(vector) != VECTOR_DIMENSIONS or not all(map(math.isfinite, vector)):
        raise ValueError("Embedder must return 256 finite numbers.")
    return "[" + ",".join(format(value, ".8g") for value in vector) + "]"
