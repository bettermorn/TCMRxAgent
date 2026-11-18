// 极简且安全的 Markdown 子集渲染（不使用 dangerouslySetInnerHTML）：
// 标题 ##/###、**粗体**、*斜体*、`代码`、- 列表、1. 有序列表、> 引用、段落。
import React from "react";

function inline(text, keyPrefix) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`)/g;
  let last = 0;
  let m;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    const k = `${keyPrefix}-${i++}`;
    if (tok.startsWith("**")) out.push(<strong key={k}>{tok.slice(2, -2)}</strong>);
    else if (tok.startsWith("`")) out.push(<code key={k}>{tok.slice(1, -1)}</code>);
    else out.push(<em key={k}>{tok.slice(1, -1)}</em>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function parseBlocks(md) {
  const lines = String(md || "").replace(/\r/g, "").split("\n");
  const blocks = [];
  let para = [];
  const flush = () => { if (para.length) { blocks.push({ t: "p", text: para.join(" ") }); para = []; } };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) { flush(); continue; }
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { flush(); blocks.push({ t: "h", level: m[1].length, text: m[2] }); continue; }
    if ((m = line.match(/^>\s?(.*)$/))) {
      flush();
      const prev = blocks[blocks.length - 1];
      if (prev && prev.t === "q") prev.text += " " + m[1]; else blocks.push({ t: "q", text: m[1] });
      continue;
    }
    if ((m = line.match(/^\s*[-*]\s+(.*)$/))) {
      flush();
      const prev = blocks[blocks.length - 1];
      if (prev && prev.t === "ul") prev.items.push(m[1]); else blocks.push({ t: "ul", items: [m[1]] });
      continue;
    }
    if ((m = line.match(/^\s*(\d+)[.、]\s+(.*)$/))) {
      flush();
      const prev = blocks[blocks.length - 1];
      if (prev && prev.t === "ol") prev.items.push(m[2]); else blocks.push({ t: "ol", items: [m[2]] });
      continue;
    }
    // 列表项的续行（缩进的 “  - 子项”）并入上一个 ul
    if (/^\s{2,}/.test(line) && blocks[blocks.length - 1]?.t === "ul") {
      const prev = blocks[blocks.length - 1];
      prev.items[prev.items.length - 1] += "　" + line.trim().replace(/^[-*]\s+/, "· ");
      continue;
    }
    para.push(line.trim());
  }
  flush();
  return blocks;
}

export default function Markdown({ text }) {
  const blocks = parseBlocks(text);
  return (
    <div className="md">
      {blocks.map((b, i) => {
        if (b.t === "h") {
          const Tag = `h${Math.min(b.level + 1, 5)}`;
          return <Tag key={i}>{inline(b.text, i)}</Tag>;
        }
        if (b.t === "q") return <blockquote key={i}>{inline(b.text, i)}</blockquote>;
        if (b.t === "ul") return <ul key={i}>{b.items.map((it, j) => <li key={j}>{inline(it, `${i}-${j}`)}</li>)}</ul>;
        if (b.t === "ol") return <ol key={i}>{b.items.map((it, j) => <li key={j}>{inline(it, `${i}-${j}`)}</li>)}</ol>;
        return <p key={i}>{inline(b.text, i)}</p>;
      })}
    </div>
  );
}
