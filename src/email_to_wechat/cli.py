import argparse
import logging
import sys

from .config import AppConfig, ConfigError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="email-to-wechat")
    parser.add_argument("--env-file", default=".env", help="Path to dotenv-style config file.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("check-config", help="Validate configuration that can be checked locally.")

    run_parser = subparsers.add_parser("run", help="Fetch matching emails and create WeChat drafts.")
    run_parser.add_argument("--dry-run", action="store_true", help="Render locally without publishing.")
    run_parser.add_argument("--limit", type=int, default=10, help="Maximum messages to process.")
    run_parser.add_argument("--include-seen", action="store_true", help="Include already-seen IMAP messages.")

    sample_parser = subparsers.add_parser("render-sample", help="Render a local .eml file.")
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
        results = pipeline.run(
            dry_run=args.dry_run,
            limit=args.limit,
            include_seen=args.include_seen,
        )
        for result in results:
            print(result.summary())
        return 0

    if args.command == "render-sample":
        html = pipeline.render_sample(args.path)
        print(html)
        return 0

    parser.error("unknown command")
    return 2
