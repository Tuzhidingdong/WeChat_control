"""Deterministic safety and idempotency helpers for WeChat draft delivery."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


class DeliverySafetyError(RuntimeError):
    """A draft cannot be submitted safely."""


class DeliveryOutcomeUnknown(DeliverySafetyError):
    """The remote service may have accepted a draft; reconcile before retrying."""


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalized_asset_url(value: str) -> str:
    value = html.unescape(value.strip())
    if value.startswith("//"):
        value = "https:" + value
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return ""
    # CDN query strings can be signed/rotated; host + path identifies the media object.
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))


def extract_body_image_urls(article_html: str) -> set[str]:
    urls: set[str] = set()
    for match in re.finditer(r"<img\\b([^>]*)>", article_html or "", re.IGNORECASE):
        attrs = match.group(1)
        src = re.search(r"""\\bsrc\\s*=\\s*["']([^"']+)["']""", attrs, re.IGNORECASE)
        if src:
            normalized = _normalized_asset_url(src.group(1))
            if normalized:
                urls.add(normalized)
        srcset = re.search(r"""\\bsrcset\\s*=\\s*["']([^"']+)["']""", attrs, re.IGNORECASE)
        if srcset:
            for candidate in srcset.group(1).split(","):
                normalized = _normalized_asset_url(candidate.strip().split()[0])
                if normalized:
                    urls.add(normalized)
    return urls


def validate_cover_is_not_in_body(
    *,
    cover_file_id: str | int,
    cover_cdn_url: str,
    article_html: str,
) -> None:
    """Reject a cover reused as an in-body image, by CDN identity or file ID."""
    if not cover_file_id or not cover_cdn_url:
        raise DeliverySafetyError("Cover requires both a WeChat file ID and CDN URL.")
    cover_url = _normalized_asset_url(cover_cdn_url)
    if not cover_url:
        raise DeliverySafetyError("Cover CDN URL is not a valid HTTP(S) URL.")
    body_urls = extract_body_image_urls(article_html)
    if cover_url in body_urls:
        raise DeliverySafetyError("Cover CDN asset is also referenced by a body <img>.")
    # Also catch a body image whose URL embeds the media file ID under another CDN path.
    file_id = str(cover_file_id).strip()
    for match in re.finditer(r"<img\\b([^>]*)>", article_html or "", re.IGNORECASE):
        attrs = html.unescape(match.group(1))
        if file_id and re.search(r"(?<![A-Za-z0-9])" + re.escape(file_id) + r"(?![A-Za-z0-9])", attrs):
            raise DeliverySafetyError("Cover WeChat file ID is referenced by a body <img>.")


def build_delivery_fingerprint(account_key: str, articles: list[dict], update_appmsgid=None) -> str:
    material = {
        "account": account_key,
        "update_appmsgid": str(update_appmsgid) if update_appmsgid is not None else None,
        "articles": [
            {
                "slot": article.get("slot", index + 1),
                "title": article.get("title", ""),
                "body_sha256": sha256_text(article.get("html_body", article.get("content", ""))),
                "cover_file_id": str(article.get("file_id", "")),
                "cover_cdn_url": _normalized_asset_url(article.get("cdn_url", "")),
                "pillar_id": article.get("pillar_id", ""),
                "doi": article.get("doi", ""),
            }
            for index, article in enumerate(articles)
        ],
    }
    encoded = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(encoded)


class DraftDeliveryLedger:
    """Atomic local ledger. Ambiguous submissions are never blindly repeated."""

    def __init__(self, path: str | Path = "data/runtime/draft_delivery_ledger.json"):
        self.path = Path(path)

    def _read(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "deliveries": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DeliverySafetyError(f"Draft delivery ledger is unreadable: {self.path}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("deliveries"), dict):
            raise DeliverySafetyError(f"Draft delivery ledger has an invalid structure: {self.path}")
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\\n") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def begin(self, account_key: str, fingerprint: str, details: dict | None = None) -> dict:
        data = self._read()
        key = f"{account_key}:{fingerprint}"
        existing = data["deliveries"].get(key)
        if existing:
            state = existing.get("state")
            if state in {"SUBMITTING", "OUTCOME_UNKNOWN"}:
                raise DeliveryOutcomeUnknown(
                    f"Previous draft submission for {account_key} has state {state}; "
                    "inspect the WeChat draft box and reconcile this delivery before retrying."
                )
            if state in {"DRAFT_CREATED", "COLLECTION_PENDING", "DELIVERY_COMPLETE"}:
                return {"existing": True, "record": existing, "key": key}
        record = {
            "account_key": account_key,
            "fingerprint": fingerprint,
            "state": "SUBMITTING",
            "details": details or {},
        }
        data["deliveries"][key] = record
        self._write(data)
        return {"existing": False, "record": record, "key": key}

    def transition(self, key: str, state: str, **fields) -> dict:
        data = self._read()
        if key not in data["deliveries"]:
            raise DeliverySafetyError(f"Unknown delivery ledger key: {key}")
        record = data["deliveries"][key]
        record.update(fields)
        record["state"] = state
        self._write(data)
        return record
