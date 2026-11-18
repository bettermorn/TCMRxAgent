"""把《伤寒论方剂整理.md》与《457-伤寒论.txt》解析成结构化数据。

产出（dict）：
  formulas   : {方名: {...}}               含组成（拆成药味+剂量）、各条文出处、方后注
  clauses    : {条号: {...}}               398 条原文 + 六经归属 + 引用方剂
  families   : [{base, rows:[...]}]         方族比较（相同组成/变化的药/原因/症状）
  modifications : [...]                    方后注加减
  annotations: [...]                       林亿按语
  dose_notes : [...]                       剂量异文
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- 工具函数

CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def cn_to_num(s: str) -> float | None:
    """中文数字转 float，支持 '十四'、'三百'、'二十'、'半'、'一两半'中的前缀数字。"""
    s = s.strip()
    if not s:
        return None
    if s == "半":
        return 0.5
    total, cur = 0, 0
    seen = False
    for ch in s:
        if ch in CN_DIGITS:
            cur = CN_DIGITS[ch]
            seen = True
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
            seen = True
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
            seen = True
        elif ch == "半":
            total += cur + 0.5
            cur = 0
            seen = True
        else:
            return None
    return total + cur if seen else None


UNIT_PATTERN = r"(?:钱匕|两|斤|铢|升|合|枚|个|把|分|尺|茎|挺|方寸匕|钱)"
DOSE_RE = re.compile(r"(?:[一二三四五六七八九十百半]+)" + UNIT_PATTERN + r"(?:半)?")

# 汉制 → 克（仅作学习参考；1两≈13.8g，取傅延龄等考证的常用折算；1斤=16两，1铢=1/24两）
GRAM_PER_LIANG = 13.8


def dose_to_grams(dose: str | None) -> float | None:
    """只折算以 斤/两/铢 表达的重量；升、枚、个等容量/个数不折算。"""
    if not dose:
        return None
    d = dose.replace("各", "")
    total = 0.0
    matched = False
    for num, unit in re.findall(r"([一二三四五六七八九十百半]+)(斤|两|铢)", d):
        n = cn_to_num(num)
        if n is None:
            continue
        matched = True
        if unit == "斤":
            total += n * 16 * GRAM_PER_LIANG
        elif unit == "两":
            total += n * GRAM_PER_LIANG
        else:
            total += n * GRAM_PER_LIANG / 24
    # “一两半”这种：两后面跟半
    m = re.search(r"([一二三四五六七八九十]+)两半", d)
    if m:
        n = cn_to_num(m.group(1)) or 0
        total += 0.5 * GRAM_PER_LIANG if matched else 0
    if re.fullmatch(r".*半(斤)$", d) and not matched:
        return 8 * GRAM_PER_LIANG
    return round(total, 1) if matched else None


def split_cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def strip_md(s: str) -> str:
    return s.replace("**", "").strip()


# ---------------------------------------------------------------- 组成解析

ITEM_RE = re.compile(r"([^\s（）()]+)(?:[（(]([^）)]*)[）)])?")


def parse_composition(text: str, decoction: str = "") -> list[dict[str, Any]]:
    """解析 '桂枝（去皮，三两） 芍药（三两）...' 为 [{herb, dose, prep}]。
    支持“芍药 生姜（切） 甘草（炙） 麻黄（去节，各一两）”这种后置‘各’。
    """
    items: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for m in ITEM_RE.finditer(text):
        herb, paren = m.group(1), m.group(2)
        if herb in {"上", "各"} or re.fullmatch(r"[，。；、]+", herb):
            continue
        rec: dict[str, Any] = {"herb": herb, "dose": None, "prep": []}
        if paren:
            for part in re.split(r"[，,]", paren):
                part = part.strip()
                if not part:
                    continue
                if DOSE_RE.search(part) or part.startswith("如") or "等分" in part:
                    rec["dose"] = part
                else:
                    rec["prep"].append(part)
        if rec["dose"] and rec["dose"].startswith("各"):
            for p in pending:
                p["dose"] = rec["dose"].replace("各", "")
            rec["dose"] = rec["dose"].replace("各", "")
            pending = []
        elif rec["dose"]:
            pass
        else:
            pending.append(rec)
        items.append(rec)
    if pending and "等分" in decoction:
        for p in pending:
            p["dose"] = "等分"
    for it in items:
        it["grams"] = dose_to_grams(it["dose"])
    return items


# ---------------------------------------------------------------- md 解析


def parse_formula_md(path: str | Path) -> dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8")
    lines = text.splitlines()

    channel_titles = {
        "1.1": "太阳病", "1.2": "太阳病", "1.3": "太阳病", "1.4": "阳明病",
        "1.5": "少阳病", "1.6": "太阴病", "1.7": "少阴病", "1.8": "厥阴病",
        "1.9": "霍乱病", "1.10": "阴阳易差后劳复病",
    }
    section_re = re.compile(r"^###\s+(\d+\.\d+)\s+(.*)$")
    rows: list[dict[str, Any]] = []
    reuse_rows: list[dict[str, Any]] = []
    families: list[dict[str, Any]] = []
    modifications: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    dose_notes: list[dict[str, Any]] = []

    cur_sec = None          # '1.1' ...
    cur_sec_title = ""
    part = ""
    cur_family: dict[str, Any] | None = None
    in_part = ""

    for i, line in enumerate(lines):
        if line.startswith("## "):
            if "第一部分" in line:
                in_part = "p1"
            elif "第二部分" in line:
                in_part = "p2"
            elif "第三部分" in line:
                in_part = "p3"
            elif "第四部分" in line:
                in_part = "p4"
            else:
                in_part = ""
            cur_sec = None
            continue
        if line.startswith("### "):
            m = section_re.match(line)
            if m:
                cur_sec = m.group(1)
                cur_sec_title = m.group(2)
            else:
                cur_sec = None
                if in_part == "p2":
                    title = line[4:].strip()
                    cur_family = {"title": title, "base": "", "rows": []}
                    families.append(cur_family)
            continue
        if in_part == "p2" and line.startswith("**基础方**") and cur_family is not None:
            cur_family["base"] = line.replace("**基础方**：", "").replace("**基础方**:", "").strip()
            continue
        if not line.startswith("|") or set(line.replace("|", "").strip()) <= {"-", " ", ":"}:
            continue
        cells = split_cells(line)

        if in_part == "p1" and cur_sec in channel_titles and len(cells) == 7:
            if cells[0] == "条号":
                continue
            no = cells[0]
            if not no.isdigit():
                continue
            rows.append({
                "clause_no": int(no),
                "channel": channel_titles[cur_sec],
                "section": cur_sec_title,
                "symptom_orig": cells[1],
                "symptom_vernacular": cells[2],
                "formula": strip_md(cells[3]),
                "composition_text": cells[4],
                "decoction": cells[5],
                "decoction_vernacular": cells[6],
            })
        elif in_part == "p1" and cur_sec == "1.12" and len(cells) == 4:
            if cells[0] == "方剂":
                continue
            reuse_rows.append({
                "formula": cells[0].replace("（方阙）", ""),
                "clause_no": int(cells[1]) if cells[1].isdigit() else None,
                "section": cells[2],
                "symptom_orig": cells[3],
            })
        elif in_part == "p2" and cur_family is not None:
            if len(cells) == 6 and cells[1] != "衍生方":
                cur_family["rows"].append({
                    "shared": cells[0], "derived": cells[1], "change": cells[2],
                    "reason": cells[3], "symptoms": cells[4], "clauses": cells[5],
                })
            elif len(cells) == 5 and cells[0] != "方剂":
                modifications.append({
                    "formula": cells[0], "clause_no": int(cells[1]) if cells[1].isdigit() else None,
                    "condition": cells[2], "action": cells[3], "reason": cells[4],
                })
        elif in_part == "p3" and len(cells) == 3 and cells[0].isdigit():
            annotations.append({"clause_no": int(cells[0]), "formula": cells[1], "text": cells[2].strip("()（）")})
        elif in_part == "p4" and len(cells) == 4 and cells[0] != "方剂":
            dose_notes.append({"formula": cells[0], "a": cells[1], "b": cells[2], "note": cells[3]})

    # ---- 汇总方剂
    formulas: dict[str, dict[str, Any]] = {}
    for r in rows:
        f = formulas.setdefault(r["formula"], {
            "name": r["formula"], "appearances": [], "channels": [],
        })
        comp = parse_composition(r["composition_text"], r["decoction"])
        f["appearances"].append({**r, "composition": comp})
        if r["channel"] not in f["channels"]:
            f["channels"].append(r["channel"])
    for name, f in formulas.items():
        f["appearances"].sort(key=lambda a: a["clause_no"])
        first = f["appearances"][0]
        f["channel"] = first["channel"]
        f["composition"] = first["composition"]
        f["decoction"] = first["decoction"]
        f["decoction_vernacular"] = first["decoction_vernacular"]
        f["first_clause"] = first["clause_no"]
        f["clause_nos"] = sorted({a["clause_no"] for a in f["appearances"]})
    # 1.12 的再用条文补充到对应方剂
    for r in reuse_rows:
        if r["formula"] in formulas and r["clause_no"] not in formulas[r["formula"]]["clause_nos"]:
            formulas[r["formula"]].setdefault("reuse", []).append(r)
            formulas[r["formula"]]["clause_nos"].append(r["clause_no"])
            formulas[r["formula"]]["clause_nos"].sort()

    return {
        "formulas": formulas, "rows": rows, "reuse": reuse_rows,
        "families": families, "modifications": modifications,
        "annotations": annotations, "dose_notes": dose_notes,
    }


# ---------------------------------------------------------------- 原文 txt 解析

TXT_FIXES = [
    ("大盒饭", "大便"), ("小盒饭", "小便"), ("浓朴", "厚朴"), ("根据", "依"),
    ("KT KT", "几几"),
]


def read_gb(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    try:
        t = raw.decode("utf-8")
    except UnicodeDecodeError:
        t = raw.decode("gb18030", errors="replace")
    return t.replace("\r", "")


def fix_text(t: str) -> str:
    for a, b in TXT_FIXES:
        t = t.replace(a, b)
    return t


CHAPTERS = [
    ("辨太阳病脉证并治上", "太阳病"), ("辨太阳病脉证并治中", "太阳病"),
    ("辨太阳病脉证并治下", "太阳病"), ("辨阳明病脉证并治", "阳明病"),
    ("辨少阳病脉证并治", "少阳病"), ("辨太阴病脉证并治", "太阴病"),
    ("辨少阴病脉证并治", "少阴病"), ("辨厥阴病脉证并治", "厥阴病"),
    ("辨霍乱病脉证并治", "霍乱病"), ("辨阴阳易瘥后劳复病脉证并治", "阴阳易差后劳复病"),
]


def parse_shanghan_txt(path: str | Path, formula_names: list[str] | None = None) -> dict[int, dict[str, Any]]:
    t = fix_text(read_gb(path))
    pos_chapters: list[tuple[int, str, str]] = []
    for title, channel in CHAPTERS:
        m = re.search(r"<篇名>" + re.escape(title), t)
        if m:
            pos_chapters.append((m.start(), title, channel))
    pos_chapters.sort()
    start = pos_chapters[0][0]
    body = t[start:]
    offset = start

    idx: dict[int, int] = {}
    pos = 0
    for n in range(1, 399):
        m = re.compile(r"(?<!\d)%d．" % n).search(body, pos)
        if not m:
            continue
        idx[n] = m.start()
        pos = m.end()
    names = sorted(formula_names or [], key=len, reverse=True)
    clauses: dict[int, dict[str, Any]] = {}
    for n, s in idx.items():
        e = idx.get(n + 1, len(body))
        raw = body[s:e]
        raw = re.sub(r"<篇名>[^\n]*\n?", "", raw)
        raw = re.sub(r"\n+", "", raw.replace("\n", "")) if False else raw
        text = re.sub(r"\s*\n\s*", "", raw).strip()
        text = re.sub(r"^\d+．", "", text)
        abs_pos = s + offset
        channel = pos_chapters[0][2]
        chapter = pos_chapters[0][1]
        for p, title, ch in pos_chapters:
            if abs_pos >= p:
                channel, chapter = ch, title
        # 条文正文（到第一个“方名+方：”或药物列表之前的部分）
        head = re.split(r"\n?[^\n。]{2,12}方∶|\n[^\n]{1,12}（[^）]*[一二三四五六七八九十]两", raw, maxsplit=1)[0]
        head = re.sub(r"\s*\n\s*", "", head).strip()
        head = re.sub(r"^\d+．", "", head)
        head = re.sub(r"方[一二三四五六七八九十百]+。(?:（[^）]*）)?\s*$", "", head).strip()
        head = re.sub(r"\s+", " ", head)
        cites = [nm for nm in names if nm in head]
        clauses[n] = {
            "no": n, "channel": channel, "chapter": chapter,
            "text": text, "head": head, "formulas": _dedupe_nested(cites),
        }
    return clauses


def _dedupe_nested(names: list[str]) -> list[str]:
    """‘桂枝汤’是‘桂枝加葛根汤’的子串吗？不是；但‘四逆汤’是‘通脉四逆汤’的子串，去掉被更长名字包含的。"""
    out: list[str] = []
    for n in names:
        if any(n != m and n in m for m in names):
            continue
        out.append(n)
    return out


def load_all(md_path: str | Path, txt_path: str | Path) -> dict[str, Any]:
    md = parse_formula_md(md_path)
    clauses = parse_shanghan_txt(txt_path, list(md["formulas"].keys())) if Path(txt_path).exists() else {}
    md["clauses"] = clauses
    return md


if __name__ == "__main__":  # 快速自检
    import json
    import sys

    d = load_all(sys.argv[1], sys.argv[2])
    print("formulas", len(d["formulas"]), "rows", len(d["rows"]), "clauses", len(d["clauses"]))
    print("families", len(d["families"]), "mods", len(d["modifications"]), "ann", len(d["annotations"]))
    for k in ("桂枝汤", "小柴胡汤", "五苓散", "麻黄汤"):
        f = d["formulas"][k]
        print(k, f["channel"], f["first_clause"], [(c["herb"], c["dose"], c["grams"]) for c in f["composition"]])
    print(json.dumps(d["clauses"][12], ensure_ascii=False)[:400])
