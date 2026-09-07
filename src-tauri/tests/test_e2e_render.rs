use mk_studio_lib::models::{RenderProfile, RenderSettings, Scene};
use mk_studio_lib::render_engine::RenderEngine;

#[test]
fn test_render_engine_init() {
    let _engine = RenderEngine::new();
    let settings = RenderSettings::default();
    let profile = RenderProfile::default();
    let scene = Scene::default();

    assert_eq!(settings.fps, 30);
    assert_eq!(profile.output.resolution, "720p");
    assert_eq!(scene.duration_sec, 3.0);
}
