from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from core import matting


class MattingTests(unittest.TestCase):
    def tearDown(self) -> None:
        matting._get_session.cache_clear()

    def test_background_colors_match_plan(self) -> None:
        self.assertEqual(
            matting.BACKGROUND_COLORS,
            {
                "白": (255, 255, 255),
                "蓝": (67, 142, 219),
                "红": (255, 0, 0),
            },
        )

    def test_missing_model_fails_before_creating_session(self) -> None:
        with TemporaryDirectory() as temp_dir:
            missing_model = Path(temp_dir) / "hivision_modnet.onnx"
            with (
                patch("core.matting._model_path", return_value=missing_model),
                patch("core.matting.ort.InferenceSession") as inference_session,
            ):
                with self.assertRaises(FileNotFoundError):
                    matting._get_session()

        inference_session.assert_not_called()

    def test_session_is_created_once_and_reused(self) -> None:
        model_path = (
            Path(__file__).resolve().parents[1]
            / "assets"
            / "models"
            / "hivision_modnet.onnx"
        )
        session = object()
        with (
            patch("core.matting._model_path", return_value=model_path),
            patch(
                "core.matting.ort.InferenceSession", return_value=session
            ) as inference_session,
        ):
            first = matting._get_session()
            second = matting._get_session()

        self.assertIs(first, session)
        self.assertIs(second, session)
        inference_session.assert_called_once()
        self.assertEqual(inference_session.call_args.args, (str(model_path),))
        self.assertEqual(
            inference_session.call_args.kwargs["providers"], ["CPUExecutionProvider"]
        )

    def test_model_path_resolves_inside_the_bundled_asset_directory(self) -> None:
        with TemporaryDirectory() as bundle_root:
            with patch.object(matting.sys, "_MEIPASS", bundle_root, create=True):
                self.assertEqual(
                    matting._model_path(),
                    Path(bundle_root) / "assets" / "models" / "hivision_modnet.onnx",
                )

    def test_extract_foreground_keeps_the_models_alpha(self) -> None:
        source = Image.new("RGB", (9, 9), (20, 40, 60))
        mask = Image.new("L", source.size, 0)
        for x in range(5, 9):
            for y in range(9):
                mask.putpixel((x, y), 255)

        with patch("core.matting._predict_alpha", return_value=mask) as predict_alpha:
            foreground = matting.extract_foreground(source)

        self.assertEqual(foreground.mode, "RGBA")
        self.assertEqual(foreground.getpixel((8, 4)), (20, 40, 60, 255))
        self.assertEqual(foreground.getchannel("A").tobytes(), mask.tobytes())
        predict_alpha.assert_called_once_with(source)

    def test_semitransparent_foreground_is_blended_only_once(self) -> None:
        source = Image.new("RGB", (9, 9), (200, 150, 100))
        mask = Image.new("L", source.size, 128)

        with patch("core.matting._predict_alpha", return_value=mask):
            foreground = matting.extract_foreground(source)

        self.assertEqual(foreground.getpixel((4, 4)), (200, 150, 100, 128))
        result = matting.composite_background(foreground, "白")
        self.assertEqual(result.getpixel((4, 4)), (227, 202, 177))

    def test_predict_alpha_preserves_hivision_modnet_input_and_output(self) -> None:
        source = Image.new("RGB", (7, 11), (255, 128, 0))

        class FakeSession:
            def __init__(self) -> None:
                self.batch = None
                self.outputs = None

            def get_inputs(self):
                return [SimpleNamespace(name="input1")]

            def get_outputs(self):
                return [SimpleNamespace(name="output1")]

            def run(self, outputs, feed):
                self.outputs = outputs
                self.batch = feed["input1"]
                return [np.full((1, 1, 512, 512), 0.5, dtype=np.float32)]

        session = FakeSession()
        with patch("core.matting._get_session", return_value=session):
            mask = matting._predict_alpha(source)

        self.assertEqual(session.batch.shape, (1, 3, 512, 512))
        self.assertEqual(session.batch.dtype, np.float32)
        self.assertTrue(session.batch.flags.c_contiguous)
        np.testing.assert_allclose(
            session.batch[0, :, 0, 0], [-1.0, 1 / 255, 1.0], atol=1e-7
        )
        self.assertEqual(session.outputs, ["output1"])
        self.assertEqual(mask.mode, "L")
        self.assertEqual(mask.size, source.size)
        self.assertEqual(mask.getextrema(), (127, 127))

    def test_composite_background_uses_exact_selected_color(self) -> None:
        foreground = Image.new("RGBA", (2, 1))
        foreground.putdata(((1, 2, 3, 0), (10, 20, 30, 255)))

        result = matting.composite_background(foreground, "蓝")

        self.assertEqual(result.mode, "RGB")
        self.assertEqual(result.getpixel((0, 0)), (67, 142, 219))
        self.assertEqual(result.getpixel((1, 0)), (10, 20, 30))


if __name__ == "__main__":
    unittest.main()
