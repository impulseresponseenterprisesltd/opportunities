"""Offline tests: python -m unittest discover tests"""

import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

from collect import build
from core import (clean, deduplicate, find_deadline, is_live, make_item,
                  parse_robots, robots_allows, to_date)
from sources import Source, Context, add_details, job_categories, news_categories, read_feed, run_all

TODAY = date(2027, 1, 10)
NOW = datetime(2027, 1, 10, tzinfo=timezone.utc)


def item(title="A grant", url="https://x.org/a", source="S", categories=("grants",), **extra):
    return make_item(source, title, url, categories, **extra)


class Robots(unittest.TestCase):
    def test_wildcards_and_longest_match(self):
        rules = parse_robots("User-agent: *\nDisallow: /*/rss.xml\nDisallow: /api/\nAllow: /api/public$")
        self.assertFalse(robots_allows(rules, "/jobs/rss.xml"))
        self.assertFalse(robots_allows(rules, "/api/x"))
        self.assertTrue(robots_allows(rules, "/api/public"))
        self.assertTrue(robots_allows(rules, "/feed/"))

    def test_rules_for_other_bots_are_ignored(self):
        rules = parse_robots("User-agent: BadBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n")
        self.assertTrue(robots_allows(rules, "/feed/"))

    def test_shared_group(self):
        rules = parse_robots("User-agent: A\nUser-agent: *\nDisallow: /x")
        self.assertFalse(robots_allows(rules, "/x"))


class Text(unittest.TestCase):
    def test_clean_removes_markup(self):
        self.assertEqual(clean("&lt;p&gt;Hi&lt;/p&gt;<script>bad()</script> &amp; bye\x03"), "Hi & bye")

    def test_dates(self):
        for text in ("2027-01-25", "01/25/2027", "January 25, 2027", "25 January 2027",
                     "Jan 25th, 2027", "Mon, 25 Jan 2027 10:00:00 +0000", 1800835200):
            self.assertEqual(to_date(text), date(2027, 1, 25), text)
        self.assertIsNone(to_date("rolling"))

    def test_deadline(self):
        self.assertEqual(find_deadline("Deadline: January 25, 2027 (Spring) / February 12, 2027 (Fall)"), date(2027, 2, 12))
        self.assertEqual(find_deadline("The application deadline is 14 January 2027 at 17:00"), date(2027, 1, 14))
        self.assertIsNone(find_deadline("Founded on 3 March 2001. Deadline: not specified"))


class Items(unittest.TestCase):
    def test_unsafe_or_empty_items_are_dropped(self):
        self.assertIsNone(item(url="javascript:alert(1)"))
        self.assertIsNone(item(title="  "))
        self.assertIsNone(item(categories=()))

    def test_expiry(self):
        self.assertTrue(is_live(item(deadline="2027-01-10"), TODAY))
        self.assertFalse(is_live(item(deadline="2027-01-09"), TODAY))
        self.assertFalse(is_live(item(posted="2026-10-01"), TODAY))
        self.assertFalse(is_live(item(event_start="2027-01-05"), TODAY))

    def test_same_link_with_tracking_is_a_duplicate(self):
        kept = deduplicate([item(), item(url="http://www.x.org/a/?utm_source=z", categories=["internships"],
                                         deadline="2027-02-01")])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["categories"], ["grants", "internships"])
        self.assertEqual(kept[0]["deadline"], "2027-02-01")

    def test_reworded_news_titles_merge_but_different_years_do_not(self):
        a = item("UNESCO Kalinga Prize for Popularization of Science 2027", "https://a.org/1", "N1")
        b = item("The UNESCO Kalinga Prize for the Popularization of Science 2027", "https://b.org/2", "N2")
        c = item("UNESCO Kalinga Prize for Popularization of Science 2028", "https://b.org/3", "N2")
        self.assertEqual(len(deduplicate([a, b, c], {"N1", "N2"})), 2)

    def test_same_title_in_two_places_is_kept(self):
        a = item("Intern", "https://a.org/1", organisation="UN", location="Geneva")
        b = item("Intern", "https://a.org/2", organisation="UN", location="Nairobi")
        self.assertEqual(len(deduplicate([a, b])), 2)


class Sorting(unittest.TestCase):
    def test_news(self):
        self.assertEqual(news_categories("ACU Early Career Conference Grants 2027", []), ["conference_funding", "grants"])
        self.assertEqual(news_categories("Best phones of 2027", []), [])
        self.assertEqual(news_categories("100 Global Scholarships and Grants Closing Soon", ["Grants"]), [])
        self.assertEqual(news_categories("International Monetary Fund Research Analyst Program", []), [])
        self.assertIn("research_funding", news_categories("Postdoctoral Research Fellowship 2027", []))

    def test_jobs(self):
        self.assertEqual(job_categories("International Sales Lead"), ["remote_jobs"])
        self.assertEqual(job_categories("Tax Consultant", "Contractor"), ["remote_jobs", "consultancies"])
        self.assertEqual(job_categories("Data Intern"), ["remote_jobs", "internships"])

    def test_feed_with_broken_characters(self):
        feed = b'<?xml version="1.0"?><rss><channel><item><title>A\x03B</title><category>C</category></item></channel></rss>'
        self.assertEqual((read_feed(feed)[0]["title"], read_feed(feed)[0]["tags"]), ("AB", ["C"]))


class Details(unittest.TestCase):
    def test_unchecked_items_wait_and_checked_ones_are_not_opened_again(self):
        opened = []

        class Fake:
            def get(self, url, delay=None):
                opened.append(url)
                return b"Closing 2027-02-01"
        ctx = Context(Fake(), TODAY, detail_limit=1)
        items = lambda: [item(url="https://x.org/1"), item(url="https://x.org/2")]
        read = lambda page: to_date(page)
        first = add_details(ctx, items(), read, 0)
        self.assertEqual([i["deadline"] for i in first], ["2027-02-01"])
        self.assertEqual(len(add_details(ctx, items(), read, 0)), 2)
        self.assertEqual(opened, ["https://x.org/1", "https://x.org/2"])


class Building(unittest.TestCase):
    old = {"sources": [], "items": [{**item(source="A", deadline="2027-03-01"), "first_seen": "2027-01-01"}]}

    def test_a_failing_source_does_not_stop_the_others_and_keeps_its_old_items(self):
        def broken(ctx):
            raise OSError("down")
        sources = [Source("A", "", broken, True), Source("B", "", lambda ctx: [item("New", "https://x.org/n", "B")])]
        data = build(self.old, run_all(Context(None, TODAY), sources), sources, NOW)
        self.assertEqual({i["title"] for i in data["items"]}, {"A grant", "New"})
        self.assertEqual([s["ok"] for s in data["sources"]], [False, True])

    def test_complete_sources_drop_missing_items_and_partial_ones_keep_them(self):
        new = [item("New", "https://x.org/n", "A")]
        for complete, titles in ((True, {"New"}), (False, {"New", "A grant"})):
            sources = [Source("A", "", None, complete)]
            data = build(self.old, {"A": (new, None)}, sources, NOW)
            self.assertEqual({i["title"] for i in data["items"]}, titles)

    def test_job_boards_forget_jobs_that_left_the_feed(self):
        new = [item("New", "https://x.org/n", "A")]
        data = build(self.old, {"A": (new, None)}, [Source("A", "", None, keep_days=7)], NOW)
        self.assertEqual([i["title"] for i in data["items"]], ["New"])


if __name__ == "__main__":
    unittest.main()
