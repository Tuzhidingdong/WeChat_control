import unittest
from datetime import datetime, timezone
from scripts.rank_articles import evaluate_relevance, score, build_cta_url

class EditorialStrategyTests(unittest.TestCase):
    def setUp(self):
        self.strategy={"content_pillars":[{"id":"computational_chemistry","name":"计算化学","weight":1,"keywords":["DFT","AIMD","CP2K","计算化学"]},{"id":"scientific_ml","name":"科学机器学习","weight":1,"keywords":["MACE","DeepMD","机器学习势"]}]}
    def test_relevant_topic_matches_pillar(self):
        result=evaluate_relevance({"title":"DFT and AIMD with CP2K","summary":"计算化学"},self.strategy)
        self.assertGreater(result["website_relevance"],0)
        self.assertEqual(result["matched_pillars"][0]["id"],"computational_chemistry")
    def test_unrelated_consumer_ai_has_zero_relevance(self):
        result=evaluate_relevance({"title":"New chatbot for social media","summary":"smartphone app"},self.strategy)
        self.assertEqual(result["website_relevance"],0)
    def test_score_prefers_relevance(self):
        now=datetime.now(timezone.utc)
        related,_=score({"title":"MACE machine learning potentials","summary":"materials simulation","source_trust":0.9},now,self.strategy)
        unrelated,_=score({"title":"Consumer chatbot","summary":"social media app","source_trust":0.9},now,self.strategy)
        self.assertGreater(related,unrelated)
    def test_cta_uses_utm_parameters(self):
        url=build_cta_url({"url":"https://www.aequoai.com/","utm_source":"wechat"},"source 01")
        self.assertIn("utm_source=wechat",url);self.assertIn("utm_content=source-01",url)
if __name__=="__main__":unittest.main()
