import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app

SOURCE = {"name": "A", "zone": "monde"}


def article(link, source="A", title="Titre", date=1_000_000):
    return {"link": link, "source": source, "title": title, "date": date}


class AppTest(unittest.TestCase):
    def test_canonical_retire_le_suivi(self):
        self.assertEqual(app.canonical("https://Ex.org/a?utm_source=x&id=2&xtor=RSS-1#top"),
                         "https://ex.org/a?id=2")

    def test_meme_url_la_premiere_source_gagne(self):
        result = app.dedupe([article("https://ex.org/a", "B"), article("https://ex.org/a?utm_medium=rss")],
                            ["A", "B"])
        self.assertEqual([a["source"] for a in result.values()], ["A"])

    def test_meme_titre_meme_source(self):
        result = app.dedupe([article("https://ex.org/a"), article("https://ex.org/b", title="TITRE !")], ["A"])
        self.assertEqual(len(result), 1)

    def test_meme_titre_sources_differentes(self):
        result = app.dedupe([article("https://ex.org/a"), article("https://ex.org/b", "B")], ["A", "B"])
        self.assertEqual(len(result), 2)

    def test_flux_rss(self):
        xml = (b'<rss><channel><item><title>Guerre</title><link>https://ex.org/a</link>'
               b'<description>&lt;b&gt;x&lt;/b&gt;</description></item>'
               b'<item><title>piege</title><link>javascript:alert(1)</link></item></channel></rss>')
        items = app.parse_feed(xml, SOURCE)
        self.assertEqual([(a["title"], a["summary"], a["category"]) for a in items], [("Guerre", "x", "Conflits")])

    def test_entites_refusees(self):
        with self.assertRaises(ValueError):
            app.parse_feed(b'<!DOCTYPE r [<!ENTITY a "b">]><rss/>', SOURCE)


if __name__ == "__main__":
    unittest.main()
