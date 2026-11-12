import json,tempfile,unittest,sys
from pathlib import Path
from scripts.render_wechat import render
from scripts.preflight import main as preflight_main
class RendererTests(unittest.TestCase):
    def test_renderer_escapes_unsafe_markup_and_keeps_inline_styles(self):
        output=render("# Page title\n\n## Heading\n\n<script>alert(1)</script> **bold**")
        self.assertIn("font-size:20px",output);self.assertIn("&lt;script&gt;",output);self.assertIn("<strong>bold</strong>",output)
    def test_preflight_passes_local_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/"assets").mkdir();(root/"assets"/"body.png").write_bytes(b"png");(root/"cover.jpg").write_bytes(b"jpg")
            (root/"article.html").write_text('<section><p>Body with <a href="https://source.example">source</a>.</p><img src="" data-local-path="assets/body.png"/></section>',encoding="utf-8")
            (root/"metadata.json").write_text(json.dumps({"title":"A useful AI research update","author":"Editor","digest":"A short summary.","cover_image":"cover.jpg"}),encoding="utf-8")
            old=sys.argv
            try:
                sys.argv=["preflight.py",str(root/"article.html"),"--metadata",str(root/"metadata.json"),"--report",str(root/"result.json")]
                self.assertEqual(preflight_main(),0)
            finally:sys.argv=old
    def test_preflight_blocks_template_placeholders(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/"a.html").write_text("<p>请根据来源撰写中文稿。待编辑</p>",encoding="utf-8")
            (root/"metadata.json").write_text(json.dumps({"title":"待编辑"}),encoding="utf-8")
            old=sys.argv
            try:
                sys.argv=["preflight.py",str(root/"a.html"),"--metadata",str(root/"metadata.json")]
                self.assertEqual(preflight_main(),1)
            finally:sys.argv=old
if __name__=="__main__":unittest.main()
