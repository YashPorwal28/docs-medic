import tomllib
from dataclasses import dataclass
from pathlib import Path

_PRICES = tomllib.loads((Path(__file__).parent.parent / "prices.toml").read_text())


class UnknownModel(Exception):
    pass


@dataclass(frozen=True)
class Price:
    input: float
    cached_input: float
    output: float

    def cost(self, input_tokens: int, cached_tokens: int, output_tokens: int) -> float:
        """`input_tokens` includes the cached ones, as the API reports it."""
        fresh = input_tokens - cached_tokens
        total = fresh * self.input + cached_tokens * self.cached_input + output_tokens * self.output
        return total / 1_000_000


def price_of(model: str) -> Price:
    entry = _PRICES["models"].get(model)
    if entry is None:
        raise UnknownModel(f"no price for model {model!r} in prices.toml")
    return Price(
        entry["input"], entry.get("cached_input", entry["input"]), entry.get("output", 0.0)
    )
