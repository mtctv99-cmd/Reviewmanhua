"""
Performance profiling script for MK Studio backend.

Profiles critical paths to identify bottlenecks.
"""
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

import cProfile
import pstats
import io

from app_backend.services.service_container import ServiceContainer
from app_backend.core.project_manager import ProjectManager
from app_backend.services.crop_ai_suggest import (
    compute_row_means_gray,
    find_whitespace_cut_ys,
)
from PIL import Image


def profile_project_operations():
    """Profile project creation and loading operations."""
    print("Profiling project operations...")

    manager = ProjectManager()

    # Create test project data
    test_data = [
        {
            "image_path": f"test_image_{i}.jpg",
            "text": f"Test caption {i}",
            "index": i
        }
        for i in range(100)
    ]

    manager.data = test_data
    manager.file_path = "test_project.mk"


def profile_crop_ai():
    """Profile crop AI suggestion algorithms."""
    print("Profiling crop AI algorithms...")

    # Create test image
    img = Image.new('RGB', (1000, 5000), color='white')

    # Add some black sections to simulate content
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)
    for i in range(0, 5000, 500):
        draw.rectangle([0, i, 1000, i + 200], fill='black')

    # Profile row means computation
    row_means = compute_row_means_gray(img)

    # Profile cut detection
    cuts = find_whitespace_cut_ys(row_means, height=5000)

    print(f"Found {len(cuts)} cuts")


def profile_service_container():
    """Profile service container initialization."""
    print("Profiling service container...")

    container = ServiceContainer.get_instance()

    # Access all services
    _ = container.event_hub
    _ = container.project_service
    _ = container.pipeline_service
    _ = container.download_crop_service
    _ = container.job_manager


def run_profiling():
    """Run all profiling tests."""
    profiler = cProfile.Profile()

    print("=" * 60)
    print("MK Studio Performance Profiling")
    print("=" * 60)
    print()

    # Profile each component
    components = [
        ("Service Container", profile_service_container),
        ("Project Operations", profile_project_operations),
        ("Crop AI", profile_crop_ai),
    ]

    results = {}

    for name, func in components:
        print(f"\n{'=' * 60}")
        print(f"Profiling: {name}")
        print('=' * 60)

        profiler.clear()
        profiler.enable()

        try:
            func()
        except Exception as e:
            print(f"Error during profiling: {e}")
            continue

        profiler.disable()

        # Capture stats
        s = io.StringIO()
        ps = pstats.Stats(profiler, stream=s)
        ps.strip_dirs()
        ps.sort_stats('cumulative')
        ps.print_stats(20)  # Top 20 functions

        results[name] = s.getvalue()
        print(s.getvalue())

    # Save results to file
    output_dir = Path("docs")
    output_dir.mkdir(exist_ok=True)

    output_file = output_dir / "PERFORMANCE-PROFILE.txt"
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write("=" * 60 + "\n")
        f.write("MK Studio Performance Profiling Results\n")
        f.write("=" * 60 + "\n\n")

        for name, result in results.items():
            f.write(f"\n{'=' * 60}\n")
            f.write(f"{name}\n")
            f.write('=' * 60 + "\n")
            f.write(result)
            f.write("\n")

    print(f"\n\nResults saved to: {output_file}")
    print("\nProfiling complete!")


if __name__ == "__main__":
    run_profiling()
