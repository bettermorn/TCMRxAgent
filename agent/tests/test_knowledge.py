"""知识解析与数据完整性测试（无 DB）。"""
from __future__ import annotations

from tcmagent.knowledge.parser import cn_to_num, dose_to_grams, parse_composition


def test_counts(kb):
    assert len(kb.formulas) == 112
    assert len(kb.clauses) == 398
    assert len(kb.families) >= 9
    assert len(kb.modifications) >= 30
    assert len(kb.annotations) >= 8


def test_every_formula_has_profile(kb):
    missing = [n for n, f in kb.formulas.items() if not f.get("profile")]
    assert not missing, missing


def test_profile_features_exist(kb):
    bad = []
    for n, f in kb.formulas.items():
        p = f["profile"]
        for k in list((p.get("core") or {}).keys()) + list((p.get("excl") or {}).keys()):
            if k.lstrip("!") not in kb.features:
                bad.append((n, k))
    assert not bad, bad


def test_profile_clauses_exist(kb):
    bad = [(n, c) for n, f in kb.formulas.items() for c in f["profile"].get("kc", []) if c not in kb.clauses]
    assert not bad, bad


def test_guizhi_composition(kb):
    comp = {h["herb"]: h["dose"] for h in kb.formulas["桂枝汤"]["composition"]}
    assert comp == {"桂枝": "三两", "芍药": "三两", "甘草": "二两", "生姜": "三两", "大枣": "十二枚"}


def test_clause_text_and_fix(kb):
    assert "桂枝汤主之" in kb.clauses[12]["text"]
    # 转码错字已还原
    assert all("盒饭" not in c["text"] for c in kb.clauses.values())
    assert any("厚朴" in c["text"] for c in kb.clauses.values())


def test_clause_formula_link(kb):
    assert "麻黄汤" in kb.clauses[35]["formulas"]
    assert "小柴胡汤" in kb.clauses[96]["formulas"]


def test_cn_numbers():
    assert cn_to_num("十四") == 14
    assert cn_to_num("三百") == 300
    assert cn_to_num("二十") == 20
    assert cn_to_num("半") == 0.5


def test_dose_to_grams():
    assert dose_to_grams("三两") == 41.4
    assert dose_to_grams("十枚") is None


def test_parse_each_style():
    comp = parse_composition("芍药 生姜（切） 甘草（炙） 麻黄（去节，各一两） 大枣（擘，四枚）")
    d = {h["herb"]: h["dose"] for h in comp}
    assert d["芍药"] == "一两" and d["生姜"] == "一两" and d["麻黄"] == "一两" and d["大枣"] == "四枚"


def test_shared_fixes_in_formula_names(kb):
    for n, f in kb.formulas.items():
        for h in f["composition"]:
            assert h["herb"], n


def test_herb_dictionary_covers_formulas(kb):
    uncovered = {h["herb"] for f in kb.formulas.values() for h in f["composition"]} - set(kb.herbs)
    # 允许少数非药物条目（如烧裈散的描述文字）
    uncovered = {u for u in uncovered if len(u) <= 6}
    assert not uncovered, uncovered
