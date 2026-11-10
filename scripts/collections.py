from __future__ import annotations

import html
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    from .common import ROOT, read_json
except ImportError:
    from common import ROOT, read_json


DEFAULT_CONFIG = ROOT / "config" / "collections.json"
PROFILE_CARD_CLASS = "mp_profile_iframe_wrp"


class CollectionConfigError(ValueError):
    pass


def load_collection_config(config_path: str | Path | None = None) -> dict:
    path = Path(config_path) if config_path else DEFAULT_CONFIG
    if not path.is_absolute():
        path = ROOT / path
    data = read_json(path)
    if not isinstance(data.get("accounts"), dict):
        raise CollectionConfigError("collections config must contain an accounts object")
    return data


def resolve_collection(account_key: str, pillar_id: str,
                       config_path: str | Path | None = None) -> tuple[dict, dict, dict]:
    config = load_collection_config(config_path)
    account = config["accounts"].get(account_key)
    if not account:
        raise CollectionConfigError(f"Unknown collection account key: {account_key}")
    collection = account.get("collections", {}).get(pillar_id)
    if not collection:
        raise CollectionConfigError(
            f"No collection mapping for account={account_key!r}, pillar_id={pillar_id!r}"
        )
    url = collection.get("url", "")
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    if (parts.scheme != "https" or parts.hostname != "mp.weixin.qq.com" or
            parts.path != "/mp/appmsgalbum" or not query.get("__biz") or
            not query.get("album_id")):
        raise CollectionConfigError(
            f"Collection URL is not a valid public WeChat album URL: {pillar_id}"
        )
    if query["__biz"][0] != account.get("biz_id"):
        raise CollectionConfigError(
            f"Collection belongs to a different Official Account: {account_key}/{pillar_id}"
        )
    if "token" in query or "access_token" in query:
        raise CollectionConfigError("Collection URLs must not contain access tokens")
    return config, account, collection


def resolve_profile_card_path(account_key: str,
                              config_path: str | Path | None = None) -> Path:
    config = load_collection_config(config_path)
    account = config["accounts"].get(account_key)
    if not account:
        raise CollectionConfigError(f"Unknown collection account key: {account_key}")
    relative = Path(account.get("profile_card_template", ""))
    if not relative.parts or relative.is_absolute():
        raise CollectionConfigError(f"Invalid profile-card template path for {account_key}")
    target = (ROOT / relative).resolve()
    data_root = (ROOT / "data").resolve()
    if not target.is_relative_to(data_root):
        raise CollectionConfigError("Profile-card template must be saved under the gitignored data/ directory")
    return target


def build_publication_footer(account_key: str, pillar_id: str,
                             config_path: str | Path | None = None) -> tuple[str, dict]:
    _, account, collection = resolve_collection(account_key, pillar_id, config_path)
    album_url = html.escape(collection["url"], quote=True)
    collection_name = html.escape(collection["name"])
    footer = (
        '<section style="margin:30px 0 18px;padding:16px 14px;'
        'border-top:1px solid #e6ebe8;border-bottom:1px solid #e6ebe8;'
        'text-align:center;line-height:1.8;">'
        '<p style="margin:0 0 6px;color:#68736e;font-size:13px;">继续阅读本专题</p>'
        f'<p style="margin:0;"><a href="{album_url}" '
        'style="color:#18785f;text-decoration:none;font-size:15px;font-weight:600;">'
        f'查看「{collection_name}」合集 →</a></p>'
        '</section>'
    )
    card_path = resolve_profile_card_path(account_key, config_path)
    card_present = card_path.is_file()
    if card_present:
        card_html = card_path.read_text(encoding="utf-8").strip()
        if PROFILE_CARD_CLASS not in card_html:
            raise CollectionConfigError(
                f"Saved profile-card template is missing .{PROFILE_CARD_CLASS}: {card_path}"
            )
        if re.search(r"<\\s*script|\\son[a-z]+\\s*=|javascript:", card_html, flags=re.IGNORECASE):
            raise CollectionConfigError("Profile-card template contains active script/event markup")
        footer += card_html
    return footer, {
        "account_key": account_key,
        "account_display_name": account.get("display_name"),
        "pillar_id": pillar_id,
        "collection_name": collection["name"],
        "collection_url": collection["url"],
        "profile_card_present": card_present,
        "profile_card_path": str(card_path),
    }



def ensure_publication_footer(article_html: str, account_key: str, pillar_id: str,
                              config_path: str | Path | None = None) -> tuple[str, dict]:
    """Guarantee one correct account-specific album link and native profile card."""
    footer, details = build_publication_footer(account_key, pillar_id, config_path)
    if not details["profile_card_present"]:
        raise CollectionConfigError(
            f"Native profile card has not been captured for account {account_key}; "
            f"run browser_control.py extract-profile-card --account {account_key}"
        )

    _, account, collection = resolve_collection(account_key, pillar_id, config_path)
    album_match = re.search(r"[?&]album_id=([^&#]+)", collection["url"])
    album_id = album_match.group(1) if album_match else ""
    has_album = bool(album_id and album_id in article_html)
    has_account_biz = account.get("biz_id", "") in article_html
    card_count = article_html.count(PROFILE_CARD_CLASS)

    if has_album or card_count:
        if has_album and article_html.count(album_id) == 1 and has_account_biz and card_count == 1:
            return article_html, details
        raise CollectionConfigError(
            "Article already contains a partial, duplicate, or cross-account footer; "
            "refusing to append another one."
        )

    closing_body = re.search(r"</body\s*>", article_html, flags=re.IGNORECASE)
    if closing_body:
        result = article_html[:closing_body.start()] + footer + article_html[closing_body.start():]
    else:
        result = article_html.rstrip() + footer
    return result, details
