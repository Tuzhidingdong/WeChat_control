from __future__ import annotations
import argparse,json,subprocess,sys
try:from .common import ROOT,resolve_run_dir
except ImportError:from common import ROOT,resolve_run_dir
def run_step(script:str,*args:str)->None:
    command=[sys.executable,str(ROOT/"scripts"/script),*args];print("\n$ "+" ".join(command),flush=True)
    result=subprocess.run(command,cwd=ROOT)
    if result.returncode!=0:raise RuntimeError(f"Step {script} failed with exit code {result.returncode}")
def main()->int:
    p=argparse.ArgumentParser(description="Prepare a daily AI/science news article workspace")
    p.add_argument("--run-dir");p.add_argument("--sources-config",default=str(ROOT/"config/sources.json"));p.add_argument("--editorial-config",default=str(ROOT/"config/editorial.json"))
    p.add_argument("--prepare-only",action="store_true",help="Stop after source-backed article workspace preparation (default)");a=p.parse_args();run=resolve_run_dir(a.run_dir)
    try:
        run_step("collect_sources.py","--config",a.sources_config,"--output",str(run))
        run_step("deduplicate.py","--run-dir",str(run))
        run_step("rank_articles.py","--run-dir",str(run),"--editorial-config",a.editorial_config)
        run_step("compose_article.py","--run-dir",str(run))
    except RuntimeError as exc:print(str(exc),file=sys.stderr);return 2
    print(json.dumps({"state":"needs_agent_composition","run_dir":str(run),"next":"Agent should read editorial_brief.md + sources.json, write article.md and metadata.json; then render and preflight. No WeChat action has been performed."},ensure_ascii=False,indent=2));return 0
if __name__=="__main__":raise SystemExit(main())
