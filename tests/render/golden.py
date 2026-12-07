"""Golden SHA-256 digests of the demo-fixture cards.

Card text is outlined to paths from pinned static font instances, so a render is
byte-deterministic: the same summary always produces the same SVG. That makes a
hash a cheap, total regression guard — any accidental change to layout, palette,
animation CSS or font loading moves it.

After an *intentional* change, review the rendered diff and then refresh the
digests with::

    uv run python -m tests.render.golden --update
"""

from __future__ import annotations

import hashlib
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from codemaru.core.summary import build_summary
from codemaru.fixtures.demo import DEMO_INPUT, full_bundle
from codemaru.models.render import RenderOptions, ThemeName
from codemaru.render import render_card, render_error_card

TIMESTAMP = datetime(2026, 5, 31, tzinfo=UTC)
ERROR_MESSAGE = "github: invalid handle"
UPDATE_COMMAND = "uv run python -m tests.render.golden --update"

GOLDEN = {
    # --- begin golden digests ---
    "default": "3f30d57ce6fcaa187b4c425675d0cfb4d467d55ad0bd1be8d12bd33b69fb06be",
    "dark": "3789d70d616b17ca878b9942823df7fc073a253ca0bef1fa8970c0ad23f942ec",
    "transparent": "e256f466a617deade25037408c1e429aa5120ed70b34cbfe67eb29cf6dcd8d6c",
    "compact": "f31080eaf4c101bb3f60bdfb28fa4edbded1a1e5417cc3521993e18e67c5931d",
    "error": "eb77e88a6eb46326c6b527a584e26644ce0f624d39e767522bc173c7a8b487ca",
    # --- end golden digests ---
}


def render_variants() -> dict[str, str]:
    """Render the five reference SVGs from the demo fixture at a fixed timestamp."""
    summary = build_summary(DEMO_INPUT, full_bundle(), TIMESTAMP)
    return {
        "default": render_card(summary, RenderOptions(animate=True)),
        "dark": render_card(summary, RenderOptions(theme=ThemeName.DARK, animate=True)),
        "transparent": render_card(
            summary, RenderOptions(theme=ThemeName.TRANSPARENT, animate=True)
        ),
        "compact": render_card(summary, RenderOptions(compact=True, animate=True)),
        "error": render_error_card(ERROR_MESSAGE),
    }


def digests() -> dict[str, str]:
    """SHA-256 of each reference SVG, keyed the same way as GOLDEN."""
    return {
        name: hashlib.sha256(svg.encode("utf-8")).hexdigest()
        for name, svg in render_variants().items()
    }


def _update() -> int:
    """Rewrite the GOLDEN block in this file with freshly rendered digests."""
    path = Path(__file__)
    body = "".join(f'    "{name}": "{d}",\n' for name, d in digests().items())
    new = re.sub(
        r"(    # --- begin golden digests ---\n).*?(    # --- end golden digests ---\n)",
        lambda m: m.group(1) + body + m.group(2),
        path.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )
    path.write_text(new, encoding="utf-8")
    print(f"updated {len(GOLDEN)} golden digests in {path}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] != ["--update"]:
        print(f"usage: {UPDATE_COMMAND}", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(_update())
