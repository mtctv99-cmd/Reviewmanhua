use super::*;
use crate::image_workflow::DownloadCropFile;

#[tokio::test]
async fn crop_web_serves_desktop_ui_and_scopes_api_and_assets() {
    let dir = std::env::temp_dir().join(format!("mk-crop-web-{}", Uuid::new_v4()));
    let service = Arc::new(ImageWorkflowService::new(&dir).unwrap());
    let root = dir.join("photos");
    let dist = dir.join("dist");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::create_dir_all(dist.join("assets")).unwrap();
    std::fs::write(dist.join("index.html"), "<!doctype html><html>MK</html>").unwrap();
    std::fs::write(dist.join("assets").join("app.js"), "console.log('ok')").unwrap();
    let image = root.join("preview.png");
    let outside = dir.join("outside.png");
    image::RgbImage::new(4, 8).save(&image).unwrap();
    image::RgbImage::new(4, 8).save(&outside).unwrap();

    let session = service
        .get_or_create_session("session_crop_web_test", None)
        .await;
    let session = service
        .update_session(&session.session_id, |s| {
            s.download_dir = root.to_string_lossy().into_owned();
            s.stitched_height = 8;
            s.crop_draft = Some(crate::image_workflow::DownloadCropDraft {
                save_dir: Some("desktop-output".into()),
                preview_zoom: 0.35,
                step: "crop".into(),
                ..Default::default()
            });
            s.downloaded_files.push(DownloadCropFile {
                index: 0,
                name: "preview.png".into(),
                path: image.to_string_lossy().into_owned(),
                asset_url: "/assets/preview.png".into(),
                width: 4,
                height: 8,
            });
        })
        .await
        .unwrap();

    // The only delegated operation is scoped to the selected session.
    let internal_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let internal_addr = internal_listener.local_addr().unwrap();
    let internal_token = "internal-secret-token".to_string();
    let expected_token = internal_token.clone();
    let internal_app = Router::new().route(
        "/workflows/download-crop/{id}/suggest",
        post(move |Path(id): Path<String>, headers: HeaderMap| {
            let expected = expected_token.clone();
            async move {
                assert_eq!(
                    headers.get("x-mk-token").and_then(|v| v.to_str().ok()),
                    Some(expected.as_str())
                );
                assert_eq!(id, "session_crop_web_test");
                Json(serde_json::json!({ "ok": true, "data": { "cuts": [4], "excluded_ranges": [], "private": "hidden" } }))
            }
        }),
    );
    let internal_server =
        tokio::spawn(async move { axum::serve(internal_listener, internal_app).await.unwrap() });

    let review = Arc::new(
        Review::new(
            service.clone(),
            session.clone(),
            format!("http://{internal_addr}"),
            internal_token,
            StaticSource {
                app_handle: None,
                dist_dir: Some(dist),
            },
        )
        .unwrap(),
    );
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    let app = router(review.clone());
    let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let client = reqwest::Client::builder().no_proxy().build().unwrap();

    // Public app shell works without auth
    let index_res = client.get(format!("{base}/")).send().await.unwrap();
    assert_eq!(index_res.status(), 200);
    assert!(index_res.text().await.unwrap().contains("MK"));
    assert_eq!(
        client
            .get(format!("{base}/assets/app.js"))
            .send()
            .await
            .unwrap()
            .status(),
        200
    );

    // Unauthenticated API rejected
    assert_eq!(
        client
            .get(format!(
                "{base}/workflows/download-crop/session_crop_web_test"
            ))
            .send()
            .await
            .unwrap()
            .status(),
        401
    );

    // Auth endpoint validates token and sets HttpOnly cookie
    let auth_res = client
        .post(format!("{base}/__crop_web/auth"))
        .bearer_auth(&review.token)
        .send()
        .await
        .unwrap();
    assert_eq!(auth_res.status(), 200);
    let set_cookie = auth_res.headers()[header::SET_COOKIE]
        .to_str()
        .unwrap()
        .to_string();
    assert!(set_cookie.contains("HttpOnly"));
    let auth_json: serde_json::Value = auth_res.json().await.unwrap();
    assert_eq!(auth_json["data"]["session_id"], "session_crop_web_test");

    // Non-crop desktop routes blocked
    for blocked in [
        "/auth/token",
        "/settings/ai",
        "/projects/current",
        "/events/stream",
        "/workflows/download-crop/sessions",
        "/workflows/download-crop/other_session",
    ] {
        assert_eq!(
            client
                .get(format!("{base}{blocked}"))
                .bearer_auth(&review.token)
                .send()
                .await
                .unwrap()
                .status(),
            404,
            "route {blocked} must be blocked"
        );
    }

    // Operations that write image/project files stay on desktop.
    for action in [
        "crop/save",
        "finalize",
        "apply-watermarks",
        "detect-watermarks",
    ] {
        assert_eq!(
            client
                .post(format!(
                    "{base}/workflows/download-crop/session_crop_web_test/{action}"
                ))
                .bearer_auth(&review.token)
                .send()
                .await
                .unwrap()
                .status(),
            404
        );
    }

    // Web payload contains only session-relative image IDs.
    let session_res = client
        .get(format!(
            "{base}/workflows/download-crop/session_crop_web_test"
        ))
        .bearer_auth(&review.token)
        .send()
        .await
        .unwrap();
    assert_eq!(session_res.status(), 200);
    let session_json: serde_json::Value = session_res.json().await.unwrap();
    assert_eq!(session_json["data"]["session_id"], "session_crop_web_test");

    let data = &session_json["data"];
    assert!(data.get("download_dir").is_none());
    assert!(data["crop_draft"].get("save_dir").is_none());
    assert_eq!(
        data["downloaded_files"][0]["asset_url"],
        "/assets/crop-source/0"
    );
    let draft_url = format!(
        "{base}/workflows/download-crop/{}/crop/draft",
        session.session_id
    );
    let saved = client
        .post(&draft_url)
        .bearer_auth(&review.token)
        .json(&serde_json::json!({
            "cuts": [4], "excluded_sections": [0], "last_edited_y": 4, "save_dir": "ignored"
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(saved.status(), 200);
    let saved = service
        .get_session(&session.session_id)
        .await
        .unwrap()
        .crop_draft
        .unwrap();
    assert_eq!(saved.cuts, vec![4.0]);
    assert_eq!(saved.save_dir.as_deref(), Some("desktop-output"));
    assert_eq!(saved.preview_zoom, 0.35);
    assert_eq!(
        client
            .post(&draft_url)
            .bearer_auth(&review.token)
            .json(&serde_json::json!({
                "cuts": [10], "excluded_sections": []
            }))
            .send()
            .await
            .unwrap()
            .status(),
        400
    );
    let suggestion: serde_json::Value = client
        .post(format!(
            "{base}/workflows/download-crop/{}/suggest",
            session.session_id
        ))
        .bearer_auth(&review.token)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(suggestion["data"]["cuts"], serde_json::json!([4]));
    assert!(suggestion["data"].get("private").is_none());

    // Allowed image serves via preview route
    let img_res = client
        .get(format!("{base}/assets/preview/crop-source/0?width=400"))
        .bearer_auth(&review.token)
        .send()
        .await
        .unwrap();
    assert_eq!(img_res.status(), 200);
    assert_eq!(img_res.headers()[header::CONTENT_TYPE], "image/png");
    assert!(img_res.bytes().await.unwrap().starts_with(b"\x89PNG"));

    // Other images are not addressable.
    let out_res = client
        .get(format!("{base}/assets/preview/crop-source/1?width=400"))
        .bearer_auth(&review.token)
        .send()
        .await
        .unwrap();
    assert_eq!(out_res.status(), 404);

    // Changing input_revision invalidates share
    service
        .update_session(&session.session_id, |s| s.input_revision = "changed".into())
        .await
        .unwrap();
    assert_eq!(
        client
            .get(format!(
                "{base}/workflows/download-crop/session_crop_web_test"
            ))
            .bearer_auth(&review.token)
            .send()
            .await
            .unwrap()
            .status(),
        410
    );

    server.abort();
    internal_server.abort();
    std::fs::remove_dir_all(dir).unwrap();
}
