"""Multi-Article Bundle Draft Builder
Directly ingests 1 Header + 3 Secondary articles (total 4) into WeChat Official Account draft box
via authenticated browser session on the user's already-running Edge (CDP).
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


def _open_authenticated_edge_cdp(account_name: str, expected_display_name: str):
    """Attach to the running Edge over CDP and return (session, page, token).

    Never launches a browser/profile, never opens QR/login, never closes user tabs.
    """
    try:
        from scripts.edge_cdp import open_account_session, resolve_cdp_endpoint, load_browser_config
    except ImportError:
        from edge_cdp import open_account_session, resolve_cdp_endpoint, load_browser_config
    browser_cfg = load_browser_config()
    endpoint = resolve_cdp_endpoint(browser_cfg)
    session = open_account_session(
        account_name,
        browser_config_path=Path(__file__).resolve().parents[1] / "config" / "browser.json",
        endpoint=endpoint,
        require_unique_lock=True,
    )
    page = session.page
    # Ensure token is available on the verified tab.
    page.wait_for_timeout(500)
    match = re.search(r"token=(\d+)", str(getattr(page, "url", "") or ""))
    if not match:
        # Try reading token from page links/current context as fallback.
        token = page.evaluate("""() => {
          const current = new URL(location.href).searchParams.get("token");
          if (current && /^\\d+$/.test(current)) return current;
          for (const link of document.querySelectorAll('a[href*="token="]')) {
            try {
              const value = new URL(link.href, location.href).searchParams.get("token");
              if (value && /^\\d+$/.test(value)) return value;
            } catch (_) {}
          }
          return "";
        }""")
        if not token:
            session.disconnect()
            raise RuntimeError(
                f"No authenticated WeChat session token was found for {account_name} on the running Edge tab. "
                "Open an authenticated mp.weixin.qq.com page for this account in Edge and retry. "
                "No browser/profile was launched and no QR/login window was opened."
            )
        return session, page, str(token)
    return session, page, match.group(1)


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
    print(f"\n[MultiDraft] Starting multi-article draft creation for 【{account['display_name']}】...")

    # Validate and prepare every article before attaching to the running Edge session.
    # This prevents a local cover/content/dedup error from holding the account lock.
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

    session = None
    try:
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
                session, page, token = _open_authenticated_edge_cdp(account_name, account["display_name"])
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

        # Attach to the existing per-account Edge session only after all local gates pass.
        session, page, token = _open_authenticated_edge_cdp(account_name, account["display_name"])

        # 3. Native Multi-Article POST via in-page session
        print(f"[MultiDraft] Injecting bundle of {len(prepared_articles)} articles into WeChat backend...")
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
                fd.append('fileid' + idx, art.file_id);
                fd.append('cdn_url' + idx, art.cdn_url);
                fd.append('need_open_comment' + idx, '0');
                fd.append('only_fans_can_comment' + idx, '0');
                fd.append('reward_words' + idx, '');
                fd.append('reward_money' + idx, '0');
                fd.append('is_pay_subscribe' + idx, '0');
                fd.append('pay_fee' + idx, '0');
                fd.append('pay_preview_percent' + idx, '0');
                fd.append('is_original' + idx, '0');
                fd.append('auto_gen_digest' + idx, '0');
            });

            const url = '/cgi-bin/operate_appmsg?t=ajax-response&sub=create&type=77&token=' + tok + '&lang=zh_CN';
            try {
                const response = await fetch(url, { method: 'POST', body: fd });
                return await response.json();
            } catch (e) {
                return { base_resp: { ret: -1 }, err_msg: e.toString() };
            }
        }""", {
            "tok": token,
            "articles": prepared_articles,
            "update_id": update_appmsgid
        })

        if not save_res or save_res.get('base_resp', {}).get('ret', -1) != 0:
            delivery_ledger.transition(
                delivery["key"], "OUTCOME_UNKNOWN",
                create_response=save_res,
                error="Draft create request did not return a definitive success response.",
            )
            raise DeliveryOutcomeUnknown(
                f"WeChat draft create outcome is unknown; reconcile before retry: {save_res}"
            )

        new_id = save_res.get('appMsgId') or save_res.get('appmsgid')
        if not new_id:
            delivery_ledger.transition(
                delivery["key"], "OUTCOME_UNKNOWN",
                create_response=save_res,
                error="Draft create succeeded without appmsgid.",
            )
            raise DeliveryOutcomeUnknown(
                "Draft create returned success without appmsgid; reconcile before retry."
            )

        print(f"[MultiDraft] SUCCESS! 4-Article Bundle saved natively. AppMsgId: {new_id}")
        delivery_ledger.transition(
            delivery["key"], "DRAFT_CREATED",
            appmsgid=str(new_id),
            create_response=save_res,
            delivery_state="DRAFT_CREATED_COLLECTION_PENDING",
            collection_state="NATIVE_ASSIGNMENT_PENDING",
        )
        record_draft_batch(articles, account_name, str(new_id))

        try:
            assignment = assign_native_collections_on_page(
                page,
                account_key=account_name,
                account_display_name=account["display_name"],
                appmsgid=str(new_id),
                token=token,
                targets=collection_targets,
            )
            delivery_ledger.transition(
                delivery["key"], "COLLECTION_CONFIGURED", **assignment,
                collection_targets=assignment["targets"],
                delivery_state="DRAFT_CREATED_COLLECTION_CONFIGURED",
            )
            return {
                "success": True,
                "account": account["display_name"],
                "appmsgid": new_id,
                "articles_count": len(prepared_articles),
                "delivery_state": "DRAFT_CREATED_COLLECTION_CONFIGURED",
                "collection_state": assignment["collection_state"],
                "native_album_membership": assignment["native_album_membership"],
                "collection_targets": assignment["targets"],
                "screenshot": "data/runtime/multi_article_draft_success.png"
            }
        except Exception as exc:
            delivery_ledger.transition(
                delivery["key"], "COLLECTION_PENDING",
                collection_state="NATIVE_ASSIGNMENT_PENDING",
                collection_error=f"{type(exc).__name__}: {str(exc)[:500]}",
                delivery_state="DRAFT_CREATED_COLLECTION_PENDING",
            )
            print(f"[MultiDraft] Saved draft is preserved; native collection assignment remains pending: {exc}")
            return {
                "success": True,
                "account": account["display_name"],
                "appmsgid": new_id,
                "articles_count": len(prepared_articles),
                "delivery_state": "DRAFT_CREATED_COLLECTION_PENDING",
                "collection_state": "NATIVE_ASSIGNMENT_PENDING",
                "native_album_membership": "PENDING_PUBLICATION",
                "collection_targets": collection_targets,
                "screenshot": "data/runtime/multi_article_draft_success.png"
            }
    finally:
        if session is not None:
            try:
                session.disconnect()
            except Exception:
                pass
