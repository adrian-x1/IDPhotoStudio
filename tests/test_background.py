from pathlib import Path
import unittest

from PIL import Image, ImageOps

from core.background import is_white_backdrop
from core.color import to_srgb


class WhiteBackdropTests(unittest.TestCase):
    @staticmethod
    def _image_with_corners(
        left: tuple[int, int, int],
        right: tuple[int, int, int],
    ) -> Image.Image:
        image = Image.new("RGB", (100, 100), (0, 0, 0))
        image.paste(left, (0, 0, 8, 8))
        image.paste(right, (92, 0, 100, 8))
        return image

    def test_pure_white_rgb_and_grayscale_images_are_white(self) -> None:
        self.assertTrue(is_white_backdrop(Image.new("RGB", (100, 100), "white")))
        self.assertTrue(is_white_backdrop(Image.new("L", (100, 100), 255)))

    def test_blue_and_red_backdrops_are_not_white(self) -> None:
        self.assertFalse(
            is_white_backdrop(Image.new("RGB", (100, 100), (67, 142, 219)))
        )
        self.assertFalse(
            is_white_backdrop(Image.new("RGB", (100, 100), (255, 0, 0)))
        )

    def test_contradictory_white_and_blue_corners_are_not_white(self) -> None:
        image = self._image_with_corners((255, 255, 255), (67, 142, 219))

        self.assertFalse(is_white_backdrop(image))

    def test_brightness_boundary_is_inclusive_at_230(self) -> None:
        self.assertTrue(
            is_white_backdrop(Image.new("RGB", (100, 100), (230, 230, 230)))
        )
        self.assertFalse(
            is_white_backdrop(Image.new("RGB", (100, 100), (229, 229, 229)))
        )

    def test_channel_spread_boundary_is_inclusive_at_15(self) -> None:
        self.assertTrue(
            is_white_backdrop(Image.new("RGB", (100, 100), (245, 245, 230)))
        )
        self.assertFalse(
            is_white_backdrop(Image.new("RGB", (100, 100), (246, 246, 230)))
        )

    def test_measured_229_corner_intentionally_fails_brightness_gate(self) -> None:
        # Measured at the top-left of 微信…7_290.  Missing the 230 floor by
        # one level is intentional: this visible light grey is not white.
        image = Image.new("RGB", (100, 100), (229, 229, 228))

        self.assertFalse(is_white_backdrop(image))

    def test_light_grey_backdrop_is_not_white(self) -> None:
        self.assertFalse(
            is_white_backdrop(Image.new("RGB", (100, 100), (200, 200, 200)))
        )

    def test_image_smaller_than_twice_the_minimum_patch_is_not_white(self) -> None:
        self.assertFalse(is_white_backdrop(Image.new("RGB", (15, 15), "white")))

    def test_only_question_image_is_white_in_private_samples(self) -> None:
        samples_dir = Path(__file__).resolve().parents[1] / "samples"
        sample_paths = sorted(
            {
                path
                for pattern in ("*.jpg", "*.jpeg", "*.png")
                for path in samples_dir.glob(pattern)
            }
        )
        if len(sample_paths) < 5:
            self.skipTest("private sample photos are not part of this checkout")

        results = {}
        for sample_path in sample_paths:
            with Image.open(sample_path) as opened:
                results[sample_path.name] = is_white_backdrop(
                    to_srgb(ImageOps.exif_transpose(opened))
                )

        self.assertEqual(
            [name for name, is_white in results.items() if is_white],
            ["Question image.png"],
        )


if __name__ == "__main__":
    unittest.main()
