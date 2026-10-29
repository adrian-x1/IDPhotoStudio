import io
import struct
import unittest

import numpy as np
from PIL import Image, ImageCms

from core.color import to_srgb


# Display P3 colorants adapted to D50, as Apple's profile stores them.
DISPLAY_P3_COLORANTS = {
    b"rXYZ": (0.515121, 0.241196, -0.001053),
    b"gXYZ": (0.291977, 0.692245, 0.041885),
    b"bXYZ": (0.157104, 0.066574, 0.784073),
}
SAMPLE_COLORS = [
    (200, 30, 30),
    (30, 200, 30),
    (30, 30, 200),
    (230, 190, 170),
    (128, 128, 128),
    (255, 255, 255),
]


def display_p3_profile() -> bytes:
    """Return sRGB's own profile with its colorants swapped for Display P3's.

    Both spaces share the sRGB tone curve and D65 white, so this converts
    exactly as the Display P3 profiles phones embed do, without shipping a
    third-party profile file.
    """
    data = bytearray(
        ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    )
    (tag_count,) = struct.unpack(">I", data[128:132])
    for index in range(tag_count):
        entry = 132 + index * 12
        signature, offset, _size = struct.unpack(">4sII", data[entry : entry + 12])
        if signature in DISPLAY_P3_COLORANTS:
            # XYZType: "XYZ ", four reserved bytes, three s15Fixed16 values.
            data[offset + 8 : offset + 20] = b"".join(
                struct.pack(">i", round(value * 65536))
                for value in DISPLAY_P3_COLORANTS[signature]
            )
    return bytes(data)


def pixels(image: Image.Image) -> list[tuple[int, ...]]:
    return [tuple(int(channel) for channel in pixel) for pixel in np.asarray(image)[0]]


class ToSrgbTests(unittest.TestCase):
    def tagged_image(self, mode: str = "RGB") -> Image.Image:
        image = Image.new("RGB", (len(SAMPLE_COLORS), 1))
        image.putdata(SAMPLE_COLORS)
        image = image.convert(mode)
        image.info["icc_profile"] = display_p3_profile()
        return image

    def test_display_p3_pixels_are_converted_rather_than_reinterpreted(
        self,
    ) -> None:
        converted = to_srgb(self.tagged_image())

        self.assertEqual(converted.mode, "RGB")
        self.assertEqual(
            pixels(converted),
            [
                (218, 0, 6),
                (0, 204, 0),
                (30, 30, 208),
                (238, 188, 167),
                (128, 128, 128),
                (255, 255, 255),
            ],
        )

    def test_converted_image_carries_no_stale_profile(self) -> None:
        source = self.tagged_image()
        converted = to_srgb(source)

        self.assertNotIn("icc_profile", converted.info)
        self.assertIn("icc_profile", source.info)
        encoded = io.BytesIO()
        converted.save(encoded, format="PNG")
        encoded.seek(0)
        with Image.open(encoded) as reopened:
            self.assertNotIn("icc_profile", reopened.info)

    def test_untagged_pixels_are_left_alone(self) -> None:
        image = Image.new("RGB", (len(SAMPLE_COLORS), 1))
        image.putdata(SAMPLE_COLORS)

        converted = to_srgb(image)

        self.assertIsNot(converted, image)
        self.assertEqual(pixels(converted), SAMPLE_COLORS)

    def test_srgb_tagged_pixels_are_left_alone(self) -> None:
        image = Image.new("RGB", (len(SAMPLE_COLORS), 1))
        image.putdata(SAMPLE_COLORS)
        image.info["icc_profile"] = ImageCms.ImageCmsProfile(
            ImageCms.createProfile("sRGB")
        ).tobytes()

        self.assertEqual(pixels(to_srgb(image)), SAMPLE_COLORS)

    def test_unreadable_profile_falls_back_to_the_raw_pixels(self) -> None:
        image = Image.new("RGB", (len(SAMPLE_COLORS), 1))
        image.putdata(SAMPLE_COLORS)
        image.info["icc_profile"] = b"not an icc profile"

        converted = to_srgb(image)

        self.assertEqual(pixels(converted), SAMPLE_COLORS)
        self.assertNotIn("icc_profile", converted.info)

    def test_modes_with_alpha_or_a_palette_are_converted_too(self) -> None:
        expected = pixels(to_srgb(self.tagged_image()))
        for mode in ("RGBA", "P"):
            with self.subTest(mode=mode):
                converted = to_srgb(self.tagged_image(mode))
                self.assertEqual(converted.mode, "RGB")
                if mode == "RGBA":
                    self.assertEqual(pixels(converted), expected)
                else:
                    reinterpreted = self.tagged_image(mode).convert("RGB")
                    self.assertNotEqual(pixels(converted), pixels(reinterpreted))


if __name__ == "__main__":
    unittest.main()
