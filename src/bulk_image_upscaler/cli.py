from __future__ import annotations

import argparse
import json
import sys
from typing import Any, List, Optional, Sequence

from .client import (
    DEFAULT_BASE_URL,
    MODE_POLICIES,
    BulkImageUpscaler,
    plan_upscale,
    read_image_info,
)


def _format_scale_spec(policy: dict[str, Any]) -> str:
    if policy["scaleSelectionType"] == "none":
        return "Auto (no scale)"
    if policy["scaleSelectionType"] == "discrete":
        scales = ", ".join(f"{s}x" for s in policy["allowedScales"])
        return f'{scales} (default {policy["defaultScale"]}x)'
    return f'{policy["minScale"]}x–{policy["maxScale"]}x (default {policy["defaultScale"]}x)'


def _print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [
        max(len(h), *(len(str(row[i])) for row in rows)) if rows else len(h)
        for i, h in enumerate(headers)
    ]

    def fmt(cells: Sequence[str]) -> str:
        return "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(cells))

    print(fmt(headers))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print(fmt(row))


def _cmd_modes(as_json: bool) -> int:
    modes = list(MODE_POLICIES.values())
    if as_json:
        print(json.dumps({"modes": modes}, indent=2))
        return 0
    _print_table(
        ["Mode", "Tier", "Scales", "Max Output", "Credits", "Description"],
        [
            [
                m["modeCode"],
                m["tier"],
                _format_scale_spec(m),
                "Auto"
                if m["maxOutputMegapixels"] is None
                else f'{m["maxOutputMegapixels"]} MP',
                m["creditHint"],
                m["description"],
            ]
            for m in modes
        ],
    )
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    infos = [read_image_info(p) for p in args.files]
    plan = plan_upscale(infos, mode=args.mode, target=args.target)
    if args.json:
        print(json.dumps(plan, indent=2))
        return 0

    print(
        f'Mode: {plan["modeName"]} ({plan["mode"]}, {plan["creditHint"]}) | Target: {plan["targetLabel"]}\n'
    )
    _print_table(
        ["File", "Input", "Scale", "Output", "Output MP", "Notes"],
        [
            [
                item["fileName"],
                f'{item["inputWidth"]}x{item["inputHeight"]}',
                "auto"
                if item["recommendedScale"] is None
                else f'{item["recommendedScale"]}x',
                f'{item["estimatedOutputWidth"]}x{item["estimatedOutputHeight"]}'
                if item["estimatedOutputWidth"]
                else "auto",
                f'{item["estimatedOutputMegapixels"]} MP'
                if item["estimatedOutputMegapixels"] is not None
                else "auto",
                item["note"],
            ]
            for item in plan["items"]
        ],
    )
    print(f'\nInteractive calculator: {plan["calculatorUrl"]}')
    return 0


def _cmd_quote(args: argparse.Namespace) -> int:
    client = BulkImageUpscaler(api_key=args.api_key, base_url=args.base_url)
    quote = client.quote(args.files, mode=args.mode, scale=args.scale)
    if args.json:
        print(json.dumps(quote, indent=2))
        return 0

    scale_str = "auto" if quote["scale"] is None else f'{quote["scale"]}x'
    print(
        f'Quote {quote["quoteId"]} | Mode: {quote["modeName"]} ({quote["mode"]}) | Scale: {scale_str}'
    )
    print(
        f'Total credits: {quote["credits"]} | Current balance: {quote["balance"]} | Expires: {quote["expiresAt"]}\n'
    )
    _print_table(
        ["File", "Credits", "Estimated Output"],
        [
            [
                item["fileName"],
                str(item["credits"]),
                f'{item["estimatedOutputWidth"]}x{item["estimatedOutputHeight"]}'
                if item["estimatedOutputWidth"]
                else "auto",
            ]
            for item in quote["items"]
        ],
    )
    return 0


def _cmd_upscale(args: argparse.Namespace) -> int:
    client = BulkImageUpscaler(api_key=args.api_key, base_url=args.base_url)
    result = client.upscale(
        args.files,
        mode=args.mode,
        scale=args.scale,
        out_dir=args.out,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        scale_str = "auto" if result["scale"] is None else f'{result["scale"]}x'
        print(
            f'Job {result["jobId"] or "n/a"} | Mode: {result["modeName"]} ({result["mode"]}) | Scale: {scale_str}'
        )
        _print_table(
            ["#", "Status", "File", "Credits", "Output / Error"],
            [
                [
                    str(item["index"] + 1),
                    item["status"],
                    item["fileName"] or "-",
                    str(item["credits"]) if item["credits"] is not None else "-",
                    item["outputPath"] if item["status"] == "done" else item["error"],
                ]
                for item in result["results"]
            ],
        )
        print(
            f'\nSummary: {result["succeededCount"]} succeeded, {result["failedCount"]} failed | '
            f'Credits charged: {result["creditsCharged"]} (quoted: {result["quotedCredits"]})'
        )
    return 1 if result["failedCount"] > 0 else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="biu",
        description="Bulk Image Upscaler CLI — offline 4K/8K/print scale planner & batch AI upscaling client.",
    )
    subparsers = parser.add_subparsers(dest="command")

    modes_p = subparsers.add_parser(
        "modes", help="List active upscaling modes, scale options, and credit hints."
    )
    modes_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    plan_p = subparsers.add_parser(
        "plan",
        help="Inspect local JPG/PNG/WebP headers offline and compute target scale.",
    )
    plan_p.add_argument("files", nargs="+", help="Local image file paths.")
    plan_p.add_argument(
        "--target",
        default="4k",
        help="Target long edge: 4k, 8k, print16x20, or <px> (default: 4k).",
    )
    plan_p.add_argument("--mode", default="standard", help="Upscaling mode.")
    plan_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    quote_p = subparsers.add_parser(
        "quote", help="Preview credits and output dimensions via /api/upscale/quote."
    )
    quote_p.add_argument("files", nargs="+", help="Local image file paths.")
    quote_p.add_argument("--mode", default="standard", help="Upscaling mode.")
    quote_p.add_argument("--scale", type=int, default=None, help="Scale factor.")
    quote_p.add_argument("--api-key", default=None, help="Personal API key.")
    quote_p.add_argument(
        "--base-url", default=DEFAULT_BASE_URL, help="API base URL."
    )
    quote_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    upscale_p = subparsers.add_parser(
        "upscale", help="Quote, upload, and save upscaled images to --out."
    )
    upscale_p.add_argument("files", nargs="+", help="Local image file paths.")
    upscale_p.add_argument("--mode", default="standard", help="Upscaling mode.")
    upscale_p.add_argument("--scale", type=int, default=None, help="Scale factor.")
    upscale_p.add_argument(
        "--out", default="./upscaled", help="Output directory (default: ./upscaled)."
    )
    upscale_p.add_argument("--api-key", default=None, help="Personal API key.")
    upscale_p.add_argument(
        "--base-url", default=DEFAULT_BASE_URL, help="API base URL."
    )
    upscale_p.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def main(argv: Optional[List[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        raise SystemExit(0)

    try:
        if args.command == "modes":
            code = _cmd_modes(args.json)
        elif args.command == "plan":
            code = _cmd_plan(args)
        elif args.command == "quote":
            code = _cmd_quote(args)
        elif args.command == "upscale":
            code = _cmd_upscale(args)
        else:
            parser.print_help()
            code = 1
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    raise SystemExit(code)


if __name__ == "__main__":
    main()
