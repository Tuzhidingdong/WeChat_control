"""Multi-Article Bundle Draft Builder
Directly ingests 1 Header + 3 Secondary articles (total 4) into WeChat Official Account draft box
via authenticated browser context session and native in-page WeChat API bridge.
Zero DOM click fragility, 100% reliable multi-article bundling.
"""
from __future__ import annotations
import sys
import os
import json
import re
from pathlib import Path
from typing import Optional
from scripts.dedup_checker import check_duplicate, record_draft_batch
from scripts.collections import ensure_publication_footer
from scripts.literature_typesetter import verify_grounding_assertions
from scripts.delivery_safety import (
    DeliveryOutcomeUnknown,
    DeliverySafetyError,
    DraftDeliveryLedger,
    build_delivery_fingerprint,
    validate_cover_is_not_in_body,
)
from scripts.native_collection_assigner import (
    assign_native_collections_on_page,
    build_collection_targets,
)

def _open_authenticated_context(
    pw, profile_dir: Path, account_key: str, expected_display_name: str,
    browser_config_path: str | Path | None = None,
):
    """Open the configured Edge profile and positively verify its account before any draft write."""
    context = pw.chromium.launch_persistent_context(
        str(profile_dir),
        channel="msedge",
        headless=True,
        viewport={"width": 1440, "height": 960},
        args=["--no-first-run", "--disable-background-networking"],
    )
    try:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        match = re.search(r"token=(\d+)", page.url)
        if not match:
            raise RuntimeError(
                f"Session expired or no authenticated token was found for {account_key}. "
                "Re-authenticate the configured Edge profile before retrying."
            )

        config_path = (
            Path(browser_config_path) if browser_config_path
            else Path(__file__).resolve().parents[1] / "config" / "browser.json"
        )
        if not config_path.is_absolute():
            config_path = Path(__file__).resolve().parents[1] / config_path
        if not config_path.is_file():
            raise FileNotFoundError(f"Required local browser config is missing: {config_path}")
        browser_config = json.loads(config_path.read_text(encoding="utf-8"))
        selector = browser_config.get("selectors", {}).get("account_name", "")
        if not isinstance(selector, str) or not selector.strip():
            raise RuntimeError("config/browser.json must define selectors.account_name before draft creation.")
        account_locator = page.locator(selector)
        if account_locator.count() != 1 or not account_locator.is_visible():
            raise RuntimeError(
                f"Account identity selector must match exactly one visible element for {account_key}."
            )
        observed_name = account_locator.evaluate(
            "(el) => ('value' in el ? el.value : (el.innerText || el.textContent || ''))"
        )
        from scripts.browser_control import verify_account_identity
        verify_account_identity(expected_display_name, str(observed_name or ""))
        print(f"[MultiDraft] Authenticated account verified: {account_key}.")
        return context, page, match.group(1)
    except Exception:
        try:
            context.close()
        except Exception:
            pass
        raise


def build_multi_article_draft(account_name: str, articles: list[dict], update_appmsgid: Optional[str | int] = None) -> dict:
    """Builds and saves a multi-article bundle (up to 8, standard 4) into the specified account."""
    project_root = Path(__file__).resolve().parents[1]
    accounts_file = project_root / "config" / "accounts.json"
    if not accounts_file.exists():
        raise FileNotFoundError("config/accounts.json not found")
        
    with open(accounts_file, "r", encoding="utf-8") as f:
        acc_config = json.load(f)
        
    accounts_dict = acc_config.get("accounts", acc_config)
    if account_name not in accounts_dict:
        raise ValueError(f"Account {account_name} not found in config/accounts.json")
        
    account = accounts_dict[account_name]
    profile_dir = Path(account["profile_dir"])
    if not profile_dir.is_absolute():
        profile_dir = project_root / profile_dir

    print(f"\n[MultiDraft] Starting multi-article draft creation for 【{account['display_name']}】...")

    # Import the optional browser dependency only when the live delivery path is invoked.
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Install the browser extra with: "
            "python -m pip install -e \".[browser]\""
        ) from exc

    # Validate and prepare every article before opening the persistent Edge profile.
    # This prevents a local cover/content/dedup error from leaving the profile locked.
    with sync_playwright() as pw:
        context = None
        page = None
        token = None

        # 1. Enforce Explicit Cover Invariant & Paper Figure Quarantine
        prepared_articles = []
        for idx, art in enumerate(articles):
            explicit_fid = art.get("file_id")
            explicit_cdn = art.get("cdn_url")
            chosen_name = art.get("cover_name", "")

            # Hard Security Rule: ZERO FALLBACK. Every single slot must explicitly provide cover credentials!
            if not explicit_fid or not explicit_cdn:
                raise AssertionError(
                    f"[COVER_MISSING_ERROR] Slot {idx+1} '{art.get('title')}' is missing explicit file_id or cdn_url!\n"
                    f"MANDATORY REQUIREMENT: Automatic fallback to media library is permanently disabled. "
                    f"Every slot (Slot 1 head banner or Slot 2-4 sub covers) must be explicitly generated, uploaded, and bound."
                )

            fid = explicit_fid
            cdn = explicit_cdn

            # Hard Security Assertion 1: Article cover MUST NEVER be an in-article figure!
            low_name = str(chosen_name).lower()
            if low_name.startswith("paper_") or low_name.startswith("fig_") or "_fig" in low_name:
                raise AssertionError(
                    f"[CRITICAL PROTOCOL VIOLATION] In-article figure '{chosen_name}' cannot be used as cover for Slot {idx+1}!"
                )

            # Hard Security Assertion 2: Literature review articles MUST execute Stage 1-3 with authentic in-article figures!
            art_title = art.get("title", "")
            art_content = art.get("html_body", "")
            if idx == 0 or "论文精读" in art_title or "顶刊直译" in art_title or "【论文精读】" in art_content:
                in_article_figs = re.findall(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', art_content)
                if len(in_article_figs) < 2:
                    raise AssertionError(
                        f"[ACADEMIC INTEGRITY VIOLATION] Slot {idx+1} '{art_title}' is marked as '论文精读' "
                        f"but only contains {len(in_article_figs)} in-article figures!\n"
                        f"MANDATORY REQUIREMENT: Every literature review article MUST strictly execute Stage 1 (PDF acquisition), "
                        f"Stage 2 (native PyMuPDF figure extraction), and Stage 3 (figure CDN upload + faithful translation typesetting). "
                        f"Pure-text shortcuts or omitting figures is strictly prohibited by specification!"
                    )
                bundle_path = art.get("bundle_path")
                md_body = art.get("md_body", "")
                if bundle_path and Path(bundle_path).exists():
                    bundle_obj = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
                    expected_fig_cnt = len(bundle_obj.get("figures", []))
                    if len(in_article_figs) != expected_fig_cnt:
                        raise AssertionError(
                            f"[FIGURE COUNT MISMATCH] Slot {idx+1} HTML contains {len(in_article_figs)} <img> tags, "
                            f"but Stage 2 bundle has {expected_fig_cnt} figures!"
                        )
                    if md_body:
                        verify_grounding_assertions(bundle_obj, md_body)

            # Hard Security Assertion 3: Anti-Duplicate & Zero Historical Data Reuse Gate!
            pillar_id = str(art.get("pillar_id") or "").strip()
            if not pillar_id:
                raise ValueError(
                    f"Slot {idx+1} is missing pillar_id. Set it to one of the seven configured collection IDs; "
                    "the publisher will not guess a category."
                )
            content_html, collection_details = ensure_publication_footer(art_content, account_name, pillar_id)
            validate_cover_is_not_in_body(
                cover_file_id=fid,
                cover_cdn_url=cdn,
                article_html=content_html,
            )
            art_for_dedup = {**art, "html_body": content_html}
            dedup_ignore_id = None if art.get("strict_zero_reuse", False) else update_appmsgid
            is_dup, dup_reason = check_duplicate(art_for_dedup, account_name, ignore_appmsgid=dedup_ignore_id)
            if is_dup:
                raise AssertionError(
                    f"[DUPLICATE / HISTORICAL DATA REUSE VIOLATION] Slot {idx+1} '{art_title}' rejected by deduplication engine:\n{dup_reason}"
                )

            prepared_articles.append({
                "title": art.get("title", f"文章 {idx+1}"),
                "author": art.get("author", account["display_name"]),
                "digest": art.get("digest", "")[:120],
                "content": content_html,
                "file_id": fid,
                "cdn_url": cdn,
                "pillar_id": pillar_id,
                "collection_details": collection_details,
            })

        # 2. Resolve native album targets before creating the draft.
        collection_targets = build_collection_targets(
            account_name,
            [{"title": item["title"], "pillar_id": item["pillar_id"]} for item in prepared_articles],
        )

        # 3. Persist intent before the non-idempotent remote create operation.
        fingerprint = build_delivery_fingerprint(account_name, articles, update_appmsgid)
        delivery_ledger = DraftDeliveryLedger()
        delivery = delivery_ledger.begin(
            account_name,
            fingerprint,
            details={
                "article_count": len(prepared_articles),
                "titles": [item["title"] for item in prepared_articles],
                "pillar_ids": [item["pillar_id"] for item in prepared_articles],
                "collection_targets": collection_targets,
                "update_appmsgid": str(update_appmsgid) if update_appmsgid is not None else None,
            },
        )
        if delivery["existing"]:
            record = delivery["record"]
            appmsgid = record.get("appmsgid")
            state = record.get("state")
            if state == "COLLECTION_CONFIGURED":
                return {
                    "success": True,
                    "account": account["display_name"],
                    "appmsgid": appmsgid,
                    "articles_count": len(prepared_articles),
                    "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED",
                    "collection_state": record.get("collection_state", "DRAFT_SELECTION_VERIFIED"),
                    "native_album_membership": record.get("native_album_membership", "PENDING_PUBLICATION"),
                    "collection_targets": record.get("collection_targets", collection_targets),
                    "reused_delivery_record": True,
                    "screenshot": record.get("screenshot"),
                }
            if appmsgid and state in {"DRAFT_CREATED", "COLLECTION_PENDING"}:
                context, page, token = _open_authenticated_context(
                    pw, profile_dir, account_name, account["display_name"]
                )
                try:
                    assignment = assign_native_collections_on_page(
                        page, account_key=account_name,
                        account_display_name=account["display_name"],
                        appmsgid=str(appmsgid), token=token, targets=collection_targets,
                    )
                    record = delivery_ledger.transition(
                        delivery["key"], "COLLECTION_CONFIGURED", **assignment,
                        collection_targets=assignment["targets"],
                        delivery_state="DRAFT_CREATED_COLLECTION_CONFIGURED",
                    )
                except Exception as exc:
                    record = delivery_ledger.transition(
                        delivery["key"], "COLLECTION_PENDING",
                        collection_state="NATIVE_ASSIGNMENT_PENDING",
                        collection_error=f"{type(exc).__name__}: {str(exc)[:500]}",
                        delivery_state="DRAFT_CREATED_COLLECTION_PENDING",
                    )
                    print(f"[MultiDraft] Saved draft is preserved; native collection assignment remains pending: {exc}")
                finally:
                    context.close()
                configured = record.get("collection_state") == "DRAFT_SELECTION_VERIFIED"
                return {
                    "success": True,
                    "account": account["display_name"],
                    "appmsgid": appmsgid,
                    "articles_count": len(prepared_articles),
                    "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED" if configured else "DRAFT_CREATED_COLLECTION_PENDING",
                    "collection_state": record.get("collection_state", "NATIVE_ASSIGNMENT_PENDING"),
                    "native_album_membership": record.get("native_album_membership", "PENDING_PUBLICATION"),
                    "collection_targets": record.get("collection_targets", collection_targets),
                    "reused_delivery_record": True,
                    "screenshot": record.get("screenshot"),
                }
            # Unknown or rejected create outcomes are not collection failures.
            # Never retry a non-idempotent create until the draft box has been reconciled.
            unknown_outcome = state in {"SUBMITTING", "OUTCOME_UNKNOWN"}
            return {
                "success": False,
                "account": account["display_name"],
                "appmsgid": appmsgid,
                "articles_count": len(prepared_articles),
                "delivery_state": "OUTCOME_UNKNOWN" if unknown_outcome else (state or "UNKNOWN"),
                "collection_state": (
                    "BLOCKED_UNKNOWN_DRAFT_OUTCOME" if unknown_outcome
                    else "BLOCKED_NO_CONFIRMED_DRAFT"
                ),
                "recovery_required": True,
                "reused_delivery_record": True,
                "screenshot": record.get("screenshot"),
            }

        # Open the existing per-account Edge profile only after all local gates pass.
        context, page, token = _open_authenticated_context(
            pw, profile_dir, account_name, account["display_name"]
        )

        # 3. Native Multi-Article POST via in-page session
        print(f"[MultiDraft] Injecting bundle of {len(prepared_articles)} articles into WeChat backend...")
        try:
            save_res = page.evaluate("""async (payload) => {
            const { tok, articles, update_id } = payload;
            const fd = new FormData();
            fd.append('token', tok);
            fd.append('lang', 'zh_CN');
            fd.append('f', 'json');
            fd.append('ajax', '1');
            fd.append('AppMsgId', update_id ? update_id.toString() : '');
            fd.append('count', articles.length.toString());
            fd.append('articlenum', articles.length.toString());
            fd.append('isnew', update_id ? '0' : '1');
            fd.append('operate_from', '0');

            articles.forEach((art, idx) => {
                fd.append('title' + idx, art.title);
                fd.append('author' + idx, art.author);
                fd.append('digest' + idx, art.digest);
                fd.append('content' + idx, art.content);
                fd.append('fileid' + idx, art.file_id.toString());
                fd.append('cdn_url' + idx, art.cdn_url);
                fd.append('show_cover_pic' + idx, '1');
                fd.append('need_open_comment' + idx, '1');
                fd.append('only_fans_can_comment' + idx, '0');
                fd.append('is_user_title' + idx, '1');
                fd.append('auto_gen_digest' + idx, '0');
            });

            const sub_act = update_id ? 'update' : 'create';
            const url = '/cgi-bin/operate_appmsg?t=ajax-response&sub=' + sub_act + '&type=77&token=' + tok + '&lang=zh_CN';
            const resp = await fetch(url, {
                method: 'POST',
                body: fd
            });
            return await resp.json();
        }""", {"tok": token, "articles": prepared_articles, "update_id": update_appmsgid})
        except Exception as exc:
            delivery_ledger.transition(delivery["key"], "OUTCOME_UNKNOWN", error=str(exc))
            context.close()
            raise DeliveryOutcomeUnknown(
                "The WeChat create request ended without a trustworthy response. "
                "Inspect the account draft box and reconcile the ledger before retrying."
            ) from exc

        print(f"[MultiDraft] Ingest result: {save_res}")
        if not isinstance(save_res, dict):
            delivery_ledger.transition(delivery["key"], "OUTCOME_UNKNOWN", response_type=type(save_res).__name__)
            context.close()
            raise DeliveryOutcomeUnknown("WeChat returned a non-object response; reconcile the draft box before retrying.")
        ret = save_res.get("base_resp", {}).get("ret")
        if ret is None:
            ret = save_res.get("ret")
        appmsgid = save_res.get("appMsgId")
        if ret is None:
            delivery_ledger.transition(
                delivery["key"], "OUTCOME_UNKNOWN", response=save_res,
                error="WeChat response omitted both an explicit result code and a reliable create status",
            )
            context.close()
            raise DeliveryOutcomeUnknown(
                "WeChat response omitted its result code; reconcile the draft box before retrying."
            )
        if ret not in (0, "0"):
            if appmsgid:
                delivery_ledger.transition(
                    delivery["key"], "OUTCOME_UNKNOWN", response=save_res,
                    appmsgid=str(appmsgid), error="WeChat response contains both an error code and an appMsgId",
                )
                context.close()
                raise DeliveryOutcomeUnknown(
                    "WeChat response is contradictory; reconcile the draft box before retrying."
                )
            delivery_ledger.transition(
                delivery["key"], "REJECTED", response=save_res, error="WeChat explicitly rejected the request"
            )
            context.close()
            raise RuntimeError(f"WeChat backend returned error on save: {save_res}")

        if not appmsgid:
            delivery_ledger.transition(
                delivery["key"], "OUTCOME_UNKNOWN", response=save_res,
                error="WeChat returned success without an appMsgId",
            )
            context.close()
            raise DeliveryOutcomeUnknown(
                "WeChat returned a success-like response without appMsgId; reconcile the draft box before retrying."
            )

        try:
            delivery_ledger.transition(
                delivery["key"],
                "COLLECTION_PENDING",
                appmsgid=str(appmsgid),
                collection_state="NATIVE_ASSIGNMENT_PENDING",
                native_album_membership="PENDING_PUBLICATION",
                collection_targets=collection_targets,
                note="The draft is saved. Native collection selection must be performed and read back in the authenticated editor.",
            )
        except Exception:
            try:
                context.close()
            except Exception:
                pass
            # The remote draft may exist, but its ID was not durably recorded.
            # The ledger remains blocking so a later run cannot create a duplicate.
            raise

        # The remote draft ID is durable now. Collection assignment edits only this saved
        # draft; a UI failure must never cause a second draft-create request.
        collection_assignment = None
        collection_error = None
        try:
            collection_assignment = assign_native_collections_on_page(
                page, account_key=account_name,
                account_display_name=account["display_name"],
                appmsgid=str(appmsgid), token=token, targets=collection_targets,
            )
            delivery_ledger.transition(
                delivery["key"], "COLLECTION_CONFIGURED", **collection_assignment,
                appmsgid=str(appmsgid),
                collection_targets=collection_assignment["targets"],
                delivery_state="DRAFT_CREATED_COLLECTION_CONFIGURED",
            )
        except Exception as exc:
            collection_error = f"{type(exc).__name__}: {str(exc)[:500]}"
            delivery_ledger.transition(
                delivery["key"], "COLLECTION_PENDING",
                appmsgid=str(appmsgid),
                collection_state="NATIVE_ASSIGNMENT_PENDING",
                native_album_membership="PENDING_PUBLICATION",
                collection_error=collection_error,
                delivery_state="DRAFT_CREATED_COLLECTION_PENDING",
            )
            print(f"[MultiDraft] Draft saved; native collection assignment pending: {collection_error}")

        configured = bool(collection_assignment)
        ledger_state = "COLLECTION_CONFIGURED" if configured else "COLLECTION_PENDING"

        # Local history update is secondary and must not demote a configured draft.
        try:
            record_draft_batch(account_name, articles, appmsgid)
        except Exception as exc:
            delivery_ledger.transition(
                delivery["key"], ledger_state, history_ledger_error=str(exc)
            )
            print(f"[MultiDraft] Draft is saved, but local history ledger update failed: {exc}")

        # 4. Screenshot is diagnostic only; failure must not turn a saved draft into a failed delivery.
        list_url = f"https://mp.weixin.qq.com/cgi-bin/appmsg?begin=0&count=10&type=77&action=list_card&token={token}&lang=zh_CN"
        shot_dest = Path("data/runtime/delivery_screenshots") / f"{account_name}_{appmsgid}.png"
        screenshot_path = None
        cards_summary = []
        try:
            shot_dest.parent.mkdir(parents=True, exist_ok=True)
            page.goto(list_url, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            page.screenshot(path=str(shot_dest))
            screenshot_path = str(shot_dest)
            cards_summary = page.evaluate("""() => {
                return Array.from(document.querySelectorAll('.appmsg-card, .weui-desktop-card, .appmsg_card_wrp')).map(c => c.innerText.trim());
            }""")
        except Exception as exc:
            print(f"[MultiDraft] Optional draft-box screenshot/summary failed: {exc}")
        finally:
            context.close()

        delivery_ledger.transition(
            delivery["key"], ledger_state, screenshot=screenshot_path,
            draft_box_observed=bool(cards_summary),
        )
        return {
            "success": True,
            "account": account["display_name"],
            "appmsgid": appmsgid,
            "articles_count": len(prepared_articles),
            "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED" if configured else "DRAFT_CREATED_COLLECTION_PENDING",
            "collection_state": (
                collection_assignment["collection_state"] if configured else "NATIVE_ASSIGNMENT_PENDING"
            ),
            "native_album_membership": "PENDING_PUBLICATION",
            "collection_targets": (
                collection_assignment["targets"] if configured else collection_targets
            ),
            "collection_error": collection_error,
            "screenshot": screenshot_path,
            "backend_cards": cards_summary,
        }

if __name__ == "__main__":
    print("Multi-article draft builder loaded.")
