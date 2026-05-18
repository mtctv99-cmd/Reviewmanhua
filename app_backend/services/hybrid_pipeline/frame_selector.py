from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    import cv2
    import numpy as np

from app_backend.services.hybrid_pipeline.models import FrameInput

_logger = logging.getLogger("MKStudio.HybridPipeline.FrameSelector")


class FrameSelector:
    """Stage 1: Frame Selection - chọn các frame quan trọng từ video."""

    def __init__(self, config: dict[str, Any] | None = None):
        """Khởi tạo frame selector với config.

        Args:
            config: Dict chứa các thông số:
                - max_frames: Số frame tối đa (default: 100)
                - min_interval: Khoảng cách tối thiểu giữa các frame (giây) (default: 1.0)
                - scene_threshold: Ngưỡng phát hiện scene change (default: 30.0)
                - use_scene_detection: Sử dụng scene detection (default: True)
                - output_dir: Thư mục lưu frame (default: temp)
        """
        config = config or {}
        
        self.max_frames = config.get("max_frames", 100)
        self.min_interval = config.get("min_interval", 1.0)
        self.scene_threshold = config.get("scene_threshold", 30.0)
        self.use_scene_detection = config.get("use_scene_detection", True)
        self.output_dir = Path(config.get("output_dir", "temp/frames"))
        
        # Tạo thư mục output nếu chưa tồn tại
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # Lazy import cv2
        self._cv2 = None
        
        _logger.info(
            f"FrameSelector initialized: max_frames={self.max_frames}, "
            f"min_interval={self.min_interval}s, "
            f"scene_detection={self.use_scene_detection}"
        )

    def _ensure_cv2(self):
        """Lazy import cv2 khi cần thiết."""
        if self._cv2 is None:
            try:
                import cv2
                self._cv2 = cv2
            except ImportError:
                raise ImportError(
                    "opencv-python is required for frame selection. "
                    "Install it with: pip install opencv-python"
                )
        return self._cv2

    async def select_frames(
        self,
        video_path: Path,
        progress_callback: Any = None,
    ) -> list[FrameInput]:
        """Chọn các frame quan trọng từ video.

        Args:
            video_path: Đường dẫn đến video
            progress_callback: Callback báo cáo tiến độ (optional)

        Returns:
            List các FrameInput đã chọn
        """
        _logger.info(f"Selecting frames from video: {video_path}")
        
        # Đảm bảo cv2 đã được import
        self._ensure_cv2()
        
        # Chạy trong thread pool vì OpenCV là blocking I/O
        loop = asyncio.get_event_loop()
        frame_inputs = await loop.run_in_executor(
            None,
            self._select_frames_sync,
            video_path,
            progress_callback,
        )
        
        _logger.info(f"Selected {len(frame_inputs)} frames")
        
        return frame_inputs

    def _select_frames_sync(
        self,
        video_path: Path,
        progress_callback: Any = None,
    ) -> list[FrameInput]:
        """Chọn frames (sync version).

        Args:
            video_path: Đường dẫn video
            progress_callback: Callback báo cáo tiến độ

        Returns:
            List các FrameInput
        """
        cv2 = self._cv2
        cap = cv2.VideoCapture(str(video_path))
        
        if not cap.isOpened():
            _logger.error(f"Cannot open video: {video_path}")
            return []
        
        try:
            # Lấy thông tin video
            fps = cap.get(cv2.CAP_PROP_FPS)
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            duration = total_frames / fps if fps > 0 else 0
            
            _logger.info(
                f"Video info: {total_frames} frames, {fps:.2f} fps, "
                f"{duration:.2f}s duration"
            )
            
            if self.use_scene_detection:
                # Sử dụng scene detection
                selected_indices = self._detect_scene_changes(
                    cap, fps, total_frames, progress_callback
                )
            else:
                # Chọn đều theo interval
                selected_indices = self._select_uniform_frames(
                    fps, total_frames
                )
            
            # Trích xuất và lưu các frame đã chọn
            frame_inputs = self._extract_frames(
                cap, selected_indices, fps, video_path
            )
            
            return frame_inputs
            
        finally:
            cap.release()

    def _detect_scene_changes(
        self,
        cap: Any,
        fps: float,
        total_frames: int,
        progress_callback: Any = None,
    ) -> list[int]:
        """Phát hiện scene changes và chọn frame tại các scene boundary.

        Args:
            cap: VideoCapture object
            fps: Frame rate
            total_frames: Tổng số frame
            progress_callback: Callback báo cáo tiến độ

        Returns:
            List các frame index đã chọn
        """
        cv2 = self._cv2
        _logger.info("Detecting scene changes...")
        
        selected_indices = [0]  # Luôn chọn frame đầu tiên
        prev_frame = None
        frame_idx = 0
        min_interval_frames = int(self.min_interval * fps)
        last_selected = 0
        
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        
        while frame_idx < total_frames:
            ret, frame = cap.read()
            
            if not ret:
                break
            
            # Tính histogram difference nếu có frame trước
            if prev_frame is not None and frame_idx - last_selected >= min_interval_frames:
                diff = self._calculate_frame_difference(prev_frame, frame)
                
                if diff > self.scene_threshold:
                    selected_indices.append(frame_idx)
                    last_selected = frame_idx
                    _logger.debug(
                        f"Scene change detected at frame {frame_idx} "
                        f"(diff={diff:.2f})"
                    )
            
            prev_frame = frame
            frame_idx += 1
            
            # Báo cáo tiến độ
            if progress_callback and frame_idx % 100 == 0:
                progress = frame_idx / total_frames
                try:
                    if not asyncio.iscoroutinefunction(progress_callback):
                        progress_callback("scene_detection", progress)
                except Exception as e:
                    _logger.debug(f"Progress callback error: {e}")
            
            # Giới hạn số frame
            if len(selected_indices) >= self.max_frames:
                break
        
        # Luôn chọn frame cuối cùng nếu chưa chọn
        if selected_indices[-1] != total_frames - 1:
            selected_indices.append(total_frames - 1)
        
        _logger.info(f"Detected {len(selected_indices)} scene changes")
        
        return selected_indices

    def _select_uniform_frames(
        self,
        fps: float,
        total_frames: int,
    ) -> list[int]:
        """Chọn frame đều theo interval.

        Args:
            fps: Frame rate
            total_frames: Tổng số frame

        Returns:
            List các frame index
        """
        _logger.info("Selecting frames uniformly...")
        
        interval_frames = int(self.min_interval * fps)
        selected_indices = list(range(0, total_frames, interval_frames))
        
        # Giới hạn số frame
        if len(selected_indices) > self.max_frames:
            step = len(selected_indices) // self.max_frames
            selected_indices = selected_indices[::step][:self.max_frames]
        
        _logger.info(f"Selected {len(selected_indices)} frames uniformly")
        
        return selected_indices

    def _calculate_frame_difference(
        self,
        frame1: Any,
        frame2: Any,
    ) -> float:
        """Tính sự khác biệt giữa 2 frame bằng histogram.

        Args:
            frame1: Frame thứ nhất
            frame2: Frame thứ hai

        Returns:
            Độ khác biệt (0-100)
        """
        cv2 = self._cv2
        
        # Chuyển sang grayscale
        gray1 = cv2.cvtColor(frame1, cv2.COLOR_BGR2GRAY)
        gray2 = cv2.cvtColor(frame2, cv2.COLOR_BGR2GRAY)
        
        # Tính histogram
        hist1 = cv2.calcHist([gray1], [0], None, [256], [0, 256])
        hist2 = cv2.calcHist([gray2], [0], None, [256], [0, 256])
        
        # Normalize
        hist1 = cv2.normalize(hist1, hist1).flatten()
        hist2 = cv2.normalize(hist2, hist2).flatten()
        
        # Tính correlation (1 = giống nhau, 0 = khác nhau)
        correlation = cv2.compareHist(hist1, hist2, cv2.HISTCMP_CORREL)
        
        # Chuyển thành difference score (0-100)
        difference = (1 - correlation) * 100
        
        return difference

    def _extract_frames(
        self,
        cap: Any,
        frame_indices: list[int],
        fps: float,
        video_path: Path,
    ) -> list[FrameInput]:
        """Trích xuất và lưu các frame.

        Args:
            cap: VideoCapture object
            frame_indices: List các frame index cần trích xuất
            fps: Frame rate
            video_path: Đường dẫn video gốc

        Returns:
            List các FrameInput
        """
        cv2 = self._cv2
        _logger.info(f"Extracting {len(frame_indices)} frames...")
        
        frame_inputs = []
        video_name = video_path.stem
        
        for idx in frame_indices:
            # Đọc frame
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ret, frame = cap.read()
            
            if not ret:
                _logger.warning(f"Cannot read frame {idx}")
                continue
            
            # Lưu frame
            frame_filename = f"{video_name}_frame_{idx:06d}.jpg"
            frame_path = self.output_dir / frame_filename
            
            cv2.imwrite(str(frame_path), frame)
            
            # Tạo FrameInput
            timestamp = idx / fps if fps > 0 else 0
            
            frame_input = FrameInput(
                frame_index=idx,
                timestamp=timestamp,
                frame_path=frame_path,
            )
            
            frame_inputs.append(frame_input)
        
        _logger.info(f"Extracted {len(frame_inputs)} frames to {self.output_dir}")
        
        return frame_inputs
