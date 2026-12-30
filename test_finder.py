"""Run: uv run test_finder.py"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import app
import finder
import notion
import researchers

FORM = {"roles": ["AI engineer", "data scientist"], "countries": ["IN"], "remote": True, "years": 2, "min_salary": 2100000,
        "currency": "INR", "days": 14, "exclude": ["intern"], "sources": ["indeed"], "save_max": 10}


def judge(q=None, **job):
    q = finder.clean(FORM | (q or {}))
    j = finder.jobber.job(source="x", title="AI Engineer", company="Acme", url="https://a.co/1", location="Pune, India") | job
    return finder.judge(j, q, finder.jobber_cfg(q, {"INR": 1, "USD": 90}))


class Filters(unittest.TestCase):
    def test_titles(self):
        for t in ("Senior AI/ML Engineer", "GenAI Engineer", "Engineer, Artificial Intelligence", "Data Scientists", "AI Developer"):
            self.assertTrue(judge(title=t), t)
        for t in ("AI Engineer Intern", "Data Engineer", "Mechanical Engineer", "Captain"):
            self.assertIsNone(judge(title=t), t)

    def test_role_names_with_symbols(self):
        self.assertTrue(judge({"roles": ["C++ developer"]}, title="Senior C++ Developer"))
        self.assertIsNone(judge({"roles": ["C++ developer"]}, title="C Developer"))

    def test_skipped_words_never_cancel_a_role(self):
        q = {"roles": ["product manager"], "exclude": ["manager", "director"]}
        self.assertTrue(judge(q, title="Product Manager"))
        self.assertIsNone(judge(q, title="Director, Product Manager"))

    def test_local_language_titles(self):
        for t in ("KI-Entwickler (m/w/d)", "AI-utvikler / Legal Engineer", "Ingeniero de IA", "AI Ingenieur"):
            self.assertTrue(judge(title=t), t)

    def test_contact_address(self):
        self.assertEqual(judge(description="Mail jane [at] acme [dot] com, not support@acme.com")["email"], "jane@acme.com")
        for text in ("privacy@acme.com or no-reply@acme.com", "Meet us @ the office. Apply online."):
            self.assertEqual(judge(description=text)["email"], "", text)

    def test_town_on_a_national_board(self):
        place = lambda name, loc: finder.locate(finder.from_board({"location": loc}, name, "local")["location"])[0]  # noqa: E731
        self.assertEqual(place("VDAB", "Halle"), {"BE"})
        self.assertEqual(place("Prace.cz", "Strančice"), {"CZ"})
        self.assertEqual(place("Bulldogjob", "London"), {"GB"})

    def test_countries(self):
        for loc in ("KA, India", "Bengaluru", "Greater Bengaluru Area", "Hyderabad, IN", "Berlin, Germany; Pune"):
            self.assertTrue(judge(location=loc), loc)
        for loc in ("Berlin, DE", "San Francisco, CA", "Bloomington, IN", "London", "Toronto, ON", "Remote - USA", "Remote, Europe"):
            self.assertIsNone(judge(location=loc), loc)
        self.assertTrue(judge({"countries": ["DE"]}, location="Remote, Europe"))

    def test_remote(self):
        self.assertIn("eligible", judge(location="Remote")["notes"])
        self.assertEqual(judge(location="Worldwide", remote=True)["notes"], "")
        self.assertIsNone(judge({"remote": False}, location="Remote, India"))
        self.assertTrue(judge({"countries": []}, location="Remote - USA"))
        self.assertIsNone(judge({"countries": []}, location="Pune, India"))

    def test_cities(self):
        q = {"cities": ["Bangalore"]}
        self.assertTrue(judge(q, location="Bengaluru, Karnataka, India"))
        self.assertEqual(judge(q, location="KA, India")["notes"], "city not stated")
        self.assertIsNone(judge(q, location="Pune, India"))

    def test_experience(self):
        self.assertEqual(judge(experience_text="2-4 Yrs")["experience"], "2-4")
        self.assertIn("stretch", judge(experience_text="3-5 Yrs")["notes"])
        for text in ("4-8 Yrs", "0-1 Yrs"):
            self.assertIsNone(judge(experience_text=text), text)
        self.assertEqual(judge(description="Build agents.")["experience"], "Not stated")
        self.assertEqual(judge()["experience"], "Not checked")
        self.assertTrue(judge({"years": ""}, experience_text="10-12 Yrs"))
        self.assertIsNone(judge(title="AI Engineer (min 7 years of exp)"))

    def test_pay(self):
        self.assertIsNone(judge(salary_text="8-12 LPA"))
        self.assertEqual(judge(salary_text="20-30 LPA")["pay"], "INR 2,000,000 to 3,000,000 a year")
        self.assertIsNone(judge(sal_max=20000, currency="USD", interval="yearly"))
        self.assertTrue(judge(sal_max=30000, currency="USD", interval="yearly"))

    def test_age(self):
        old = (date.today() - timedelta(days=15)).isoformat()
        self.assertIsNone(judge(posted=old))
        self.assertTrue(judge(posted=None))

    def test_unsafe_link(self):
        self.assertIsNone(judge(url="javascript:alert(1)"))

    def test_bad_input(self):
        for bad in ({"roles": []}, {"roles": ["!!"]}, {"countries": ["XX"]}, {"countries": [], "remote": False}, {"years": "two"},
                    {"sources": []}, {"days": 500}, {"roles": ["r"] * 11}):
            with self.assertRaises(ValueError, msg=bad):
                finder.clean(FORM | bad)


class Duplicates(unittest.TestCase):
    def test_same_job_on_two_sites_and_in_tracker(self):
        a = judge(url="https://www.linkedin.com/jobs/view/ai-engineer-at-acme-4502842473/?trk=x", experience_text="2+ years experience")
        b = judge(company="Acme.com, Inc.", url="https://in.indeed.com/viewjob?jk=abc")
        c = judge(company="Other", url="https://in.indeed.com/viewjob?jk=def&utm_source=q")
        self.assertEqual([r["url"] for r in finder.merge([b, a, c], set())], [a["url"], c["url"]])
        known = finder.keys("", "", "https://www.linkedin.com/jobs/view/4502842473") | finder.keys("", "", "https://in.indeed.com/viewjob?jk=def")
        self.assertEqual(finder.merge([a, c], known), [])

    def test_a_repeat_passes_on_its_tip(self):
        full = judge(company="Volvo", url="https://a.co/1", experience_text="2+ years experience")
        tip = judge(company="Volvo", url="https://b.co/2", note="in English, no Swedish needed")
        rows = finder.merge([tip, tip, full], set())
        self.assertEqual([(r["url"], r["notes"]) for r in rows], [("https://a.co/1", "in English, no Swedish needed")])
        self.assertEqual(finder.merge([tip], finder.keys("Volvo", "AI Engineer", "")), [])


class FairCompanies(unittest.TestCase):
    LIST = ("- [Notes](https://x.com/a)\n## A\n- [Acme](https://acme.com/careers) | Pune, India / Remote | Take home, then [pairing](https://acme.com/p)\n"
            "- [Bare](https://bare.co) | Berlin, Germany\n- [Meta (UI Team)](https://meta.com) | Remote | Pairing\n")

    def test_reads_the_list_and_notes_the_process(self):
        with mock.patch.object(finder.requests, "get", return_value=mock.Mock(text=self.LIST)):
            fair = finder.fair_companies(print)
        self.assertEqual([c["name"] for c in fair.values()], ["Acme", "Bare", "Meta (UI Team)"])
        rows = [judge(company=c, url=f"https://a.co/{i}") for i, c in enumerate(("ACME Pvt. Ltd.", "Bare GmbH", "Meta", "Acme Foods", ""))]
        finder.add_process(rows, fair)
        self.assertEqual([r["notes"] for r in rows], ["no whiteboard interview: Take home, then pairing", "no whiteboard interview", "", "", ""])

    def test_list_offline(self):
        with mock.patch.object(finder.requests, "get", side_effect=finder.requests.ConnectionError):
            self.assertEqual(finder.fair_companies(lambda line: None), {})


class Search(unittest.TestCase):
    def test_one_source_failing_keeps_the_others(self):
        q, status = finder.clean(FORM | {"sources": ["indeed", "linkedin", "google"]}), {}
        good = [finder.jobber.job(source="indeed", title="AI Engineer", company="Acme", url="https://a.co/1", location="Pune, India")]
        with mock.patch.object(finder, "exchange_rates", return_value={"INR": 1}), mock.patch.object(finder, "fair_companies", return_value={}), \
                mock.patch.object(finder.jobber, "jobspy_sites", return_value=good), \
                mock.patch.object(finder.linkedin_browser, "fetch", side_effect=RuntimeError("page changed")):
            rows = finder.search(q, {}, status, set(), set())
        self.assertEqual(len(rows), 1)
        self.assertEqual({s: v["state"] for s, v in status.items()}, {"indeed": "done", "linkedin": "failed", "google": "skipped"})


class CountrySites(unittest.TestCase):
    def test_only_the_chosen_countries_are_searched(self):
        q = finder.clean(FORM | {"countries": ["DE", "SE"], "sources": ["local"]})
        self.assertEqual(finder.country_readers(q)["FirstSeen"][1], ["DE", "SE"])
        names = set(finder.country_readers(q)) | {b["name"] for b in finder.board_requests(q, {"local"})}
        self.assertLessEqual({"Platsbanken", "Arbeitsagentur", "Germany Dev Jobs"}, names)
        self.assertFalse(names & {"TokyoDev", "Job Bank Canada", "VDAB", "Internshala"})

    def test_one_site_failing_keeps_the_others(self):
        q, status = finder.clean(FORM | {"countries": ["JP"], "sources": ["local"]}), {}
        good = lambda q, want: [finder.jobber.job(title="AI Engineer", company="Acme", url="https://a.co/1", location="Tokyo, Japan")]  # noqa: E731
        readers = {"Good": ({"JP"}, good), "Changed": ({"JP"}, mock.Mock(side_effect=KeyError("title")))}
        with mock.patch.object(finder, "exchange_rates", return_value={"INR": 1}), mock.patch.object(finder, "NODE", "/no/such/program"), \
                mock.patch.object(finder, "fair_companies", return_value={}), mock.patch.dict(finder.sites.READERS, readers, clear=True):
            rows = finder.search(q, {}, status, set(), set())
        self.assertEqual([r["source"] for r in rows], ["Good"])
        self.assertEqual((status["local"]["state"], status["local"]["sites"]), ("done", {"Good": (1, 1)}))
        self.assertTrue(any("Changed" in p for p in status["local"]["problems"]))

    def test_hacker_news_posts(self):
        posts = ["Acme (YC W24) | Berlin, Germany or Remote (EU) | Full-time | acme.com<p>We are hiring:<p>- Senior AI Engineer<p>Write to jo [at] acme.com",
                 "Beta | AI Engineer | San Francisco | ONSITE", "Gamma | Accountant | Berlin", "Just a comment about an AI engineer"]
        replies = [{"hits": [{"title": "Ask HN: Who wants to be hired? (May 2026)", "objectID": "2"}, {"title": "Ask HN: Who is hiring? (May 2026)", "objectID": "1"}]},
                   {"children": [{"id": n, "text": t} for n, t in enumerate(posts)] + [{"id": 9, "text": None}]}]
        q = finder.clean(FORM | {"countries": ["DE"], "sources": ["startups"]})
        with mock.patch.object(finder.sites, "_get", side_effect=[mock.Mock(json=lambda r=r: r) for r in replies]):
            jobs = finder.sites.hacker_news(q)
        rows = [r for j in jobs if (r := finder.judge(j | {"source": "Hacker News"}, q, finder.jobber_cfg(q, {"INR": 1})))]
        self.assertEqual([(r["company"], r["title"], r["email"], r["notes"]) for r in rows], [("Acme", "Senior AI Engineer", "jo@acme.com", "May 2026 hiring thread")])

    def test_pay_in_any_currency(self):
        for text, want in (("zł 24k–37k / month", (24000, 37000, "PLN", "monthly")), ("65,000–90,000 SEK a month", (65000, 90000, "SEK", "monthly")),
                           ("€150k–250k / year", (150000, 250000, "EUR", "yearly")), ("¥7.5M ~ ¥10M", (7.5e6, 1e7, "JPY", "yearly")),
                           ("$76K - $84K", (76000, 84000, "USD", "yearly")), ("$24–37k", (24000, 37000, "USD", "yearly"))):
            got = finder.sites.pay(text)
            self.assertEqual((got["sal_min"], got["sal_max"], got["currency"], got["interval"]), want, text)
        self.assertEqual(finder.sites.pay("Senior Full Time"), {})
        self.assertEqual(finder.sites.pay("24 days holiday"), {})

    def test_indeed_accepts_our_country_names(self):
        from jobspy.model import Country
        for c in ("IN", "NL", "CZ", "GB", "US", "AE", "KR", "HK", "TW"):
            self.assertTrue(Country(finder.COUNTRIES[c]["name"].lower()), c)

    def test_work_in_estonia_reads_every_page(self):
        card = '<div class="card-job"><a class="card-job__link" href="https://cv.ee/{0}"></a><div class="card-job__slide-title">Job {0}</div><div class="card-job__company">Bolt</div></div>'
        pages = {1: {"html": card.format(1), "paged": 2}, 2: {"html": card.format(2), "paged": False}}
        with mock.patch.object(finder.sites.time, "sleep"), mock.patch.object(finder.sites.requests, "post") as post:
            post.side_effect = lambda url, data, **kw: mock.Mock(json=lambda: pages[data["paged"]])
            jobs = finder.sites.work_in_estonia({}, ["EE"])
        self.assertEqual([(j["title"], j["company"], j["url"]) for j in jobs], [("Job 1", "Bolt", "https://cv.ee/1"), ("Job 2", "Bolt", "https://cv.ee/2")])

    def test_too_many_countries_for_linkedin(self):
        many = sorted(finder.sites.EU)[:11]
        with self.assertRaisesRegex(ValueError, "at most 10"):
            finder.clean(FORM | {"countries": many})
        self.assertTrue(finder.clean(FORM | {"countries": many, "sources": ["local"]}))

    def test_dates(self):
        day = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
        for text, n in (("Posted today", 0), ("Posted yesterday", 1), ("Posted 3 weeks ago", 21), ("Posted 1 year ago", 365)):
            self.assertEqual(finder.sites.ago(text), day(n), text)
        self.assertIsNone(finder.sites.ago(""))


class Daily(unittest.TestCase):
    """What a morning run reports, over several days."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, name, new in ((app, "DATA", Path(folder.name)), (app, "run", {"sources": {"indeed": {"read": 5, "state": "done", "problems": []}}})):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def morning(self, day, *jobs):
        """(days searched, companies reported) on that day of May 2026."""
        class Day(date):
            @classmethod
            def today(cls):
                return cls(2026, 5, day)
        with mock.patch.object(app, "date", Day):
            days = app.look_back()
            rows = [dict(company=c, title="AI Engineer", url=f"https://a.co/{c}", posted=posted) for c, posted in jobs]
            return days, [r["company"] for r in app.only_new(rows)]

    def test_each_job_is_reported_once(self):
        self.assertEqual(self.morning(1, ("Dated", "2026-05-01"), ("Undated", None)), (1, ["Dated"]))  # an undated job could be old
        self.assertEqual(self.morning(1, ("Dated", "2026-05-01"), ("Undated", None)), (1, ["Dated"]))  # asked again the same day
        self.assertEqual(self.morning(2, ("Dated", "2026-05-01"), ("Undated", None), ("New undated", None)), (2, ["New undated"]))
        self.assertEqual(self.morning(2, ("New undated", None)), (2, ["New undated"]))
        self.assertEqual(self.morning(3, ("New undated", None), ("Undated", None)), (2, []))

    def test_missed_days_are_caught_up(self):
        self.morning(1, ("A", "2026-05-01"))
        self.assertEqual(self.morning(6, ("A", "2026-05-01"), ("B", "2026-05-03")), (6, ["B"]))

    def test_offline_run_is_not_counted(self):
        self.morning(1, ("A", "2026-05-01"))
        app.run["sources"]["indeed"]["read"] = 0
        with self.assertRaisesRegex(RuntimeError, "online"):
            self.morning(2)
        app.run["sources"]["indeed"]["read"] = 5
        self.assertEqual(self.morning(3)[0], 3)

    def test_report(self):
        sources = {"linkedin": {"state": "failed", "problems": ["No Chrome", "x"]}, "startups": {"state": "done", "problems": ["a", "b"]},
                   "exa": {"state": "skipped", "problems": ["no Exa key"]}}
        with mock.patch.object(finder, "date", mock.Mock(today=lambda: date(2026, 5, 1), fromisoformat=date.fromisoformat)):
            row = judge(title="AI Engineer [Remote]", experience_text="2-4 Yrs", posted="2026-05-01", note="visa sponsorship")
        text = app.report([row], sources)
        self.assertIn("1. [AI Engineer (Remote)](https://a.co/1): Acme, Pune, India, 2-4 years. x, posted 2026-05-01. Note: visa sponsorship.", text)
        self.assertIn("- LinkedIn: No Chrome\n- Startup boards: 2 pages\n", text)
        self.assertNotIn("Exa", text)
        self.assertTrue(app.report([], {}).startswith("# No new jobs, "))

    def test_command_line_countries(self):
        with mock.patch("sys.argv", ["app.py", "daily", "--roles", "AI engineer, data scientist", "--countries", "India, uk, de, Atlantis", "--no-remote"]):
            a = app.command_line()
        self.assertEqual((a.roles, a.countries, a.remote), (["AI engineer", "data scientist"], ["IN", "GB", "DE", "ATLANTIS"], False))
        self.assertFalse(hasattr(a, "years"))  # left out: taken from the page's last search
        with self.assertRaisesRegex(ValueError, "ATLANTIS"):
            finder.clean(FORM | {"countries": a.countries})
        with mock.patch("sys.argv", ["app.py", "daily", "--sources", "LinkedIn, linkdin"]), mock.patch("sys.stderr") as said, self.assertRaises(SystemExit):
            app.command_line()
        self.assertIn("unknown: linkdin. Choose from", "".join(str(c.args[0]) for c in said.write.call_args_list))

    def test_pay_currency(self):
        for countries, currency, want in ((["IN", "DE"], "", "INR"), (["DE"], "usd", "USD"), ([], None, "USD")):
            self.assertEqual(finder.clean(FORM | {"countries": countries, "currency": currency})["currency"], want)
        with self.assertRaisesRegex(ValueError, "RUPEES"):
            finder.clean(FORM | {"currency": "rupees"})

    def test_list_is_printed_even_if_notion_fails(self):
        row = judge(posted=date.today().isoformat())
        table = mock.Mock(existing=lambda: (set(), set()), add=mock.Mock(side_effect=notion.NotionError("no access")))
        with mock.patch("sys.argv", ["app.py", "daily", "--roles", "AI engineer", "--countries", "India"]):
            a = app.command_line()
        with mock.patch.object(app, "tracker", return_value=table), mock.patch.object(finder, "search") as search:
            search.side_effect = lambda q, keys, status, *known: status.update(indeed={"read": 1, "state": "done", "problems": []}) or [row]
            text = app.run_command(a)
        self.assertIn("1. [AI Engineer]", text)
        self.assertIn("Not saved to Notion: no access", text)
        self.assertEqual((app.DATA / "new-jobs.md").read_text(encoding="utf-8"), text)


class Researchers(unittest.TestCase):
    def test_whose_address(self):
        names = ["Jane van Doe", "Minho Chen", "Ana Silva", "Rita Silva", "Mary Smith-Jones", "Işıl Öztürk"]
        text = "{jdoe, mhchen, rita.silva, ana.silva}@x.edu marysj@y.ai ozturk@x.edu silva@x.edu info@x.edu lab2@x.edu"
        self.assertEqual(researchers.assign(names, text), {
            0: "jdoe@x.edu", 1: "mhchen@x.edu", 2: "ana.silva@x.edu", 3: "rita.silva@x.edu", 4: "marysj@y.ai", 5: "ozturk@x.edu"})

    def test_names_and_who_is_who(self):
        def author(printed, i=None, where="X University"):
            return researchers._author({"author": {"id": i, "display_name": "Jane Doe"}, "raw_author_name": printed, "institutions": [{"display_name": where}]}, "paper 1")
        self.assertEqual({author(n)["name"] for n in ("Doe, Jane", "Jane Doe, PhD", "Jane Doe1,*", "Jane Doe", "")}, {"Jane Doe"})
        self.assertEqual(len({author("Jane Doe", i, where)["id"] for i, where in ((None, "X University"), (None, "Y University"), (None, ""), ("a1", ""))}), 4)

    def test_address_at_the_end_of_a_sentence(self):
        self.assertEqual(researchers.emails("Write to jane@cs.x.edu.We thank {ann, bo.li}@y.ac.in. or <ann|bo> @z.org"),
                         ["jane@cs.x.edu", "ann@y.ac.in", "bo.li@y.ac.in", "ann@z.org", "bo@z.org"])

    def test_name_next_to_the_address(self):
        self.assertEqual(researchers.assign(["Sam Poe", "Tom Roe"], "Correspondence to: Tom Roe <q17@x.edu>, Sam Poe (k9@x.edu). Tom Roe z3@x.edu"), {1: "q17@x.edu", 0: "k9@x.edu"})

    def test_page_that_prints_addresses_one_place_off(self):
        author = '<span class="ltx_role_author"><span class="ltx_personname">{}</span> Email: {}</span>'
        right = author.format("Sam Poe", "q4@x.edu") + author.format("Tom Roe", "tom.roe@x.edu")
        shifted = author.format("Sam Poe", "tom.roe@x.edu") + author.format("Tom Roe", "k7@x.edu")
        self.assertEqual(researchers.from_arxiv(right + "<section>a@b.co</section>", ["Sam Poe", "Tom Roe"]), {0: "q4@x.edu", 1: "tom.roe@x.edu"})
        self.assertEqual(researchers.from_arxiv(shifted, ["Sam Poe", "Tom Roe"]), {1: "tom.roe@x.edu"})

    def test_corresponding_author_in_a_journal(self):
        who = '<contrib contrib-type="author"{}><name><surname>{}</surname><given-names>{}</given-names></name></contrib>'
        notes = "<author-notes><corresp><email>q4@x.edu</email></corresp></author-notes>"
        xml = "<article-meta>" + who.format("", "Poe", "Sam") + who.format(' corresp="yes"', "Roe", "Tom") + notes + "</article-meta>"
        self.assertEqual(researchers.from_pmc(xml, ["Sam Poe", "Tom Roe"]), {1: "q4@x.edu"})

    def test_find(self):
        def author(name, i, lines=(), where="X University"):
            return {"author": {"id": i, "display_name": name}, "raw_author_name": name, "institutions": [{"display_name": where, "country_code": "IN"}],
                    "raw_affiliation_strings": list(lines)}
        work = lambda n, title, link, *authors: {"id": n, "title": title, "publication_date": "2026-01-02", "authorships": list(authors),  # noqa: E731
                                                 "locations": [{"landing_page_url": link}], "ids": {}}
        found = {"results": [work("1", "One", "http://arxiv.org/abs/2601.00001", author("Doe, Jane", "a1"), author("Raj Rao", "a2")),
                             work("2", "Two", "https://doi.org/2", author("Bo Kim", None), author("Ann Lee", None, ["X University. ann.lee@x.in"])),
                             work("3", "Three", "http://arxiv.org/abs/2601.00003", author("Jane Mary Doe", "a1", where="Y University"), author("Raj Rao", "a2")),
                             work("4", "ONE", "https://doi.org/4", author("Jane Doe", "a1"), author("Raj Rao", "a2")),
                             work("5", "Four", "https://doi.org/5", author("Big Model Team", "a9"))]}

        def get(url, **kw):
            if url.endswith("/html/2601.00001"):
                raise researchers.requests.Timeout
            return mock.Mock(status_code=200, json=lambda: found, text="<div>Jane Mary Doe jmdoe@x.in Raj Rao rrao@x.in</div><section></section>")
        cache = {}
        with mock.patch.object(researchers.requests, "get", side_effect=get) as asked, mock.patch.object(researchers.time, "sleep"):
            people = researchers.find("inference", cache=cache)
            self.assertEqual(asked.call_count, 3)  # the search, the paper that failed, and the one that names both
            researchers.find("inference", cache=cache)
            self.assertEqual(asked.call_count, 4)  # that paper is remembered
        self.assertEqual([(p["name"], p["email"]) for p in people], [("Jane Doe", "jmdoe@x.in"), ("Raj Rao", "rrao@x.in"), ("Ann Lee", "ann.lee@x.in"), ("Bo Kim", "")])
        self.assertEqual((people[0]["email_from"]["title"], people[0]["where"]), ("Three", "Y University"))
        self.assertEqual(([x["title"] for x in people[0]["papers"]], people[2]["email_from"]["url"]), (["One", "Three"], "https://doi.org/2"))

    def test_free_searches_used_up(self):
        with mock.patch.object(researchers.requests, "get", return_value=mock.Mock(status_code=429)):
            with self.assertRaisesRegex(RuntimeError, "free key"):
                researchers.papers("inference", 2)


class KeyedApis(unittest.TestCase):
    """Response shapes from the Adzuna, SerpApi and Exa documentation; no network."""
    CTX = {"keys": {"adzuna_id": "i", "adzuna_key": "k", "serpapi_key": "s", "exa_key": "e"}}

    def fetch(self, source, *replies):
        q = finder.clean(FORM | {"roles": ["AI engineer"], "sources": ["adzuna"]})
        answers = [mock.Mock(status_code=200, json=lambda r=r: r) for r in replies]
        with mock.patch.object(finder.requests, "get", side_effect=answers), mock.patch.object(finder.requests, "post", side_effect=answers), \
                mock.patch.object(finder.time, "sleep"):
            jobs = source(q, self.CTX, print)
        return [finder.judge(j, q, finder.jobber_cfg(q, {"INR": 1})) for j in jobs]

    def test_adzuna_ignores_guessed_pay(self):
        ad = {"title": "<strong>AI</strong> Engineer", "company": {"display_name": "Acme"}, "location": {"display_name": "Pune, Maharashtra"},
              "redirect_url": "https://www.adzuna.in/land/ad/1", "created": f"{date.today()}T10:00:00Z", "description": "Build",
              "salary_min": 500000, "salary_max": 600000}
        guessed, real = self.fetch(finder.adzuna, {"results": [ad | {"salary_is_predicted": "1"}, ad | {"salary_is_predicted": 0}]})
        self.assertEqual((guessed["title"], guessed["pay"], guessed["posted"]), ("AI Engineer", "Not stated", date.today().isoformat()))
        self.assertIsNone(real)  # stated pay below the minimum

    def test_google_reads_the_next_page(self):
        job = lambda n: {"title": "AI Engineer", "company_name": n, "location": "Bengaluru, Karnataka, India", "via": "Shine",  # noqa: E731
                         "description": "2-4 years experience", "detected_extensions": {"posted_at": "3 days ago"},
                         "apply_options": [{"title": "Shine", "link": f"https://shine.com/{n}"}]}
        rows = self.fetch(finder.google, {"jobs_results": [job("A")], "serpapi_pagination": {"next_page_token": "t"}}, {"jobs_results": [job("B")]})
        self.assertEqual([r["company"] for r in rows], ["A", "B"])
        self.assertEqual((rows[0]["source"], rows[0]["experience"], rows[0]["posted"]),
                         ("Google Jobs: Shine", "2-4", (date.today() - timedelta(days=3)).isoformat()))

    def test_exa_keeps_only_open_job_pages(self):
        facts = {"one_open_job": True, "title": "AI Engineer", "company": "Acme", "location": "Pune, India", "pay": "", "experience": "2-4 years"}
        page = lambda **kw: {"url": "https://www.acme.com/jobs/1", "publishedDate": f"{date.today()}T00:00:00.000Z", "text": "Build",  # noqa: E731
                             "summary": finder.json.dumps(facts | kw)}
        rows = self.fetch(finder.exa, {"results": [page(), page(one_open_job=False), {"url": "https://x.com", "title": "No summary"}]})
        self.assertEqual([(r["company"], r["source"], r["experience"], r["posted"]) for r in rows], [("Acme", "Exa: acme.com", "2-4", date.today().isoformat())])

    def test_exa_out_of_credit(self):
        q = finder.clean(FORM | {"sources": ["exa"]})
        with mock.patch.object(finder.requests, "post", return_value=mock.Mock(status_code=402, json=lambda: {"error": "Payment Required"})):
            with self.assertRaisesRegex(RuntimeError, "credit is used up"):
                finder.exa(q, self.CTX, print)
        self.assertEqual(finder.skip_reason("exa", q, {}), "no Exa key")


class NotionWrites(unittest.TestCase):
    """Against Notion's documented request and response shapes; no network."""
    COLUMNS = {"Company": {"type": "title"}, "Position": {"type": "rich_text"}, "Link": {"type": "url"}, "Posted": {"type": "date"},
               "Source": {"type": "select"}, "Stage": {"type": "status", "status": {"options": [{"name": "Found"}, {"name": "Discard"}]}}}

    def setUp(self):
        self.calls, self.replies = [], [
            {"title": [{"plain_text": "Applications"}], "data_sources": [{"id": "ds"}]}, {"properties": self.COLUMNS}]
        patch = mock.patch("requests.Session.request", side_effect=self.request)
        patch.start()
        self.addCleanup(patch.stop)

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        reply = self.replies.pop(0)
        code = reply if isinstance(reply, int) else 200
        return mock.Mock(status_code=code, ok=code == 200, headers={"Retry-After": "0"}, json=lambda: {"message": "no"} if code != 200 else reply)

    def tracker(self):
        return notion.Tracker("t", "https://app.notion.com/p/x-00112233445566778899aabbccddeeff?v=" + "0" * 32)

    def test_reads_every_page_of_the_tracker(self):
        t = self.tracker()
        self.assertIn("/databases/00112233445566778899aabbccddeeff", self.calls[0][1])
        row = lambda n: {"properties": {"Company": {"type": "title", "title": [{"plain_text": n}]},
                                        "Position": {"type": "rich_text", "rich_text": [{"plain_text": "AI Engineer"}]}, "Link": {"type": "url", "url": None}}}
        self.replies += [{"results": [row("Acme")], "next_cursor": "c"}, {"results": [row("Beta")], "next_cursor": None}]
        self.assertEqual(t.existing(), ({"acme|aiengineer", "beta|aiengineer"}, set()))

    def test_adds_a_row_and_retries_when_rate_limited(self):
        t = self.tracker()
        self.replies += [429, {"id": "p"}]
        t.add(judge(posted=date.today().isoformat()) | {"source": "Google Jobs: A, B"})
        sent = self.calls[-1][2]["json"]
        self.assertEqual(sent["parent"], {"type": "data_source_id", "data_source_id": "ds"})
        self.assertEqual(sent["properties"]["Stage"], {"status": {"name": "Found"}})
        self.assertNotIn(",", sent["properties"]["Source"]["select"]["name"])
        self.assertNotIn("Pay", sent["properties"])  # the database has no such column

    def test_bad_token_is_explained(self):
        self.replies[:] = [401]
        with self.assertRaisesRegex(notion.NotionError, "token"):
            self.tracker()


if __name__ == "__main__":
    unittest.main()
