"""PowerShell entry point for the verified HDR-metadata remux."""

import argparse
import sys
from pathlib import Path

from .core.tool_paths import get_tool_paths
from .worker.dv81_generation_service import HDRMetadataRemuxService, hdr_metadata_output_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="HDR10+ und Dolby Vision 8.1 für HEVC-HDR-Dateien erzeugen.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--hdr10plus", action="store_true", help="HDR10+ ergänzen")
    parser.add_argument("--dv81", action="store_true", help="Dolby Vision 8.1 ergänzen")
    parser.add_argument("--profile", type=str.upper, choices=("A", "B"), default="A")
    parser.add_argument("--target-nits", type=int, default=400, help="Referenzhelligkeit für Profil B")
    parser.add_argument("--analysis-width", type=int, choices=(256, 512), default=256)
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--output", type=Path)
    destination.add_argument("--replace-original", action="store_true", help="Original nach Prüfung ersetzen")
    args = parser.parse_args(argv)
    if not (args.hdr10plus or args.dv81):
        parser.error("--hdr10plus, --dv81 oder beide angeben.")
    if not 1 <= args.target_nits <= 10_000:
        parser.error("--target-nits muss zwischen 1 und 10000 liegen.")

    output = args.input if args.replace_original else args.output or hdr_metadata_output_path(
        args.input, hdr10plus=args.hdr10plus, dv81=args.dv81,
    )
    service = HDRMetadataRemuxService(tools=get_tool_paths(), logger=lambda message, _level: print(message))
    try:
        result = service.remux(
            args.input, output, hdr10plus=args.hdr10plus, dv81=args.dv81, replace_original=args.replace_original,
            encoder_options={
                "hdr10plus_profile": args.profile, "hdr10plus_target_nits": args.target_nits,
                "hdr10plus_analysis_width": args.analysis_width,
            },
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 2
    if result.output:
        print(result.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
