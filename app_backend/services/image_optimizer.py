"""Image optimization service for resizing and generating thumbnails."""

from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None


class ImageOptimizer:
    """Optimize images by resizing and generating thumbnails."""

    def __init__(self, cache_dir: str = "data/cache/thumbnails"):
        self.logger = logging.getLogger("MKStudio.ImageOptimizer")
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.supported_sizes = {200, 400, 800, 1200}  # Responsive sizes
        self.supported_formats = {"webp", "jpeg"}  # WebP preferred, JPEG fallback
        self._webp_supported: bool | None = None
        self._resize_slots = threading.BoundedSemaphore(2)

    def is_available(self) -> bool:
        """Check if PIL is available for image processing."""
        return Image is not None

    def supports_webp(self) -> bool:
        """Check if PIL can save WebP format (cached after first call)."""
        if self._webp_supported is not None:
            return self._webp_supported
        if not self.is_available():
            self._webp_supported = False
            return False
        try:
            test_img = Image.new("RGB", (1, 1))
            test_img.save(self.cache_dir / ".test_webp", "WEBP")
            (self.cache_dir / ".test_webp").unlink()
            self._webp_supported = True
            return True
        except Exception:
            self._webp_supported = False
            return False

    def get_optimized_image(
        self, file_path: str, width: int = 800, format: str = "webp"
    ) -> Path | None:
        """
        Get resized image in specified format.

        Args:
            file_path: Path to original image
            width: Target width for resize (maintains aspect ratio)
            format: Output format ('webp' for best compression, 'jpeg' for compatibility)

        Returns:
            Path to optimized image or None if PIL unavailable
        """
        if not self.is_available():
            return None

        # Use JPEG if WebP not available
        if format == "webp" and not self.supports_webp():
            format = "jpeg"

        try:
            original = Path(file_path)
            if not original.exists():
                return None

            cache_path = self._get_cache_path(original, width, format)

            # Return cache if exists and is newer than original
            if cache_path.exists() and cache_path.stat().st_mtime > original.stat().st_mtime:
                return cache_path

            # Do not let hundreds of first-load previews monopolize the backend.
            # If resize workers are busy, route falls back to the original file immediately.
            if not self._resize_slots.acquire(blocking=False):
                self.logger.debug("image_optimizer:busy file=%s", file_path)
                return None
            try:
                return self._resize_and_save(original, cache_path, width, format)
            finally:
                self._resize_slots.release()

        except Exception as e:
            self.logger.warning("image_optimizer:optimize_failed file=%s error=%s", file_path, e)
            return None

    def get_thumbnail(self, file_path: str) -> Path | None:
        """Generate small thumbnail (200px width) in WebP format."""
        return self.get_optimized_image(file_path, width=200, format="webp")

    def _get_cache_path(self, original: Path, width: int, format: str) -> Path:
        """Generate cache file path."""
        ext = "webp" if format == "webp" else "jpg"
        normalized_path = str(original.resolve(strict=False)).encode("utf-8")
        digest = hashlib.sha256(normalized_path).hexdigest()[:16]
        cache_filename = f"{original.stem}_{digest}_w{width}.{ext}"
        return self.cache_dir / cache_filename

    def _resize_and_save(
        self, original: Path, cache_path: Path, width: int, format: str
    ) -> Path | None:
        """Resize image and save to cache in specified format."""
        try:
            with Image.open(original) as img:
                img.load()

                # Convert RGBA to RGB for WebP/JPEG.
                if img.mode in ("RGBA", "P"):
                    rgb_img = Image.new("RGB", img.size, (255, 255, 255))
                    if img.mode == "RGBA":
                        rgb_img.paste(img, mask=img.split()[-1])
                    else:
                        rgb_img.paste(img)
                    img = rgb_img

                aspect_ratio = img.height / img.width if img.width > 0 else 1
                new_height = int(width * aspect_ratio)
                img.thumbnail((width, new_height), Image.Resampling.BILINEAR)

                if format == "webp":
                    img.save(cache_path, "WEBP", quality=78, method=0)
                else:
                    img.save(cache_path, "JPEG", quality=82, optimize=False)

            original_size = original.stat().st_size
            cache_size = cache_path.stat().st_size
            savings = (1 - cache_size / original_size) * 100 if original_size > 0 else 0
            self.logger.info(
                "image_optimizer:saved file=%s format=%s size_diff=%.1f%%",
                cache_path.name,
                format,
                savings,
            )
            return cache_path
        except Exception as e:
            self.logger.error("image_optimizer:resize_failed file=%s error=%s", original, e)
            return None

    def clear_cache(self) -> int:
        """Clear all cached thumbnails using rmtree for speed."""
        if not self.cache_dir.exists():
            return 0

        try:
            import shutil

            shutil.rmtree(self.cache_dir)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            return 1
        except Exception as e:
            self.logger.warning("image_optimizer:clear_cache_failed error=%s", e)

        return 0


# Global instance
_optimizer: ImageOptimizer | None = None


def get_image_optimizer() -> ImageOptimizer:
    """Get or create global optimizer instance."""
    global _optimizer
    if _optimizer is None:
        _optimizer = ImageOptimizer()
    return _optimizer
