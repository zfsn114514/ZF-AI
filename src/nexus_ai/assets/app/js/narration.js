/* 旁白识别：把「场景/动作描写」从回复里拆出来。
 *
 * 规则与 Python 端 `ui/viewmodels/reply_segments.py` 保持一致：
 * 只有整块被 （）/()/** 包裹、并且站在行首或行尾的，才算旁白；
 * 句子中间夹的括号（`她抬头（笑了笑）看着你`）属于语气补充，不拆。
 */

const BLOCK = /[（(][^（）()\n]{1,300}[）)]|\*[^*\n]{1,300}\*/g;
const FULL = /^([（(][^（）()\n]{1,300}[）)]|\*[^*\n]{1,300}\*)$/;

export function isNarration(text) {
  const body = String(text || "").trim();
  if (body.length < 2) return false;
  return FULL.test(body);
}

export function splitNarration(text) {
  const source = String(text || "");
  if (!source.trim()) return [];
  const out = [];
  let cursor = 0;
  const re = new RegExp(BLOCK.source, "g");
  let match;
  while ((match = re.exec(source)) !== null) {
    const start = match.index;
    const end = start + match[0].length;
    const lineStart = source.lastIndexOf("\n", start - 1) + 1;
    let lineEnd = source.indexOf("\n", end);
    if (lineEnd === -1) lineEnd = source.length;
    const before = source.slice(lineStart, start).trim();
    const after = source.slice(end, lineEnd).trim();
    if (before && after) continue; // 句中括号：属于语气补充
    const chunk = source.slice(cursor, start);
    if (chunk.trim()) out.push({ kind: "speech", text: chunk.trim() });
    out.push({ kind: "narration", text: match[0].trim() });
    cursor = end;
  }
  const rest = source.slice(cursor);
  if (rest.trim()) out.push({ kind: "speech", text: rest.trim() });
  return out.length ? out : [{ kind: "speech", text: source.trim() }];
}
