from __future__ import annotations
import json
import math
import random
from datetime import datetime
from pathlib import Path

TAXONOMY_FILE = Path("config/topics_taxonomy.json")
ANALYTICS_DIR = Path("data/analytics")
EDITORIAL_DIR = Path("data/editorial")

COLLECTION_PILLAR_MAP = {
    "literature_translation": "literature_manuscript",
    "github_opensource": "scientific_agents",
    "global_tech_news": "industrial_rd",
    "domestic_science_news": "research_data",
    "policy_interpretation": "research_data",
    "academic_gossip_trends": "literature_manuscript",
    "scientific_agents": "scientific_agents",
    "computational_chemistry": "computational_chemistry",
    "multiscale_simulation": "multiscale_simulation",
    "scientific_ml": "scientific_ml",
    "research_data": "research_data",
    "literature_manuscript": "literature_manuscript",
    "industrial_rd": "industrial_rd",
}

def load_taxonomy() -> dict:
    if not TAXONOMY_FILE.exists():
        raise FileNotFoundError(f"Missing {TAXONOMY_FILE}")
    return json.loads(TAXONOMY_FILE.read_text(encoding="utf-8"))

def calculate_ucb_score(tag: str, tag_type: str, weights_data: dict, total_rounds: int, c: float = 1.414) -> float:
    stats = weights_data.get(tag_type, {}).get(tag, {"impressions": 0, "avg_reward": 0.5})
    n = max(stats.get("impressions", 0), 1)
    mean_reward = stats.get("avg_reward", 0.5)
    # Upper Confidence Bound formula
    exploration = c * math.sqrt(math.log(max(total_rounds, 2)) / n)
    return mean_reward + exploration

def generate_daily_editorial_plan(account_key: str = "guoke_lowcarbon", day_index: int | None = None) -> dict:
    taxonomy = load_taxonomy()
    pillars = taxonomy["pillars"]
    weights = taxonomy.get("tag_weights", {})
    total_rounds = sum(
        sum(v.get("impressions", 0) for v in category.values())
        for category in weights.values()
    ) or 10

    today = datetime.now()
    if day_index is None:
        day_index = today.timetuple().tm_yday

    # 1. Select Header Pillar (Modulo 6 rotation across the 6 pillars)
    header_pillar_idx = day_index % len(pillars)
    header_pillar = pillars[header_pillar_idx]

    # 2. Select 3 Secondary Pillars from the remaining 5
    remaining_pillars = [p for i, p in enumerate(pillars) if i != header_pillar_idx]
    # Pick 3 different pillars
    secondary_pillars = random.sample(remaining_pillars, 3)

    selected_slots = []

    # Slot 1: Header
    best_domain = max(header_pillar["domain_tags"], key=lambda t: calculate_ucb_score(t, "domain_tags", weights, total_rounds))
    best_angle = max(header_pillar["angle_tags"], key=lambda t: calculate_ucb_score(t, "angle_tags", weights, total_rounds))
    best_syntax = max(header_pillar["headline_syntaxes"], key=lambda t: calculate_ucb_score(t, "headline_syntaxes", weights, total_rounds))
    best_sentiment = max(header_pillar["sentiment_archetypes"], key=lambda t: calculate_ucb_score(t, "sentiment_archetypes", weights, total_rounds))

    selected_slots.append({
        "slot": 1,
        "type": "header",
        "pillar_id": header_pillar["id"],
        "collection_pillar_id": COLLECTION_PILLAR_MAP.get(header_pillar["id"], "literature_manuscript"),
        "pillar_name": header_pillar["name"],
        "domain_tag": best_domain,
        "angle_tag": best_angle,
        "headline_syntax": best_syntax,
        "sentiment_archetype": best_sentiment,
        "target_word_count": 2800,
        "cover_ratio": "2.35:1",
        "has_math_cards": header_pillar["id"] in ["literature_translation", "github_opensource"]
    })

    # Slots 2, 3, 4: Secondary
    for i, pillar in enumerate(secondary_pillars, start=2):
        s_domain = max(pillar["domain_tags"], key=lambda t: calculate_ucb_score(t, "domain_tags", weights, total_rounds))
        s_angle = max(pillar["angle_tags"], key=lambda t: calculate_ucb_score(t, "angle_tags", weights, total_rounds))
        s_syntax = max(pillar["headline_syntaxes"], key=lambda t: calculate_ucb_score(t, "headline_syntaxes", weights, total_rounds))
        s_sentiment = max(pillar["sentiment_archetypes"], key=lambda t: calculate_ucb_score(t, "sentiment_archetypes", weights, total_rounds))

        selected_slots.append({
            "slot": i,
            "type": "secondary",
            "pillar_id": pillar["id"],
            "collection_pillar_id": COLLECTION_PILLAR_MAP.get(pillar["id"], "research_data"),
            "pillar_name": pillar["name"],
            "domain_tag": s_domain,
            "angle_tag": s_angle,
            "headline_syntax": s_syntax,
            "sentiment_archetype": s_sentiment,
            "target_word_count": 1200,
            "cover_ratio": "1:1",
            "has_math_cards": False
        })

    plan = {
        "date": today.strftime("%Y-%m-%d"),
        "account_key": account_key,
        "total_articles": 4,
        "header_pillar": header_pillar["name"],
        "slots": selected_slots
    }

    EDITORIAL_DIR.mkdir(parents=True, exist_ok=True)
    plan_file = EDITORIAL_DIR / f"plan_{today.strftime('%Y%m%d')}.json"
    plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[TopicRotator] Daily Plan generated: {plan_file}")
    return plan


def select_daily_bundle(k_sub: int = 3, account_key: str = "guoke_lowcarbon") -> list[dict]:
    """Compatibility wrapper used by the daily-draft pipeline."""
    if k_sub < 1 or k_sub > 3:
        raise ValueError("The current daily bundle supports one header plus one to three secondary articles.")
    plan = generate_daily_editorial_plan(account_key=account_key)
    slots = plan.get("slots", [])
    return slots[:k_sub + 1]


if __name__ == "__main__":
    p = generate_daily_editorial_plan()
    print(json.dumps(p, ensure_ascii=False, indent=2))
