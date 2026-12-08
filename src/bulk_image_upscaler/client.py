from __future__ import annotations

import json
import os
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_BASE_URL = "https://www.bulkimageupscaler.com"

LEGACY_MODE_ALIASES: Dict[str, str] = {
    "smart": "high_scale",
}

MODE_POLICIES: Dict[str, Dict[str, Any]] = {
    "standard": {
        "modeCode": "standard",
        "modeName": "Standard",
        "tier": "core",
        "description": "General-purpose image upscaling",
        "scaleSelectionType": "range",
        "minScale": 2,
        "maxScale": 8,
        "scaleStep": 1,
        "allowedScales": None,
        "defaultScale": 2,
        "maxOutputMegapixels": 128,
        "startingCredits": 1,
        "creditHint": "1–2 cr",
    },
    "crisp": {
        "modeCode": "crisp",
        "modeName": "Crisp",
        "tier": "core",
        "description": "Sharp and faithful image enhancement",
        "scaleSelectionType": "none",
        "minScale": None,
        "maxScale": None,
        "scaleStep": None,
        "allowedScales": None,
        "defaultScale": None,
        "maxOutputMegapixels": None,
        "startingCredits": 1,
        "creditHint": "1 cr",
    },
    "seedvr2": {
        "modeCode": "seedvr2",
        "modeName": "SeedVR2",
        "tier": "core",
        "description": "One-step restoration for blurry, compressed, noisy, or degraded images",
        "scaleSelectionType": "none",
        "minScale": None,
        "maxScale": None,
        "scaleStep": None,
        "allowedScales": None,
        "defaultScale": None,
        "maxOutputMegapixels": None,
        "startingCredits": 1,
        "creditHint": "1 cr",
    },
    "portrait": {
        "modeCode": "portrait",
        "modeName": "Portrait",
        "tier": "core",
        "description": "Portrait-oriented enhancement",
        "scaleSelectionType": "range",
        "minScale": 2,
        "maxScale": 16,
        "scaleStep": 1,
        "allowedScales": None,
        "defaultScale": 2,
        "maxOutputMegapixels": 55,
        "startingCredits": 5,
        "creditHint": "5+ cr",
    },
    "high_scale": {
        "modeCode": "high_scale",
        "modeName": "High Scale",
        "tier": "specialized",
        "description": "Print, 8K, and versatile high-fidelity upscaling",
        "scaleSelectionType": "discrete",
        "minScale": None,
        "maxScale": None,
        "scaleStep": None,
        "allowedScales": [2, 4, 6],
        "defaultScale": 4,
        "maxOutputMegapixels": 512,
        "startingCredits": 5,
        "creditHint": "5+ cr",
    },
    "creative": {
        "modeCode": "creative",
        "modeName": "Creative",
        "tier": "specialized",
        "description": "AI art and creative texture enhancement",
        "scaleSelectionType": "discrete",
        "minScale": None,
        "maxScale": None,
        "scaleStep": None,
        "allowedScales": [2, 4, 8, 16],
        "defaultScale": 2,
        "maxOutputMegapixels": 64,
        "startingCredits": 3,
        "creditHint": "3 cr/MP",
    },
}

TARGET_PRESETS: Dict[str, Dict[str, Any]] = {
    "4k": {
        "label": "4K (3840 px)",
        "targetLongEdge": 3840,
        "calculatorUrl": f"{DEFAULT_BASE_URL}/4k-image-upscaler",
    },
    "8k": {
        "label": "8K (7680 px)",
        "targetLongEdge": 7680,
        "calculatorUrl": f"{DEFAULT_BASE_URL}/resolution-scaler",
    },
    "print16x20": {
        "label": "Print 16x20 @ 300 DPI (6000 px)",
        "targetLongEdge": 6000,
        "calculatorUrl": f"{DEFAULT_BASE_URL}/resolution-scaler",
    },
}


def normalize_mode(mode: Optional[str] = "standard") -> str:
    normalized = str(mode or "standard").strip().lower()
    resolved = LEGACY_MODE_ALIASES.get(normalized, normalized)
    if resolved not in MODE_POLICIES:
        available = ", ".join(MODE_POLICIES.keys())
        raise ValueError(f'Unsupported mode "{mode}". Available modes: {available}.')
    return resolved


def get_base_scales(policy: Dict[str, Any]) -> List[int]:
    selection = policy["scaleSelectionType"]
    if selection == "none":
        return []
    if selection == "discrete":
        return list(policy["allowedScales"] or [])
    return list(range(policy["minScale"], policy["maxScale"] + 1, policy["scaleStep"]))


def get_effective_scales(
    mode_or_policy: Any, images: Sequence[Dict[str, Any]] = ()
) -> List[int]:
    policy = (
        MODE_POLICIES[normalize_mode(mode_or_policy)]
        if isinstance(mode_or_policy, str)
        else mode_or_policy
    )
    base_scales = get_base_scales(policy)
    max_mp = policy["maxOutputMegapixels"]
    if max_mp is None or len(images) == 0:
        return base_scales
    largest_input_pixels = max(img["width"] * img["height"] for img in images)
    max_output_pixels = max_mp * 1_000_000
    return [
        scale
        for scale in base_scales
        if largest_input_pixels * scale * scale <= max_output_pixels
    ]


def _parse_png(data: bytes) -> Optional[Dict[str, Any]]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        return None
    return {"mimeType": "image/png", "width": width, "height": height}


def _parse_jpeg(data: bytes) -> Optional[Dict[str, Any]]:
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return None
    offset = 2
    length = len(data)
    while offset + 3 < length:
        if data[offset] != 0xFF:
            offset += 1
            continue
        while offset < length and data[offset] == 0xFF:
            offset += 1
        if offset >= length:
            break
        marker = data[offset]
        offset += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if offset + 1 >= length:
            break
        seg_len = struct.unpack(">H", data[offset : offset + 2])[0]
        if seg_len < 2 or offset + seg_len > length:
            break
        is_sof = 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC)
        if is_sof and offset + 7 < length:
            height, width = struct.unpack(">HH", data[offset + 3 : offset + 7])
            if width > 0 and height > 0:
                return {"mimeType": "image/jpeg", "width": width, "height": height}
            return None
        offset += seg_len
    return None


def _parse_webp(data: bytes) -> Optional[Dict[str, Any]]:
    if len(data) < 30 or data[0:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        if width > 0 and height > 0:
            return {"mimeType": "image/webp", "width": width, "height": height}
    elif chunk == b"VP8 " and len(data) >= 30:
        if data[23:26] == b"\x9d\x01\x2a":
            width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            if width > 0 and height > 0:
                return {"mimeType": "image/webp", "width": width, "height": height}
    elif chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = struct.unpack("<I", data[21:25])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        if width > 0 and height > 0:
            return {"mimeType": "image/webp", "width": width, "height": height}
    return None


def parse_image_dimensions(data: bytes) -> Optional[Dict[str, Any]]:
    return _parse_png(data) or _parse_jpeg(data) or _parse_webp(data)


def read_image_info(file_path: str | Path) -> Dict[str, Any]:
    path = Path(file_path)
    data = path.read_bytes()
    parsed = parse_image_dimensions(data)
    if not parsed:
        raise ValueError(
            f"Unsupported or corrupted image file: {file_path}. Only JPG, PNG, and WebP are supported."
        )
    return {
        "filePath": str(path),
        "fileName": path.name,
        "mimeType": parsed["mimeType"],
        "fileSize": len(data),
        "width": parsed["width"],
        "height": parsed["height"],
    }


def resolve_target(target: Any = "4k") -> Dict[str, Any]:
    raw = str(target or "4k").strip().lower()
    if raw in TARGET_PRESETS:
        return {"targetKey": raw, **TARGET_PRESETS[raw]}
    cleaned = re.sub(r"px$", "", raw, flags=re.IGNORECASE)
    if not cleaned.isdigit() or int(cleaned) <= 0:
        raise ValueError(
            f'Invalid target "{target}". Use 4k, 8k, print16x20, or a positive pixel count (e.g. 4096).'
        )
    px = int(cleaned)
    return {
        "targetKey": f"{px}px",
        "label": f"{px} px",
        "targetLongEdge": px,
        "calculatorUrl": f"{DEFAULT_BASE_URL}/resolution-scaler",
    }


def plan_upscale(
    images: Sequence[Dict[str, Any]],
    *,
    mode: str = "standard",
    target: Any = "4k",
) -> Dict[str, Any]:
    mode_code = normalize_mode(mode)
    policy = MODE_POLICIES[mode_code]
    resolved_target = resolve_target(target)
    items: List[Dict[str, Any]] = []

    for image in images:
        width = int(image["width"])
        height = int(image["height"])
        long_edge = max(width, height)
        input_mp = round((width * height) / 1_000_000, 2)
        effective_scales = get_effective_scales(policy, [image])

        if policy["scaleSelectionType"] == "none":
            items.append(
                {
                    "fileName": image["fileName"],
                    "inputWidth": width,
                    "inputHeight": height,
                    "inputMegapixels": input_mp,
                    "recommendedScale": None,
                    "estimatedOutputWidth": None,
                    "estimatedOutputHeight": None,
                    "estimatedOutputMegapixels": None,
                    "meetsTarget": None,
                    "note": "Mode determines output size automatically (no scale factor).",
                }
            )
            continue

        if not effective_scales:
            items.append(
                {
                    "fileName": image["fileName"],
                    "inputWidth": width,
                    "inputHeight": height,
                    "inputMegapixels": input_mp,
                    "recommendedScale": None,
                    "estimatedOutputWidth": None,
                    "estimatedOutputHeight": None,
                    "estimatedOutputMegapixels": None,
                    "meetsTarget": False,
                    "note": f'Input exceeds {policy["modeName"]} max output ({policy["maxOutputMegapixels"]} MP).',
                }
            )
            continue

        chosen_scale = next(
            (s for s in effective_scales if long_edge * s >= resolved_target["targetLongEdge"]),
            effective_scales[-1],
        )
        out_w = width * chosen_scale
        out_h = height * chosen_scale
        out_mp = round((out_w * out_h) / 1_000_000, 2)
        meets_target = max(out_w, out_h) >= resolved_target["targetLongEdge"]
        if meets_target:
            note = (
                "Already meets target; smallest available scale selected."
                if long_edge >= resolved_target["targetLongEdge"]
                else "Reaches target long edge."
            )
        else:
            note = f'Capped by {policy["modeName"]} mode limits ({policy["maxOutputMegapixels"]} MP max).'

        items.append(
            {
                "fileName": image["fileName"],
                "inputWidth": width,
                "inputHeight": height,
                "inputMegapixels": input_mp,
                "recommendedScale": chosen_scale,
                "estimatedOutputWidth": out_w,
                "estimatedOutputHeight": out_h,
                "estimatedOutputMegapixels": out_mp,
                "meetsTarget": meets_target,
                "note": note,
            }
        )

    return {
        "mode": policy["modeCode"],
        "modeName": policy["modeName"],
        "creditHint": policy["creditHint"],
        "target": resolved_target["targetKey"],
        "targetLabel": resolved_target["label"],
        "targetLongEdge": resolved_target["targetLongEdge"],
        "calculatorUrl": resolved_target["calculatorUrl"],
        "items": items,
    }


def parse_upscale_batch_response(
    content_type: str, body: bytes
) -> List[Dict[str, Any]]:
    match = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type or "", re.I)
    boundary = (match.group(1) or match.group(2)) if match else None
    if not boundary:
        raise ValueError("The server returned an invalid batch response.")

    part_boundary = f"--{boundary}".encode("utf-8")
    final_boundary = f"--{boundary}--".encode("utf-8")
    pos = 0
    total = len(body)

    def read_line() -> Optional[bytes]:
        nonlocal pos
        idx = body.find(b"\r\n", pos)
        if idx < 0:
            return None
        line = body[pos:idx]
        pos = idx + 2
        return line

    def read_exact(size: int) -> bytes:
        nonlocal pos
        if pos + size > total:
            raise ValueError("The server returned a truncated batch response.")
        chunk = body[pos : pos + size]
        pos += size
        return chunk

    parts: List[Dict[str, Any]] = []
    boundary_line = read_line()

    while boundary_line != final_boundary:
        if boundary_line != part_boundary:
            raise ValueError("The server returned a malformed batch boundary.")

        headers: Dict[str, str] = {}
        header_line = read_line()
        while header_line != b"":
            if header_line is None or b":" not in header_line:
                raise ValueError("The server returned malformed batch headers.")
            name_bytes, value_bytes = header_line.split(b":", 1)
            headers[name_bytes.decode("utf-8").strip().lower()] = (
                value_bytes.decode("utf-8").strip()
            )
            header_line = read_line()

        raw_length = headers.get("content-length")
        raw_index = headers.get("x-upscale-index")
        status = headers.get("x-upscale-status")
        if (
            raw_length is None
            or raw_index is None
            or not raw_length.isdigit()
            or not raw_index.isdigit()
            or status not in ("done", "error")
        ):
            raise ValueError("The server returned invalid batch part metadata.")

        content_length = int(raw_length)
        index = int(raw_index)
        part_body = read_exact(content_length)

        if read_line() != b"":
            raise ValueError("The server returned a malformed batch response.")

        boundary_line = read_line()

        if status == "done":
            encoded_name = headers.get("x-upscaled-file-name", "")
            file_name = urllib.parse.unquote(encoded_name)
            parts.append(
                {
                    "index": index,
                    "status": "done",
                    "fileName": file_name,
                    "contentType": headers.get(
                        "content-type", "application/octet-stream"
                    ),
                    "data": part_body,
                }
            )
        else:
            error_message = "Unable to upscale this image."
            try:
                payload = json.loads(part_body.decode("utf-8"))
                if isinstance(payload.get("error"), str) and payload["error"]:
                    error_message = payload["error"]
            except Exception:
                pass
            parts.append({"index": index, "status": "error", "error": error_message})

    return parts


def _encode_multipart_form_data(
    fields: Sequence[Tuple[str, str]],
    files: Sequence[Tuple[str, str, str, bytes]],
) -> Tuple[str, bytes]:
    boundary = f"biu-form-{uuid.uuid4().hex}"
    chunks: List[bytes] = []

    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")

    for field_name, file_name, mime_type, data in files:
        safe_file_name = file_name.replace('"', "_")
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_file_name}"\r\n'.encode(
                "utf-8"
            )
        )
        chunks.append(f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"))
        chunks.append(data)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


TransportFn = Callable[
    [str, str, Dict[str, str], Optional[bytes]], Tuple[int, Dict[str, str], bytes]
]


def _default_transport(
    method: str, url: str, headers: Dict[str, str], body: Optional[bytes]
) -> Tuple[int, Dict[str, str], bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            resp_headers = {k.lower(): v for k, v in response.headers.items()}
            return response.status, resp_headers, response.read()
    except urllib.error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, resp_headers, exc.read()


def _extract_error_message(status: int, body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
        if isinstance(payload.get("error"), str) and payload["error"]:
            return payload["error"]
    except Exception:
        pass
    return f"Request failed with HTTP {status}."


class BulkImageUpscaler:
    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        transport: Optional[TransportFn] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("BULK_UPSCALER_API_KEY", "")
        self.base_url = (
            base_url
            or os.environ.get("BULK_UPSCALER_BASE_URL")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        self._transport = transport or _default_transport

        if not self.api_key:
            raise ValueError(
                "Missing API key. Pass api_key=... or set BULK_UPSCALER_API_KEY."
            )

    def _auth_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "bulk-image-upscaler-python/0.1.0",
        }
        if extra:
            headers.update(extra)
        return headers

    def get_capabilities(self) -> Dict[str, Any]:
        status, _, body = self._transport(
            "GET",
            f"{self.base_url}/api/upscale/capabilities",
            self._auth_headers(),
            None,
        )
        if status >= 400:
            raise RuntimeError(_extract_error_message(status, body))
        return json.loads(body.decode("utf-8"))

    def quote(
        self,
        file_paths: Iterable[str | Path],
        *,
        mode: str = "standard",
        scale: Optional[int] = None,
    ) -> Dict[str, Any]:
        paths = [Path(p) for p in file_paths]
        if not paths:
            raise ValueError("Provide at least one image file path.")

        mode_code = normalize_mode(mode)
        policy = MODE_POLICIES[mode_code]
        infos = [read_image_info(p) for p in paths]

        payload: Dict[str, Any] = {
            "mode": mode_code,
            "images": [
                {
                    "fileName": info["fileName"],
                    "mimeType": info["mimeType"],
                    "fileSize": info["fileSize"],
                    "width": info["width"],
                    "height": info["height"],
                }
                for info in infos
            ],
        }

        if policy["scaleSelectionType"] == "none":
            if scale is not None:
                raise ValueError(f'Mode "{mode_code}" does not accept a scale factor.')
            payload["scale"] = None
        else:
            payload["scale"] = int(scale) if scale is not None else policy["defaultScale"]

        status, _, body = self._transport(
            "POST",
            f"{self.base_url}/api/upscale/quote",
            self._auth_headers({"Content-Type": "application/json"}),
            json.dumps(payload).encode("utf-8"),
        )
        if status >= 400:
            raise RuntimeError(_extract_error_message(status, body))
        return json.loads(body.decode("utf-8"))

    def upscale(
        self,
        file_paths: Iterable[str | Path],
        *,
        mode: str = "standard",
        scale: Optional[int] = None,
        out_dir: Optional[str | Path] = None,
    ) -> Dict[str, Any]:
        paths = [Path(p) for p in file_paths]
        quote = self.quote(paths, mode=mode, scale=scale)
        infos = [read_image_info(p) for p in paths]

        file_parts = [
            ("images", info["fileName"], info["mimeType"], Path(info["filePath"]).read_bytes())
            for info in infos
        ]
        content_type, body_bytes = _encode_multipart_form_data(
            [("quoteId", quote["quoteId"])],
            file_parts,
        )

        status, resp_headers, resp_body = self._transport(
            "POST",
            f"{self.base_url}/api/upscale",
            self._auth_headers({"Content-Type": content_type}),
            body_bytes,
        )
        if status >= 400:
            raise RuntimeError(_extract_error_message(status, resp_body))

        job_id = resp_headers.get("x-processing-job-id")
        parts = parse_upscale_batch_response(
            resp_headers.get("content-type", ""), resp_body
        )

        out_path_obj = Path(out_dir) if out_dir else None
        if out_path_obj is not None:
            out_path_obj.mkdir(parents=True, exist_ok=True)

        results: List[Dict[str, Any]] = []
        succeeded_count = 0
        failed_count = 0
        credits_charged = 0
        quoted_items = quote.get("items") or []

        for part in parts:
            idx = part["index"]
            quoted_item = quoted_items[idx] if idx < len(quoted_items) else None
            if part["status"] == "done":
                succeeded_count += 1
                item_credits = quoted_item["credits"] if quoted_item else 0
                credits_charged += item_credits
                safe_name = Path(
                    part["fileName"] or f"image-{idx + 1}-upscaled.png"
                ).name
                saved_path: Optional[str] = None
                if out_path_obj is not None:
                    dest = out_path_obj / safe_name
                    dest.write_bytes(part["data"])
                    saved_path = str(dest)
                entry: Dict[str, Any] = {
                    "index": idx,
                    "status": "done",
                    "fileName": safe_name,
                    "outputPath": saved_path,
                    "bytes": len(part["data"]),
                    "contentType": part["contentType"],
                    "credits": quoted_item["credits"] if quoted_item else None,
                }
                if out_path_obj is None:
                    entry["data"] = part["data"]
                results.append(entry)
            else:
                failed_count += 1
                fallback_name = (
                    quoted_item["fileName"]
                    if quoted_item
                    else (infos[idx]["fileName"] if idx < len(infos) else None)
                )
                results.append(
                    {
                        "index": idx,
                        "status": "error",
                        "fileName": fallback_name,
                        "error": part["error"],
                        "credits": 0,
                    }
                )

        return {
            "jobId": job_id,
            "quoteId": quote["quoteId"],
            "mode": quote["mode"],
            "modeName": quote["modeName"],
            "scale": quote["scale"],
            "quotedCredits": quote["credits"],
            "creditsCharged": credits_charged,
            "balanceBefore": quote["balance"],
            "succeededCount": succeeded_count,
            "failedCount": failed_count,
            "results": results,
        }
