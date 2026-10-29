import io
import re
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from PIL import Image, JpegImagePlugin

from core.export import (
    AUTO_QUALITY_RANGE,
    estimate_export_bytes,
    export_jpeg,
    export_pdf,
    export_png,
    fit_quality_to_size,
    render_photo,
    resample_to_dpi,
)
from core.layout import compose_sheet, solve_layout
from core.units import mm_to_px


MEDIA_BOX_PATTERN = re.compile(
    rb"/MediaBox\s*\[\s*([-+\d.]+)\s+([-+\d.]+)\s+"
    rb"([-+\d.]+)\s+([-+\d.]+)\s*\]"
)


def _media_box(path: Path) -> tuple[float, float, float, float]:
    match = MEDIA_BOX_PATTERN.search(path.read_bytes())
    if match is None:
        raise AssertionError("PDF does not contain a MediaBox")
    return tuple(float(value) for value in match.groups())


def _physical_pixel_density(path: Path) -> tuple[int, int, int]:
    data = path.read_bytes()
    offset = 8
    while offset < len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        chunk_data = data[offset + 8 : offset + 8 + length]
        if chunk_type == b"pHYs":
            return struct.unpack(">IIB", chunk_data)
        offset += 12 + length
    raise AssertionError("PNG does not contain a pHYs chunk")


class ExportTests(unittest.TestCase):
    def test_export_jpeg_converts_rgba_to_444_rgb_at_300_dpi(self) -> None:
        image = Image.new("RGBA", (295, 413), (40, 80, 120, 128))

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "一寸.jpg"
            export_jpeg(image, path)

            with Image.open(path) as exported:
                self.assertEqual(exported.format, "JPEG")
                self.assertEqual(exported.mode, "RGB")
                self.assertEqual(exported.info["dpi"], (300, 300))
                self.assertEqual(JpegImagePlugin.get_sampling(exported), 0)

    def test_export_jpeg_accepts_quality_and_dpi_without_changing_444(self) -> None:
        image = Image.effect_noise((400, 400), 80).convert("RGB")

        with TemporaryDirectory() as temp_dir:
            low_path = Path(temp_dir) / "low.jpg"
            high_path = Path(temp_dir) / "high.jpg"
            export_jpeg(image, low_path, quality=60, dpi=200)
            export_jpeg(image, high_path, quality=100, dpi=600)

            self.assertLess(low_path.stat().st_size, high_path.stat().st_size)
            with Image.open(low_path) as exported:
                self.assertEqual(exported.info["dpi"], (200, 200))
                self.assertEqual(JpegImagePlugin.get_sampling(exported), 0)

    def test_render_photo_returns_exact_one_and_two_inch_pixels(self) -> None:
        photo = Image.new("RGB", (100, 100), "white")

        self.assertEqual(render_photo(photo, 25, 35).size, (295, 413))
        self.assertEqual(render_photo(photo, 35, 49).size, (413, 579))

    def test_render_photo_dimensions_match_shared_mm_conversion(self) -> None:
        photo = Image.new("RGB", (100, 100), "white")

        for width_mm, height_mm in ((25, 35), (35, 49), (55, 84)):
            with self.subTest(size=(width_mm, height_mm)):
                self.assertEqual(
                    render_photo(photo, width_mm, height_mm).size,
                    (mm_to_px(width_mm), mm_to_px(height_mm)),
                )

    def test_export_png_preserves_pixels_and_writes_300_dpi_phys(self) -> None:
        image = Image.new("RGB", (1205, 1795), "white")

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "一寸_4R.png"
            export_png(image, path)

            with Image.open(path) as exported:
                self.assertEqual(exported.size, image.size)
                self.assertAlmostEqual(exported.info["dpi"][0], 300, delta=0.01)
                self.assertAlmostEqual(exported.info["dpi"][1], 300, delta=0.01)
            self.assertEqual(_physical_pixel_density(path), (11811, 11811, 1))

    def test_export_pdf_uses_image_pixels_as_300_dpi_page_size(self) -> None:
        image = Image.new("RGB", (1205, 1795), "white")

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "一寸_4R.pdf"
            export_pdf(image, path)

            media_box = _media_box(path)

        expected = (0.0, 0.0, 289.2, 430.8)
        for actual, target in zip(media_box, expected, strict=True):
            self.assertAlmostEqual(actual, target, delta=1.0)

    def test_export_pdf_quality_changes_dctdecode_file_size(self) -> None:
        image = Image.effect_noise((413, 295), 80).convert("RGB")

        with TemporaryDirectory() as temp_dir:
            low_path = Path(temp_dir) / "quality-20.pdf"
            high_path = Path(temp_dir) / "quality-95.pdf"
            export_pdf(image, low_path, quality=20)
            export_pdf(image, high_path, quality=95)

            self.assertLess(low_path.stat().st_size, high_path.stat().st_size)

    def test_single_photo_pdf_media_box_matches_25_by_35_mm(self) -> None:
        image = Image.new("RGB", (295, 413), "white")

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "一寸.pdf"
            export_pdf(image, path)
            _, _, width, height = _media_box(path)

        self.assertAlmostEqual(width, 25 / 25.4 * 72, delta=0.2)
        self.assertAlmostEqual(height, 35 / 25.4 * 72, delta=0.2)

    def test_three_inch_landscape_pdf_is_wider_than_tall(self) -> None:
        layout = solve_layout(55, 84)
        self.assertGreater(layout.paper_width_mm, layout.paper_height_mm)
        photo = Image.new("RGB", (650, 992), "white")
        sheet = compose_sheet(photo, 55, 84, layout)

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "三寸_4R.pdf"
            export_pdf(sheet, path)
            _, _, width, height = _media_box(path)

        self.assertGreater(width, height)

    def test_resample_to_dpi_preserves_mm_and_changes_pixel_dimensions(self) -> None:
        image = Image.new("RGB", (1205, 1795), "white")

        self.assertEqual(resample_to_dpi(image, 102, 152, 150).size, (602, 898))
        self.assertEqual(resample_to_dpi(image, 102, 152, 600).size, (2409, 3591))

        same_size = Image.effect_noise((1205, 1795), 40)
        copied = resample_to_dpi(same_size, 102, 152, 300)
        self.assertIsNot(copied, same_size)
        self.assertEqual(copied.tobytes(), same_size.tobytes())

    def test_resample_to_dpi_uses_the_shared_mm_conversion(self) -> None:
        image = Image.new("RGB", (10, 10), "white")

        with patch("core.export.mm_to_px", side_effect=(123, 456)) as convert:
            resized = resample_to_dpi(image, 25, 35, 200)

        self.assertEqual(convert.call_args_list, [call(25, 200), call(35, 200)])
        self.assertEqual(resized.size, (123, 456))

    def test_png_and_pdf_accept_explicit_dpi_metadata(self) -> None:
        image = Image.new("RGB", (602, 898), "white")

        with TemporaryDirectory() as temp_dir:
            png_path = Path(temp_dir) / "sheet.png"
            pdf_path = Path(temp_dir) / "sheet.pdf"
            export_png(image, png_path, dpi=150)
            export_pdf(image, pdf_path, dpi=150)

            with Image.open(png_path) as exported:
                self.assertAlmostEqual(exported.info["dpi"][0], 150, delta=0.02)
            _, _, width, height = _media_box(pdf_path)
            self.assertAlmostEqual(width, 102 / 25.4 * 72, delta=1.0)
            self.assertAlmostEqual(height, 152 / 25.4 * 72, delta=1.0)

    def test_estimate_export_bytes_matches_actual_in_memory_encoding(self) -> None:
        image = Image.effect_noise((240, 320), 40).convert("RGB")

        jpeg_size = estimate_export_bytes(image, "JPG", quality=75, dpi=200)
        png_size = estimate_export_bytes(image, "PNG", dpi=300)
        pdf_size = estimate_export_bytes(image, "PDF", dpi=600)

        self.assertGreater(jpeg_size, 0)
        self.assertGreater(png_size, 0)
        self.assertGreater(pdf_size, 0)
        self.assertNotEqual(jpeg_size, png_size)

    def test_estimate_export_bytes_matches_the_written_file_for_each_quality(
        self,
    ) -> None:
        image = Image.effect_noise((240, 320), 40).convert("RGB")
        writers = {"JPG": export_jpeg, "PDF": export_pdf}

        for fmt, writer in writers.items():
            for quality in (40, 95):
                with self.subTest(format=fmt, quality=quality):
                    written = io.BytesIO()
                    writer(image, written, quality=quality, dpi=300)
                    self.assertEqual(
                        estimate_export_bytes(
                            image, fmt, quality=quality, dpi=300
                        ),
                        written.tell(),
                    )

    def test_fitted_quality_is_the_highest_that_stays_within_the_limit(
        self,
    ) -> None:
        image = Image.effect_noise((480, 640), 10).convert("RGB")

        for fmt in ("JPG", "PDF"):
            with self.subTest(format=fmt):
                fitted = fit_quality_to_size(image, fmt, 50_000, dpi=300)
                self.assertIsNotNone(fitted)
                quality, byte_count = fitted
                self.assertLess(quality, AUTO_QUALITY_RANGE[1])
                self.assertEqual(
                    byte_count,
                    estimate_export_bytes(image, fmt, quality=quality, dpi=300),
                )
                self.assertLessEqual(byte_count, 50_000)
                self.assertGreater(
                    estimate_export_bytes(
                        image, fmt, quality=quality + 1, dpi=300
                    ),
                    50_000,
                )

    def test_fitting_reports_limits_that_cannot_be_met_or_never_bind(
        self,
    ) -> None:
        image = Image.effect_noise((480, 640), 10).convert("RGB")

        self.assertIsNone(fit_quality_to_size(image, "JPG", 5_000))
        quality, _byte_count = fit_quality_to_size(image, "JPG", 10_000_000)
        self.assertEqual(quality, AUTO_QUALITY_RANGE[1])

    def test_estimate_export_bytes_rejects_unknown_format_and_options(self) -> None:
        image = Image.new("RGB", (10, 10), "white")

        with self.assertRaisesRegex(ValueError, "unsupported export format"):
            estimate_export_bytes(image, "WEBP")
        with self.assertRaisesRegex(TypeError, "unsupported export options"):
            estimate_export_bytes(image, "PNG", compression=5)


if __name__ == "__main__":
    unittest.main()
