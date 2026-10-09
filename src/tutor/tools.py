"""JSON CLI exposing the read-only practice tools and the validated rebuild.

The CLI is the stable contract used by the Pi adapter in the ``piano-tutor``
workspace (TKT-008). On success stdout is a single JSON document. On any error
the message goes to stderr and the process exits non-zero.

Commands::

    python -m src.tutor.tools query --sql "SELECT ..."
    python -m src.tutor.tools stats --scope trailing --trailing-days 14
    python -m src.tutor.tools phrase-compare --since 2026-09-01 --min-attempts 3
    python -m src.tutor.tools rebuild --gap-sec 300
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from src.constants import DEFAULT_SESSION_DIR
from src.sessionizer import rebuild
from src.sessionizer.sessionizer import DEFAULT_DB_PATH, DEFAULT_SESSION_GAP_SEC

from .db import open_readonly, run_query
from .queries import practice_stats, phrase_compare


class ToolError(RuntimeError):
    """Structured, non-fatal tool failure surfaced to the caller as JSON."""


def rebuild_practice_db(
    gap_sec: float | None = None,
    *,
    input_path: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Run the validated sessionizer rebuild and report what was published.

    The sessionizer writes a candidate, validates it, and only then publishes,
    so a validation failure leaves the previous database untouched. This
    function never writes SQL itself. A raised rebuild error is returned as a
    structured failure instead of being swallowed.
    """
    target_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    target_input = Path(input_path) if input_path is not None else DEFAULT_SESSION_DIR
    try:
        sessions, notes, events = rebuild(
            target_input,
            target_db,
            gap_sec if gap_sec is not None else DEFAULT_SESSION_GAP_SEC,
        )
    except Exception as error:  # noqa: BLE001 - surfaced as structured data
        return {
            "tool": "rebuild_practice_db",
            "ok": False,
            "error": str(error),
            "error_type": type(error).__name__,
            "db_path": str(target_db),
            "input_path": str(target_input),
        }
    return {
        "tool": "rebuild_practice_db",
        "ok": True,
        "sessions": sessions,
        "notes": notes,
        "events": events,
        "rebuilt_at_utc": datetime.now(timezone.utc).isoformat(),
        "db_path": str(target_db),
        "input_path": str(target_input),
    }


def _resolve_db(args: argparse.Namespace) -> Path:
    return Path(args.db) if args.db else DEFAULT_DB_PATH


def _cmd_query(args: argparse.Namespace) -> dict[str, Any]:
    db_path = _resolve_db(args)
    conn = open_readonly(db_path)
    try:
        return run_query(conn, args.sql, max_rows=args.max_rows)
    finally:
        conn.close()


def _cmd_stats(args: argparse.Namespace) -> dict[str, Any]:
    return practice_stats(
        _resolve_db(args),
        args.scope,
        since=args.since,
        until=args.until,
        trailing_days=args.trailing_days,
    )


def _cmd_phrase_compare(args: argparse.Namespace) -> dict[str, Any]:
    return phrase_compare(
        _resolve_db(args),
        since=args.since,
        min_attempts=args.min_attempts,
        limit=args.limit,
    )


def _cmd_rebuild(args: argparse.Namespace) -> dict[str, Any]:
    return rebuild_practice_db(
        args.gap_sec,
        input_path=Path(args.input) if args.input else None,
        db_path=Path(args.db) if args.db else None,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.tutor.tools",
        description="Read-only practice tools and validated rebuild for the piano tutor.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    query = subparsers.add_parser("query", help="run a guarded read-only query")
    query.add_argument("--sql", required=True)
    query.add_argument("--db", default=None)
    query.add_argument("--max-rows", type=int, default=200)
    query.set_defaults(func=_cmd_query)

    stats = subparsers.add_parser("stats", help="Tier A rollup statistics")
    stats.add_argument(
        "--scope", choices=["day", "week", "lifetime", "trailing"], default="lifetime"
    )
    stats.add_argument("--since", default=None)
    stats.add_argument("--until", default=None)
    stats.add_argument("--trailing-days", type=int, default=14)
    stats.add_argument("--db", default=None)
    stats.set_defaults(func=_cmd_stats)

    phrase = subparsers.add_parser(
        "phrase-compare", help="Tier B repeated-phrase comparison"
    )
    phrase.add_argument("--since", default=None)
    phrase.add_argument("--min-attempts", type=int, default=3)
    phrase.add_argument("--limit", type=int, default=20)
    phrase.add_argument("--db", default=None)
    phrase.set_defaults(func=_cmd_phrase_compare)

    rebuild_parser = subparsers.add_parser(
        "rebuild", help="run the validated sessionizer rebuild"
    )
    rebuild_parser.add_argument("--gap-sec", type=float, default=None)
    rebuild_parser.add_argument("--input", default=None)
    rebuild_parser.add_argument("--db", default=None)
    rebuild_parser.set_defaults(func=_cmd_rebuild)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except Exception as error:  # noqa: BLE001 - CLI boundary
        print(f"error: {error}", file=sys.stderr)
        return 1
    payload = result if isinstance(result, dict) else {"result": result}
    json.dump(payload, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
