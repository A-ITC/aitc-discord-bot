"""Small image assets for isolated zako tests; no production assets required."""

import base64
from pathlib import Path


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII="
)


def create_images(root):
    root = Path(root)
    for name in ("typeA/first.png", "typeA/second.png", "typeB/thumbnail.png"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PNG)
    (root / "typeA" / "README.md").write_text("Not an image", encoding="utf-8")
    return root
