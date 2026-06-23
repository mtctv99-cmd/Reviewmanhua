{
  "name": "test_run",
  "data": [
    [
      null,
      null,
      "Thử nghiệm Vbee TTS lần nữa để kiểm tra tính ổn định.",
      "",
      null
    ]
  ],
  "settings": {
    "tts": {
      "chrome_profile": "",
      "max_chars": 500
    },
    "video": {
      "resolution": "1920x1080",
      "fps": 30
    },
    "story": {
      "story_id": "",
      "story_name": "",
      "locked": false,
      "migration_version": 1
    },
    "pipeline": {
      "pipeline_version": "story_agent_unified",
      "agent_mode": "story_agent_unified",
      "caption_strategy": "story_agent_unified",
      "max_retries": 3,
      "session_window_size": 10,
      "token_budget": 2500,
      "entity_registry": {},
      "terminology_glossary": {},
      "generator": {
        "profile_version": 2,
        "agent_role": "story_review_narrator",
        "narrative_mode": "dramatic_grounded",
        "intensity": "medium",
        "genre": "drama",
        "style": "youtube_recap_unified",
        "quality_gate": {
          "enabled": false,
          "rewrite_threshold": 0.42,
          "judge_pass_threshold": 0.85,
          "judge_rewrite_threshold": 0.72,
          "max_rewrite_attempts": 1
        },
        "anti_repeat": {
          "enabled": false
        },
        "story_bible": {
          "narrator_voice": "reviewer",
          "xung_ho_policy": {
            "protagonist_male": [
              "main",
              "cau ta",
              "han"
            ],
            "protagonist_female": [
              "co ay",
              "co",
              "nu chinh"
            ],
            "antagonist": [
              "han ta",
              "ke phan dien"
            ]
          },
          "forbidden_phrases": [
            "khong the tin noi",
            "qua la ba dao",
            "cuoc doi that vo thuong"
          ]
        }
      },
      "ai": {
        "provider": "",
        "preset": "agent",
        "auto_fallback": true,
        "fallback_model": "",
        "models": {
          "main_model": "",
          "embedding": "",
          "crop_model": ""
        }
      },
      "chapter_script_max_lines": 200,
      "agent_runtime_state": {
        "working_state": {},
        "chapter_script": "",
        "chapter_script_lines": [],
        "updated_at": null
      },
      "last_checkpoint_at": null,
      "frames": {
        "0": {
          "sync": {
            "text_hash": "78c72ecb68b56f2c",
            "audio_hash": "",
            "audio_path": "",
            "audio_stale": false,
            "audio_missing": true,
            "image_hash": "",
            "image_stale": false,
            "video_stale": false,
            "segment_path": "",
            "segment_valid": false,
            "render_hash": "",
            "has_text": true,
            "has_audio": false,
            "has_media": false,
            "ready_to_render": false
          }
        }
      },
      "benchmark_annotations": {}
    }
  },
  "project_uid": "a3d28ca5f3ddca7faff5fb4e4f2e9269",
  "created": 1782202198.0712392
}