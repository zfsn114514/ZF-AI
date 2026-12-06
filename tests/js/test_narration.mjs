/* 旁白拆分的前端断言（与 Python 端 reply_segments 的规则对齐）。
 * 跑法：node tests/js/test_narration.mjs
 */
import { splitNarration, isNarration } from "../../src/nexus_ai/assets/app/js/narration.js";

const splitCases = [
  ["（她趴在桌边，手指绕着发梢转了一圈，抬眼看向你）", [["narration", "（她趴在桌边，手指绕着发梢转了一圈，抬眼看向你）"]]],
  ["（笑了笑）好啊，那就这样定了。", [["narration", "（笑了笑）"], ["speech", "好啊，那就这样定了。"]]],
  ["她抬起头（笑了笑）看着你，什么也没说。", [["speech", "她抬起头（笑了笑）看着你，什么也没说。"]]],
  ["*揉了揉眼睛* 几点了？", [["narration", "*揉了揉眼睛*"], ["speech", "几点了？"]]],
  ["你先坐。\n（转身去倒水）\n水有点烫。", [["speech", "你先坐。"], ["narration", "（转身去倒水）"], ["speech", "水有点烫。"]]],
  ["今天天气不错", [["speech", "今天天气不错"]]],
  ["", []],
];

const flagCases = [
  ["（她抬起头）", true],
  ["(叹气)", true],
  ["*揉了揉眼睛*", true],
  ["我（小声）说", false],
  ["（笑了笑）好啊", false],
  ["", false],
];

let failed = 0;
const fail = (...args) => { failed += 1; console.log("FAIL", ...args); };

for (const [text, want] of splitCases) {
  const got = splitNarration(text).map((part) => [part.kind, part.text]);
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    fail(JSON.stringify(text), "\n  got ", JSON.stringify(got), "\n  want", JSON.stringify(want));
  }
}
for (const [text, want] of flagCases) {
  if (isNarration(text) !== want) fail("isNarration", JSON.stringify(text), "want", want);
}

const total = splitCases.length + flagCases.length;
console.log(failed ? `${failed} / ${total} failed` : `all ${total} passed`);
process.exit(failed ? 1 : 0);
