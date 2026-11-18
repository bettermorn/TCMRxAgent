import React, { useState } from "react";

const CONDITIONS = ["高血压", "糖尿病", "心脏病", "肝功能异常", "肾功能异常", "服用抗凝/抗血小板药", "出血倾向", "消化道溃疡/出血史", "哮喘", "癫痫", "甲状腺疾病", "哺乳期"];

export const emptyPatient = { age: "", sex: "未知", pregnant: false, conditions: [], notes: "" };

/** 患者情况表单：年龄/性别/孕期/基础病会进入安全审查（如孕妇慎禁药、麻黄与高血压等）。 */
export default function PatientForm({ value, onChange, compact = false }) {
  const [open, setOpen] = useState(!compact);
  const set = (k, v) => onChange({ ...value, [k]: v });
  const toggle = (c) => set("conditions", value.conditions.includes(c) ? value.conditions.filter((x) => x !== c) : [...value.conditions, c]);
  const summary = [value.age !== "" ? `${value.age}岁` : null, value.sex !== "未知" ? value.sex : null, value.pregnant ? "孕期" : null, ...value.conditions].filter(Boolean).join(" · ");
  return (
    <section className="card patient">
      <header onClick={() => setOpen(!open)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpen(!open)}>
        <h3>患者情况 <span className="muted small">（影响用药安全审查）</span></h3>
        <span className="chev">{open ? "▾" : "▸"}</span>
      </header>
      {!open && <div className="muted small">{summary || "未填写，点击展开"}</div>}
      {open && (
        <div className="form">
          <div className="grid2">
            <label>年龄
              <input type="number" min="0" max="130" inputMode="numeric" value={value.age} placeholder="岁"
                onChange={(e) => set("age", e.target.value === "" ? "" : Math.max(0, Math.min(130, Number(e.target.value))))} />
            </label>
            <label>性别
              <select value={value.sex} onChange={(e) => set("sex", e.target.value)}>
                <option>未知</option><option>男</option><option>女</option>
              </select>
            </label>
          </div>
          <label className="check">
            <input type="checkbox" checked={!!value.pregnant} onChange={(e) => set("pregnant", e.target.checked)} /> 孕期/疑似怀孕
          </label>
          <div className="chips" aria-label="基础病与特殊情况">
            {CONDITIONS.map((c) => (
              <button key={c} type="button" className={value.conditions.includes(c) ? "chip on" : "chip"} onClick={() => toggle(c)}>{c}</button>
            ))}
          </div>
          <label>补充说明
            <input type="text" maxLength={200} value={value.notes} placeholder="如：正在服用的西药" onChange={(e) => set("notes", e.target.value)} />
          </label>
        </div>
      )}
    </section>
  );
}

/** 转为后端接受的格式（空值不传）。 */
export function toPayload(p) {
  const out = {};
  if (p.age !== "" && p.age != null) out.age = Number(p.age);
  if (p.sex && p.sex !== "未知") out.sex = p.sex;
  if (p.pregnant) out.pregnant = true;
  if (p.conditions?.length) out.conditions = p.conditions;
  if (p.notes) out.notes = p.notes;
  return Object.keys(out).length ? out : undefined;
}
