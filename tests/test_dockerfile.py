import re
from pathlib import Path

DOCKERFILE = Path(__file__).parent.parent / "Dockerfile"


def test_playwright_package_matches_base_image():
    """The browsers are baked into the base image, and each playwright release only launches its
    own browser build. Dependabot bumps the FROM tag but not the pip pin."""
    text = DOCKERFILE.read_text()
    image = re.search(r"^FROM \S+/playwright/python:v([\d.]+)-", text, re.M)
    package = re.search(r"\bplaywright==([\d.]+)", text)
    assert image and package
    assert package[1] == image[1]
