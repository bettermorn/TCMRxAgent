"""回答合成：把『已校验的结构化结论』渲染为教学型回答。

模板输出是系统的事实底线（始终可用）；LLM 可在此基础上润色，但润色结果要通过输出护栏
（剂量剥离、方名/条号校验）否则回退模板。
"""
from __future__ import annotations

from typing import Any

from ..knowledge.kb import KnowledgeBase
from ..models import Evidence, FormulaCandidate, Match

LEVEL_CN = {"high": "较高", "medium": "中等", "low": "较低"}


def comp_line(c: FormulaCandidate | dict[str, Any], with_prep: bool = False) -> str:
    comp = c.composition if isinstance(c, FormulaCandidate) else c["composition"]
    parts = []
    for h in comp:
        s = h["herb"]
        if h.get("prep") and with_prep:
            s += "（" + "，".join(h["prep"]) + "）"
        if h.get("dose"):
            s += h["dose"]
        parts.append(s)
    return "、".join(parts)


def _hit_lines(c: FormulaCandidate) -> list[str]:
    lines = []
    for m in c.matched:
        if m.kind == "hit" and not m.feature.startswith("脉") and m.feature != "舌象":
            lines.append(f"- **{m.feature}**：{m.note}")
    pulses = [m for m in c.matched if m.kind == "hit" and m.feature.startswith("脉")]
    for m in pulses:
        lines.append(f"- **{m.feature}**：{m.note}")
    for m in c.matched:
        if m.feature == "舌象" and m.kind == "hit":
            lines.append(f"- **舌象**：{m.note}")
    for m in c.matched:
        if m.kind == "partial":
            lines.append(f"- *（相近）* {m.note}")
    return lines


def render_candidate(c: FormulaCandidate, kb: KnowledgeBase, idx: int, detail: bool = True) -> str:
    out = [f"### {idx}. {c.name}（{c.channel}）　匹配度：{LEVEL_CN[c.level]}（{int(c.confidence * 100)}%）"]
    if c.pattern:
        out.append(f"**方证**：{c.pattern}")
    hits = _hit_lines(c)
    if hits:
        out.append("**为什么考虑此方（症状—方证对应）**")
        out += hits[:8]
    if c.clauses:
        cl = c.clauses[0]
        out.append(f"**经典依据**：《伤寒论》第{cl['no']}条——「{cl['text'][:90]}{'…' if len(cl['text']) > 90 else ''}」")
    if c.mechanism or c.rule:
        out.append(f"**病机**：{c.mechanism}　**治法**：{c.rule}")
    if detail:
        out.append(f"**组成（原文剂量）**：{comp_line(c)}")
        if c.roles:
            out.append("**方义（君臣佐使）**：" + "；".join(f"{k}—{v}" for k, v in list(c.roles.items())[:6]))
    if c.conflicts:
        out.append("**不太吻合之处**：" + "；".join(c.conflicts[:3]))
    if c.missing:
        out.append("**还需确认**：" + "、".join(c.missing[:4]))
    if c.differentials:
        d = c.differentials[0]
        out.append(f"**易混鉴别**（{d.get('title', '')}）：{d.get('detail', '')}")
    if c.warnings:
        out.append("**注意**：" + "；".join(c.warnings[:4]))
    return "\n\n".join(out)


def render_recommend(cands: list[FormulaCandidate], kb: KnowledgeBase, extracted: dict[str, Any],
                     follow_ups: list[str], safety_notices: list[str], sparse: bool) -> str:
    sx = "、".join(extracted.get("present", {}).keys()) or "（无）"
    ab = "、".join("无" + k for k in extracted.get("absent", {}).keys())
    pulse = "".join(extracted.get("pulse", []))
    head = f"我从你的描述中识别到：**{sx}**" + (f"；明确否认：{ab}" if ab else "") + (f"；脉：{pulse}" if pulse else "") + "。"
    out = [head]
    if safety_notices:
        out += ["> " + n for n in safety_notices]
    if not cands:
        out.append("目前信息不足以与《伤寒论》中的方证建立可靠对应。请补充症状（寒热、汗、口渴、二便、饮食、睡眠、舌脉等）。")
        return "\n\n".join(out)
    if sparse:
        out.append("目前信息较少，下面的方证只是**初步方向**，不是结论；请按末尾的问题补充，我会重新辨析。")
    top = cands[0]
    out.append(f"综合方证对应，**首选考虑：{top.name}**。")
    for i, c in enumerate(cands[:3], 1):
        out.append(render_candidate(c, kb, i, detail=(i == 1)))
    if follow_ups:
        out.append("**为了进一步确认，请告诉我：**\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(follow_ups, 1)))
    return "\n\n".join(out)


def commentary_block(evidence: list[Evidence], formula: str, limit: int = 2) -> str:
    """历代医家论述：只引用 RAG 检索到的古籍片段（保证有出处），且片段需提到该方剂/关键词。"""
    items = []
    for e in evidence:
        if e.kind != "book":
            continue
        body = e.text.split("】", 1)[-1].strip().replace("\n", " ")
        if formula[:2] not in e.text and formula[:3] not in e.text:
            continue
        items.append(f"- 《{e.source}》「{e.title}」：{body[:150]}{'…' if len(body) > 150 else ''}")
        if len(items) >= limit:
            break
    return ("**历代医家论述（检索自古籍，供参考）**\n" + "\n".join(items)) if items else ""


def render_explain(c: FormulaCandidate, kb: KnowledgeBase, evidence: list[Evidence], derivations: list[dict[str, Any]],
                   children: list[dict[str, Any]], safety_notices: list[str]) -> str:
    out = [f"## {c.name}（{c.channel}）"]
    if safety_notices:
        out += ["> " + n for n in safety_notices]
    out.append(f"**方证**：{c.pattern or '（暂无结构化方证说明）'}")
    if c.mechanism:
        out.append(f"**病机**：{c.mechanism}")
    if c.rule:
        out.append(f"**治法**：{c.rule}")
    out.append(f"**组成（原文剂量，不换算）**：{comp_line(c, with_prep=True)}")
    if c.decoction:
        out.append(f"**煎服法（方后注）**：{c.decoction}")
    if c.roles:
        out.append("**方义（君臣佐使）**\n" + "\n".join(f"- **{k}**：{v}" for k, v in c.roles.items()))
    if c.clauses:
        out.append("**条文依据**\n" + "\n".join(f"- 第{x['no']}条：{x['text'][:110]}{'…' if len(x['text']) > 110 else ''}" for x in c.clauses[:4]))
    if c.tip:
        out.append(f"**用方要点**：{c.tip}")
    if derivations:
        out.append("**方族来历**\n" + "\n".join(
            f"- 由 **{d['base']}** 加减而来：{d['change']}。原因：{d['reason']}（症状：{d['symptoms']}）" for d in derivations[:3]))
    if children:
        out.append("**常见变方**\n" + "\n".join(f"- **{d['derived']}**：{d.get('change', '')}（{d.get('symptoms', '')}）" for d in children[:5]))
    if c.differentials:
        out.append("**易混方剂鉴别**\n" + "\n".join(f"- {d['title']}：{d['detail']}" for d in c.differentials[:3]))
    if c.warnings:
        out.append("**禁忌与注意**\n" + "\n".join(f"- {w}" for w in c.warnings))
    cm = commentary_block(evidence, c.name)
    if cm:
        out.append(cm)
    return "\n\n".join(out)


def render_compare(cands: list[FormulaCandidate], contrasts: list[dict[str, Any]], kb: KnowledgeBase, safety_notices: list[str]) -> str:
    names = "、".join(c.name for c in cands)
    out = [f"## 方剂比较：{names}"]
    if safety_notices:
        out += ["> " + n for n in safety_notices]
    herbsets = [{h["herb"] for h in c.composition} for c in cands]
    common = set.intersection(*herbsets) if herbsets else set()
    if common:
        out.append("**共同药味**：" + "、".join(sorted(common)))
    for c, hs in zip(cands, herbsets):
        uniq = sorted(hs - common)
        out.append(f"**{c.name}**（{c.channel}）：{c.pattern}。治法：{c.rule}。\n特有药味：{'、'.join(uniq) or '（无）'}。\n要点：{c.tip}")
    if contrasts:
        out.append("**鉴别要点**\n" + "\n".join(f"- {d['title']}（关键：{d['key']}）：{d['detail']}" for d in contrasts[:4]))
    else:
        out.append("**鉴别思路**：比较两方的病机（寒/热/虚/实）、关键症（有汗/无汗、口渴与否、二便）、脉舌的差异，并看条文中各自的『主之』条件。")
    return "\n\n".join(out)


def render_modify(c: FormulaCandidate, mods: list[dict[str, Any]], children: list[dict[str, Any]],
                  derivations: list[dict[str, Any]], safety_notices: list[str]) -> str:
    out = [f"## {c.name}的加减化裁（以《伤寒论》原文为据）"]
    if safety_notices:
        out += ["> " + n for n in safety_notices]
    if mods:
        out.append("**方后注中的随症加减**\n" + "\n".join(
            f"- 若**{m.get('condition')}**：{m.get('action')}。理由：{m.get('reason')}" for m in mods))
    if children:
        out.append("**经典变方（加减后另立方名）**\n" + "\n".join(
            f"- **{d['derived']}**：{d.get('change', '')}。原因：{d.get('reason', '')}（症状：{d.get('symptoms', '')}）" for d in children[:8]))
    if derivations:
        out.append("**本方由何加减而来**\n" + "\n".join(f"- 由 **{d['base']}**：{d['change']}（{d['reason']}）" for d in derivations[:3]))
    if not mods and not children and not derivations:
        out.append("知识库中暂未收录该方的加减法。一般思路是：保留核心药味，依据兼夹症（兼寒、热、饮、气滞等）增减。")
    out.append("> 加减须以辨证为准，且用量须由执业医师决定。")
    return "\n\n".join(out)


def render_herb(c: FormulaCandidate, kb: KnowledgeBase, safety_notices: list[str]) -> str:
    out = [f"## {c.name}的药物与方义"]
    if safety_notices:
        out += ["> " + n for n in safety_notices]
    for h in c.composition:
        info = kb.herbs.get(h["herb"], {})
        role = c.roles.get(h["herb"]) or next((v for k, v in c.roles.items() if k in h["herb"] or h["herb"] in k), "")
        dose = f"（{h['dose']}）" if h.get("dose") else ""
        prep = f"，炮制/用法：{'、'.join(h['prep'])}" if h.get("prep") else ""
        line = f"- **{h['herb']}**{dose}{prep}"
        if role:
            line += f"\n  - 方中作用：{role}"
        if info.get("eff"):
            line += f"\n  - 功效：{info['eff']}（{info.get('nature', '')}）"
        if info.get("note"):
            line += f"\n  - 注意：{info['note']}"
        if info.get("toxic"):
            line += f"\n  - ⚠ {info['toxic']}"
        out.append(line)
    return "\n\n".join(out)


def render_source(c: FormulaCandidate, evidence: list[Evidence], kb: KnowledgeBase) -> str:
    out = [f"## {c.name}的经典出处"]
    if c.clauses:
        for x in c.clauses[:6]:
            out.append(f"**第{x['no']}条**（{x.get('channel', '')}）\n> {x['text']}")
    else:
        out.append("未在知识库中找到该方的条文出处。")
    notes = [a for a in kb.annotations if a["formula"] == c.name]
    for a in notes:
        out.append(f"**林亿等校注（第{a['clause_no']}条）**：{a['text']}")
    dn = [d for d in kb.dose_notes if c.name in d["formula"]]
    for d in dn:
        out.append(f"**剂量/版本异文**：{d['a']}；{d['b']}（{d['note']}）")
    return "\n\n".join(out)


def render_safety(c: FormulaCandidate, notices: list[str], kb: KnowledgeBase) -> str:
    out = [f"## {c.name}的禁忌与注意"]
    if notices:
        out += ["> " + n for n in notices]
    if c.warnings:
        out.append("\n".join(f"- {w}" for w in c.warnings))
    else:
        out.append("知识库中未列出该方的特殊禁忌。但任何方剂都应辨证使用，不可自行服用。")
    herbs = {h["herb"] for h in c.composition}
    tox = [h for h in herbs if kb.herbs.get(h, {}).get("toxic")]
    if tox:
        out.append("**含需特殊处理的药味**：" + "；".join(f"{h}（{kb.herbs[h]['toxic']}）" for h in tox))
    return "\n\n".join(out)
