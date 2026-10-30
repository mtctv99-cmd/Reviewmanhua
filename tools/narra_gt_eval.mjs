// tools/narra_gt_eval.mjs — so khớp speaker Analyst với ground truth gán tay.
// Usage: node tools/narra_gt_eval.mjs <ground_truth.json> <bench_report.json>
import { readFileSync } from "node:fs";

const [gtPath, reportPath] = process.argv.slice(2);
if (!gtPath || !reportPath) {
  console.error("usage: node tools/narra_gt_eval.mjs <ground_truth.json> <bench_report.json>");
  process.exit(1);
}

const gt = JSON.parse(readFileSync(gtPath, "utf8"));
const report = JSON.parse(readFileSync(reportPath, "utf8"));
const MUST = new Set(["dialogue", "inner_thought"]);
const isPurePunctuation = (s) => !/[0-9A-Za-zÀ-ỹ]/.test(s);
const norm = (s) =>
  s.toLowerCase().normalize("NFC").replace(/\s+/g, " ").trim();
const normName = (s) =>
  norm(s)
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/đ/g, "d")
    .replace(/\s+/g, "");
const KNOWN = ["Mạc Huy Anh", "Thanh Huyền"].map((n) => ({ name: n, key: normName(n) }));

const rows = [];
let correct = 0;
let wrong = 0;
let gtUnknown = 0;
let predUnknown = 0;
let narrationNamed = 0;
let narrationWrongName = 0;

for (const result of report.results ?? []) {
  const expected = gt.frames?.[String(result.frame_index)];
  if (!expected) continue;
  const items = (result.ocr_typed ?? [])
    .filter((o) => MUST.has(o.type ?? o.kind))
    .filter((o) => !isPurePunctuation((o.translated_vi ?? o.text ?? "").trim()));
  if (items.length !== expected.length) {
    rows.push({ frame: result.frame_index, note: `số mục lệch: GT ${expected.length}, OCR ${items.length}` });
  }
  for (let i = 0; i < Math.min(items.length, expected.length); i += 1) {
    const want = expected[i];
    const got = (items[i].speaker_id ?? "").trim();
    const gotKey = normName(got || "unknown_speaker");
    if (want === "UNKNOWN") {
      gtUnknown += 1;
      if (gotKey === "unknown_speaker" || gotKey === "") correct += 1;
      else wrong += 1;
      continue;
    }
    const wantKey = normName(want);
    if (gotKey === "unknown_speaker" || gotKey === "") predUnknown += 1;
    if (gotKey === wantKey) correct += 1;
    else {
      wrong += 1;
      rows.push({
        frame: result.frame_index,
        item: i + 1,
        expected: want,
        analyst: got || "unknown_speaker",
        quote: ((items[i].translated_vi ?? items[i].text) ?? "").slice(0, 60),
      });
    }

    const text = norm(result.narration_text ?? "");
    const named = normName(result.narration_text ?? "").includes(wantKey);
    if (named) narrationNamed += 1;
    const other = KNOWN.find((k) => k.key !== wantKey);
    if (other && text.includes(other.key) && !named) narrationWrongName += 1;
  }
}

const total = correct + wrong;
console.log(
  JSON.stringify(
    {
      report: reportPath,
      ground_truth: gtPath,
      frames: Object.keys(gt.frames ?? {}).length,
      items: total,
      analystCorrect: correct,
      analystWrong: wrong,
      analystAccuracy: total ? Number((correct / total).toFixed(3)) : null,
      gtUnknownItems: gtUnknown,
      predictedUnknownOnKnown: predUnknown,
      narrationMentionsExpectedName: narrationNamed,
      narrationMentionsOnlyWrongName: narrationWrongName,
      mismatches: rows.slice(0, 20),
    },
    null,
    1,
  ),
);
