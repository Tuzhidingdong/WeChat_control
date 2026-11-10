"""Literature Harvester & Structured Asset Extractor
Inspired by chem-literature:
- Discovers authentic latest papers (2024-2026) in chemistry, materials, and battery sciences.
- Penetrates publisher pages via headless browser (supporting WebVPN sessions or direct access).
- Extracts structured paper assets: Metadata, Sections, High-Res Figures, and Original Captions.
- Saves local figures and exports a ready-to-typeset paper_bundle.json.
"""
from __future__ import annotations
import sys
import os
import re
import json
import time
import requests
from pathlib import Path
from typing import Optional, Dict, Any, List
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding='utf-8')

USER_EDGE_EXE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not os.path.exists(USER_EDGE_EXE):
    USER_EDGE_EXE = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"

class LiteratureHarvester:
    def __init__(self, cache_dir: str = "data/literature_cache"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.headers = {"User-Agent": "ChemLiteratureHarvester/2.0"}

    @staticmethod
    def safe_filename(doi: str) -> str:
        return re.sub(r"[^\w\-]+", "_", doi.strip())[:80]

    def discover_top_paper(self, query: str = "solid state lithium battery interface nucleation", year_start: int = 2024, year_end: int = 2026) -> Optional[dict]:
        """Discovers the top original research publication matching query."""
        print(f"[*] Discovering literature for topic: '{query}' ({year_start}-{year_end})...")
        url = "https://api.openalex.org/works"
        params = {
            "search": query,
            "filter": f"publication_year:{year_start}-{year_end},type:article,is_oa:true",
            "per_page": 10,
            "sort": "cited_by_count:desc"
        }
        try:
            resp = requests.get(url, params=params, headers=self.headers, timeout=20)
            if resp.status_code != 200:
                print(f"[!] OpenAlex API status: {resp.status_code}")
                return None
            works = resp.json().get("results", [])
            for w in works:
                title = w.get("title") or ""
                # Filter out reviews and meeting abstracts
                if any(k in title.lower() for k in ["review", "meeting abstract", "perspective", "retraction"]):
                    continue
                doi = (w.get("doi") or "").replace("https://doi.org/", "").strip()
                if not doi:
                    continue
                
                src = (w.get("primary_location") or {}).get("source") or {}
                journal = src.get("display_name") or "Top Scientific Journal"
                oa_url = (w.get("open_access") or {}).get("oa_url") or f"https://doi.org/{doi}"
                
                authors = [a.get("author", {}).get("display_name") for a in w.get("authorships", []) if a.get("author")]
                insts = [a.get("institutions", [{}])[0].get("display_name") for a in w.get("authorships", []) if a.get("institutions")]
                
                return {
                    "doi": doi,
                    "title": title,
                    "journal": journal,
                    "year": w.get("publication_year"),
                    "cited_by_count": w.get("cited_by_count", 0),
                    "url": oa_url,
                    "authors": authors[:5],
                    "institutions": insts[:3]
                }
        except Exception as e:
            print(f"[!] Error during discovery: {e}")
            return None
        return None

    def harvest_paper_assets(self, paper_info: dict, max_figures: int = 4) -> dict:
        """Navigates to paper page, lazy-scrolls DOM, and captures structured figures + text."""
        doi = paper_info["doi"]
        sid = self.safe_filename(doi)
        paper_dir = self.cache_dir / sid
        figs_dir = paper_dir / "figures"
        figs_dir.mkdir(parents=True, exist_ok=True)
        
        target_url = paper_info["url"]
        # If URL ends with .pdf, strip it to get the HTML full-text landing page
        if target_url.endswith('.pdf'):
            target_url = re.sub(r'(\.pdf|_reference\.pdf)$', '', target_url)
        # Prefer direct DOI landing page
        if paper_info.get("doi"):
            target_url = f"https://doi.org/{paper_info['doi']}"
        print(f"\n[*] Harvesting structured assets for: {paper_info['title']}")
        print(f"[*] Navigating to: {target_url}")

        bundle = {
            "meta": paper_info,
            "figures": [],
            "abstract": "",
            "sections": []
        }

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1600, "height": 1200})
            
            try:
                page.goto(target_url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                
                # 1. Progressive lazy scroll across the full document to load images
                print("[*] Executing DOM lazy scroll to resolve high-res figures...")
                page.evaluate("""async () => {
                    const total = Math.min(document.body.scrollHeight || 15000, 35000);
                    for (let y = 0; y <= total; y += 800) {
                        window.scrollTo(0, y);
                        await new Promise(r => setTimeout(r, 80));
                    }
                    window.scrollTo(0, 0);
                }""")
                page.wait_for_timeout(2000)
                
                # 2. Extract abstract and section headers
                text_info = page.evaluate("""() => {
                    const absEl = document.querySelector('#Abs1-content, .c-article-section__content, .abstract, [data-test="abstract-content"]');
                    const abs = absEl ? absEl.innerText.trim() : '';
                    
                    const sections = Array.from(document.querySelectorAll('section, .c-article-section')).map(s => {
                        const h = s.querySelector('h2, h3');
                        const p = Array.from(s.querySelectorAll('p')).map(el => el.innerText.trim()).filter(Boolean);
                        return {
                            title: h ? h.innerText.trim() : '',
                            paragraphs: p
                        };
                    }).filter(s => s.title && s.paragraphs.length > 0);
                    
                    return { abstract: abs, sections: sections.slice(0, 5) };
                }""")
                
                bundle["abstract"] = text_info.get("abstract", "")
                bundle["sections"] = text_info.get("sections", [])
                
                # Dismiss cookie banners / backdrops to prevent gray overlays
                page.evaluate("""() => {
                    const selectors = ['#onetrust-consent-sdk', '.cc-banner', '.overlay', '[id*="cookie"]', '.cookie-banner'];
                    selectors.forEach(s => {
                        document.querySelectorAll(s).forEach(el => el.remove());
                    });
                }""")
                page.wait_for_timeout(500)
                
                # 3. Capture high-res figures and extract exact captions
                fig_locators = page.locator('figure').all()
                print(f"[*] Located {len(fig_locators)} figure elements in DOM.")
                
                fig_idx = 0
                for f_el in fig_locators:
                    if fig_idx >= max_figures:
                        break
                    
                    img = f_el.locator('img').first
                    cap = f_el.locator('figcaption').first
                    
                    if img.count() == 0 or cap.count() == 0:
                        continue
                    
                    f_el.scroll_into_view_if_needed()
                    page.wait_for_timeout(500)
                    
                    cap_text = cap.inner_text().strip()
                    fig_num = f"Figure {fig_idx + 1}"
                    # Match Fig number if present
                    m_fig = re.match(r'^(Fig(?:ure)?\.?\s*\d+)', cap_text, re.I)
                    if m_fig:
                        fig_num = m_fig.group(1)
                    
                    out_img_path = figs_dir / f"fig_{fig_idx + 1}.png"
                    downloaded = False
                    
                    # Method A: Try direct publisher CDN high-res asset download (pure, unshaded)
                    try:
                        raw_src = img.get_attribute("src") or ""
                        source_el = f_el.locator('source').first
                        if source_el.count() > 0:
                            raw_src = source_el.get_attribute("srcset") or raw_src
                        
                        if raw_src:
                            if raw_src.startswith("//"):
                                raw_src = "https:" + raw_src
                            full_res_url = re.sub(r'/lw\d+/', '/full/', raw_src)
                            full_res_url = re.sub(r'\?as=webp.*$', '', full_res_url)
                            
                            img_resp = requests.get(full_res_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                            if img_resp.status_code == 200 and len(img_resp.content) > 20000:
                                out_img_path.write_bytes(img_resp.content)
                                downloaded = True
                                print(f"  [+] Direct high-res downloaded {fig_num}: {out_img_path.name} ({len(img_resp.content)} bytes)")
                    except Exception as err:
                        print(f"  [!] Direct asset download error: {err}")
                    
                    # Method B: Fallback to DOM screenshot if direct download unavailable
                    if not downloaded:
                        try:
                            img.screenshot(path=str(out_img_path))
                            if out_img_path.stat().st_size > 20000:
                                downloaded = True
                                print(f"  [+] Captured DOM screenshot {fig_num}: {out_img_path.name} ({out_img_path.stat().st_size} bytes)")
                        except Exception as err:
                            print(f"  [!] Failed to screenshot figure: {err}")
                    
                    if downloaded:
                        fig_idx += 1
                        bundle["figures"].append({
                            "fig_id": fig_idx,
                            "label": fig_num,
                            "local_path": str(out_img_path),
                            "en_caption": cap_text
                        })

            finally:
                browser.close()

        # Save bundle manifest
        bundle_file = paper_dir / "paper_bundle.json"
        bundle_file.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[+] Saved structured paper bundle to: {bundle_file}")
        return bundle

if __name__ == "__main__":
    harvester = LiteratureHarvester()
    # Test on a prominent solid state lithium interface paper
    paper = harvester.discover_top_paper("solid state lithium battery interface dendrite nucleation")
    if paper:
        b = harvester.harvest_paper_assets(paper, max_figures=3)
        print(f"\nHarvest summary: {len(b['figures'])} figures, abstract len: {len(b['abstract'])}")
    else:
        print("[!] No paper found.")
