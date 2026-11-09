import unittest
from scripts.collect_sources import _feed_items,_json_feed
class FeedTests(unittest.TestCase):
    def test_atom_feed(self):
        xml=b'''<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>AI research update</title><link href="https://example.org/paper"/><summary>Abstract &amp; details</summary><published>2026-11-09T01:00:00Z</published></entry></feed>'''
        items=_feed_items(xml,{"id":"arxiv","name":"arXiv","type":"atom","trust":0.9})
        self.assertEqual(len(items),1);self.assertEqual(items[0]["url"],"https://example.org/paper");self.assertIn("Abstract",items[0]["summary"])
    def test_json_feed(self):
        items=_json_feed(b'{"items":[{"title":"Title","url":"https://e.test/a","content_text":"Body","date_published":"2026-11-09T00:00:00Z"}]}',{"id":"json","name":"Feed"})
        self.assertEqual(items[0]["title"],"Title");self.assertEqual(items[0]["source_type"],"json")
if __name__=="__main__":unittest.main()
