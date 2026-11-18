// 前端纯逻辑单测（node:test，不需要浏览器）。
import assert from "node:assert/strict";
import { describe, it } from "node:test";

// api.js 引用了 localStorage/crypto 仅在运行时调用；这里只导入纯函数。
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
const { parseSSE } = await import("../src/api.js");
const { parseBlocks } = await import("../src/Markdown.jsx").catch(async () => ({ parseBlocks: null }));
const { layout } = await import("../src/components/GraphView.jsx").catch(async () => ({ layout: null }));
const { toPayload } = await import("../src/components/PatientForm.jsx").catch(async () => ({ toPayload: null }));

describe("parseSSE", () => {
  it("解析多个完整事件并保留残余", () => {
    const { events, rest } = parseSSE('event: trace\ndata: {"a":1}\n\nevent: delta\ndata: {"text":"你好"}\n\nevent: fin');
    assert.equal(events.length, 2);
    assert.deepEqual(events[1], { event: "delta", data: { text: "你好" } });
    assert.equal(rest, "event: fin");
  });
  it("忽略损坏的 JSON 事件", () => {
    const { events } = parseSSE("event: x\ndata: {bad\n\nevent: y\ndata: {\"ok\":true}\n\n");
    assert.equal(events.length, 1);
    assert.equal(events[0].event, "y");
  });
  it("无 event 行默认为 message", () => {
    assert.equal(parseSSE('data: {"k":1}\n\n').events[0].event, "message");
  });
});

// 以下依赖 JSX，需要 Vite 转译；在纯 node 下跳过（由 `npm run build` 保证可编译）。
describe("jsx 模块（需转译，纯 node 下跳过）", { skip: !parseBlocks }, () => {
  it("Markdown 块解析", () => {
    const b = parseBlocks("## 标题\n\n- a\n- b\n\n1. x\n2. y\n\n> 引用\n\n普通 **粗**");
    assert.deepEqual(b.map((x) => x.t), ["h", "ul", "ol", "q", "p"]);
  });
  it("图谱布局给每个节点分配坐标", () => {
    const l = layout({ nodes: [{ id: 1, type: "Formula", label: "桂枝汤", focus: true }, { id: 2, type: "Herb", label: "桂枝" }], edges: [{ source: 1, target: 2, rel: "COMPOSED_OF" }] });
    assert.ok(l.nodes.every((n) => Number.isFinite(n.x) && Number.isFinite(n.y)));
    assert.equal(l.edges.length, 1);
  });
  it("患者载荷过滤空值", () => {
    assert.equal(toPayload({ age: "", sex: "未知", pregnant: false, conditions: [], notes: "" }), undefined);
    assert.deepEqual(toPayload({ age: "30", sex: "女", pregnant: true, conditions: ["高血压"], notes: "" }), { age: 30, sex: "女", pregnant: true, conditions: ["高血压"] });
  });
});
