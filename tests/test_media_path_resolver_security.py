from app_backend.utils.media_path_resolver import (
    clear_media_path_resolver_cache,
    resolve_media_path,
)


def test_resolve_media_path_rejects_absolute_file_outside_project_roots(tmp_path) -> None:
    clear_media_path_resolver_cache()
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project_file = project_dir / "story.mkproj"
    project_file.write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside-secret.png"
    outside.write_text("not really an image", encoding="utf-8")

    assert (
        resolve_media_path(
            str(outside),
            project_file=project_file,
            workspace_root=project_dir,
        )
        is None
    )


def test_resolve_media_path_accepts_absolute_file_inside_project_roots(tmp_path) -> None:
    clear_media_path_resolver_cache()
    project_dir = tmp_path / "project"
    images_dir = project_dir / "images"
    images_dir.mkdir(parents=True)
    project_file = project_dir / "story.mkproj"
    project_file.write_text("{}", encoding="utf-8")
    image = images_dir / "frame.png"
    image.write_text("fake image", encoding="utf-8")

    assert (
        resolve_media_path(str(image), project_file=project_file, workspace_root=project_dir)
        == image
    )


def test_resolve_media_path_does_not_search_roots_for_missing_absolute_path(
    tmp_path, monkeypatch
) -> None:
    clear_media_path_resolver_cache()
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project_file = project_dir / "story.mkproj"
    project_file.write_text("{}", encoding="utf-8")
    missing = project_dir / "missing.png"

    def fail_find_by_filename(filename, roots):  # noqa: ANN001
        raise AssertionError("missing absolute paths must not trigger a root-wide search")

    monkeypatch.setattr(
        "app_backend.utils.media_path_resolver._find_by_filename",
        fail_find_by_filename,
    )

    assert (
        resolve_media_path(
            str(missing),
            project_file=project_file,
            workspace_root=project_dir,
        )
        is None
    )
