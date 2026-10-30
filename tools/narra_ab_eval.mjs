
// tools/narra_ab_eval.mjs — deterministic Narration A/B metrics (no AI calls).
// Usage: node tools/narra_ab_eval.mjs <bench_report.json> [...more]
import { readFileSync } from "node:fs";

const CJK = /[\u3040-\u9fff\uf900-\ufaff\u0400-\u04ff]/;
const stripCite = (s) => s.replace(/\[cite:\s*\d+\]/gi, "");
const canonicalQuote = (s) => stripCite(s).replace(/"/g, "'").split(/\s+/).filter(Boolean).join(" ");
const preferred = (o) => {
  const vi = (o.translated_vi ?? "").trim();
  const raw = (o.text ?? "").trim();
  if (vi && !CJK.test(vi)) return vi;
  return raw;
};
const MUST = new Set(["dialogue", "inner_thought"]);
const isPurePunctuation = (s) => !/[0-9A-Za-zÀ-ỹ]/.test(s);
const mustLines = (ev) => (ev.ocr_typed ?? [])
  .filter((o) => MUST.has(o.type ?? o.kind))
  .map((o) => ({ quote: canonicalQuote(preferred(o)), speaker: (o.speaker_id ?? "").trim(), kind: o.type ?? o.kind }))
  .filter((l) => l.quote.length > 0 && !isPurePunctuation(l.quote));
const QUOTE_RE = /["“]([^"”]*)["”]/g;
const quotes = (text) => { const out = []; let m; QUOTE_RE.lastIndex = 0; while ((m = QUOTE_RE.exec(text))) out.push(m[1]); return out; };
const isOpaqueSpeaker = (s) => !s || /^(char_|entity_|unknown_speaker$|system$|narrator$|\?$)/.test(s) || /_[0-9a-f]{8,}$/.test(s);
const normName = (s) => s.toLowerCase().normalize("NFC").trim();

// Vai trò/chức danh dùng chung: xuất hiện quanh quote không chứng minh người nói.
const ROLE_WORDS = new Set(["chưởng môn","gia chủ","môn chủ","tông chủ","đường chủ","thành chủ","trưởng lão","đệ tử","lão giả","nam tử","nữ tử","cung chủ","quận chủ","tộc trưởng","sư phụ","sư tôn","đại nhân","bệ hạ","hoàng đế","thánh tử","thiếu chủ"]);
const tailAliases = (vocab) => {
  const out = [];
  for (const n of vocab) {
    const words = n.split(/\s+/);
    if (words.length >= 2) {
      const tail2 = words.slice(-2).join(" ");
      const tail1 = words[words.length - 1];
      if (!ROLE_WORDS.has(tail2)) out.push({ alias: tail2, full: n });
      if (tail1.length >= 4 && !ROLE_WORDS.has(tail1) && words.length === 2) out.push({ alias: tail1, full: n });
    }
  }
  return out;
};

function evaluate(report, castVocabHint = []) {
  const results = report.results ?? [];
  const cast = new Set(castVocabHint.map(normName));
  for (const r of results) {
    for (const c of r.characters ?? []) if (c?.name) cast.add(normName(c.name));
    for (const v of r.characters_visible ?? []) if (typeof v === "string" && v.length > 1 && !/\s{3,}/.test(v)) cast.add(normName(v));
  }
  const vocab = [...cast].filter((n) => n.length > 1 && !isOpaqueSpeaker(n)).sort((a, b) => b.length - a.length);

  const m = {
    frames: results.length,
    framesWithDialogue: 0,
    dialogueItems: 0,
    unknownSpeaker: 0,
    opaqueSpeaker: 0,
    fidelityOk: 0,
    fidelityBroken: [],
    tagConflicts: [],
    guessedAttributions: [],
    vocativeSelf: [],
    tailConflicts: [],
    quoteMissing: 0,
    duplicateSentences: 0,
    totalChars: 0,
    perDecileUnknown: [],
  };

  const sentenceSeen = new Map();
  for (const r of results) {
    const text = r.narration_text ?? "";
    m.totalChars += text.length;
    const must = mustLines(r);
    const dlg = must.filter((l) => l.kind !== "system");
    m.dialogueItems += dlg.length;
    if (dlg.length) m.framesWithDialogue++;
    for (const l of dlg) {
      if (isOpaqueSpeaker(l.speaker)) { m.unknownSpeaker += l.speaker === "unknown_speaker" || !l.speaker ? 1 : 0; m.opaqueSpeaker += (l.speaker.startsWith("char_") || l.speaker.startsWith("entity_")) ? 1 : 0; }
    }
    // fidelity: required quotes must appear in order with multiplicity
    const q = quotes(text);
    const quotas = new Map();
    for (const l of must) quotas.set(l.quote, (quotas.get(l.quote) ?? 0) + 1);
    const observed = [];
    for (const x of q) { const c = quotas.get(x) ?? 0; if (c > 0) { quotas.set(x, c - 1); observed.push(x); } }
    const okSeq = JSON.stringify(observed) === JSON.stringify(must.map((l) => l.quote));
    if (okSeq) m.fidelityOk++; else m.fidelityBroken.push({ frame: r.frame_index, expected: must.map((l) => l.quote.slice(0, 30)), got: observed.map((x) => x.slice(0, 30)) });
    const missing = must.length - observed.length; if (missing > 0) m.quoteMissing += missing;

    // attribution consistency: nearest cast name before a quote must equal the resolved speaker
    for (const l of dlg) {
      if (!l.quote) continue;
      const idx = text.indexOf(l.quote);
      if (idx < 0) continue;
      const before = text.slice(Math.max(0, idx - 70), idx).toLowerCase();
      let tag = null;
      for (const n of vocab) { const p = before.lastIndexOf(n); if (p >= 0) { if (!tag || p > tag.pos) tag = { name: n, pos: p }; } }
      const speaker = normName(l.speaker);
      const speakerKnown = !isOpaqueSpeaker(l.speaker);
      if (tag && speakerKnown && tag.name !== speaker) {
        m.tagConflicts.push({ frame: r.frame_index, speaker, tag: tag.name, text: text.slice(0, 150) });
      }
      if (speakerKnown) {
        const tails = tailAliases(vocab);
        let tailless = null;
        for (const t of tails) {
          if (normName(t.full) === speaker) continue;
          const pos = before.lastIndexOf(t.alias);
          if (pos >= 0 && (!tailless || pos > tailless.pos)) tailless = { alias: t.alias, full: t.full, pos };
        }
        if (tailless) m.tailConflicts.push({ frame: r.frame_index, speaker, alias: tailless.alias, full: tailless.full, text: text.slice(0, 150) });
      }
      if (tag && !speakerKnown) {
        m.guessedAttributions.push({ frame: r.frame_index, tag: tag.name, text: text.slice(0, 150) });
      }
      if (speakerKnown) {
        const head = l.quote.toLowerCase().slice(0, 60);
        const voc = vocab.find((n) => head.startsWith(n + " ") || head.startsWith(n + ",") || head.startsWith(n + "!"));
        if (voc && voc === speaker) m.vocativeSelf.push({ frame: r.frame_index, speaker, quote: l.quote.slice(0, 60) });
      }
    }
    for (const s of text.split(/(?<=[.!?…])\s+/).map((x) => x.trim().toLowerCase()).filter((x) => x.split(/\s+/).length >= 6)) {
      sentenceSeen.set(s, (sentenceSeen.get(s) ?? 0) + 1);
    }
  }
  m.duplicateSentences = [...sentenceSeen.values()].filter((c) => c > 1).length;
  m.unknownRate = m.dialogueItems ? m.unknownSpeaker / m.dialogueItems : 0;
  const n = results.length || 1;
  for (let d = 0; d < 10; d++) {
    const slice = results.filter((_, i) => Math.min(9, Math.floor((i / n) * 10)) === d);
    const items = slice.flatMap((r) => mustLines(r).filter((l) => l.kind !== "system"));
    const unk = items.filter((l) => isOpaqueSpeaker(l.speaker)).length;
    m.perDecileUnknown.push({ d, items: items.length, unk, rate: items.length ? +(unk / items.length).toFixed(2) : 0 });
  }
  return m;
}

const files = process.argv.slice(2);
if (!files.length) { console.error("usage: node tools/narra_ab_eval.mjs <bench.json> ..."); process.exit(1); }
const out = {};
for (const f of files) {
  const report = JSON.parse(readFileSync(f, "utf8"));
  const m = evaluate(report);
  out[f] = {
    benchmark: report.benchmark,
    elapsed_sec: report.elapsed_sec,
    completed: report.completed_frames,
    error: report.error,
    metrics: { ...m, fidelityBroken: m.fidelityBroken.length, tagConflicts: m.tagConflicts.slice(0, 40), guessedAttributions: m.guessedAttributions.slice(0, 40), vocativeSelf: m.vocativeSelf.slice(0, 20), tailConflicts: m.tailConflicts.slice(0, 30), fidelityBrokenSamples: m.fidelityBroken.slice(0, 8) },
    counts: {
      frames: m.frames, dialogueItems: m.dialogueItems, unknownSpeaker: m.unknownSpeaker, opaqueSpeaker: m.opaqueSpeaker,
      unknownRate: +(m.unknownRate * 100).toFixed(1), fidelityOk: m.fidelityOk, quoteMissing: m.quoteMissing,
      tagConflicts: m.tagConflicts.length, guessedAttributions: m.guessedAttributions.length, vocativeSelf: m.vocativeSelf.length, tailConflicts: m.tailConflicts.length,
      duplicateSentences: m.duplicateSentences, avgChars: +(m.totalChars / Math.max(1, m.frames)).toFixed(1),
    },
    perDecileUnknown: m.perDecileUnknown,
  };
}
console.log(JSON.stringify(out, null, 1));
