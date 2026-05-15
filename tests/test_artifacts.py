import json
import os
import tempfile
import unittest
from datetime import date, datetime

from email_to_wechat.artifacts import RunArtifactWriter
from email_to_wechat.models import ColumnDigest, ColumnSection, SourceCandidate


class ArtifactTests(unittest.TestCase):
    def test_market_snapshot_artifact_excludes_market_tagged_knowledge_cards(self):
        digest = ColumnDigest(
            title="AI、金钱与碳基生物｜测试",
            issue="2026-05-18",
            date=None,
            intro="测试",
            sections=[ColumnSection("ai", "AI", ""), ColumnSection("money", "金钱", ""), ColumnSection("carbon", "碳基", "")],
            source="multi-source",
            original_message_id="issue:2026-05-18",
        )
        raw = [
            SourceCandidate(
                "knowledge_cards",
                "纳指知识卡",
                "解释市场概念。",
                "",
                datetime(2026, 5, 18),
                8,
                "money",
                section_hint="money",
                topic_tags=["market"],
                evergreen=True,
                content_type="knowledge",
            ),
            SourceCandidate(
                "money_market",
                "QQQ 市场快照",
                "市场数据。",
                "https://example.com/qqq",
                datetime(2026, 5, 18),
                30,
                "money",
                section_hint="money",
                topic_tags=["market"],
                content_type="market_snapshot",
            ),
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            run_dir = RunArtifactWriter(temp_dir).write_column_run(
                "2026-05-18",
                date(2026, 5, 15),
                date(2026, 5, 18),
                raw,
                raw,
                digest,
                "<p>test</p>",
            )
            with open(os.path.join(run_dir, "market_snapshot.json"), encoding="utf-8") as handle:
                market_snapshot = json.load(handle)
            with open(os.path.join(run_dir, "knowledge_cards.json"), encoding="utf-8") as handle:
                knowledge_cards = json.load(handle)

        self.assertEqual([item["title"] for item in market_snapshot["items"]], ["QQQ 市场快照"])
        self.assertEqual([item["title"] for item in knowledge_cards["items"]], ["纳指知识卡"])


if __name__ == "__main__":
    unittest.main()
