import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import dedup_checker, multi_draft_builder, topic_rotator


def test_real_history_ledger_has_2026_11_20_records_and_blocks_replay():
    """Read-only check against actual data/editorial/history_ledger.json."""
    ledger_path = Path(__file__).resolve().parent.parent / "data" / "editorial" / "history_ledger.json"
    if not ledger_path.is_file():
        pytest.skip("history_ledger.json not present")
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    records = ledger.get("records", [])
    assert len(records) >= 8
    nov20_ids = {str(r.get("appmsgid")) for r in records if str(r.get("date", "")).startswith("2026-11-20")}
    assert "100000688" in nov20_ids
    assert "100000702" in nov20_ids

    # Replaying 2026-11-20 secondary slots against the real ledger must be blocked
    base = Path(__file__).resolve().parent.parent / "data" / "daily_runs" / "2026-11-20"
    for acct, run_id in [
        ("guoke_lowcarbon", "20261120T081648-b64291b4"),
        ("research_subscription", "20261120T081648-26982ca0"),
    ]:
        for slot in (2, 3, 4):
            md_path = base / acct / run_id / f"slot{slot}.md"
            if not md_path.is_file():
                pytest.skip(f"Missing {md_path}")
            txt = md_path.read_text(encoding="utf-8")
            title = next((l.strip()[2:].strip() for l in txt.splitlines() if l.strip().startswith("# ")), "")
            is_dup, reason = dedup_checker.check_duplicate(
                {"slot": slot, "type": "secondary", "title": title, "raw_markdown": txt},
                acct,
                records_override=records,
            )
            assert is_dup, f"Real ledger failed to block {acct} slot {slot}: {reason}"


def test_record_draft_batch_roundtrip_persists_full_fingerprints(tmp_path, monkeypatch):
    isolated_ledger = tmp_path / "history_ledger.json"
    monkeypatch.setattr(dedup_checker, "LEDGER_PATH", isolated_ledger)

    body = (
        "# [实验团队] [最新] [报告]：新型固态电解质界面原位表征方法\n\n"
        "## 1. 研究背景与表征痛点\n"
        "固态电解质与金属锂界面在循环过程中容易发生元素互扩散与空间电荷层演化，传统非原位手段难以捕捉真实动态。\n\n"
        "## 2. 同步辐射与电化学联用平台\n"
        "本文构建了高通量原位同步辐射 X 射线衍射与阻抗谱联用装置，实现毫秒级时间分辨界面相变追踪。\n\n"
        "撰文：林晨    审核：张斌    编辑：沈青\n"
    )
    dedup_checker.record_draft_batch(
        "research_subscription",
        [{
            "title": "[实验团队] [最新] [报告]：新型固态电解质界面原位表征方法",
            "topic_name": "科学装置 — 原位同步辐射表征",
            "source_url": "https://example.org/news/123",
            "material_id": "mat_20261121_s2",
            "pillar_id": "computational_chemistry",
            "raw_markdown": body,
            "html_body": f"<p>{body}</p>",
        }],
        appmsgid="777888",
    )

    saved = json.loads(isolated_ledger.read_text(encoding="utf-8"))
    assert "records" in saved and len(saved["records"]) == 1
    rec = saved["records"][0]
    for key in ("body_sha256", "paragraph_hashes", "salient_terms", "headings_ngrams", "sample_ngrams", "topic_name", "material_id"):
        assert rec.get(key), f"Missing persisted fingerprint field: {key}"

    # Next-day / restart / resume readback blocks title-changed or paraphrased copy
    is_dup, _ = dedup_checker.check_duplicate(
        {
            "slot": 2,
            "type": "secondary",
            "title": "[全新标题]：另一篇完全改名的接口测试文章",
            "raw_markdown": body.replace("# [实验团队] [最新] [报告]：新型固态电解质界面原位表征方法", "# [全新标题]：另一篇完全改名的接口测试文章"),
        },
        "research_subscription",
    )
    assert is_dup


def test_topic_rotator_reuses_domain_tags_across_days_and_populates_micro_tags(tmp_path, monkeypatch):
    isolated_ledger = tmp_path / "history_ledger.json"
    # Seed ledger with the default top-ranked topics; domain_tags must remain reusable across days
    base_plan = topic_rotator.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=None)
    seeded_records = [
        {
            "id": f"seed_{s['slot']}",
            "appmsgid": "555",
            "account": "guoke_lowcarbon",
            "slot": s["slot"],
            "title": s.get("topic_name") or f"{s['pillar_name']} — {s['domain_tag']}",
            "topic_name": s.get("topic_name") or f"{s['pillar_name']} — {s['domain_tag']}",
            "doi": "",
            "content_hash": f"h_{s['slot']}",
            "sample_ngrams": [],
        }
        for s in base_plan[1:]
    ]
    isolated_ledger.write_text(json.dumps({"version": "1.0.0", "records": seeded_records}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(dedup_checker, "LEDGER_PATH", isolated_ledger)

    next_day = topic_rotator.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", strategy_plan_path=None)
    rotated_offset = topic_rotator.select_daily_bundle(k_sub=3, account_key="guoke_lowcarbon", rank_offset=1, strategy_plan_path=None)
    assert len({s["domain_tag"] for s in next_day[1:]}) == 3, "Same-day secondary slots must have distinct domain_tags"
    assert {s["domain_tag"] for s in rotated_offset[1:]} != {s["domain_tag"] for s in next_day[1:]}, "rank_offset must still rotate domain_tags"
    for s in next_day[1:]:
        assert s.get("micro_tags", {}).get("domain") == s["domain_tag"]
        assert s.get("micro_tags", {}).get("angle") == s["angle_tag"]


def test_stage7_multi_draft_builder_blocks_duplicate_before_delivery(tmp_path, monkeypatch):
    isolated_ledger = tmp_path / "history_ledger.json"
    monkeypatch.setattr(dedup_checker, "LEDGER_PATH", isolated_ledger)
    monkeypatch.setattr(multi_draft_builder, "check_duplicate", dedup_checker.check_duplicate)

    dup_body = (
        "# [团队] [最新] [Nature]：单原子催化剂在二氧化碳电还原中的配位重构\n\n"
        "## 1. 科学背景\n"
        "单原子催化剂在电化学还原反应中往往发生动态配位演化，决定最终产物选择性。\n"
    )
    dedup_checker.record_draft_batch(
        "guoke_lowcarbon",
        [{"title": "[团队] [最新] [Nature]：单原子催化剂在二氧化碳电还原中的配位重构", "raw_markdown": dup_body, "html_body": dup_body}],
        appmsgid="111",
    )

    html_with_figs = (
        "<p>单原子催化剂在电化学还原反应中往往发生动态配位演化，决定最终产物选择性。</p>"
        '<img src="https://mmbiz.qpic.cn/fig1.png"/>'
        '<img src="https://mmbiz.qpic.cn/fig2.png"/>'
    )
    with pytest.raises(AssertionError, match="DUPLICATE / HISTORICAL DATA REUSE VIOLATION"):
        multi_draft_builder.build_multi_article_draft(
            articles=[{
                "slot": 1,
                "type": "header",
                "title": "[改名后]：单原子催化剂二氧化碳电还原配位重构再探",
                "html_body": html_with_figs,
                "raw_markdown": dup_body,
                "file_id": "fid_1",
                "cdn_url": "https://mmbiz.qpic.cn/fake_cover.png",
                "pillar_id": "literature_manuscript",
            }],
            account_name="guoke_lowcarbon",
        )


def test_doi_exemption_cannot_bypass_secondary_or_copied_body():
    hist_sec = (
        "# [综述]：固态电池软短路假象识别与数据诚信红线\n\n"
        "## 1. 科学背景与核心问题\n"
        "部分测试中出现的电压平台波动常被误判为可逆沉积，实则源于微观软短路渗流通道。\n\n"
        "## 2. 多维度诊断方法与定量判据\n"
        "结合弛豫电压曲线与原位阻抗谱，可有效区分真实离子传输与电子漏导。\n"
    )
    rec = {
        "id": "old_1",
        "appmsgid": "222",
        "account": "research_subscription",
        "slot": 4,
        "title": "[综述]：固态电池软短路假象识别与数据诚信红线",
        "doi": "10.1038/old-cited-doi",
        "content_hash": dedup_checker._compute_body_signals("t", hist_sec)["content_hash"],
        "body_sha256": dedup_checker._compute_body_signals("t", hist_sec)["body_sha256"],
        "paragraph_hashes": sorted(dedup_checker._compute_body_signals("t", hist_sec)["para_hashes"]),
        "salient_terms": sorted(dedup_checker._compute_body_signals("t", hist_sec)["terms"]),
        "headings_ngrams": sorted(dedup_checker._compute_body_signals("t", hist_sec)["headings_ngrams"]),
        "sample_ngrams": sorted(dedup_checker._compute_body_signals("t", hist_sec)["ngrams"]),
    }

    # 1) Secondary article citing a DIFFERENT DOI in prose must STILL be blocked
    paraphrased_sec = (
        "# [最新评述]：软短路假象甄别与固态电池数据诚信守正\n\n"
        "## 1. 科学背景与核心问题\n"
        "实验测试中出现的电压平台异常波动常被误以为可逆锂沉积，实际上多由微观软短路通道引发 (DOI: 10.1016/new-cited-doi)。\n\n"
        "## 2. 多维度诊断方法与定量判据\n"
        "联合弛豫电压分析与原位电化学阻抗谱，能够准确甄别真实离子传导与电子漏导假象。\n"
    )
    is_dup_sec, _ = dedup_checker.check_duplicate(
        {"slot": 4, "type": "secondary", "title": "[最新评述]：软短路假象甄别与固态电池数据诚信守正", "raw_markdown": paraphrased_sec},
        "research_subscription",
        records_override=[rec],
    )
    assert is_dup_sec, "Secondary article citing a different DOI must NOT bypass anti-paraphrase check"

    # 2) Even Slot 1 header with a NEW DOI must be blocked if body paragraphs are copied
    is_dup_hdr, _ = dedup_checker.check_duplicate(
        {
            "slot": 1,
            "type": "header",
            "title": "完全不同的主篇标题：新论文解读",
            "doi": "10.1002/brand-new-paper",
            "raw_markdown": hist_sec,
        },
        "research_subscription",
        records_override=[rec],
    )
    assert is_dup_hdr, "Header with new DOI must still be blocked when body paragraphs are copied"


def test_independent_same_domain_articles_with_shared_boilerplate_pass():
    art_a = (
        "<!-- COLLECTION_PILLAR_ID: scientific_ml -->\n"
        "🏷️ 专栏：【计算实战】\n"
        "# [北大团队] [发布] [开源工具]：机器学习势函数加速高熵合金相图预测\n\n"
        "## 1. 科学背景与核心问题\n"
        "五元高熵合金构型空间高达十的十次方量级，传统密度泛函理论遍历搜索在计算上完全不可行。\n\n"
        "## 2. 主动学习训练流程\n"
        "通过等变图神经网络主动采样极端畸变局域环境，仅用三千帧第一性原理计算即可收敛力场精度。\n\n"
        "撰文：林晨    审核：张斌    编辑：沈青\n"
    )
    art_b = (
        "<!-- COLLECTION_PILLAR_ID: scientific_ml -->\n"
        "🏷️ 专栏：【科技要闻】\n"
        "# [上海交大] [最新] [进展]：大语言模型驱动催化文献反应条件自动抽取基准\n\n"
        "## 1. 科学背景与核心问题\n"
        "百万篇催化期刊论文中的温度、压力与空速参数长期以非结构化表格和插图形式沉睡在 PDF 中。\n\n"
        "## 2. 多模态抽取评估\n"
        "团队构建了涵盖一万二千条人工校验反应记录的评测集，将化学实体抽取准确率提升至百分之九十四。\n\n"
        "撰文：林晨    审核：张斌    编辑：沈青\n"
    )
    rec_a = {
        "id": "a_1",
        "appmsgid": "333",
        "account": "guoke_lowcarbon",
        "slot": 3,
        "title": "[北大团队] [发布] [开源工具]：机器学习势函数加速高熵合金相图预测",
        "doi": "",
        **{
            k: (sorted(v) if isinstance(v, set) else v)
            for k, v in dedup_checker._compute_body_signals("a", art_a).items()
        },
    }
    rec_a["paragraph_hashes"] = rec_a.pop("para_hashes")
    rec_a["salient_terms"] = rec_a.pop("terms")
    rec_a["sample_ngrams"] = rec_a.pop("ngrams")

    is_dup, reason = dedup_checker.check_duplicate(
        {"slot": 3, "type": "secondary", "title": "[上海交大] [最新] [进展]：大语言模型驱动催化文献反应条件自动抽取基准", "raw_markdown": art_b},
        "guoke_lowcarbon",
        records_override=[rec_a],
    )
    assert not is_dup, f"Independent same-domain articles with shared boilerplate should pass, got: {reason}"
