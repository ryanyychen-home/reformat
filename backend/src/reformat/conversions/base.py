from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ConversionResult:
    outputs: tuple[Path, ...] = ()
    errors: tuple[str, ...] = ()


class Converter(Protocol):
    def __call__(
        self, inputs: tuple[Path, ...], output_dir: Path, settings: dict[str, object]
    ) -> ConversionResult: ...


def not_implemented(*args: object, **kwargs: object) -> ConversionResult:
    raise NotImplementedError("This operation is scaffolded, not implemented")
