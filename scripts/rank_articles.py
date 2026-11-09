from __future__ import annotations
import argparse,json,math
from datetime import datetime,timezone
try:
    from .common import ROOT,parse_datetime,read_json,resolve_run_dir,write_json
except ImportError:
    from common import ROOT,parse_datetime,read_json,resolve_run_dir,write_json
KEYWORDS={"ai":["artificial intelligence","agent","llm","language model","deep learning","foundation model","人工智能","大模型","智能体"],
"research":["paper","study","research","arxiv","nature","science","experiment","dataset","论文","研究","实验"],
"technology":["chip","semiconductor","robot","quantum","computing","energy","battery","芯片","半导体","机器人","量子","电池"]}
def score(item:dict,now:datetime)->tuple[float,dict]:
    dt=parse_datetime(item.get("published_at"));age=max(0.0,(now-dt).total_seconds()/3600) if dt else 72.0
    freshness=math.exp(-age/36.0) if dt else 0.15;trust=max(0.0,min(1.0,float(item.get("source_trust",0.6))))
    text=(item.get("title","")+" "+item.get("summary","")).lower()
    matches=[k for group in KEYWORDS.values() for k in group if k.lower() in text]
    relevance=min(1.0,len(set(matches))/5.0);depth=min(1.0,len(item.get("summary",""))/900.0)
    value=0.38*freshness+0.35*trust+0.20*relevance+0.07*depth
    return round(value,4),{"freshness":round(freshness,3),"source_trust":round(trust,3),"keyword_relevance":round(relevance,3),"summary_depth":round(depth,3),"matched_terms":matches[:12]}
def main()->int:
    p=argparse.ArgumentParser(description="Rank deduplicated news items");p.add_argument("--run-dir",required=True);p.add_argument("--editorial-config",default=str(ROOT/"config/editorial.json"));a=p.parse_args()
    run=resolve_run_dir(a.run_dir);cfg=read_json(a.editorial_config,default={});data=read_json(run/"deduplicated.json");now=datetime.now(timezone.utc);ranked=[]
    for item in data.get("records",[]):
        value,parts=score(item,now);item["score"]=value;item["score_breakdown"]=parts
        if value>=float(cfg.get("min_score",0.0)):ranked.append(item)
    ranked.sort(key=lambda x:(x["score"],x.get("published_at") or ""),reverse=True);ranked=ranked[:int(cfg.get("max_candidates",80))]
    selected=ranked[:int(cfg.get("top_n",8))]
    write_json(run/"ranked.json",{"ranked":ranked,"selected":selected,"count":len(ranked)})
    lines=["# 今日选题简报","",f"- 生成时间（UTC）：{now.isoformat()}",f"- 候选：{len(ranked)}；建议选题：{len(selected)}","","## 建议选题"]
    for i,x in enumerate(selected,1):
        lines += [f"### {i}. {x['title']}",f"- 评分：{x['score']}；来源可信度：{x['source_trust']}",f"- 来源：{x['source_name']}（{x['source_id']}）",f"- 发布时间：{x.get('published_at') or '未知'}",f"- 链接：{x['canonical_url']}",f"- 摘要：{x.get('summary','')[:800]}",f"- 评分解释：{json.dumps(x['score_breakdown'],ensure_ascii=False)}","- 编辑任务：核对原始来源；区分已确认事实、作者观点和不确定内容；禁止补写来源中没有的数据。",""]
    (run/"editorial_brief.md").write_text("\n".join(lines),encoding="utf-8")
    print(json.dumps({"ranked":len(ranked),"selected":len(selected),"brief":str(run/"editorial_brief.md")},ensure_ascii=False,indent=2));return 0
if __name__=="__main__":raise SystemExit(main())
