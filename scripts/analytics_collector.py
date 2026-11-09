from __future__ import annotations
import json
import time
from datetime import datetime
from pathlib import Path

TAXONOMY_FILE = Path("config/topics_taxonomy.json")
ANALYTICS_DIR = Path("data/analytics")

def update_tag_stats(category: str, tag: str, reward: float, taxonomy: dict):
    cat_weights = taxonomy["tag_weights"].setdefault(category, {})
    tag_stat = cat_weights.setdefault(tag, {"impressions": 0, "avg_reward": 0.5, "rewards_history": []})
    
    n = tag_stat["impressions"]
    prev_avg = tag_stat["avg_reward"]
    # Incremental average update
    new_avg = (prev_avg * n + reward) / (n + 1)
    
    tag_stat["impressions"] = n + 1
    tag_stat["avg_reward"] = round(new_avg, 4)
    tag_stat["rewards_history"].append(round(reward, 4))
    if len(tag_stat["rewards_history"]) > 30:
        tag_stat["rewards_history"].pop(0)

def ingest_performance_record(
    article_title: str,
    domain_tag: str,
    angle_tag: str,
    headline_syntax: str,
    sentiment_archetype: str,
    reads: int,
    finish_rate: float,
    shares: int,
    new_followers: int
) -> dict:
    ANALYTICS_DIR.mkdir(parents=True, exist_ok=True)
    
    # Normalized score between 0.0 and 1.0
    # Finish rate benchmark 0.40 -> 1.0; Shares benchmark 50 -> 1.0; Reads benchmark 2000 -> 1.0
    r_reads = min(reads / 2000.0, 1.0)
    r_finish = min(finish_rate / 0.50, 1.0)
    r_shares = min(shares / 50.0, 1.0)
    r_foll = min(new_followers / 20.0, 1.0)

    composite_reward = (
        0.25 * r_reads +
        0.35 * r_finish +
        0.25 * r_shares +
        0.15 * r_foll
    )

    record = {
        "timestamp": datetime.now().isoformat(),
        "title": article_title,
        "tags": {
            "domain_tag": domain_tag,
            "angle_tag": angle_tag,
            "headline_syntax": headline_syntax,
            "sentiment_archetype": sentiment_archetype
        },
        "metrics": {
            "reads": reads,
            "finish_rate": finish_rate,
            "shares": shares,
            "new_followers": new_followers
        },
        "composite_reward": round(composite_reward, 4)
    }

    # Log to jsonl
    log_file = ANALYTICS_DIR / "performance_log.jsonl"
    with log_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # Update taxonomy weights
    if TAXONOMY_FILE.exists():
        tax = json.loads(TAXONOMY_FILE.read_text(encoding="utf-8"))
        update_tag_stats("domain_tags", domain_tag, composite_reward, tax)
        update_tag_stats("angle_tags", angle_tag, composite_reward, tax)
        update_tag_stats("headline_syntaxes", headline_syntax, composite_reward, tax)
        update_tag_stats("sentiment_archetypes", sentiment_archetype, composite_reward, tax)
        TAXONOMY_FILE.write_text(json.dumps(tax, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[Analytics] Updated tag weights for '{domain_tag}' with reward {composite_reward:.4f}")

    return record

if __name__ == "__main__":
    # Test record ingestion
    res = ingest_performance_record(
        article_title="打破经典成核假说：AI与微观模拟重塑晶体成核动力学认知",
        domain_tag="固态锂电/钠电",
        angle_tag="顶刊原理解析",
        headline_syntax="反直觉颠覆式",
        sentiment_archetype="前沿崇拜",
        reads=1280,
        finish_rate=0.42,
        shares=38,
        new_followers=15
    )
    print("Test Record:", json.dumps(res, ensure_ascii=False, indent=2))
