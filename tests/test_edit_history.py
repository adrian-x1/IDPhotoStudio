import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QUndoStack
from PySide6.QtWidgets import QApplication

from core.crop import CropBox
from ui.edit_history import MERGE_WINDOW_S, EditCommand, EditState


def edit_state(**overrides) -> EditState:
    values = dict(
        source=None,
        detection=None,
        backdrop_is_white=False,
        rotation_quarters=0,
        landscape=False,
        spec="一寸",
        custom_mm=(None, None),
        custom_px=(None, None),
        crop_box=None,
        background="保持原底",
        gap=1.0,
        margin=1.0,
        cut_lines=False,
        cut_lines_overridden=False,
    )
    values.update(overrides)
    return EditState(**values)


class EditStateTests(unittest.TestCase):
    def test_photos_compare_by_identity_not_pixels(self) -> None:
        photo = Image.new("RGB", (4, 4), "white")
        twin = Image.new("RGB", (4, 4), "white")

        self.assertEqual(edit_state(source=photo), edit_state(source=photo))
        self.assertNotEqual(edit_state(source=photo), edit_state(source=twin))

    def test_geometry_ignores_output_settings(self) -> None:
        state = edit_state(crop_box=CropBox(0, 0, 10, 14))

        self.assertTrue(
            state.same_geometry(
                replace(state, background="蓝", gap=3.0, cut_lines=True)
            )
        )
        self.assertFalse(
            state.same_geometry(replace(state, crop_box=CropBox(1, 0, 11, 14)))
        )
        self.assertFalse(state.same_geometry(replace(state, rotation_quarters=1)))


class EditCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.stack = QUndoStack()
        self.restored: list[EditState] = []

    def push(self, before, after, *, merge_key=None, at=0.0) -> None:
        with patch("ui.edit_history.time.monotonic", return_value=at):
            command = EditCommand(
                "间距",
                before,
                after,
                self.restored.append,
                merge_key=merge_key,
            )
        self.stack.push(command)

    def test_pushing_does_not_reapply_the_change_but_undo_and_redo_do(
        self,
    ) -> None:
        first, second = edit_state(), edit_state(gap=2.0)

        self.push(first, second)
        self.assertEqual(self.restored, [])

        self.stack.undo()
        self.stack.redo()
        self.assertEqual(self.restored, [first, second])

    def test_quick_steps_of_one_kind_undo_together(self) -> None:
        states = [edit_state(gap=gap) for gap in (1.0, 1.5, 2.0)]

        self.push(states[0], states[1], merge_key="gap", at=10.0)
        self.push(states[1], states[2], merge_key="gap", at=10.5)

        self.assertEqual(self.stack.count(), 1)
        self.stack.undo()
        self.assertEqual(self.restored, [states[0]])

    def test_steps_apart_in_time_or_kind_stay_separate(self) -> None:
        states = [edit_state(gap=gap) for gap in (1.0, 1.5, 2.0, 2.5)]

        self.push(states[0], states[1], merge_key="gap", at=10.0)
        self.push(
            states[1], states[2], merge_key="gap", at=10.0 + MERGE_WINDOW_S + 0.1
        )
        self.push(states[2], states[3], merge_key="margin", at=11.2)

        self.assertEqual(self.stack.count(), 3)

    def test_unkeyed_steps_never_merge(self) -> None:
        states = [edit_state(gap=gap) for gap in (1.0, 1.5, 2.0)]

        self.push(states[0], states[1], at=10.0)
        self.push(states[1], states[2], at=10.0)

        self.assertEqual(self.stack.count(), 2)

    def test_a_merge_back_to_the_start_leaves_nothing_to_undo(self) -> None:
        start = edit_state(crop_box=CropBox(0, 0, 10, 14))
        nudged = replace(start, crop_box=CropBox(1, 0, 11, 14))

        self.push(start, nudged, merge_key="crop", at=10.0)
        self.push(nudged, start, merge_key="crop", at=10.2)

        self.assertEqual(self.stack.count(), 0)
        self.assertFalse(self.stack.canUndo())


if __name__ == "__main__":
    unittest.main()
