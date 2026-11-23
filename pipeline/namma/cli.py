"""`namma` command line: one subcommand per pipeline stage."""

import argparse
import importlib

# Each stage module registers itself here as (name, add_arguments, run) when imported.
COMMANDS: list[tuple[str, callable, callable]] = []
STAGE_MODULES = ["namma.capture", "namma.frames", "namma.align", "namma.clean", "namma.grid", "namma.demo", "namma.checks", "namma.layout", "namma.tour", "namma.scene", "namma.plan", "namma.report", "namma.views", "namma.verify",
                 "namma.contracts", "namma.bundle", "namma.arkit_io", "namma.fuse", "namma.pois", "namma.rooms", "namma.package", "namma.provenance", "namma.release", "namma.venue", "namma.refine", "namma.rehearsal"]


def build_parser() -> argparse.ArgumentParser:
    for module in STAGE_MODULES:
        importlib.import_module(module)
    parser = argparse.ArgumentParser(prog="namma", description="Namma Space reconstruction pipeline")
    sub = parser.add_subparsers(dest="command")
    for name, add_arguments, run in COMMANDS:
        p = sub.add_parser(name)
        add_arguments(p)
        p.set_defaults(run=run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "run", None):
        parser.print_help()
        return 0
    return args.run(args) or 0
