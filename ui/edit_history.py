"""Undo history for the main window, built on Qt's own undo stack.

Most edits cannot be reversed step by step: changing the size, the rotation
or the crop orientation recomputes the crop box from the face and throws any
manual adjustment away.  Each history step therefore records the whole edit
state before and after, and undoing simply puts the earlier state back.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING, Callable

from PIL import Image
from PySide6.QtGui import QUndoCommand

from core.crop import CropBox

if TYPE_CHECKING:
    from core.detect import FaceDetectionResult


# Successive steps of the same kind closer together than this collapse into
# one: a burst of arrow-key nudges or spin-box clicks is one change to undo.
MERGE_WINDOW_S = 1.0

_merge_ids: dict[str, int] = {}


@dataclass(frozen=True, kw_only=True)
class EditState:
    """Everything the user can change, captured at one moment."""

    # The photo is compared by identity: comparing pixels would be slow and
    # two imports of the same file are still two different documents.
    source: Image.Image | None = field(compare=False, repr=False)
    source_id: int = field(init=False)
    # Kept so undoing a rotation does not run face detection again.
    detection: FaceDetectionResult | None = field(compare=False, repr=False)
    backdrop_is_white: bool = field(compare=False)
    rotation_quarters: int
    landscape: bool
    spec: str
    custom_mm: tuple[float | None, float | None]
    custom_px: tuple[int | None, int | None]
    crop_box: CropBox | None
    background: str
    gap: float
    margin: float
    cut_lines: bool
    cut_lines_overridden: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_id", id(self.source))

    def same_geometry(self, other: EditState) -> bool:
        """Whether both states crop the same pixels out of the same photo."""
        return (
            self.source_id,
            self.rotation_quarters,
            self.landscape,
            self.spec,
            self.custom_mm,
            self.custom_px,
            self.crop_box,
        ) == (
            other.source_id,
            other.rotation_quarters,
            other.landscape,
            other.spec,
            other.custom_mm,
            other.custom_px,
            other.crop_box,
        )


class EditCommand(QUndoCommand):
    """One undoable step between two edit states."""

    def __init__(
        self,
        text: str,
        before: EditState,
        after: EditState,
        restore: Callable[[EditState], None],
        *,
        merge_key: str | None = None,
    ) -> None:
        super().__init__(text)
        self.before = before
        self.after = after
        self._restore = restore
        self._merge_id = (
            -1
            if merge_key is None
            else _merge_ids.setdefault(merge_key, len(_merge_ids) + 1)
        )
        self._timestamp = time.monotonic()
        # The change has already happened by the time the step is pushed, and
        # QUndoStack.push calls redo() straight away.
        self._applied = True

    def id(self) -> int:
        return self._merge_id

    def mergeWith(self, other: QUndoCommand) -> bool:
        if (
            not isinstance(other, EditCommand)
            or other.id() != self.id()
            or other._timestamp - self._timestamp > MERGE_WINDOW_S
        ):
            return False
        self.after = other.after
        self._timestamp = other._timestamp
        # Nudging there and back again leaves nothing to undo.
        self.setObsolete(self.after == self.before)
        return True

    def undo(self) -> None:
        self._restore(self.before)

    def redo(self) -> None:
        if self._applied:
            self._applied = False
            return
        self._restore(self.after)
