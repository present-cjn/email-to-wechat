import argparse
import logging
import sys
from datetime import datetime

from .config import AppConfig, ConfigError
from .date_window import single_day_window, yesterday_window


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="email-to-wechat")
    parser.add_argument("--env-file", default=".env", help="Path to dotenv-style config file.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("check-config", help="Validate configuration that can be checked locally.")

    run_parser = subparsers.add_parser("run", help="Fetch matching emails and create WeChat drafts.")
    run_parser.add_argument(
        "--mode",
        choices=("column", "briefing", "article"),
        default="column",
        help="Draft mode. column creates 'AI、金钱与碳基生物'; briefing creates a tech briefing; article preserves the old flow.",
    )
    run_parser.add_argument("--dry-run", action="store_true", help="Render locally without publishing.")
    run_parser.add_argument("--limit", type=int, default=10, help="Maximum messages to process.")
    run_parser.add_argument(
        "--max-drafts",
        type=int,
        default=None,
        help="Maximum matching messages to render or publish. Real runs default to 1; dry runs default to unlimited.",
    )
    run_parser.add_argument("--include-seen", action="store_true", help="Include already-seen IMAP messages.")
    date_group = run_parser.add_mutually_exclusive_group()
    date_group.add_argument("--yesterday", action="store_true", help="Process yesterday's messages by local date.")
    date_group.add_argument("--date", help="Process messages from a local date in YYYY-MM-DD format.")
    run_parser.add_argument(
        "--ignore-state",
        action="store_true",
        help="Dry-run already processed messages. Refused for real publishing.",
    )
    run_parser.add_argument(
        "--reprocess",
        action="store_true",
        help="Allow real publishing for already processed messages. Use with --max-drafts for controlled rebuilds.",
    )

    sample_parser = subparsers.add_parser("render-sample", help="Render a local .eml file.")
    sample_parser.add_argument(
        "--mode",
        choices=("column", "briefing", "article"),
        default="column",
        help="Rendering mode for the sample.",
    )
    sample_parser.add_argument("path", help="Path to an .eml file.")

    return parser


def configure_logging(config: AppConfig) -> None:
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = AppConfig.from_env_file(args.env_file)
    except ConfigError as exc:
        parser.error(str(exc))
        return 2

    configure_logging(config)

    if args.command == "check-config":
        problems = config.validation_warnings()
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1
        print("configuration looks usable")
        return 0

    from .pipeline import Pipeline

    pipeline = Pipeline(config)
    if args.command == "run":
        try:
            if args.ignore_state and not args.dry_run:
                raise ConfigError("--ignore-state is only allowed with --dry-run")
            if args.reprocess and args.dry_run:
                raise ConfigError("--reprocess is only for real publishing; use --ignore-state for dry-run")
            max_drafts = args.max_drafts
            if max_drafts is None and not args.dry_run:
                max_drafts = 1
            date_from = None
            date_to = None
            if args.yesterday:
                date_from, date_to = yesterday_window()
            elif args.date:
                try:
                    target_date = datetime.strptime(args.date, "%Y-%m-%d").date()
                except ValueError as exc:
                    raise ConfigError("--date must use YYYY-MM-DD") from exc
                date_from, date_to = single_day_window(target_date)
            results = pipeline.run(
                dry_run=args.dry_run,
                limit=args.limit,
                include_seen=args.include_seen,
                max_drafts=max_drafts,
                date_from=date_from,
                date_to=date_to,
                ignore_state=args.ignore_state or args.reprocess,
                mode=args.mode,
            )
        except Exception as exc:
            logging.getLogger(__name__).error("run failed: %s", exc)
            print("error: %s" % exc, file=sys.stderr)
            return 1
        if not results:
            print("no messages found")
            return 0
        for result in results:
            print(result.summary())
        return 0

    if args.command == "render-sample":
        html = pipeline.render_sample(args.path, mode=args.mode)
        print(html)
        return 0

    parser.error("unknown command")
    return 2
