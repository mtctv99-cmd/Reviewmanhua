import io, sys

p = r"C:\Users\MaiThanhChu\Desktop\MK_Studio_v2\src-tauri\src\bin\sheet_bench.rs"
src = io.open(p, encoding="utf-8").read()

old = """    let project: serde_json::Value = serde_json::from_slice(&std::fs::read(&project_path)?)?;
    let mut images: HashMap<usize, String> = HashMap::new();
    let mut seeds: Vec<(usize, String)> = Vec::new();
    let mut order = 0usize;
    for ch in project["chapters"].as_array().unwrap_or(&vec![]) {
        for s in ch["scenes"].as_array().unwrap_or(&vec![]) {
            if let Some(p) = s["image_path"].as_str() {
                images.insert(order, p.to_string());
            }
            let nt = s["narration_text"].as_str().unwrap_or("");
            if !nt.trim().is_empty() {
                seeds.push((order, nt.to_string()));
            }
            order += 1;
        }
    }"""

new = """    let project: serde_json::Value = serde_json::from_slice(&std::fs::read(&project_path)?)?;
    let norm = |x: &str| -> String {
        x.chars().filter(|c| !c.is_whitespace()).collect::<String>().to_lowercase()
    };
    let mut quote_to_image: HashMap<String, String> = HashMap::new();
    let mut seeds: Vec<(usize, String)> = Vec::new();
    let mut order = 0usize;
    for ch in project["chapters"].as_array().unwrap_or(&vec![]) {
        for s in ch["scenes"].as_array().unwrap_or(&vec![]) {
            if let Some(p) = s["image_path"].as_str() {
                let ev = s.get("pipeline_state").and_then(|ps| ps.get("narration")).and_then(|n| n.get("evidence"));
                if let Some(ls) = ev.and_then(|e| e.get("ocr_typed")).and_then(|o| o.as_array()) {
                    for o in ls {
                        let t = o.get("translated_vi")
                            .and_then(|v| v.as_str())
                            .or_else(|| o.get("text").and_then(|v| v.as_str()))
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        if t.chars().count() >= 10 {
                            quote_to_image.entry(norm(&t)).or_insert_with(|| p.to_string());
                        }
                    }
                }
            }
            let nt = s["narration_text"].as_str().unwrap_or("");
            if !nt.trim().is_empty() {
                seeds.push((order, nt.to_string()));
            }
            order += 1;
        }
    }
    let mut images: HashMap<usize, String> = HashMap::new();
    let mut unmatched = 0usize;
    for r in &report.results {
        let mut done = false;
        for o in &r.ocr_typed {
            let t = if o.translated_vi.is_empty() { o.text.trim() } else { o.translated_vi.trim() };
            if t.chars().count() >= 10 {
                if let Some(p) = quote_to_image.get(&norm(t)) {
                    images.insert(r.frame_index, p.clone());
                    done = true;
                    break;
                }
            }
        }
        if !done {
            unmatched += 1;
        }
    }
    println!("images matched {}/{}, unmatched {}", images.len(), report.results.len(), unmatched);"""

if old not in src:
    print("OLD BLOCK NOT FOUND")
    sys.exit(1)
src = src.replace(old, new, 1)
io.open(p, "w", encoding="utf-8").write(src)
print("patched")
