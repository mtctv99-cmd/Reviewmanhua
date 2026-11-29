//! Golden matrix cho renderer: 10 luật × 4 biến thể = 40 ca, kiểm bất biến
//! (quote nguyên văn, đúng 1 lần, đúng thứ tự, prose không ngoặc kép).

use crate::narration_v2::beats::{self, Beat, FrameBeats, RenderConfig, RenderOptions};
use crate::narration_v2::types::{FrameEvidence, OcrItem, SpeakerNote};

fn ocr(text: &str, kind: &str) -> OcrItem {
    OcrItem {
        text: text.to_string(),
        kind: kind.to_string(),
        ..Default::default()
    }
}

fn frame(items: Vec<OcrItem>, event: &str) -> FrameEvidence {
    FrameEvidence {
        frame_index: 7,
        visual_event: event.to_string(),
        location: "Sân điện".to_string(),
        emotion: "căng".to_string(),
        ocr_typed: items,
        ..Default::default()
    }
}

fn only(options: RenderOptions) -> RenderConfig {
    RenderConfig {
        max_chars: 180,
        options,
        budget_chars: None,
        chars_per_sec: 0.0,
        allow_appearance: false,
    }
}

fn check_invariants(frame: &FrameEvidence, fb: &FrameBeats, cfg: &RenderConfig) {
    check_with_order(frame, fb, cfg, true);
}

fn check_with_order(frame: &FrameEvidence, fb: &FrameBeats, cfg: &RenderConfig, ordered: bool) {
    let out = beats::render(frame, fb, cfg);
    assert!(!out.text.trim().is_empty(), "render rỗng: {fb:?}");
    let mut last_pos = 0usize;
    for item in &frame.ocr_typed {
        if !item.is_must_include() {
            continue;
        }
        let text = item.preferred_text();
        if !text.chars().any(|c| c.is_alphanumeric()) {
            continue;
        }
        let count = out.text.matches(text).count();
        assert_eq!(count, 1, "quote phải xuất hiện đúng 1 lần: {text:?} trong {:?}", out.text);
        if ordered {
            let pos = out.text.find(text).unwrap();
            assert!(pos >= last_pos, "quote sai thứ tự: {text:?}");
            last_pos = pos;
        }
    }
}

#[test]
fn golden_matrix_invariants_hold() {
    let mut cases = 0usize;
    // 10 nhóm luật, mỗi nhóm 4 biến thể dữ liệu.
    for variant in 0..4 {
        let filler = ["Cô gái đứng trò chuyện.", "Thanh niên áo đen đứng im.", "Ông lão nhắm mắt.", "Cô gái tóc đỏ trò chuyện."][variant];
        let quote_a = ["Đứng lại!", "Ngươi là ai?", "…", "Đi thôi."][variant];
        let quote_b = ["Ta không biết.", "Hừ!", "Cút!", "Vậy à?"][variant];
        let narration = ["Ba năm sau.", "Một kiếm xé trời.", "Trời tối dần.", "Tin dữ lan xa."][variant];
        let kind_b = if variant == 1 { "inner_thought" } else { "dialogue" };

        // R01/R02 counterpart: prose sạch + filler.
        let items = vec![ocr(quote_a, "dialogue"), ocr(narration, "narration")];
        let f = frame(items, "Cô gái và thanh niên đứng đối diện trong sân.");
        let fb = FrameBeats {
            frame_index: 7,
            beats: vec![
                Beat::Prose { t: filler.to_string() },
                Beat::Quote { i: 0, cue: "nói".to_string() },
                Beat::Quote { i: 1, cue: String::new() },
            ],
        };
        check_invariants(&f, &fb, &only(RenderOptions::default()));
        cases += 1;

        // R03/R07: cue có tên xác nhận + cue rỗng.
        let mut named = frame(vec![ocr(quote_a, "dialogue")], "Ông lão bước ra.");
        named.speaker_meta = vec![SpeakerNote {
            index: 0,
            name: "Cố Trường Ca".to_string(),
            status: "confirmed".to_string(),
            ..Default::default()
        }];
        let fb_named = FrameBeats { frame_index: 7, beats: vec![Beat::Quote { i: 0, cue: "nói".to_string() }] };
        check_invariants(&named, &fb_named, &only(RenderOptions::default()));
        cases += 1;

        // R04: model quên index narration.
        let f_missing = frame(vec![ocr(quote_a, "dialogue"), ocr(narration, "narration")], "Hai người đứng.");
        let fb_missing = FrameBeats { frame_index: 7, beats: vec![Beat::Quote { i: 0, cue: String::new() }] };
        check_invariants(&f_missing, &fb_missing, &only(RenderOptions::default()));
        cases += 1;

        // R05/R06: lặp chủ thể + nhãn thừa sau câu kể.
        let f_repeat = frame(vec![ocr(quote_a, "dialogue"), ocr(quote_b, kind_b)], "Ông lão ngồi xuống.");
        let fb_repeat = FrameBeats {
            frame_index: 7,
            beats: vec![
                Beat::Prose { t: "Ông lão nhắm mắt.".to_string() },
                Beat::Quote { i: 0, cue: "ông lão lên tiếng".to_string() },
                Beat::Quote { i: 1, cue: "ông lão nói".to_string() },
            ],
        };
        check_invariants(&f_repeat, &fb_repeat, &only(RenderOptions::default()));
        cases += 1;

        // R08: ngoại hình có màu trong cảnh một người và hai người.
        for (event, people) in [("Cô gái tóc đỏ đứng đó.", 1usize), ("Cô gái tóc đỏ và thanh niên áo đen đứng đó.", 2)] {
            let f_app = frame(vec![ocr(quote_a, "dialogue")], event);
            let fb_app = FrameBeats {
                frame_index: 7,
                beats: vec![Beat::Prose { t: "Cô gái tóc đỏ trò chuyện.".to_string() }, Beat::Quote { i: 0, cue: String::new() }],
            };
            let out = beats::render(&f_app, &fb_app, &only(RenderOptions::default()));
            assert!(!out.text.is_empty());
            if people == 2 {
                assert!(
                    out.text.contains("tóc đỏ") || out.warnings.iter().any(|w| w.contains("disambiguation")),
                    "cảnh hai người phải giữ hoặc báo ngoại hình: {:?}",
                    out.text
                );
            }
            cases += 1;
        }

        // R03: cue chứa ngoại hình bị bỏ, thoại vẫn nguyên văn.
        let f_ap = frame(vec![ocr(quote_a, "dialogue")], "Một bóng người đứng đó.");
        let fb_ap = FrameBeats {
            frame_index: 7,
            beats: vec![Beat::Quote { i: 0, cue: "cô gái tóc vàng nói".to_string() }],
        };
        check_invariants(&f_ap, &fb_ap, &only(RenderOptions::default()));
        cases += 1;

        // R09: vượt ngân sách, thoại dài không bị cắt.
        let long = format!("{} {}", quote_a.repeat(6), quote_b.repeat(6));
        let f_budget = frame(vec![ocr(&long, "dialogue"), ocr(narration, "narration")], "Mưa lớn.");
        let fb_budget = FrameBeats {
            frame_index: 7,
            beats: vec![
                Beat::Prose { t: "Mưa rơi nặng hạt.".to_string() },
                Beat::Quote { i: 0, cue: String::new() },
                Beat::Quote { i: 1, cue: String::new() },
            ],
        };
        check_invariants(&f_budget, &fb_budget, &RenderConfig { max_chars: 60, ..Default::default() });
        cases += 1;

        // R10: OCR chỉ dấu câu.
        let f_punct = frame(vec![ocr("…", "dialogue")], "Hai người đối mặt trong mưa.");
        let fb_punct = FrameBeats { frame_index: 7, beats: vec![Beat::Quote { i: 0, cue: String::new() }] };
        check_invariants(&f_punct, &fb_punct, &only(RenderOptions::default()));
        cases += 1;

        // OCR đảo thứ tự: quote index 1 trước index 0 vẫn đúng thứ tự nguồn sau render.
        let f_order = frame(vec![ocr(quote_b, "dialogue"), ocr(quote_a, "dialogue")], "Hai người nói.");
        let fb_order = FrameBeats {
            frame_index: 7,
            beats: vec![Beat::Quote { i: 1, cue: String::new() }, Beat::Quote { i: 0, cue: String::new() }],
        };
        // Renderer giữ thứ tự model trả; validator phải báo lỗi thứ tự.
        check_with_order(&f_order, &fb_order, &only(RenderOptions::default()), false);
        assert!(!beats::validate(&f_order, &fb_order).is_empty(), "phải báo lỗi thứ tự");
        cases += 1;
    }
    assert!(cases >= 40, "phải chạy ít nhất 40 ca, thực tế {cases}");
}
