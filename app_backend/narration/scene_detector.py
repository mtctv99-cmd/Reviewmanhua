"""Scene boundary detection using OpenCV histogram comparison.

Detects hard cuts and transitions between frames by measuring
color histogram divergence. Used to group frames into scenes
for the Context Builder (Trạm 2).
"""

from __future__ import annotations

import logging

try:
    import cv2

    _HAS_CV2 = True
except ImportError:
    _HAS_CV2 = False
    cv2 = None

logger = logging.getLogger("MKStudio.Narration.SceneDetector")

_DEFAULT_HIST_THRESHOLD = 0.45
_MAX_SCENE_FRAMES = 10


class SceneDetector:
    """Detect scene boundaries by comparing consecutive frame histograms."""

    def __init__(self, hist_threshold: float = _DEFAULT_HIST_THRESHOLD):
        self._threshold = hist_threshold

    def detect_boundary(self, frame_path_n: str, frame_path_n_prev: str) -> bool:
        """Compare two frames — True if scene change detected."""
        if not _HAS_CV2:
            return False
        hist_n = self._compute_histogram(frame_path_n)
        hist_prev = self._compute_histogram(frame_path_n_prev)
        if hist_n is None or hist_prev is None:
            return False
        score = cv2.compareHist(hist_n, hist_prev, cv2.HISTCMP_BHATTACHARYYA)
        return score > self._threshold

    def detect_boundary_score(
        self, frame_path_n: str, frame_path_n_prev: str
    ) -> float:
        """Return raw Bhattacharyya score (0 = identical, 1 = completely diff)."""
        if not _HAS_CV2:
            return 0.0
        hist_n = self._compute_histogram(frame_path_n)
        hist_prev = self._compute_histogram(frame_path_n_prev)
        if hist_n is None or hist_prev is None:
            return 0.0
        return float(cv2.compareHist(hist_n, hist_prev, cv2.HISTCMP_BHATTACHARYYA))

    def group_into_scenes(
        self, frame_paths: list[tuple[int, str]]
    ) -> list[list[int]]:
        """Group frame indices into scenes based on histogram boundaries.

        Args:
            frame_paths: list of (frame_index, image_path)

        Returns:
            list of scene frame-index groups, each ≤ MAX_SCENE_FRAMES
        """
        if not frame_paths:
            return []

        scenes: list[list[int]] = []
        current_scene: list[int] = [frame_paths[0][0]]

        for i in range(1, len(frame_paths)):
            prev_idx, prev_path = frame_paths[i - 1]
            curr_idx, curr_path = frame_paths[i]

            is_boundary = self.detect_boundary(curr_path, prev_path)

            if is_boundary or len(current_scene) >= _MAX_SCENE_FRAMES:
                scenes.append(current_scene)
                current_scene = [curr_idx]
            else:
                current_scene.append(curr_idx)

        if current_scene:
            scenes.append(current_scene)

        return scenes

    @staticmethod
    def _compute_histogram(image_path: str):
        """Compute 3D HSV histogram for an image file."""
        if not _HAS_CV2:
            return None
        try:
            img = cv2.imread(image_path)
            if img is None:
                logger.warning("Cannot read image: %s", image_path)
                return None
            img = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist(
                [img], [0, 1, 2], None, [8, 8, 8], [0, 180, 0, 256, 0, 256]
            )
            cv2.normalize(hist, hist)
            return hist
        except Exception as exc:
            logger.warning("Histogram error for %s: %s", image_path, exc)
            return None
