"""Command line entry point: `llmprices collect | validate | build`."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import inspect
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .collectors import COLLECTORS
from .store import ROOT, ChangeReport, CollectorAnomaly, apply_observations, validate_all

SNAPSHOT_DIR = ROOT / "snapshots"


def load_config() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text())


def _save_snapshot(provider: str, data: bytes, ext: str, now: datetime) -> Path:
    digest = hashlib.sha256(data).hexdigest()[:12]
    path = SNAPSHOT_DIR / provider / f"{now:%Y-%m-%dT%H%M}Z-{digest}.{ext}.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
        f.write(data)
    return path


def _report_markdown(reports: list[ChangeReport], failures: dict[str, str], snapshots: dict[str, Path]) -> str:
    out = ["## Price update", ""]
    if not any(r.has_changes for r in reports):
        out.append("No price changes detected.")
    for r in reports:
        if not (r.has_changes or r.warnings or r.suspicious):
            continue
        out.append(f"### {r.provider}")
        if r.suspicious:
            out.append("> [!WARNING]\n> Large price moves; verify against the source before merging:")
            out += [f"> - {s}" for s in r.suspicious]
            out.append("")
        for title, items in (("Changed", r.changed), ("Added", r.added), ("Removed", r.removed)):
            if items:
                out.append(f"<details><summary><b>{title}</b> ({len(items)})</summary>\n")
                out += [f"- {i}" for i in items[:300]]
                if len(items) > 300:
                    out.append(f"- ... and {len(items) - 300} more")
                out.append("\n</details>\n")
        if r.provider in snapshots:
            out.append(f"Evidence: `{snapshots[r.provider].relative_to(ROOT)}`\n")
        if r.warnings:
            out.append("Collector warnings:")
            out += [f"- {w}" for w in r.warnings[:50]]
            out.append("")
    if failures:
        out.append("### Failed collectors")
        out += [f"- **{p}**: {msg}" for p, msg in failures.items()]
    return "\n".join(out) + "\n"


def cmd_collect(args) -> int:
    config = load_config()
    now = datetime.now(timezone.utc)
    providers = args.provider or list(config["providers"])
    reports, failures, snapshots = [], {}, {}
    for provider in providers:
        collect = COLLECTORS.get(provider)
        if collect is None:
            failures[provider] = "unknown provider"
            continue
        print(f"→ {provider}: collecting", flush=True)
        try:
            kwargs = {}
            regions = config["providers"].get(provider, {}).get("regions")
            if regions and "regions" in inspect.signature(collect).parameters:
                kwargs["regions"] = regions
            result = collect(**kwargs)
            report = apply_observations(
                provider, result.observations, now.date(), allow_mass_removal=args.allow_mass_removal
            )
            report.warnings = result.warnings + report.warnings
            if report.has_changes:
                snapshots[provider] = _save_snapshot(provider, result.snapshot, result.snapshot_ext, now)
            reports.append(report)
            print(
                f"  {len(result.observations)} offers observed; "
                f"{len(report.added)} added, {len(report.changed)} changed, {len(report.removed)} removed",
                flush=True,
            )
            for w in report.warnings:
                print(f"  warning: {w}")
        except CollectorAnomaly as exc:
            failures[provider] = str(exc)
            print(f"  ANOMALY: {exc}", file=sys.stderr)
        except Exception as exc:  # one broken source must not block the others
            failures[provider] = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()

    md = _report_markdown(reports, failures, snapshots)
    if args.report:
        Path(args.report).write_text(md)
    else:
        print(md)
    return 1 if failures else 0


def cmd_validate(args) -> int:
    errors = validate_all()
    for e in errors:
        print(f"✗ {e}")
    if errors:
        print(f"{len(errors)} problem(s) found")
        return 1
    print("✓ data is valid")
    return 0


def cmd_backfill(args) -> int:
    from . import backfill

    config = load_config()
    providers = args.provider or list(backfill.SERIES)
    for provider in providers:
        regions = config["providers"].get(provider, {}).get("regions")
        backfill.run(provider, regions=regions)
    return cmd_validate(args)


def cmd_build(args) -> int:
    from .build import build

    build(Path(args.out), load_config())
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="llmprices", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("collect", help="fetch provider prices and update the history")
    p.add_argument("provider", nargs="*", help="providers to collect (default: all)")
    p.add_argument("--report", help="write a markdown change report to this file")
    p.add_argument("--allow-mass-removal", action="store_true", help="bypass the removal safety guard")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("backfill", help="reconstruct past prices from archived copies of the sources")
    p.add_argument("provider", nargs="*", help="anthropic, openai, bedrock (default: all)")
    p.set_defaults(func=cmd_backfill)

    p = sub.add_parser("validate", help="check the data files")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("build", help="build the static API and website")
    p.add_argument("--out", default="dist")
    p.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
