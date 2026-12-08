import json
import struct
import tempfile
import unittest
from pathlib import Path

from bulk_image_upscaler import (
    MODE_POLICIES,
    BulkImageUpscaler,
    parse_image_dimensions,
    parse_upscale_batch_response,
    plan_upscale,
    read_image_info,
)


def make_png(width: int, height: int) -> bytes:
    header = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
    return header + struct.pack(">II", width, height)


def make_jpeg(width: int, height: int) -> bytes:
    return bytes(
        [
            0xFF,
            0xD8,
            0xFF,
            0xE0,
            0x00,
            0x04,
            0x00,
            0x00,
            0xFF,
            0xC0,
            0x00,
            0x0B,
            0x08,
            (height >> 8) & 0xFF,
            height & 0xFF,
            (width >> 8) & 0xFF,
            width & 0xFF,
            0x03,
            0x01,
            0x11,
            0x00,
            0xFF,
            0xD9,
        ]
    )


def make_webp_vp8x(width: int, height: int) -> bytes:
    buf = bytearray(30)
    buf[0:4] = b"RIFF"
    buf[8:12] = b"WEBP"
    buf[12:16] = b"VP8X"
    buf[24:27] = (width - 1).to_bytes(3, "little")
    buf[27:30] = (height - 1).to_bytes(3, "little")
    return bytes(buf)


class TestBulkImageUpscaler(unittest.TestCase):
    def test_parse_image_dimensions(self) -> None:
        self.assertEqual(
            parse_image_dimensions(make_png(1920, 1080)),
            {"mimeType": "image/png", "width": 1920, "height": 1080},
        )
        self.assertEqual(
            parse_image_dimensions(make_jpeg(1200, 800)),
            {"mimeType": "image/jpeg", "width": 1200, "height": 800},
        )
        self.assertEqual(
            parse_image_dimensions(make_webp_vp8x(2048, 1536)),
            {"mimeType": "image/webp", "width": 2048, "height": 1536},
        )
        self.assertIsNone(parse_image_dimensions(b"not-an-image"))

    def test_plan_upscale_targets_and_caps(self) -> None:
        plan = plan_upscale(
            [{"fileName": "sample.jpg", "width": 1200, "height": 800}],
            mode="standard",
            target="4k",
        )
        self.assertEqual(plan["targetLongEdge"], 3840)
        self.assertEqual(
            plan["calculatorUrl"],
            "https://www.bulkimageupscaler.com/4k-image-upscaler",
        )
        self.assertEqual(plan["items"][0]["recommendedScale"], 4)
        self.assertEqual(plan["items"][0]["estimatedOutputWidth"], 4800)
        self.assertEqual(plan["items"][0]["estimatedOutputHeight"], 3200)
        self.assertTrue(plan["items"][0]["meetsTarget"])

        crisp_plan = plan_upscale(
            [{"fileName": "doc.png", "width": 1000, "height": 1000}],
            mode="crisp",
            target="4k",
        )
        self.assertIsNone(crisp_plan["items"][0]["recommendedScale"])
        self.assertEqual(len(MODE_POLICIES), 6)

    def test_parse_upscale_batch_response_mixed_and_errors(self) -> None:
        boundary = "upscale-py-test"
        fake_png = make_png(100, 100) + f"--{boundary}".encode("utf-8") + b"\x00\xff"
        err_json = json.dumps({"error": "Needs retry."}).encode("utf-8")
        body = (
            f"--{boundary}\r\n"
            f"Content-Type: image/png\r\n"
            f"Content-Length: {len(fake_png)}\r\n"
            f"X-Upscale-Index: 0\r\n"
            f"X-Upscale-Status: done\r\n"
            f"X-Upscaled-File-Name: photo%201-upscaled.png\r\n\r\n".encode("utf-8")
            + fake_png
            + f"\r\n--{boundary}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(err_json)}\r\n"
            f"X-Upscale-Index: 1\r\n"
            f"X-Upscale-Status: error\r\n\r\n".encode("utf-8")
            + err_json
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )

        parts = parse_upscale_batch_response(
            f'multipart/mixed; boundary="{boundary}"', body
        )
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0]["status"], "done")
        self.assertEqual(parts[0]["fileName"], "photo 1-upscaled.png")
        self.assertEqual(parts[0]["data"], fake_png)
        self.assertEqual(
            parts[1], {"index": 1, "status": "error", "error": "Needs retry."}
        )

        with self.assertRaises(ValueError):
            parse_upscale_batch_response("text/plain", b"invalid")

        with self.assertRaises(ValueError):
            parse_upscale_batch_response(
                f'multipart/mixed; boundary="{boundary}"',
                f"--{boundary}\r\nContent-Type: image/png\r\nContent-Length: 50\r\nX-Upscale-Index: 0\r\nX-Upscale-Status: done\r\n\r\nabc".encode(
                    "utf-8"
                ),
            )

    def test_client_quote_and_upscale_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "hero.png"
            out_dir = Path(tmp) / "out"
            input_path.write_bytes(make_png(640, 480))
            upscaled_bytes = make_png(1280, 960)

            info = read_image_info(input_path)
            self.assertEqual(info["width"], 640)
            self.assertEqual(info["height"], 480)

            def mock_transport(method, url, headers, body):
                self.assertTrue(headers["Authorization"].startswith("Bearer biu_live_"))
                if url.endswith("/api/upscale/quote"):
                    payload = json.loads(body.decode("utf-8"))
                    self.assertEqual(payload["mode"], "standard")
                    self.assertEqual(payload["scale"], 2)
                    return (
                        200,
                        {"content-type": "application/json"},
                        json.dumps(
                            {
                                "quoteId": "11111111-1111-4111-8111-111111111111",
                                "mode": "standard",
                                "modeName": "Standard",
                                "scale": 2,
                                "credits": 1,
                                "balance": 10,
                                "expiresAt": "2026-12-08T13:00:00.000Z",
                                "items": [
                                    {
                                        "fileName": "hero.png",
                                        "credits": 1,
                                        "estimatedOutputWidth": 1280,
                                        "estimatedOutputHeight": 960,
                                    }
                                ],
                            }
                        ).encode("utf-8"),
                    )
                if url.endswith("/api/upscale"):
                    boundary = "upscale-mock-py"
                    resp = (
                        f"--{boundary}\r\n"
                        f"Content-Type: image/png\r\n"
                        f"Content-Length: {len(upscaled_bytes)}\r\n"
                        f"X-Upscale-Index: 0\r\n"
                        f"X-Upscale-Status: done\r\n"
                        f"X-Upscaled-File-Name: hero-upscaled.png\r\n\r\n".encode("utf-8")
                        + upscaled_bytes
                        + f"\r\n--{boundary}--\r\n".encode("utf-8")
                    )
                    return (
                        200,
                        {
                            "content-type": f'multipart/mixed; boundary="{boundary}"',
                            "x-processing-job-id": "job-456",
                        },
                        resp,
                    )
                raise AssertionError(f"Unexpected URL: {url}")

            client = BulkImageUpscaler(
                api_key="biu_live_" + ("a" * 48),
                base_url="https://www.bulkimageupscaler.com",
                transport=mock_transport,
            )
            result = client.upscale([input_path], mode="standard", scale=2, out_dir=out_dir)

            self.assertEqual(result["jobId"], "job-456")
            self.assertEqual(result["succeededCount"], 1)
            self.assertEqual(result["failedCount"], 0)
            self.assertEqual(result["creditsCharged"], 1)
            saved = Path(result["results"][0]["outputPath"])
            self.assertTrue(saved.exists())
            self.assertEqual(saved.read_bytes(), upscaled_bytes)


if __name__ == "__main__":
    unittest.main()
