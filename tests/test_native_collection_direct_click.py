from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts import native_collection_assigner as nca


def _write_browser_cfg(tmp_path: Path) -> Path:
    cfg = {
        "collection_unassigned_text": "未添加",
        "save_success_markers": ["已保存"],
        "selectors": {
            "account_name": ".weui-desktop-account__info",
            "title": "#title",
            "collection_article_item": ".js_appmsg_item",
            "collection_open": ".js_article_tags_label",
            "collection_search": ".weui-desktop-dialog input[placeholder='请选择合集']",
            "collection_option": "li.select-opt-li",
            "collection_confirm": ".weui-desktop-dialog button.weui-desktop-btn_primary:has-text('确认')",
            "collection_selected": ".js_article_tags_content",
            "save_draft": "#js_submit",
        },
    }
    p = tmp_path / "browser.json"
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _make_page(appmsgid: str = "100000582"):
    page = MagicMock()
    page.url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit&action=edit&appmsgid={appmsgid}&token=12345"
    save_btn = MagicMock()
    body_loc = MagicMock()
    body_loc.inner_text.return_value = ""
    edu_loc = MagicMock()
    edu_loc.count.return_value = 0

    def locator_side_effect(sel: str):
        if sel == "body":
            return body_loc
        if sel == "#js_submit":
            return save_btn
        if "education-dialog" in sel:
            return edu_loc
        return MagicMock()

    page.locator.side_effect = locator_side_effect
    return page, save_btn


def test_unassigned_calls_select_one_collection_without_open_settings(tmp_path: Path):
    cfg_path = _write_browser_cfg(tmp_path)
    page, save_btn = _make_page("100000582")
    targets = [{"slot": 1, "title": "t1", "pillar_id": "p1", "album_id": "a1", "collection_name": "文献研究与论文工作流"}]

    with patch.object(nca, "_current_article"), \
         patch.object(nca, "_read_selected_collection", side_effect=["未添加", "文献研究与论文工作流"]), \
         patch.object(nca, "_open_collection_settings", side_effect=AssertionError("Must not call _open_collection_settings")), \
         patch.object(nca, "_select_one_collection") as mock_select, \
         patch.object(nca, "_one_visible", return_value=save_btn):
        res = nca.assign_native_collections_on_page(
            page,
            account_key="research_subscription",
            account_display_name="成核生长",
            appmsgid="100000582",
            token="12345",
            targets=targets,
            browser_config_path=cfg_path,
        )
    mock_select.assert_called_once()
    save_btn.click.assert_called_once()
    assert res["collection_state"] == "DRAFT_SELECTION_VERIFIED"


def test_already_assigned_skips_click(tmp_path: Path):
    cfg_path = _write_browser_cfg(tmp_path)
    page, save_btn = _make_page("100000587")
    targets = [{"slot": 1, "title": "t1", "pillar_id": "p1", "album_id": "a1", "collection_name": "文献研究与论文工作流"}]

    with patch.object(nca, "_current_article"), \
         patch.object(nca, "_read_selected_collection", side_effect=["文献研究与论文工作流", "文献研究与论文工作流"]), \
         patch.object(nca, "_select_one_collection") as mock_select, \
         patch.object(nca, "_one_visible", return_value=save_btn):
        res = nca.assign_native_collections_on_page(
            page,
            account_key="guoke_lowcarbon",
            account_display_name="国科低碳视界",
            appmsgid="100000587",
            token="12345",
            targets=targets,
            browser_config_path=cfg_path,
        )
    mock_select.assert_not_called()
    assert res["collection_state"] == "DRAFT_SELECTION_VERIFIED"


def test_slot_failure_raises_before_save_and_never_clicks_save(tmp_path: Path):
    cfg_path = _write_browser_cfg(tmp_path)
    page, save_btn = _make_page("100000582")
    targets = [
        {"slot": 1, "title": "t1", "pillar_id": "p1", "album_id": "a1", "collection_name": "文献研究与论文工作流"},
        {"slot": 2, "title": "t2", "pillar_id": "p2", "album_id": "a2", "collection_name": "计算化学"},
    ]

    with patch.object(nca, "_current_article"), \
         patch.object(nca, "_read_selected_collection", return_value="未添加"), \
         patch.object(nca, "_select_one_collection", side_effect=[None, RuntimeError("slot 2 failed")]), \
         patch.object(nca, "_capture_collection_diagnostic", return_value=None):
        with pytest.raises(nca.NativeCollectionAssignmentError, match="slot=2: RuntimeError: slot 2 failed|slot=2: slot 2 failed"):
            nca.assign_native_collections_on_page(
                page,
                account_key="research_subscription",
                account_display_name="成核生长",
                appmsgid="100000582",
                token="12345",
                targets=targets,
                browser_config_path=cfg_path,
            )
    save_btn.click.assert_not_called()
