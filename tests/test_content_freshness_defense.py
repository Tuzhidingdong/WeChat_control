import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.dedup_checker import (
    _compute_body_signals,
    check_duplicate,
    check_upstream_candidate_duplicate,
    strip_editorial_boilerplate,
)


def _make_record(title: str, body: str, doi: str = "", account: str = "guoke_lowcarbon", slot: int = 2, topic_name: str = "") -> dict:
    sig = _compute_body_signals(title, body)
    return {
        "id": f"test_{slot}",
        "appmsgid": "999000",
        "account": account,
        "slot": slot,
        "title": title,
        "topic_name": topic_name,
        "doi": doi,
        "content_hash": sig["content_hash"],
        "body_sha256": sig["body_sha256"],
        "paragraph_hashes": sorted(sig["para_hashes"]),
        "salient_terms": sorted(sig["terms"]),
        "headings_ngrams": sorted(sig["headings_ngrams"]),
        "sample_ngrams": sorted(sig["ngrams"]),
        "date": "2026-11-19 10:00:00",
    }


OLD_BODY_SEC = """
<!-- COLLECTION_PILLAR_ID: computational_chemistry -->
🏷️ 专栏：【计算实战】
# [崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构

> 冷冻电镜无损制样技术正在破解高活性金属锂界面表征难题。

## 1. 科学背景与核心问题
传统室温透射电镜高能电子束极易损伤对辐照高度敏感的金属锂负极与固态电解质界面，导致真实纳米结构在观测瞬间发生分解或重构。

## 2. 冷冻无损制样原理与工艺流程
在液氮温区环境下，Cryo-FIB 聚焦离子束减薄能够有效抑制热扩散与界面副反应，完整保留固态电解质界面膜（SEI）的原始化学价态与晶格特征。

## 3. 冷冻电镜表征与界面机理解析
通过低剂量 Cryo-TEM 成像与电子能量损失谱，研究者首次在原子尺度分辨出碳酸酯体系中双层 SEI 的晶体与非晶镶嵌分布规律。

撰文：林晨    审核：张斌    编辑：沈青
"""


def test_fresh_article_passes():
    hist = [_make_record("[崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构", OLD_BODY_SEC)]
    fresh_body = """
<!-- COLLECTION_PILLAR_ID: industrial_rd -->
🏷️ 专栏：【科技要闻】
# [清华大学团队] [发布] [产业报告]：绿氨合成催化剂低温低圧连续化中试验证突破

> 面向可再生能源波动工况的钌基低温合成氨中试装置完成千小时连续稳定运行。

## 1. 工业脱碳需求与传统哈伯法瓶颈
传统铁基催化剂需在四百五十摄氏度与两百大气压以上运行，难以匹配风光发电的间歇性功率波动特征。

## 2. 稀土助剂促进的低温活性位点设计
通过在介孔氧化镁载体表面引入镧铈双金属助剂，显著降低了氮氮三键解离能垒，在三百二十摄氏度下实现高效稳态氨合成。

## 3. 千小时中试装置考核与能耗评估
连续运转测试表明，系统启停响应时间缩短至十五分钟以内，吨氨综合电耗较传统工艺降低百分之十八。
"""
    is_dup, reason = check_duplicate(
        {"title": "[清华大学团队] [发布] [产业报告]：绿氨合成催化剂低温低压连续化中试验证突破", "raw_markdown": fresh_body},
        "guoke_lowcarbon",
        records_override=hist,
    )
    assert not is_dup, f"Fresh article should pass, got: {reason}"


def test_title_only_changed_duplicate_blocked():
    hist = [_make_record("[崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构", OLD_BODY_SEC)]
    # Completely different title, identical body paragraphs
    renamed_body = OLD_BODY_SEC.replace(
        "# [崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构",
        "# [能源材料观察] [深度解读]：新一代固态界面成像技术全景梳理",
    )
    is_dup, reason = check_duplicate(
        {"title": "[能源材料观察] [深度解读]：新一代固态界面成像技术全景梳理", "raw_markdown": renamed_body},
        "guoke_lowcarbon",
        records_override=hist,
    )
    assert is_dup, "Title-only-changed duplicate must be blocked"


def test_lightly_paraphrased_same_topic_blocked():
    hist = [_make_record("[崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构", OLD_BODY_SEC)]
    paraphrased_body = """
# [国内表征团队] [最新发表] [Science]：冷冻电镜无损制样破解电池界面失效难题

> 依托液氮低温防护，Cryo-FIB 与 Cryo-TEM 联合解析高活性锂界面真实微观构型。

## 1. 科学背景与核心问题
常规室温透射电子显微镜的电子束辐照会迅速破坏金属锂与固态电解质界面的原始晶体结构，使研究者无法获得真实形貌信息。

## 2. 冷冻无损制样原理与工艺流程
借助液氮温区 Cryo-FIB 离子束减薄工艺，可以大幅抑制热损伤与化学副反应，将固态电解质界面膜（SEI）维持在原生状态。

## 3. 冷冻电镜表征与界面机理解析
利用低剂量 Cryo-TEM 成像及能谱分析，研究团队在原子级尺度清晰揭示了双层 SEI 中晶体相与非晶相的镶嵌排布规律。
"""
    is_dup, reason = check_duplicate(
        {"title": "[国内表征团队] [最新发表] [Science]：冷冻电镜无损制样破解电池界面失效难题", "raw_markdown": paraphrased_body},
        "guoke_lowcarbon",
        records_override=hist,
    )
    assert is_dup, "Lightly paraphrased same-topic article must be blocked"


def test_same_domain_new_doi_paper_passes():
    hist = [
        _make_record(
            "南京工业大学杨广明团队AM论文：热驱动铜再分布构筑高活性CO₂电解阴极",
            OLD_BODY_SEC,
            doi="10.1002/adma.75705",
            slot=1,
        )
    ]
    new_paper_body = """
# 中山大学与大连化物所团队Angew：沸石限域反向氢溢流驱动CO2高效电甲烷化

## 1. 科学背景与核心问题
二氧化碳电催化甲烷化涉及八电子质子耦合转移，副反应析氢竞争严重。

## 2. 沸石限域串联催化位点构筑
研究团队设计了沸石限域铜镍双位点，利用反向氢溢流机制高效加氢中间体。

## 3. 原位红外与理论计算验证
原位谱学证实关键甲酰基中间体覆盖度显著提升，甲烷法拉第效率达到百分之八十二。
"""
    is_dup, reason = check_duplicate(
        {
            "title": "中山大学与大连化物所团队Angew：沸石限域反向氢溢流驱动CO2高效电甲烷化",
            "doi": "10.1002/anie.2410919",
            "raw_markdown": new_paper_body,
        },
        "guoke_lowcarbon",
        records_override=hist,
    )
    assert not is_dup, f"Distinct DOI paper in same broad domain should pass, got: {reason}"


def test_cross_account_reuse_blocked():
    hist = [_make_record("[崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构", OLD_BODY_SEC, account="guoke_lowcarbon")]
    is_dup, _ = check_duplicate(
        {"title": "[崔屹团队] [发表于] [Science]：冷冻电镜原子级揭示电池界面结构", "raw_markdown": OLD_BODY_SEC},
        "research_subscription",
        records_override=hist,
    )
    assert is_dup, "Cross-account reuse of identical article must be blocked"


def test_upstream_topic_duplicate_caught_against_records(monkeypatch):
    fake_ledger = {
        "version": "1.0.0",
        "records": [
            {
                "id": "100_1",
                "appmsgid": "100",
                "account": "research_subscription",
                "slot": 2,
                "title": "[国自然材料学部] [最新导向] [立项透视]：金属材料与晶体生长资助逻辑深度剖析",
                "topic_name": "科研基金政策与低碳/材料专项指南 — 国自然金属材料与无机非金属晶体生长立项剖析",
                "doi": "",
                "content_hash": "x",
                "sample_ngrams": [],
            }
        ],
    }
    monkeypatch.setattr("scripts.dedup_checker.load_ledger", lambda: fake_ledger)
    # 1) Synthetic taxonomy direction (domain_tag only) must NOT be blocked just because it appeared in history
    is_dup_dir, reason_dir, details_dir = check_upstream_candidate_duplicate(
        {
            "pillar_name": "科研基金政策与低碳/材料专项指南",
            "topic_name": "科研基金政策与低碳/材料专项指南 — 国自然金属材料与无机非金属晶体生长立项剖析",
            "domain_tag": "国自然金属材料与无机非金属晶体生长立项剖析",
        },
        "research_subscription",
    )
    assert not is_dup_dir, f"Taxonomy direction should be reusable across days, got: {reason_dir} / {details_dir}"
    assert details_dir.get("match_type") == "TAXONOMY_DIRECTION"

    # 2) Real source-backed candidate matching historical title MUST still be caught
    is_dup, reason, details = check_upstream_candidate_duplicate(
        {
            "topic_name": "科研基金政策与低碳/材料专项指南 — 金属材料与晶体生长资助逻辑深度剖析",
            "source_title": "[国自然材料学部] [最新导向] [立项透视]：金属材料与晶体生长资助逻辑深度剖析",
            "source_url": "https://www.nsfc.gov.cn/publish/portal0/tab434/info99999.htm",
            "domain_tag": "国自然金属材料与无机非金属晶体生长立项剖析",
        },
        "research_subscription",
    )
    assert is_dup, f"Upstream real-article collision should be caught, got: {reason} / {details}"


def test_real_2026_11_20_duplicates_detected_and_slot1_passes():
    """Calibrate against actual 2026-11-20 delivered runs on disk."""
    base = Path(__file__).resolve().parent.parent / "data" / "daily_runs" / "2026-11-20"
    pairs = [
        ("guoke_lowcarbon", 2, "20261120T081648-b64291b4/slot2.md", "20261120T001959-8a6630e4/slot2.md", True),
        ("guoke_lowcarbon", 3, "20261120T081648-b64291b4/slot3.md", "20261120T001959-8a6630e4/slot3.md", True),
        ("guoke_lowcarbon", 4, "20261120T081648-b64291b4/slot4.md", "20261120T001959-8a6630e4/slot4.md", True),
        ("research_subscription", 2, "20261120T081648-26982ca0/slot2.md", "20261120T001959-6de7e364/slot2.md", True),
        ("research_subscription", 3, "20261120T081648-26982ca0/slot3.md", "20261120T001959-6de7e364/slot3.md", True),
        ("research_subscription", 4, "20261120T081648-26982ca0/slot4.md", "20261120T001959-6de7e364/slot4.md", True),
    ]
    if not (base / pairs[0][0] / pairs[0][2]).exists():
        pytest.skip("Real 2026-11-20 run files not present")

    def _title(txt: str) -> str:
        for line in txt.splitlines():
            if line.strip().startswith("# "):
                return line.strip()[2:].strip()
        return ""

    for acct, slot, new_rel, old_rel, expect_dup in pairs:
        old_txt = (base / acct / old_rel).read_text(encoding="utf-8")
        new_txt = (base / acct / new_rel).read_text(encoding="utf-8")
        hist = [_make_record(_title(old_txt), old_txt, account=acct, slot=slot)]
        is_dup, reason = check_duplicate({"title": _title(new_txt), "raw_markdown": new_txt}, acct, records_override=hist)
        assert is_dup == expect_dup, f"{acct} slot {slot}: expected dup={expect_dup}, got {is_dup} ({reason})"

    # Slot 1 genuinely new papers must PASS against prior Slot 1
    for acct, new_rel, old_rel, new_doi, old_doi in [
        ("guoke_lowcarbon", "20261120T081648-b64291b4/slot1.md", "20261120T001959-8a6630e4/slot1.md", "10.1002/anie.2410919", "10.1002/adma.75705"),
        ("research_subscription", "20261120T081648-26982ca0/slot1.md", "20261120T001959-6de7e364/slot1.md", "10.1002/adfm.79602", "10.1002/anie.6121408"),
    ]:
        old_txt = (base / acct / old_rel).read_text(encoding="utf-8")
        new_txt = (base / acct / new_rel).read_text(encoding="utf-8")
        hist = [_make_record(_title(old_txt), old_txt, doi=old_doi, account=acct, slot=1)]
        is_dup, reason = check_duplicate({"title": _title(new_txt), "doi": new_doi, "raw_markdown": new_txt}, acct, records_override=hist)
        assert not is_dup, f"{acct} slot 1 should PASS, got: {reason}"
