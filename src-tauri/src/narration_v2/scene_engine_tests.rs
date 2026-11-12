use super::{
    context_pack::StoryPromptContext, FrameRef, FrameResult, NarrationRunStopped,
    SceneNarrationEngine,
};
use crate::models::{AiProvider, NarrationEngineV2, NarrationTier};
use std::{
    sync::{
        atomic::{AtomicBool, AtomicUsize, Ordering},
        Arc, Mutex,
    },
    time::Duration,
};

const SCRIPT: &str =
    "Nàng giữ tay người đang rời đi: \"Đừng đi.\" Người ấy quay lại đáp: \"Ta sẽ trở lại.\"";

struct Fixture {
    engine: SceneNarrationEngine,
    frames: Vec<FrameRef>,
    requests: Arc<Mutex<Vec<serde_json::Value>>>,
    cancel: Arc<AtomicBool>,
    server: tokio::task::JoinHandle<()>,
    root: std::path::PathBuf,
    trace: std::path::PathBuf,
}

impl Fixture {
    async fn new(reject_final: bool, cancel_on_read: bool) -> Self {
        use axum::{routing::post, Json, Router};
        let requests = Arc::new(Mutex::new(Vec::new()));
        let cancel = Arc::new(AtomicBool::new(false));
        let reviews = Arc::new(AtomicUsize::new(0));
        let (seen, flag) = (requests.clone(), cancel.clone());
        let app = Router::new().route("/chat/completions", post(move |Json(body): Json<serde_json::Value>| {
            let (seen, flag, reviews) = (seen.clone(), flag.clone(), reviews.clone());
            async move {
                let stage = body["messages"][0]["content"].as_str().unwrap().to_owned();
                seen.lock().unwrap().push(body);
                let content = if stage.contains("SCENE_READ") {
                    if cancel_on_read {
                        flag.store(true, Ordering::SeqCst);
                        tokio::time::sleep(Duration::from_secs(30)).await;
                    }
                    serde_json::json!({"frames":[
                        {"frame_index":0,"visual_event":"Nàng giữ tay người đang rời đi","ocr_typed":[{"type":"dialogue","text":"Đừng đi."}]},
                        {"frame_index":1,"visual_event":"Người ấy quay lại đáp","ocr_typed":[{"type":"dialogue","text":"Ta sẽ trở lại."}]}
                    ]})
                } else if stage.contains("SCENE_MAP") {
                    serde_json::json!({"scenes":[{"frame_indices":[0,1],"summary":"Một người ngăn người kia rời đi","transition":"continuation"}]})
                } else if stage.contains("SCENE_REVIEW") {
                    let review = reviews.fetch_add(1, Ordering::SeqCst);
                    if reject_final && review > 0 {
                        serde_json::json!({"passed":false,"issues":["Không xác nhận được hành động trong bản cuối"]})
                    } else { serde_json::json!({"passed":true,"issues":[]}) }
                } else if stage.contains("SCENE_ALIGN") {
                    serde_json::json!({"segments":[{"frame_indices":[0,1],"text":SCRIPT}]})
                } else { serde_json::json!({"script":SCRIPT}) };
                Json(serde_json::json!({"choices":[{"message":{"content":content.to_string()}}]}))
            }
        }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let id = format!("scene-engine-test-{}", uuid::Uuid::new_v4());
        let root = std::env::temp_dir().join(&id);
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("source.png");
        image::RgbImage::new(16, 16).save(&path).unwrap();
        let frames = (0..2)
            .map(|index| FrameRef {
                index,
                image_path: path.to_string_lossy().into(),
            })
            .collect();
        let mut cfg = NarrationEngineV2::default();
        cfg.batch_size = 2;
        cfg.analyst.tiers = vec![NarrationTier {
            provider_id: "mock".into(),
            model: "vision".into(),
        }];
        cfg.qc.tiers = cfg.analyst.tiers.clone();
        let engine = SceneNarrationEngine::new(
            "test".into(),
            url.clone(),
            "vision".into(),
            cfg,
            vec![AiProvider {
                id: "mock".into(),
                name: "Mock".into(),
                base_url: url,
                api_key: "test".into(),
                enabled: true,
            }],
        )
        .with_correlation_id(&id);
        let trace = dirs::config_dir()
            .unwrap()
            .join("mk-studio-v2/diagnostics/scenes")
            .join(&id);
        Self {
            engine,
            frames,
            requests,
            cancel,
            server,
            root,
            trace,
        }
    }
    fn stages(&self) -> Vec<String> {
        self.requests
            .lock()
            .unwrap()
            .iter()
            .map(|v| {
                v["messages"][0]["content"]
                    .as_str()
                    .unwrap()
                    .split([':', '\n'])
                    .next()
                    .unwrap()
                    .into()
            })
            .collect()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        self.server.abort();
        let _ = std::fs::remove_dir_all(&self.root);
        let _ = std::fs::remove_dir_all(&self.trace);
    }
}

#[tokio::test]
async fn approved_scene_is_published_once_after_both_image_reviews_and_alignment() {
    let f = Fixture::new(false, false).await;
    let published = Mutex::new(Vec::<Vec<FrameResult>>::new());
    let done = |rows: &[FrameResult], ready: bool| {
        assert!(ready);
        published.lock().unwrap().push(rows.to_vec());
        Ok(())
    };
    let rows = f
        .engine
        .run(
            &f.frames,
            "test",
            1,
            &StoryPromptContext::default(),
            vec!["Đoạn cuối đã duyệt trước đó.".into()],
            None,
            Some(&done),
            None,
            None,
            None,
        )
        .await
        .unwrap();
    assert_eq!(
        f.stages(),
        [
            "SCENE_READ",
            "SCENE_MAP",
            "SCENE_DRAFT",
            "SCENE_REVIEW",
            "SCENE_EDIT",
            "SCENE_REVIEW",
            "SCENE_ALIGN"
        ]
    );
    assert_eq!(published.lock().unwrap().len(), 1);
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].narration_text, SCRIPT);
    assert!(rows[1].narration_text.is_empty());
    let head = rows[0].segment.as_ref().unwrap();
    let continuation = rows[1].segment.as_ref().unwrap();
    assert_eq!(head.id, continuation.id);
    assert_eq!(head.frame_indices, [0, 1]);
    assert_eq!(continuation.position, 1);
    assert_eq!(continuation.text, SCRIPT);
    assert!(!rows[1].is_empty_or_failed());
    let requests = f.requests.lock().unwrap();
    for body in requests.iter().filter(|v| {
        v["messages"][0]["content"]
            .as_str()
            .unwrap()
            .contains("SCENE_REVIEW")
    }) {
        let images = body["messages"][1]["content"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|p| p["type"] == "image_url")
            .count();
        assert_eq!(
            images, 2,
            "Each independent review must receive both original source images"
        );
    }
    let draft = requests
        .iter()
        .find(|v| {
            v["messages"][0]["content"]
                .as_str()
                .unwrap()
                .contains("SCENE_DRAFT")
        })
        .unwrap();
    assert!(draft.to_string().contains("Đoạn cuối đã duyệt trước đó."));
}

#[tokio::test]
async fn rejected_final_review_never_publishes_or_aligns_the_scene() {
    let f = Fixture::new(true, false).await;
    let callbacks = AtomicUsize::new(0);
    let done = |_: &[FrameResult], _: bool| {
        callbacks.fetch_add(1, Ordering::SeqCst);
        Ok(())
    };
    let error = f
        .engine
        .run(
            &f.frames,
            "test",
            1,
            &StoryPromptContext::default(),
            vec![],
            None,
            Some(&done),
            None,
            None,
            None,
        )
        .await
        .unwrap_err();
    let stopped = error.downcast_ref::<NarrationRunStopped>().unwrap();
    assert!(stopped.partial_results.is_empty());
    assert_eq!(stopped.frame_index, 0);
    assert_eq!(callbacks.load(Ordering::SeqCst), 0);
    assert!(!f.stages().iter().any(|s| s == "SCENE_ALIGN"));
    assert_eq!(
        f.stages()
            .iter()
            .filter(|s| s.as_str() == "SCENE_REVIEW")
            .count(),
        3
    );
}

#[tokio::test]
async fn cancellation_interrupts_pending_provider_without_publishing() {
    let f = Fixture::new(false, true).await;
    let cancelled = || f.cancel.load(Ordering::SeqCst);
    let callbacks = AtomicUsize::new(0);
    let done = |_: &[FrameResult], _: bool| {
        callbacks.fetch_add(1, Ordering::SeqCst);
        Ok(())
    };
    let result = tokio::time::timeout(
        Duration::from_secs(3),
        f.engine.run(
            &f.frames,
            "test",
            1,
            &StoryPromptContext::default(),
            vec![],
            Some(&cancelled),
            Some(&done),
            None,
            None,
            None,
        ),
    )
    .await
    .expect("Cancellation should drop the pending 30-second request")
    .unwrap();
    assert!(result.is_empty());
    assert_eq!(callbacks.load(Ordering::SeqCst), 0);
    assert_eq!(f.stages(), ["SCENE_READ"]);
}
