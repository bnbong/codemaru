"""Command-line interface for static card generation.

``codemaru generate --github <user> --out profile/codemaru.svg`` runs the live
adapters and writes a self-contained SVG to disk — the same scoring/render path
as the hosted API, but without needing the Vercel service. This is what the
GitHub Action (``action.yml``) invokes so users can commit a freshly generated
card into their own repository on a schedule.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from codemaru.adapters.registry import JUDGES
from codemaru.render import render_card
from codemaru.telemetry import configure_logging
from codemaru.web.query import QueryError, parse_request

# Per-flag help text, keyed by registry param. The registry's ``label`` is a UI
# label ("BOJ / solved.ac"); the CLI keeps its own established wording, and a
# judge without an entry here falls back to a label-derived one.
_JUDGE_HELP = {
    "boj": "solved.ac / BOJ handle",
    "leetcode": "LeetCode handle",
    "jungol": "JungOl / 정올 handle",
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codemaru", description="codemaru card generator")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="render a card SVG to a file")
    gen.add_argument("--github", required=True, help="GitHub username")
    for platform in JUDGES:
        gen.add_argument(
            f"--{platform.param}",
            default=None,
            help=_JUDGE_HELP.get(platform.param, f"{platform.label} handle"),
        )
    gen.add_argument("--theme", default="default", help="default | dark | transparent")
    gen.add_argument("--compact", action="store_true", help="compact layout (tier panel only)")
    gen.add_argument(
        "--animate",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="embed the entrance animation (default: on; --no-animate for a static card)",
    )
    gen.add_argument("--out", required=True, help="output path for the generated SVG")
    return parser


async def _generate(args: argparse.Namespace) -> int:
    # Static generation is always live — serving fixtures here would defeat the
    # purpose. Force it on, then drop the cached Settings so the override applies
    # even if some import read settings earlier in the process.
    os.environ["FIXTURE_MODE"] = "false"
    from codemaru.settings import get_settings

    get_settings.cache_clear()

    from codemaru.service import get_summary

    try:
        profile, options = parse_request(
            args.github,
            theme=args.theme,
            compact="true" if args.compact else "false",
            animate="true" if args.animate else "false",
            **{p.param: getattr(args, p.param, None) for p in JUDGES},
        )
    except QueryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        summary = await get_summary(profile)
    except Exception as exc:  # noqa: BLE001 - a workflow wants an exit code, not a traceback
        # Adapters map their own failures to `unavailable` snapshots, so reaching
        # here means something genuinely unexpected broke. Exit 1 (runtime
        # failure) to keep it distinct from exit 2 (bad arguments).
        print(f"error: {exc}", file=sys.stderr)
        return 1

    svg = render_card(summary, options)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(svg, encoding="utf-8")

    status = summary.overall_status.value
    print(f"wrote {out} ({len(svg)} bytes, status={status})")
    if status != "ok":
        # A degraded card still gets written (better than a failed workflow), but
        # surface it so the user can check tokens/handles.
        print(
            f"warning: card is degraded (status={status}); "
            "check GITHUB_TOKEN and the handles you passed",
            file=sys.stderr,
        )
        if getattr(args, "boj", None) and not _solvedac_configured():
            # solved.ac v4 refuses every request without app credentials, so a
            # --boj card can never be complete until they are set.
            print(
                "warning: --boj needs solved.ac API credentials; set "
                "SOLVEDAC_CLIENT_ID and SOLVEDAC_CLIENT_SECRET",
                file=sys.stderr,
            )
    return 0


def _solvedac_configured() -> bool:
    """Whether both solved.ac app credentials are set (values never printed)."""
    from codemaru.settings import get_settings

    settings = get_settings()
    return bool(
        (settings.solvedac_client_id or "").strip()
        and (settings.solvedac_client_secret or "").strip()
    )


def main(argv: list[str] | None = None) -> int:
    # Same structured stdout lines as the service, so an Action run is debuggable
    # from its job log. No-ops when the host process already owns logging.
    configure_logging()
    args = _build_parser().parse_args(argv)
    if args.command == "generate":
        return asyncio.run(_generate(args))
    return 2  # pragma: no cover - argparse enforces a valid subcommand


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
