"""Repository paths independent of a test module's nesting depth."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


LAMBDA = ROOT / "lambda"
