# bulk-image-upscaler

Zero-dependency Python CLI and SDK for [Bulk Image Upscaler](https://www.bulkimageupscaler.com/) — plan 4K/8K/print scales offline from local image headers and automate batch AI image upscaling via Personal API Keys.

## Features

- **Zero external dependencies** — built purely on the Python (`>= 3.9`) standard library (`urllib.request`, `struct`, `argparse`, `json`).
- **Offline scale planner (no API key required)** — run `biu modes` and `biu plan` locally to inspect JPG, PNG, and WebP dimensions, pick the minimum clean scale factor for 4K/8K/300 DPI print targets, and check output megapixel caps.
- **Batch cloud API** — preview credits with `biu quote`, then upscale and save results with `biu upscale`, with per-image partial-success handling.
- **Python SDK** — import `BulkImageUpscaler`, `plan_upscale`, `read_image_info`, and `MODE_POLICIES` in automation scripts or data pipelines.

## Installation

```bash
pip install bulk-image-upscaler
```

## Quick Start

### 1. Plan scales offline (no API key required)

```bash
biu modes
biu plan ./photos/*.jpg --target 4k
biu plan ./poster.png --target print16x20 --mode high_scale
```

Need a browser-based calculator? Try the [4K image upscaler](https://www.bulkimageupscaler.com/4k-image-upscaler) or the [online resolution scaler](https://www.bulkimageupscaler.com/resolution-scaler).

### 2. Batch upscale with your Personal API Key

Create an account on [Bulk Image Upscaler](https://www.bulkimageupscaler.com/) (new accounts receive 10 free credits), then generate a Personal API Key from **Dashboard → Personal API Keys** (`biu_live_...`).

```bash
export BULK_UPSCALER_API_KEY="biu_live_..."

# Preview credits and estimated output dimensions
biu quote ./photos/*.jpg --mode standard --scale 2

# Upscale batch and save results to ./upscaled
biu upscale ./photos/*.jpg --mode standard --scale 2 --out ./upscaled
```

## Python SDK Example

```python
import os
from bulk_image_upscaler import BulkImageUpscaler, plan_upscale, read_image_info

# Offline scale planning
info = read_image_info("./photo.jpg")
plan = plan_upscale([info], target="4k", mode="standard")
print(plan["items"][0])

# Cloud batch upscaling
client = BulkImageUpscaler(api_key=os.environ["BULK_UPSCALER_API_KEY"])

quote = client.quote(["./photo.jpg"], mode="standard", scale=2)
print("Quoted credits:", quote["credits"])

result = client.upscale(["./photo.jpg"], mode="standard", scale=2, out_dir="./upscaled")
print("Saved:", result["results"])
```

## Active Modes

| Mode | Tier | Scales | Max Output | Credits | Best For |
| --- | --- | --- | --- | --- | --- |
| `standard` | Core | 2x–8x (default 2x) | 128 MP | 1–2 cr | General-purpose image upscaling |
| `crisp` | Core | Auto (no scale) | Auto | 1 cr | Sharp and faithful image enhancement |
| `seedvr2` | Core | Auto (no scale) | Auto | 1 cr | One-step restoration for blurry, compressed, or noisy images |
| `portrait` | Core | 2x–16x (default 2x) | 55 MP | 5+ cr | Portrait-oriented enhancement |
| `high_scale` | Specialized | 2x, 4x, 6x (default 4x) | 512 MP | 5+ cr | Print, 8K, and versatile high-fidelity upscaling |
| `creative` | Specialized | 2x, 4x, 8x, 16x (default 2x) | 64 MP | 3 cr/MP | AI art and creative texture enhancement |

## Credits & Plans

API calls use your account's credit balance and plan batch limits. Visit [credit plans & pricing](https://www.bulkimageupscaler.com/pricing) to compare monthly plans and permanent credit packs.

## License

MIT
