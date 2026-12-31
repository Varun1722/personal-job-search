"""Run: uv run test_finder.py"""
import contextlib
import copy
import http.client
import json
import re
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs

import requests

import app
import finder
import mail
import notion
import outreach
import pipeline
import researchers
import store
import sync

FORM = {"roles": ["AI engineer", "data scientist"], "countries": ["IN"], "remote": True, "years": 2, "min_salary": 2100000,
        "currency": "INR", "days": 14, "exclude": ["intern"], "sources": ["indeed"], "save_max": 10}


ME = outreach.YOU | {"name": "Sam Poe", "one_line": "I build search tools that people use every day.", "proudest": "My last one answers in 0.3 seconds.", "links": "sampoe.test"}


class Data(unittest.TestCase):
    """Runs with an empty data folder of its own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.patch(store, "DATA", Path(folder.name))
        self.patch(sync, "COMPUTER", Path(folder.name) / ".computer")
        self.patch(sync, "_memory", {"since": None, "refused": {}})
        self.patch(sync, "status", dict(sync.status))

    def patch(self, target, name, new):
        patch = mock.patch.object(target, name, new)
        patch.start()
        self.addCleanup(patch.stop)

    def row(self, **given):
        """Puts one entry into the pipeline and returns its id."""
        r = pipeline.new(**{"company": "Acme", "role": "AI engineer", "stage": "To apply", "contact": {"name": "Ann Roe", "email": "ann@acme.test", "checked": True}} | given)
        with pipeline.changing() as have:
            have.append(r)
        return r["id"]

    def now(self, id):
        return pipeline.find(pipeline.rows(), id)

    def step(self, id, after=0):
        """(kind, text, whether it waits for you), so many days from now."""
        return pipeline.next_step(self.now(id), date.today() + timedelta(days=after))


def days_ago(n):
    return (datetime.now() - timedelta(days=n)).isoformat(timespec="seconds")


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

    def test_website_of_the_company(self):
        for company, text, want in (("Widgets Technologies Pvt. Ltd.", "See https://www.widgets.co.in/jobs", "widgets.co.in"), ("Quokka AI", "Write to jobs@usequokka.ai", "usequokka.ai"),
                                    ("Zibble.ai (via Hirer)", "hirer.com, zibble.ai", "zibble.ai"), ("Acme", "acme.greenhouse.io, linkedin.com/company/acme and node.js", ""), ("Acme", "acmebank.com", "")):
            self.assertEqual(finder.website(company, text), want, company)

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

    def test_the_years_however_an_ad_writes_them(self):
        for text, want in (("Experience: 10+ years", 10), ("Exp: 5+ yrs", 5), ("Experience Required: 6+ Years", 6), ("Minimum experience: 5 years", 5), ("Years of experience: 5-8", 5),
                           ("Experience (in years): 4-6", 4), ("2+ years of relevant professional software development experience", 2), ("3-5 years of experience", 3),
                           ("Build with 3D tools. 24 days holiday.", None), ("Experience our culture. 25 years in business.", None), ("Experience with 5 languages", None)):
            self.assertEqual(finder.years_asked({"experience_text": "", "description": text})[0], want, text)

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

    def test_jobs_through_a_recruiter(self):
        keys, nobody = (lambda company, url: finder.keys(company, "AI Engineer", url)), "Company not stated (via Some Agency)"
        self.assertTrue(keys("Acme (via Some Agency)", "https://a.co/1") & keys("Acme Inc.", "https://b.co/2"))
        self.assertFalse(keys(nobody, "https://a.co/1") & keys(nobody, "https://a.co/2"))  # two clients of one agency look for the same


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

    def catalogue(self, answer):
        """(what it was asked for, the jobs, the problems)"""
        asked, problems = [], []

        def post(url, json, **kw):
            asked.append(json["params"]["arguments"])
            return mock.Mock(status_code=200, json=lambda: {"result": {"structuredContent": answer(len(asked))}})
        with mock.patch.object(finder.requests, "post", post), mock.patch.object(finder.time, "sleep"):
            return asked, finder.catalogue(finder.clean(FORM | {"roles": ["AI engineer", "ML engineer"], "sources": ["catalogue"]}), {}, problems.append), problems

    def test_the_catalogue_learns_only_what_you_look_for(self):
        found = {"title": "AI Engineer", "employer": {"name": "Acme"}, "locations": ["Pune, India"], "url": "https://a.co/1", "salary": {"min": 30, "max": 40, "currency": "USD", "period": "hour"}}
        asked, jobs, problems = self.catalogue(lambda n: {"results": [found], "next_cursor": f"page{n}"})
        self.assertEqual((len(asked), set().union(*asked), problems), (8, {"query", "candidate_country", "first_seen_since", "limit", "cursor"}, []))  # four pages for each title
        self.assertEqual((jobs[0]["company"], jobs[0]["interval"]), ("Acme", "hourly"))

    def test_a_busy_catalogue_keeps_what_was_read(self):
        found = {"title": "AI Engineer", "locations": None, "url": "https://a.co/1"}
        asked, jobs, problems = self.catalogue(lambda n: {"results": [found]} if n == 1 else {"error": "busy"})
        self.assertEqual((len(asked), len(jobs), problems), (2, 1, ["error: the catalogue gave no answer: busy"]))

    def test_jobs_from_your_email(self):
        q, status, job = finder.clean(FORM | {"sources": ["mail"]}), {}, {"title": "AI Engineer", "url": "https://a.co/1", "company": "Acme", "place": "Pune (Remote)", "years": "2-4 Yrs", "pay": "20-30 Lacs PA"}
        got = [("LinkedIn", date.today(), [job, job | {"title": "Update profile", "url": "https://a.co/2"}]), ("Naukri", date.today(), [])]
        with mock.patch.object(finder, "exchange_rates", return_value={"INR": 1}), mock.patch.object(finder, "fair_companies", return_value={}), mock.patch.object(mail, "alerts", return_value=got):
            [r] = finder.search(q, {"gmail": "sam@x.test", "gmail_password": "p"}, status, set(), set())
        self.assertEqual((r["source"], r["location"], r["experience"], r["pay"]), ("LinkedIn alert", "Pune", "2-4", "INR 2,000,000 to 3,000,000 a year"))
        self.assertEqual(status["mail"]["problems"], ["no job could be read in 1 emails from Naukri"])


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

    def test_a_table_of_ai_jobs(self):
        line = ('<tr><td>Acme</td><td><div><div>AI Engineer</div></div><p>Posted 2 days ago</p><a href="/jobs/ai-1">View</a></td><td><span>Pune</span><span>+2 more</span></td>'
                '<td>{}</td><td>Full-time</td><td>Remote</td><td>{}</td><td>Python</td></tr>')
        page = f"<table><tr><th>Company</th></tr>{line.format('Fresher', '₹40 LPA Estimated')}{line.format('2-4 years', '₹20-30 LPA')}</table>"
        with mock.patch.object(finder.sites, "_get", side_effect=[mock.Mock(content=page), mock.Mock(content="")]):
            jobs = finder.sites.top_gen_ai_jobs(finder.clean(FORM), ["IN"])
        self.assertEqual([(j["title"], j["company"], j["location"], j["remote"], j["salary_text"]) for j in jobs], [("AI Engineer", "Acme", "Pune, India", True, pay) for pay in ("", "₹20-30 LPA")])
        self.assertEqual([finder.years_asked(j) for j in jobs], [(0, 1), (2, 4)])

    def test_who_raised_money(self):
        for headline, want in (("Defence tech startup Acme raises $5 million in seed round led by Big Capital", "Acme"), ("Exclusive: YC-backed AcmePhone raises $4 million to give agents a voice", "AcmePhone"),
                               ("Acme, one of the largest labs, raises $200M at $2B valuation", "Acme"), ("Big Ventures invests in enterprise agentic AI firm Acme AI", "Acme AI"),
                               ("Acme to raise Rs 29 crore in ongoing funding round", "Acme"), ("Acme bags large government order", ""), ("Big Capital closes $300 million", ""),
                               ("Why startups raise less this year", ""), ("Startup funding falls 20% this week", "")):
            self.assertEqual(finder.sites.startup_in(headline), want, headline)

    def test_one_newspaper_is_enough(self):
        feed = "<rss><channel>{}</channel></rss>".format("".join(f"<item><title>{t}</title><link>https://news.test/{n}</link><pubDate>Mon, 0{n} Jun 2026 08:00:00 +0530</pubDate></item>"
                                                                 for n, t in ((1, "Acme raises $5 million"), (2, "Beta raises $9 million"), (3, "Jo Roe raises $200 million for a third fund"))))
        with mock.patch.object(finder.sites, "_get", side_effect=[requests.ConnectionError, mock.Mock(content=feed.encode())]):
            self.assertEqual([(x["company"], x["at"], x["url"]) for x in finder.sites.just_raised(["IN"])], [("Beta", "2026-06-02", "https://news.test/2"), ("Acme", "2026-06-01", "https://news.test/1")])
        with mock.patch.object(finder.sites, "_get", side_effect=requests.ConnectionError), self.assertRaisesRegex(RuntimeError, "online"):
            finder.sites.just_raised([])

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


class Daily(Data):
    """What a morning run reports, over several days."""

    def setUp(self):
        super().setUp()
        self.patch(app, "run", {"sources": {"indeed": {"read": 5, "state": "done", "problems": []}}})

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
        self.assertEqual((store.DATA / "new-jobs.md").read_text(encoding="utf-8"), text)
        self.assertEqual([(r["company"], r["stage"]) for r in pipeline.rows()], [("Acme", "Found")])

    def test_the_page_searches_once_a_day_if_asked(self):
        class Asleep(Exception):
            pass
        self.patch(app.time, "sleep", mock.Mock(side_effect=Asleep))
        store.save("form.json", finder.clean(FORM))
        searched = []
        for daily, last in ((False, days_ago(1)), (True, days_ago(1)), (True, days_ago(0))):
            store.save("profile.json", {"daily": daily})
            store.save("last.json", {"at": last})
            with mock.patch.object(app, "start") as start, self.assertRaises(Asleep):
                app.look_after()
            searched.append(start.called)
        self.assertEqual(searched, [False, True, False])


class Applications(Data):
    """From a found job to an offer."""

    def view(self, **you):
        return pipeline.view(finder.clean(FORM), ME | you)

    def test_a_job_you_said_no_to_never_comes_back(self):
        job = judge(posted=date.today().isoformat())
        [r] = pipeline.add_found([job, job | {"url": "https://b.co/9"}])  # the same title at the same company
        pipeline.update([r["id"]], {"stage": "Not interested"})
        self.assertEqual(pipeline.add_found([job]), [])
        self.assertEqual([x["stage"] for x in pipeline.rows()], ["Not interested"])

    def test_results_nobody_looked_at_go_after_a_month(self):
        old = days_ago(31)
        for company, stage, updated in (("Ignored", "Found", old), ("Noted", "Found", days_ago(30)), ("Applied there", "Applied", old)):
            self.row(company=company, stage=stage, created=old, updated=updated)
        pipeline.add_found([])
        self.assertEqual([r["company"] for r in pipeline.rows()], ["Noted", "Applied there"])

    def test_undo_leaves_no_trace(self):
        id = self.row(log=[{"at": days_ago(3), "what": "Added"}])
        pipeline.update([id], {"stage": "Applied"})
        self.assertTrue(self.now(id)["applied"])
        pipeline.update([id], {"stage": "To apply"})
        r = self.now(id)
        self.assertEqual((r["stage"], r["applied"], [x["what"] for x in r["log"]]), ("To apply", None, ["Added"]))

    def test_follow_ups_come_after_4_and_8_days_and_then_stop(self):
        id = self.row()
        pipeline.record_sent(id, "Hello", "First", "browser")
        self.assertEqual((self.now(id)["stage"], [self.step(id, n)[0] for n in (0, 3, 4, 30)]), ("Contacted", ["wait", "wait", "follow", "follow"]))
        pipeline.record_sent(id, "Re: Hello", "Second", "browser")
        self.assertEqual([self.step(id, n)[0] for n in (7, 8)], ["wait", "follow"])
        pipeline.record_sent(id, "Re: Hello", "Third", "browser")
        self.assertEqual(self.step(id, 90), ("wait", "No answer yet", False))

    def test_put_off(self):
        id, soon = self.row(), (date.today() + timedelta(days=3)).isoformat()
        pipeline.update([id], {"remind": {"on": soon, "what": ""}})
        self.assertFalse(self.step(id)[2])
        self.assertEqual(self.step(id, 3), ("send", "Email written", True))  # back with whatever it was waiting for
        pipeline.update([id], {"remind": {"on": soon, "what": "Ask Ann"}})
        self.assertEqual(self.step(id, 3), ("remind", "Ask Ann", True))
        with self.assertRaisesRegex(ValueError, "date"):
            pipeline.update([id], {"remind": {"on": "soon"}})

    def test_an_interview_is_on_top_the_day_before(self):
        id = self.row(stage="Interview", remind={"on": "2027-05-04T16:00", "what": "Interview"})
        self.assertEqual([pipeline.next_step(self.now(id), date(2027, 5, day))[1:] for day in (2, 3, 5)],
                         [("Interview 4 May at 4:00 PM", False), ("Interview tomorrow at 4:00 PM", True), ("How did it go?", True)])

    def test_a_date_in_another_year_says_so(self):
        self.assertEqual([pipeline.when(on, date(2026, 12, 31)) for on in ("2026-12-01", "2027-01-01T08:00", "2027-12-31T01:00")],
                         ["1 Dec", "tomorrow at 8:00 AM", "31 Dec 2027 at 1:00 AM"])

    def message(self, kind="reply", sender="ann@acme.test", refs=()):
        return {"id": "<m1>", "refs": list(refs), "from": sender, "kind": kind, "at": pipeline.stamp(), "text": "Yes"}

    def test_an_answer_stops_the_follow_ups(self):
        id = self.row()
        pipeline.record_sent(id, "Hello", "First", "gmail", "<sent1>")
        reply = self.message(sender="colleague@acme.test", refs=["<sent1>"])
        self.assertEqual((pipeline.take_answers([reply]), pipeline.take_answers([reply])), (1, 0))  # the inbox is read again and again
        self.assertEqual((self.now(id)["stage"], self.now(id)["reply"]["text"], self.step(id, 30)[1]), ("Replied", "Yes", "Answer them"))

    def test_a_recruiter_hears_from_you_once_a_month(self):
        id, day = self.row(company="Some Agency", role="", recruiter=True, stage="Contacted"), date.today() + timedelta(days=30)
        self.assertEqual((self.step(id), self.step(id, 30)), (("wait", f"Check in {pipeline.when(day.isoformat(), date.today())}", False), ("follow", "Check in", True)))
        pipeline.record_sent(id, "Hello", "Still looking", "browser")
        self.assertEqual([self.step(id, n)[0] for n in (8, 29, 30)], ["wait", "wait", "follow"])  # and not after 4 and 8 days, like a company
        self.assertEqual(pipeline.next_step(self.now(id), day, follow_ups=False), ("wait", "Waiting for them", False))

    def test_jobs_through_a_recruiter_and_what_works(self):
        agent = self.row(company="Some Agency AI", role="", recruiter=True, stage="Contacted")
        job, unnamed = self.row(company="Early startup (via Some Agency)", stage="Applied"), self.row(company="Company not stated (via Some Agency)", role="AI Engineer", stage="Found")
        self.row(company="Beta", stage="Applied", source="LinkedIn", contact={}), self.row(company="Gamma", stage="Found", source="LinkedIn", contact={})
        self.assertEqual({r["id"]: r["via"] for r in self.view()["rows"] if r["via"]}, {job: agent, unnamed: agent})
        self.assertEqual([o["id"] for o in pipeline.details(unnamed, finder.clean(FORM))["same_company"]], [job])  # perhaps the one you applied for already
        self.assertEqual(self.view()["ways"], [["Recruiters", 1, 0], ["LinkedIn", 1, 0]])
        for stage in ("Interview", "Rejected"):
            pipeline.update([job], {"stage": stage})
        self.assertEqual(self.view()["ways"], [["Recruiters", 1, 1], ["LinkedIn", 1, 0]])  # it was an interview, however it ended

    def offer(self, subject="Opening for an AI engineer", sender="ann@hr.agency.co.in", **more):
        return self.message("offer", sender) | {"name": "Ann Roe", "subject": subject} | more

    def test_somebody_new_writes_about_a_job(self):
        self.assertEqual([pipeline.take_answers([m]) for m in (self.offer(), self.offer(), self.offer(id="<old>", at=days_ago(8), sender="joe@old.test"))], [1, 0, 0])
        [r] = pipeline.rows()
        self.assertEqual((r["company"], r["recruiter"], r["stage"], r["contact"]["email"], self.step(r["id"])[1]), ("Agency", True, "Replied", "ann@hr.agency.co.in", "Answer them"))
        pipeline.update([r["id"]], {"stage": "Not interested"})
        self.assertEqual((pipeline.take_answers([self.offer(id="<m2>")]), len(pipeline.rows())), (0, 1))  # you said no to them
        pipeline.take_answers([self.offer(id="<m3>", sender="kim@gmail.com"), self.offer("Your AI interview", "no-reply@tool.test", id="<m4>", name="")])
        self.assertEqual([(r["company"], r["contact"].get("email")) for r in pipeline.rows()[1:]], [("Ann Roe", "kim@gmail.com"), ("Tool", None)])  # nobody reads what you send to a program

    def test_an_invitation_goes_to_the_job_you_applied_for(self):
        on = f"{date.today() + timedelta(days=3)}T15:00"
        jane = {"name": "Jane Doe", "profile": "https://x.test/jane"}
        ids = [self.row(company="Quokka Technologies", role=role, stage=stage, contact=jane) for role, stage in (("AI engineer", "Applied"), ("Data scientist", "Applied"), ("AI engineer, voice", "Found"))]
        pipeline.take_answers([self.offer("Interview for AI Engineer", "rita@quokka.co.in", on=on)])
        self.assertEqual([self.now(i)["stage"] for i in ids], ["Interview", "Applied", "Found"])
        self.assertEqual((self.now(ids[0])["remind"], len(pipeline.rows())), ({"on": on, "what": "Interview"}, 3))
        self.assertEqual((self.now(ids[0])["contact"]["email"], self.now(ids[0])["people"]), ("rita@quokka.co.in", [jane]))  # whom you had found stays
        pipeline.take_answers([self.offer("Opening", "rita@beta.test", id="<m2>", on=f"{date.today() - timedelta(days=3)}T15:00")])
        self.assertEqual(pipeline.rows()[-1]["stage"], "Replied")  # that meeting is over
        tool = "no-reply@mail.hiring-tool.test"
        pipeline.take_answers([self.offer("Interview for Data Scientist at Quokka Technologies", tool, id="<m3>", name="Quokka Technologies Hiring Team"),
                               self.offer("Your interview", tool, id="<m4>", name="Wombat Hiring Team")])
        self.assertEqual((self.now(ids[1])["stage"], self.now(ids[1])["contact"]), ("Replied", jane))
        self.assertEqual([(r["company"], r["contact"]) for r in pipeline.rows()[4:]], [("Wombat Hiring Team", {})])

    def test_which_strangers_write_about_a_job(self):
        q = finder.clean(FORM)
        for sender, subject in (("ann@agency.test", "Opening at Acme"), ("ann@agency.test", "AI Engineer | Acme | Pune"), ("hr@acme.test", "Regarding a Data Scientist position"),
                                ("ann@acme.test", "Your application for AI Engineer"), ("no-reply@tool.test", "Your interview is confirmed")):
            self.assertTrue(pipeline.about_a_job(sender, subject, q), (sender, subject))
        for sender, subject in (("ann@friends.test", "Dinner on Sunday"), ("careers@acme.test", "Your application for AI Engineer"), ("ann@acme.test", "Thank you for applying to Acme"),
                                ("no-reply@shop.test", "Jobs you may like"), ("info@acme.test", "New openings"), ("billing@acme.test", "AI engineer plan: your invoice")):
            self.assertFalse(pipeline.about_a_job(sender, subject, q), (sender, subject))

    def test_a_shared_inbox(self):
        desks = "contact info careers jobs hr hr.india hr-team hrconnect hr2 talent.acquisition recruitment contactus joinus hello team support customer.care helpdesk no-reply noreply enquiries techhiring people it.support".split()
        persons = "roeann ann.roe jobin priya.hr hr.priya prit usha dev kd hrithik careena supportha founders ceo".split()
        self.assertEqual(([w for w in desks if not pipeline.shared(w + "@acme.test")], [w for w in persons if pipeline.shared(w + "@acme.test")]), ([], []))
        self.assertEqual([pipeline.hiring(w + "@workday.test") for w in ("careers", "hr.india", "contact", "ann.roe")], [True, True, False, False])
        self.assertEqual([r["shared"] for r in (self.row(contact={}), self.row(company="B", contact={"email": "hr@b.test"})) and self.view()["rows"]], [False, True])

    def test_an_email_greets_the_person_it_goes_to(self):
        id, greeting = self.row(draft={"subject": "Hello", "body": "Hi Ann,\n\nI like Acme."}), lambda: self.now(id)["draft"]["body"].split("\n")[0]
        pipeline.update([id], {"contact": self.now(id)["contact"] | {"name": "Roe Ann"}})
        self.assertEqual(greeting(), "Hi Ann,")  # only the name was corrected, and you may have chosen the greeting yourself
        pipeline.update([id], {"contact": {"name": "Dr. Rita Hall", "email": "rita@acme.test"}, "people": [{"name": "Ann Roe", "email": "ann@acme.test"}, {}]})
        self.assertEqual((greeting(), self.now(id)["people"]), ("Hi Rita,", [{"name": "Ann Roe", "email": "ann@acme.test", "checked": True}]))
        pipeline.update([id], {"contact": {"email": "careers@acme.test"}})
        self.assertEqual((greeting(), self.now(id)["draft"]["body"].split("\n")[2]), ("Hi there,", "I like Acme."))

    def test_an_address_that_does_not_work(self):
        id = self.row()
        pipeline.record_sent(id, "Hello", "First", "gmail", "<sent1>")
        pipeline.take_answers([self.message("bounce", refs=["<sent1>"])])
        r = self.now(id)
        self.assertEqual((r["stage"], r["sent"], r["contact"].get("email"), self.step(id)[1]), ("To apply", [], None, "Address is wrong"))

    def test_somebody_who_is_away_gets_more_time(self):
        id = self.row(stage="Contacted", sent=[{"at": days_ago(4), "to": "ann@acme.test", "subject": "", "body": "", "how": "gmail", "id": ""}])
        self.assertEqual(self.step(id)[0], "follow")
        pipeline.take_answers([self.message("away")])
        self.assertEqual((self.step(id)[0], self.now(id)["stage"]), ("wait", "Contacted"))

    def test_today_has_the_best_ones_and_each_person_once(self):
        ids = [self.row(), self.row(role="Data scientist"), self.row(company="Beta", role="Senior AI engineer", contact={"email": "b@beta.test", "checked": True}),
               self.row(company="Gamma", role="Cook", contact={"email": "c@gamma.test", "checked": True})]
        texts = lambda seen: [next(r["next"]["text"] for r in seen["rows"] if r["id"] == i) for i in ids]  # noqa: E731
        self.assertEqual(texts(self.view(goal=2)), ["Ready to send", "Email written", "Ready to send", "Email written"])
        pipeline.record_sent(ids[0], "Hello", "First", "browser")
        seen = self.view(goal=2)
        self.assertEqual((seen["today"], texts(seen)[1:]), ({"goal": 2, "sent": 1, "planned": 0, "left": 1, "ready": 1}, ["Already wrote to them", "Ready to send", "Email written"]))
        self.assertEqual(self.view(one_line="", proudest="")["today"]["ready"], 0)  # there is nothing to say about you yet

    def test_a_researcher_gets_one_reminder(self):
        for paper, days, want in (({"title": "Fast Things", "url": "https://x.test/1"}, 6, "wait"), ({"title": "Fast Things", "url": "https://x.test/1"}, 7, "follow"), (None, 4, "follow")):
            sent = [{"at": (date.today() - timedelta(days=days)).isoformat()}]
            row = pipeline.new(company="Acme", stage="Contacted", paper=paper, sent=sent)
            self.assertEqual(pipeline.next_step(row, date.today())[0], want)
            self.assertEqual(pipeline.next_step(row | {"sent": sent * 2}, date.today() + timedelta(days=30))[0], "wait" if paper else "follow")

    def test_what_a_researcher_published(self):
        one, two = ({"title": t, "url": f"https://x.test/{t}", "role": "first author", "about": "We did it.", "more": "no"} for t in ("One", "Two"))
        id = pipeline.add({"company": "X University", "contact": {"name": "Ann Roe", "email": "ann@x.test"}, "paper": one, "papers": [one, two], "about": one["about"]})["id"]
        row = pipeline.rows()[0]
        self.assertEqual((row["paper"], [p["title"] for p in row["papers"]], "more" in row["papers"][0]), ({"title": "One", "url": "https://x.test/One"}, ["One", "Two"], False))
        pipeline.update([id], {"paper": two})
        self.assertEqual(pipeline.rows()[0]["paper"]["title"], "Two")
        self.assertFalse({"papers", "liked", "ideas"} & pipeline.light(row).keys())  # the list stays small

    def test_a_draft_with_open_parts_is_not_ready(self):
        id = self.row(paper={"title": "Fast Things", "url": "https://x.test/1"})
        said = lambda: self.view()["rows"][0]["next"]["text"]  # noqa: E731
        self.assertEqual(said(), "Finish the email")
        pipeline.update([id], {"liked": "I liked the cache."})
        self.assertEqual(said(), "Finish the email")
        pipeline.update([id], {"ideas": "Does it work for video?"})
        self.assertEqual(said(), "Ready to send")
        pipeline.update([id], {"draft": {"subject": "Fast Things", "body": "Dear Ann, [your question]"}})
        self.assertEqual(said(), "Finish the email")
        pipeline.update([id], {"draft": {"subject": "Fast Things", "body": "Dear Ann, why is it fast?"}})
        self.assertEqual(said(), "Ready to send")

    def test_fit(self):
        q = finder.clean(FORM)
        score = lambda **job: pipeline.fit(pipeline.new(company="Acme", **job), q, finder.jobber_cfg(q, {"INR": 1}), date.today())[0]  # noqa: E731
        good = dict(role="AI Engineer", experience="2-4", pay="₹25-36 LPA", posted=date.today().isoformat())
        self.assertEqual(score(**good), 90)  # 100 with an address
        for worse in ({"role": "Sales manager"}, {"role": "Senior AI Engineer"}, {"experience": "6-8"}, {"pay": "8-12 LPA"}, {"posted": "2020-01-01"}, {"priority": "Low"}):
            self.assertLess(score(**good | worse), 90, worse)
        self.assertIsNone(score())

    def test_a_tracker_comes_in(self):
        pipeline.add_found([judge(title="AI Engineer")])
        self.row(company="Busy", stage="Interview")
        table = [{"Company": "Acme", "Position": "AI Engineer", "Stage": "Applied", "Contact": "Ann Roe, founder", "Email": "ann@acme.com, jobs@acme.com", "Notes": "Met her"},
                 {"Company": "Busy", "Position": "AI engineer", "Stage": "Found"}, {"Company": "Other", "Stage": "Discard", "Link": "javascript:alert(1)"}, {"Company": ""}]
        self.assertEqual((pipeline.bring_in(table), pipeline.bring_in(table)), (2, 0))
        rows = {r["company"]: r for r in pipeline.rows()}
        self.assertEqual({c: r["stage"] for c, r in rows.items()}, {"Acme": "Applied", "Busy": "Interview", "Other": "Not interested"})
        acme = rows["Acme"]
        self.assertEqual((acme["contact"]["name"], acme["contact"]["email"], acme["site"], acme["notes"]), ("Ann Roe", "ann@acme.com", "acme.com", "Met her\nMore addresses: jobs@acme.com"))
        self.assertEqual(rows["Other"]["url"], "")

    def test_wrong_input(self):
        id = self.row()
        for bad in ({"stage": "Hired"}, {"site": "not a site"}, {"url": "javascript:alert(1)"}, {"contact": {"email": "ann at acme"}}, {"id": "x"}):
            with self.assertRaises(ValueError, msg=bad):
                pipeline.update([id], bad)
        with self.assertRaisesRegex(ValueError, "Already in your pipeline, under To apply"):
            pipeline.add({"company": "ACME", "role": "AI Engineer"})

    def test_a_damaged_file_is_never_overwritten(self):
        file = store.DATA / "pipeline.json"
        file.write_text("[{", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "backup"):
            pipeline.add({"company": "Acme"})
        self.assertEqual(file.read_text(encoding="utf-8"), "[{")

    def test_the_first_change_of_a_day_keeps_a_copy(self):
        for company in ("One", "Two", "Three"):
            pipeline.add({"company": company})
        [copy] = (store.DATA / "backup").iterdir()
        self.assertEqual([r["company"] for r in json.loads(copy.read_text(encoding="utf-8"))], ["One"])

    def test_commands(self):
        def run(*words):
            with mock.patch("sys.argv", ["app.py", *words]):
                return app.run_command(app.command_line())
        store.save("form.json", finder.clean(FORM))
        id = re.search(r"id (\w+)", run("add", '{"company": "Acme", "role": "AI engineer"}'))[1]
        run("update", id, '{"stage": "Applied"}')
        self.assertIn(f"## Waiting for an answer (1)\n\n- {id}: Acme, AI engineer. Applied. fit ", run("pipeline"))
        self.assertEqual(json.loads(run("pipeline", "--json"))[0]["stage"], "Applied")


def ahead(**time):
    """That much from now, or back with minus, as the page writes it."""
    return (datetime.now() + timedelta(**time)).isoformat(timespec="minutes")


class Scheduled(Data):
    """An email that goes out by itself, at the time you picked."""

    def setUp(self):
        super().setUp()
        store.save("keys.json", {"gmail": "sam@x.test", "gmail_password": "p"})
        store.save("profile.json", ME)
        self.post = mock.Mock(side_effect=lambda message, *login: message["Message-ID"])
        self.patch(mail, "send", self.post)
        self.patch(mail, "answers", lambda *asked: [])
        self.patch(app, "inbox", {"at": "", "error": ""})

    def later(self, on=None, **given):
        """An entry with a scheduled email. A time in the past stands for a time that has come."""
        id = self.row(**given)
        app.schedule({"id": id, "after": len(self.now(id)["sent"]), "on": ahead(days=1), "attach": False, "subject": "Hello", "body": "Hi Ann"})
        if on:
            pipeline.plan(id, self.now(id)["later"] | {"on": on})
        return id

    CONTACTED = {"stage": "Contacted", "sent": [{"at": days_ago(9), "to": "ann@acme.test", "subject": "Hello", "body": "Hi", "how": "gmail", "id": "<sent1>"}]}

    def test_goes_out_once_when_its_time_has_come(self):
        early, id = self.later(company="Not yet"), self.later(on=ahead(minutes=-1))
        self.assertEqual([app.send_due(), app.send_due()], [True, True])
        r, [message, *login] = self.now(id), self.post.call_args.args
        self.assertEqual((self.post.call_count, message["To"], message["Subject"], login), (1, "ann@acme.test", "Hello", ["sam@x.test", "p"]))
        self.assertIn("Hi Ann", message.get_body(("plain",)).get_content())
        self.assertEqual((r["stage"], len(r["sent"]), r["sent"][0]["id"], r["later"], r["draft"]), ("Contacted", 1, message["Message-ID"], None, None))
        self.assertEqual((self.now(early)["stage"], self.step(early)[1:]), ("To apply", (f"Goes out {pipeline.when(self.now(early)['later']['on'], date.today())}", False)))

    def test_what_goes_out_is_what_you_saw(self):
        id = self.later(on=ahead(minutes=-1))
        for changes in ({"draft": {"subject": "Hello", "body": "Something else"}}, {"contact": {"email": "else@x.test"}}):
            with self.assertRaisesRegex(ValueError, "Take it off the schedule first"):
                pipeline.update([id], changes)
        with self.assertRaisesRegex(ValueError, "Unknown field: later"):  # only the page can schedule: no command and no AI tool
            pipeline.update([id], {"later": {"on": ahead(days=1)}})
        app.send_due()
        self.assertEqual((self.post.call_args.args[0]["To"], self.now(id)["sent"][0]["body"]), ("ann@acme.test", "Hi Ann"))

    def test_taken_off_it_stays_a_draft(self):
        id = self.later(on=ahead(minutes=-1))
        app.schedule({"id": id, "on": ""})
        app.send_due()
        self.assertEqual((self.post.called, self.now(id)["draft"], self.step(id)[1]), (False, {"subject": "Hello", "body": "Hi Ann"}, "Email written"))
        with self.assertRaisesRegex(ValueError, "no longer on the schedule"):
            app.schedule({"id": id, "on": ""})

    def test_done_with_them_means_no_email(self):
        for stage, goes_out in (("Applied", True), ("Not interested", False), ("Replied", False), ("Rejected", False)):
            id = self.later(company=stage)
            pipeline.update([id], {"stage": stage})
            self.assertEqual(bool(self.now(id)["later"]), goes_out, stage)
            pipeline.update([id], {"stage": "To apply"})  # Undo
            self.assertEqual((bool(self.now(id)["later"]), self.step(id)[0]), (True, "scheduled"), stage)
        pipeline.update([id], {"skip": True})
        self.assertIsNone(self.now(id)["later"])

    def test_a_follow_up_stops_when_they_answered_a_minute_ago(self):
        id, other = self.later(on=ahead(minutes=-1), **self.CONTACTED), self.later(on=ahead(minutes=-1), company="Beta", contact={"email": "b@beta.test"}, **self.CONTACTED)
        reply = {"id": "<m1>", "refs": [], "from": "ann@acme.test", "kind": "reply", "at": pipeline.stamp(), "text": "Yes"}
        with mock.patch.object(mail, "answers", return_value=[reply]):
            app.send_due()
        r = self.now(id)
        self.assertEqual((r["stage"], len(r["sent"]), r["later"], [x["what"] for x in r["log"]][-2:]), ("Replied", 1, None, ["Ann Roe answered", "Cancelled the scheduled email"]))
        self.assertEqual(([c.args[0]["To"] for c in self.post.call_args_list], len(self.now(other)["sent"])), (["b@beta.test"], 2))

    def test_without_the_inbox_only_first_emails_go_out(self):
        follow_up, first = self.later(on=ahead(minutes=-9), **self.CONTACTED), self.later(on=ahead(minutes=-1), company="Beta", contact={"email": "b@beta.test"})
        with mock.patch.object(mail, "answers", side_effect=RuntimeError("Could not read Gmail")):
            self.assertFalse(app.send_due())
        self.assertEqual((self.step(follow_up)[0], self.now(first)["stage"], self.post.call_count), ("scheduled", "Contacted", 1))

    def test_offline_it_tries_again(self):
        id = self.later(on=ahead(minutes=-1))
        with mock.patch.object(mail, "send", side_effect=mail.Unreachable("Could not reach Gmail")):
            self.assertFalse(app.send_due())
        self.assertEqual(self.step(id)[0], "scheduled")
        self.assertTrue(app.send_due())
        self.assertEqual(self.now(id)["stage"], "Contacted")

    def test_a_little_late_goes_out_and_much_later_waits_for_you(self):
        late, too_late = self.later(on=ahead(hours=-3), company="Late"), self.later(on=ahead(hours=-5), company="Too late", contact={"email": "b@beta.test"})
        app.send_due()
        self.assertEqual((self.post.call_count, self.now(late)["stage"], self.step(too_late)), (1, "Contacted", ("missed", "Was not sent", True)))
        self.assertIn("This was to go out on ", self.now(too_late)["missed"])
        app.schedule({"id": too_late, "after": 0, "on": ahead(days=1), "subject": "Hello", "body": "Hi"})
        self.assertEqual((self.now(too_late)["missed"], self.step(too_late)[0]), (None, "scheduled"))

    def test_a_refusal_waits_for_you_with_the_reason(self):
        id = self.later(on=ahead(minutes=-1))
        with mock.patch.object(mail, "send", side_effect=RuntimeError("Daily limit reached")):
            app.send_due()
        app.send_due()
        self.assertEqual((self.post.called, self.now(id)["missed"], self.now(id)["draft"]["body"], self.step(id)[2]), (False, "Daily limit reached", "Hi Ann", True))
        pipeline.update([id], {"skip": True})
        self.assertEqual(self.step(id)[0], "apply")

    def test_stopped_in_the_middle_it_never_goes_out_twice(self):
        class PowerCut(BaseException):
            pass
        id = self.later(on=ahead(minutes=-1))
        with mock.patch.object(mail, "send", side_effect=PowerCut), self.assertRaises(PowerCut):
            app.send_due()
        self.assertEqual(self.step(id)[1], "Going out now")
        app.send_due()  # after a restart
        self.assertEqual((self.post.called, self.step(id)[0]), (False, "missed"))
        self.assertIn("Look in your Sent folder", self.now(id)["missed"])

    def test_what_cannot_be_scheduled(self):
        id = self.row()
        good = {"id": id, "after": 0, "on": ahead(days=1), "attach": False, "subject": "Hello", "body": "Hi Ann"}
        for change, want in (({"on": ahead(minutes=-5)}, "still to come"), ({"body": "Hi [name of the paper]"}, "First replace"), ({"body": " "}, "empty"), ({"subject": ""}, "subject"),
                             ({"attach": True}, "resume is no longer"), ({"after": 1}, "already sent")):
            with self.assertRaisesRegex(ValueError, want):
                app.schedule(good | change)
        store.save("keys.json", {})
        with self.assertRaisesRegex(ValueError, "Connect Gmail first"):
            app.schedule(good)
        self.assertIsNone(self.now(id).get("later"))

    def test_at_most_three_months_ahead(self):
        id, last = self.later(), ahead(days=92)
        mail_at = lambda on: app.schedule({"id": id, "after": 0, "on": on, "subject": "Hello", "body": "Hi Ann"})  # noqa: E731
        mail_at(last)
        with self.assertRaisesRegex(ValueError, "Check the year"):
            mail_at(ahead(days=93))
        self.assertEqual(self.now(id)["later"]["on"], last)  # the wrong time did not replace the right one

    def test_the_resume_goes_along(self):
        app.save_resume({"data": "JVBERi0xLjQ=", "name": "Sam.pdf"})
        id = self.row()
        app.schedule({"id": id, "after": 0, "on": ahead(days=1), "attach": True, "subject": "Hello", "body": "Hi"})
        pipeline.plan(id, self.now(id)["later"] | {"on": ahead(minutes=-1)})
        app.send_due()
        self.assertEqual([a.get_filename() for a in self.post.call_args.args[0].iter_attachments()], ["Sam.pdf"])

    def test_today_counts_the_day_you_pressed_the_button(self):
        view = lambda: pipeline.view(finder.clean(FORM), ME | {"goal": 2})  # noqa: E731
        id, same_person, other = self.later(), self.row(role="Data scientist"), self.row(company="Beta", contact={"email": "b@beta.test", "checked": True})
        seen = view()
        text = {r["id"]: (r["group"], r["next"]["text"]) for r in seen["rows"]}
        self.assertEqual(seen["today"], {"goal": 2, "sent": 0, "planned": 1, "left": 1, "ready": 1})
        self.assertEqual((text[id][0], text[same_person][1], text[other][1]), ("scheduled", "Already wrote to them", "Ready to send"))
        self.assertTrue(pipeline.details(same_person, finder.clean(FORM))["wrote_before"]["planned"])
        self.assertIn("## Scheduled (1)", app.pipeline_report(seen))
        pipeline.plan(id, {"on": ahead(minutes=-1), "made": days_ago(1), "attach": False})  # scheduled yesterday evening for this morning
        app.send_due()
        self.assertEqual(view()["today"], {"goal": 2, "sent": 1, "planned": 0, "left": 2, "ready": 1})

    def test_one_problem_does_not_stop_the_others(self):
        class Asleep(Exception):
            pass
        waits = mock.Mock(side_effect=[None, None, Asleep])
        self.patch(app.time, "sleep", waits)
        self.patch(app.traceback, "print_exc", lambda: None)
        with mock.patch.object(app, "send_due", side_effect=[OSError("disk full"), False, True]), self.assertRaises(Asleep):
            app.send_on_time()
        self.assertEqual([c.args[0] for c in waits.call_args_list], [60, 60, 15])


class Writing(Data):
    ACME = pipeline.new(company="Acme (via Some Recruiter)", role="AI engineer", contact={"name": "Dr. Ann Roe", "email": "ann@acme.test"})

    def test_a_draft_without_ai(self):
        d = outreach.draft(self.ACME, ME)
        self.assertTrue(d["body"].startswith("Hi Ann,\n\nI saw the AI engineer opening at Acme and"), d["body"])
        self.assertEqual(pipeline.gaps(d["body"]), [])
        self.assertTrue(pipeline.gaps(outreach.draft(self.ACME, outreach.YOU)["body"]))  # nothing is known about you, so that part is left to you
        self.assertEqual(outreach.draft(self.ACME | {"sent": [{"subject": "Hello", "body": d["body"]}]}, ME)["subject"], "Re: Hello")
        on_linkedin = outreach.draft(self.ACME | {"contact": {"name": "Hiring team", "profile": "https://x.test/a"}}, ME)["body"]
        self.assertTrue(on_linkedin.startswith("Hi there, ") and len(on_linkedin) <= 300, on_linkedin)
        unnamed = self.ACME | {"company": "Company not stated (via Some Recruiter)"}
        self.assertIn("I saw the AI engineer opening and wanted", outreach.draft(unnamed, ME)["body"])
        self.assertNotIn("not stated", json.dumps(outreach.draft(unnamed, ME)) + outreach.prompt(unnamed, ME))

    def test_writing_to_a_recruiter(self):
        row, me = self.ACME | {"company": "Some Agency", "role": "", "recruiter": True, "stage": "To apply"}, ME | {"role": "AI engineer"}
        first, later = outreach.draft(row, me), outreach.draft(row | {"stage": "Contacted", "sent": [{"subject": "Hello", "body": "Hi"}]}, me)
        self.assertEqual((pipeline.gaps(first["body"]), later["subject"]), ([], "Re: Hello"))
        self.assertIn("I am looking for my next role: AI engineer.", first["body"])
        self.assertIn("I am still looking for my next role: AI engineer.", later["body"])
        self.assertNotIn(ME["proudest"], later["body"])  # they know you
        for r, told in ((row, "Write a first email"), (row | {"stage": "Replied"}, "Write a check-in"), (row | {"stage": "Replied"}, "a recruitment agency")):
            self.assertIn(told, outreach.prompt(r, me))
        self.assertIn("at the recruitment agency", outreach._research(row))

    def test_an_email_about_a_paper(self):
        row = self.ACME | {"contact": {"name": "Ann Roe", "email": "ann@x.test"}, "paper": {"title": "Quick: Fast Things", "url": "https://x.test/1"}, "about": "We present Quick."}
        first = outreach.draft(row, ME)
        self.assertEqual((first["subject"], len(pipeline.gaps(first["body"]))), ('A few thoughts on your paper "Quick"', 2))
        self.assertIn("claim none", outreach.prompt(row, ME))  # the AI may not make up ideas and call them yours
        row |= {"liked": "I liked the cache.", "ideas": "Does it work for video?"}
        body, asked = outreach.draft(row, ME)["body"], outreach.prompt(row, ME)
        self.assertFalse(pipeline.gaps(body))
        for said in ("Dear Ann Roe,", '"Quick: Fast Things". I liked the cache.', "Does it work for video?", "Would you like to talk"):
            self.assertIn(said, body)
        for told in ("I liked the cache.", "Does it work for video?", "talk for 15 minutes", "not a job application", "We present Quick."):
            self.assertIn(told, asked)
        self.assertNotIn("claim none", asked)
        self.web({})  # the page of the paper cannot be read
        self.assertIn("in brackets", outreach.prompt(row | {"about": "", "ideas": ""}, ME))
        again = row | {"sent": [{"subject": "Hello", "body": body}]}
        self.assertIn('about your paper "Quick"', outreach.draft(again, ME)["body"])
        self.assertIn("follow-up number 1 of 1", outreach.prompt(again, ME))

    def test_an_ai_with_your_facts_has_no_tools(self):
        self.patch(outreach.shutil, "which", lambda command: command)
        answer = mock.Mock(stdout='shell_tool stable true\napps stable true\n{"subject": "a", "body": "b"}', stderr="")
        with mock.patch.object(outreach.subprocess, "run", return_value=answer) as ran:
            for command in outreach.AIS:
                self.assertEqual(outreach.ask("Hi", command), {"subject": "a", "body": "b"})
        lines = {c.args[0][0]: c.args[0] for c in ran.call_args_list}
        self.assertEqual(lines["claude"][lines["claude"].index("--tools") + 1], "")
        self.assertEqual(lines["codex"][1:6], ["exec", "--disable", "shell_tool", "--disable", "apps"])  # and no switch that this version does not know
        self.assertIn('web_search="disabled"', lines["codex"])

    def by_key(self, *answers):
        """APIs that answer with these, one after the other, each in the form that its documentation shows."""
        post = mock.Mock(side_effect=[a if isinstance(a, Exception) else mock.Mock(ok="error" not in str(a), json=lambda a=a: a) for a in answers])
        self.patch(requests, "post", post)
        return post

    CLAUDE = staticmethod(lambda *parts, stop="end_turn": {"content": [{"type": "text", "text": p} if isinstance(p, str) else p for p in parts], "stop_reason": stop})
    OPENAI = staticmethod(lambda text: {"output": [{"type": "reasoning", "summary": []}, {"type": "message", "content": [{"type": "output_text", "text": text}]}]})
    GEMINI = staticmethod(lambda text: {"steps": [{"type": "thought", "summary": [{"type": "text", "text": "{"}]}, {"type": "model_output", "content": [{"type": "text", "text": text}]}]})

    def test_an_ai_with_your_key_writes(self):
        store.save("keys.json", {"anthropic_key": "key-a", "openai_key": "key-o", "gemini_key": "key-g", "gemini_model": "another"})
        said = '{"subject": "a", "body": "b"}'
        asked = self.by_key(self.CLAUDE({"type": "thinking", "thinking": "{"}, said), self.OPENAI(said), self.GEMINI(said))
        for ai, host, key, model in (("anthropic", "api.anthropic.com", "key-a", "claude-sonnet-5-6"), ("openai", "api.openai.com", "key-o", "gpt-6.2-sol"), ("gemini", "generativelanguage.googleapis.com", "key-g", "another")):
            self.assertEqual(outreach.ask("Hi", ai), {"subject": "a", "body": "b"})
            (address,), sent = asked.call_args
            self.assertEqual((outreach.urlsplit(address).hostname, sent["json"]["model"], "tools" in sent["json"]), (host, model, False))  # it gets your facts, so it gets no tools
            self.assertEqual([k for k in ("key-a", "key-o", "key-g") if k in str(sent["headers"])], [key])

    def test_an_ai_with_your_key_searches(self):
        store.save("keys.json", {"anthropic_key": "a", "openai_key": "o"})
        search, found = {"type": "server_tool_use", "id": "1", "name": "web_search", "input": {}}, {"type": "web_search_tool_result", "tool_use_id": "1", "content": []}
        asked = self.by_key(self.CLAUDE("I look for {first}.", search, stop="pause_turn"), self.CLAUDE(found, '{"website": "acme.test", ', '"about": "Maps."}'),
                            self.OPENAI('{"website": "acme.test", "about": "Maps. ([acme.test](https://acme.test/a), [x.test](https://x.test))"}'))
        want = {"website": "acme.test", "about": "Maps.", "seen": []}
        self.assertEqual([outreach.ask("Hi", ai, web=True) for ai in ("anthropic", "openai")], [want, want])
        again = asked.call_args_list[1].kwargs["json"]
        self.assertEqual((again["messages"][1]["role"], again["messages"][1]["content"][1], len(again["tools"])), ("assistant", search, 2))  # it goes on where it stopped

    def test_which_ai_is_used(self):
        self.patch(outreach.shutil, "which", lambda command: None)
        used = lambda ai="auto": (outreach.chosen_ai(ME | {"ai": ai}), outreach.chosen_ai(ME | {"ai": ai}, web=True))  # noqa: E731
        self.assertEqual(used(), ("", ""))
        store.save("keys.json", {"gemini_key": "g"})
        self.assertEqual(used(), ("gemini", ""))  # Google's terms do not let it search
        store.save("keys.json", {"gemini_key": "g", "openai_key": "o"})
        self.assertEqual((used("gemini"), used("openai"), used("none")), (("gemini", "openai"), ("openai", "openai"), ("", "")))
        self.patch(outreach.shutil, "which", lambda command: command == "claude")
        self.assertEqual(used(), ("claude", "claude"))  # what you already pay for comes first

    def test_an_ai_key_is_tried_before_it_is_saved(self):
        refused = {"error": {"message": "This key is not valid."}}
        self.by_key(refused, [refused], requests.Timeout(), requests.ConnectionError(), self.OPENAI("Yes"))
        for ai, why in (("openai", "This key is not valid"), ("gemini", "This key is not valid"), ("anthropic", "took too long"), ("anthropic", "could not be reached")):
            with self.assertRaisesRegex(outreach.AiError, why):
                app.connect({f"{ai}_key": "wrong", f"{ai}_model": ""})
        self.assertEqual((store.load("keys.json", {}), app.you()["ai"]), ({}, "auto"))
        app.connect({"openai_key": " right ", "openai_model": ""})
        self.assertEqual((store.load("keys.json", {})["openai_key"], app.you()["ai"], app.setup({})["models"]["openai"]), ("right", "openai", ["gpt-6.2-sol", ""]))
        app.connect({"forget": ["openai_key", "openai_model"]})
        self.assertEqual(store.load("keys.json", {}), {})

    def web(self, pages):
        """A web that has only these pages."""
        def get(url):
            if url not in pages:
                raise requests.HTTPError("404")
            return mock.Mock(text=pages[url], url=url)
        self.patch(outreach, "_get", get)
        self.patch(outreach.time, "sleep", lambda seconds: None)

    def test_an_address_counts_when_the_search_came_upon_it_by_itself(self):
        line = lambda kind, **part: json.dumps({"type": kind, "message": {"content": [part]}})  # noqa: E731
        said = {"people": [], "website": "https://acme.test"}
        out = "\n".join([line("assistant", type="tool_use", id="1", input={"query": "Acme hiring"}), line("user", type="tool_result", tool_use_id="1", content="Mail your CV to Jo@acme.test. \nNot joann@acme.test"),
                         line("assistant", type="tool_use", id="2", input={"query": '"max@acme.test"'}), line("user", type="tool_result", tool_use_id="2", content=[{"type": "text", "text": 'Results for "max@acme.test": none'}]),
                         "not a message", json.dumps({"type": "result", "result": f"Here it is: {json.dumps(said)}"})])
        self.patch(outreach.shutil, "which", lambda command: command)
        with mock.patch.object(outreach.subprocess, "run", return_value=mock.Mock(stdout=out, stderr="")):
            got = outreach.ask("Hi", "claude", web=True)
        self.web({})
        self.assertEqual(got["website"], said["website"])
        printed = lambda name: outreach.published(f"{name}@acme.test", "https://acme.test/", got["seen"])  # noqa: E731
        self.assertEqual([printed(n) for n in ("jo", "max", "ann", "joann")], [True, False, False, True])  # it asked for max itself, and ann is only the end of joann
        self.web({"https://papers.test/1": "Second author: Lee. {max, a.roe}@acme.test"})  # as research papers print them
        self.assertEqual([outreach.published(f"{n}@acme.test", "https://papers.test/1") for n in ("a.roe", "max", "roe", "lee")], [True, True, False, False])
        self.assertTrue(outreach.published("a.roe@acme.test", "", [("acme paper", "{max, a.roe}@acme.test")]))
        self.web({"https://www.linkedin.com/posts/1": "max@acme.test", "https://acme.test/": "max@acme.test"})
        self.assertEqual([outreach.published("max@acme.test", page, got["seen"]) for page in ("https://www.linkedin.com/posts/1", "https://acme.test/", "")], [False, True, False])

    def test_addresses_are_built_like_the_others(self):
        for form, name, want in (("first.last", "Zoë Quinn", "zoe.quinn"), ("{first}{last}", "Dr. Ann Roe", "annroe"), ("flast", "Conan O'Brien", "cobrien"), ("firstname.l", "Ann Mary Roe", "ann.r"), ("first", "Cher", "cher"),
                                 ("first.last", "Cher", ""), ("as they like", "Ann Roe", ""), ("", "Ann Roe", ""), ("first.last", "王小明", "")):
            self.assertEqual(outreach.built(form, name, "acme.test"), want and want + "@acme.test", (form, name))

    def test_whether_a_mailbox_exists(self):
        says = lambda **answer: mock.patch.object(requests, "get", return_value=mock.Mock(json=lambda: answer))  # noqa: E731
        for answer, want in (({"email_state": "ok", "email_sub_state": "email_ok"}, "yes"), ({"email_state": "email_invalid", "email_sub_state": "failed_no_mailbox"}, "no"),
                             ({"email_state": "risky", "email_sub_state": "accept_all"}, "any"), ({"email_state": "email_invalid", "email_sub_state": "failed_mx_check"}, "no"),
                             ({"email_state": "email_invalid", "email_sub_state": "failed_smtp_check"}, ""), ({"email_state": "unknown"}, ""), ({"error_code": "free_limit_reached"}, "")):
            with says(**answer):
                self.assertEqual(outreach.mailbox("ann@acme.test"), want, answer)
        with mock.patch.object(requests, "get", side_effect=requests.ConnectionError):
            self.assertEqual(outreach.mailbox("ann@acme.test"), "")

    def contact(self, people, exists, contact=None, efv=None, **more):
        """Who `find_contact` picks at acme.test, when the search prints these addresses and these mailboxes exist.
        `efv`: what a pretend Email Finder Verifier finds for a last name, and the addresses that it confirms."""
        said = {"website": "https://acme.test", "people": [{"name": n, "role": role, "email": e, "email_page": "https://x.test/"} for n, role, e in people]} | more
        printed = " ".join(p["email"] for p in said["people"] if "made.up" not in p["email"]) + " " + said.get("inbox", "") + " jane@mail.test"
        self.patch(outreach, "chosen_ai", lambda you, web=False: "claude")
        self.patch(outreach, "ask", lambda *a, **kw: said | {"seen": [("acme", printed.lower())]})
        self.asked = []
        self.patch(outreach, "mailbox", lambda email: self.asked.append(email) or exists.get(email, exists.get("*", "no")))
        self.looked_up = []

        def answer(key, what, **about):
            self.looked_up.append(about.get("email") or about["last_name"])
            finds, confirms = efv  # without a key nothing may be asked
            return {"email": finds.get(about["last_name"])} if what == "find" else {"verified": about["email"] in confirms}
        self.patch(outreach, "efv", answer)
        self.web({})
        got = pipeline.clean(outreach.find_contact(pipeline.new(company="Acme", contact=contact or {}), ME, "key" if efv else ""))
        return got["contact"], got["people"]

    HR, BOSS = ("Rita Hall", "HR Business Partner"), ("Ann Roe", "Founder")

    def test_an_address_of_their_own_comes_before_a_shared_inbox(self):
        got, others = self.contact([(*self.HR, ""), (*self.BOSS, "ann@acme.test")], {"ann@acme.test": "yes"}, inbox="careers@acme.test")
        self.assertEqual((got["name"], got["email"], got["from"], got.get("note")), ("Ann Roe", "ann@acme.test", "https://x.test/", None))
        self.assertEqual([(p.get("name"), p.get("email")) for p in others], [(None, "careers@acme.test"), ("Rita Hall", None)])
        self.assertEqual(self.contact([(*self.HR, "")], {}, inbox="privacy@acme.test")[0].get("email"), None)
        got, _ = self.contact([(*self.BOSS, "hr@acme.test")], {})  # an inbox is not hers, whoever named it
        self.assertEqual((got["name"], got["email"], pipeline.shared(got["email"]), "hr@acme.test" in self.asked), ("Ann Roe", "hr@acme.test", True, False))

    def test_an_address_that_nobody_prints_needs_a_mailbox(self):
        form = {"form": "first.last@acme.test", "inbox": "careers@acme.test"}
        got, _ = self.contact([(*self.HR, "")], {"rita.hall@acme.test": "yes"}, **form)
        self.assertEqual((got["email"], got["checked"], got.get("from")), ("rita.hall@acme.test", True, None))
        self.assertIn("Not printed anywhere. It is built like their other addresses. The mailbox exists.", got["note"])
        got, others = self.contact([(*self.HR, "")], {"*": "any"}, **form)  # their server takes every name
        self.assertEqual((got["email"], others[0]["email"], "this app cannot confirm it" in others[0]["note"]), ("careers@acme.test", "rita.hall@acme.test", True))
        self.assertEqual(self.contact([(*self.HR, "")], {"*": "any"}, **form | {"inbox": "info@acme.test"})[0]["email"], "rita.hall@acme.test")
        rita = {"name": "Rita Hall", "role": "HR Business Partner"}
        got, others = self.contact([(*self.HR, "")], {"*": "no"}, **form)
        self.assertEqual((got["email"], others), ("careers@acme.test", [rita]))
        got, others = self.contact([(*self.HR, "")], {"*": ""}, **form)  # the checks for today are used up: it stays, for the person to decide
        self.assertEqual((got["email"], others), ("careers@acme.test", [rita, rita | {"email": "rita.hall@acme.test", "note": "Not printed anywhere. It is built like their other addresses.", "checked": False}]))
        got, others = self.contact([(*self.BOSS, "ann@acme.test"), (*self.HR, "")], {"*": "yes"}, form="first.last@acme.test")  # no check is spent once somebody can be reached for sure
        self.assertEqual((got["email"], others, self.asked), ("ann@acme.test", [rita], ["ann@acme.test"]))

    def test_a_company_that_prints_no_address_at_all(self):
        got, _ = self.contact([(*self.BOSS, "")], {"ann@acme.test": "yes"}, inbox="careers@acme.test")
        self.assertEqual((got["email"], got["note"], got["checked"], self.asked), ("ann@acme.test", "Not printed anywhere. The mailbox exists. " + self.WHOSE, True, ["ann@acme.test"]))
        self.contact([(*self.BOSS, "")], {"aroe@acme.test": "yes"})
        self.assertEqual(self.asked, ["ann@acme.test", "ann.roe@acme.test", "aroe@acme.test"])
        ann = {"name": "Ann Roe", "role": "Founder"}
        for answer, why in (("any", " Their mail server takes every name, so this app cannot confirm it."), ("", "")):  # a guess is there to choose, and never chosen by itself
            guess = ann | {"email": "ann@acme.test", "note": "A guess, because nobody's own address is printed." + why, "checked": False}
            self.assertEqual((self.contact([(*self.BOSS, "")], {"*": answer}), self.asked), ((ann, [guess]), ["ann@acme.test"]))
            got, others = self.contact([(*self.BOSS, "")], {"*": answer}, inbox="info@acme.test")
            self.assertEqual((got["name"], got["email"], others), ("Ann Roe", "info@acme.test", [ann, guess]))

    WHOSE = "It shows no last name, so it could be someone else there with the same first name."

    def test_a_key_finds_people_who_print_no_address(self):
        found = "Not printed anywhere. Email Finder Verifier found it. The mailbox exists."
        people, finds = [(*self.HR, ""), (*self.BOSS, "")], {"hall": "Rita.Hall@acme.test", "roe": "ann@acme.test"}
        got, others = self.contact(people, {}, efv=(finds, ("rita.hall@acme.test", "ann@acme.test")), inbox="careers@acme.test")
        self.assertEqual((got["name"], got["email"], got["note"], got["checked"]), ("Rita Hall", "rita.hall@acme.test", found, True))
        self.assertEqual([(p.get("name"), p["email"], p.get("note")) for p in others], [("Ann Roe", "ann@acme.test", f"{found} {self.WHOSE}"), (None, "careers@acme.test", None)])
        self.assertEqual(self.asked, [])  # none of the free checks are spent
        got, others = self.contact(people, {}, efv=(finds, ("ann@acme.test",)), form="first.last@acme.test", inbox="careers@acme.test")  # others there show their last name
        self.assertEqual((got["email"], [p.get("email") for p in others]), ("careers@acme.test", ["ann@acme.test", None]))
        self.assertEqual(self.looked_up, ["rita.hall@acme.test", "hall", "ann.roe@acme.test", "roe", "ann@acme.test"])  # the usual form first, and nothing twice

    def test_a_key_that_confirms_nothing_proves_nothing(self):
        got, others = self.contact([(*self.HR, "")], {"*": "any"}, efv=({"hall": "rita@acme.test"}, ()), inbox="info@acme.test")
        rita = {"name": "Rita Hall", "role": "HR Business Partner"}
        self.assertEqual((got["email"], others), ("info@acme.test", [rita, rita | {"email": "rita@acme.test", "note": "Not printed anywhere. Email Finder Verifier found it.", "checked": False}]))
        self.assertEqual(self.contact([(*self.HR, "")], {"rita@acme.test": "yes"}, efv=({"hall": "rita@acme.test"}, ()))[0]["email"], "rita@acme.test")  # the free check can still say yes
        got, others = self.contact([(*self.HR, "")], {"*": "any"}, efv=({}, ()), inbox="info@acme.test")  # it knows nobody: then a guess would only be wrong
        self.assertEqual((got["email"], others, self.looked_up), ("info@acme.test", [rita], ["hall"]))
        got, others = self.contact([(*self.HR, "")], {"*": "any"}, efv=({}, ()), form="first@acme.test", inbox="info@acme.test")  # a form that others there have may still be right
        self.assertEqual((got["email"], [(p.get("email"), p.get("checked")) for p in others]), ("info@acme.test", [(None, None), ("rita@acme.test", False)]))

    def test_a_printed_address_needs_no_look_up(self):
        self.contact([(*self.BOSS, "ann@acme.test")], {}, efv=({}, ("ann@acme.test",)))
        self.assertEqual(self.looked_up, ["ann@acme.test"])
        got, _ = self.contact([(*self.BOSS, "ann@old.test")], {}, efv=({"roe": "ann.roe@acme.test"}, ("ann@old.test", "ann.roe@acme.test")))  # printed at a company she has left
        self.assertEqual((got["email"], self.looked_up), ("ann.roe@acme.test", ["ann@old.test", "roe", "ann.roe@acme.test"]))
        got, _ = self.contact([(*self.BOSS, "made.up@acme.test")], {"*": "any"}, efv=({"roe": "aroe@acme.test"}, ("aroe@acme.test",)))
        self.assertEqual(got["email"], "aroe@acme.test")

    def test_a_slow_mail_server_does_not_hold_up_the_search(self):
        clock = iter(range(0, 10_000, 40))
        with mock.patch.object(outreach.time, "monotonic", lambda: next(clock)):
            self.contact([(f"P{c} Roe{c}", "Engineer", "") for c in "abcde"], {}, efv=({}, ()))
        self.assertEqual(self.looked_up, ["roea", "roeb"])

    def test_what_email_finder_verifier_answers(self):
        busy, good, refused = mock.Mock(status_code=429), mock.Mock(status_code=200, ok=True, json=lambda: {"verified": True}), mock.Mock(status_code=402, ok=False)
        self.patch(outreach.time, "sleep", lambda seconds: None)
        for answers, want, times in (([busy, good], {"verified": True}, 2), ([busy] * 9, {}, 3), ([refused], {}, 1), ([requests.ConnectionError()], {}, 1)):
            with mock.patch.object(requests, "get", side_effect=answers) as get:
                self.assertEqual((outreach.efv("secret", "verify", email="ann@acme.test"), get.call_count), (want, times))
            self.assertEqual((get.call_args.kwargs["params"], "secret" in get.call_args.args[0]), ({"email": "ann@acme.test"}, False))

    def test_only_a_key_that_works_is_saved(self):
        self.patch(outreach, "efv", lambda key, what: {"credits_left": 5} if key == "right" else {})
        with self.assertRaisesRegex(ValueError, "did not accept this key"):
            app.connect({"emailfinder_key": "wrong"})
        self.assertEqual(store.load("keys.json", {}), {})
        app.connect({"emailfinder_key": " right "})
        self.assertEqual(store.load("keys.json", {}), {"emailfinder_key": "right"})

    def test_an_address_that_moved_with_the_company(self):
        got, _ = self.contact([(*self.BOSS, "annroe@old.test")], {"annroe@acme.test": "yes"})
        self.assertEqual((got["email"], self.asked), ("annroe@acme.test", ["annroe@old.test", "annroe@acme.test"]))
        self.assertIn("Printed as annroe@old.test", got["note"])
        still = self.contact([(*self.BOSS, "annroe@old.test")], {"annroe@old.test": "yes"})[0]
        self.assertEqual((still["email"], still["note"]), ("annroe@old.test", "This address is at old.test, not at acme.test."))
        self.assertEqual(self.contact([(*self.HR, "")], {"rita@mail.test": "yes"}, form="first@mail.test")[0]["email"], "rita@mail.test")  # their mail has another domain than their website
        self.assertEqual(self.contact([(*self.HR, "")], {"rita@evil.test": "yes"}, form="first@evil.test")[0].get("email"), None)  # but only one that the search has seen

    def test_someone_who_may_have_left(self):
        got, others = self.contact([(*self.BOSS, "ann@old.test")], {"*": "yes"}, inbox="careers@acme.test")
        self.assertEqual((got["email"], others[0]["email"]), ("careers@acme.test", "ann@old.test"))
        for near in ("ann@acme.example", "ann@acmelabs.test", "ann@mail.acme.test"):
            self.assertNotIn("note", self.contact([(*self.BOSS, near)], {"*": "yes"}, inbox="careers@acme.test")[0], near)

    def test_capital_letters_make_no_other_address(self):
        got, others = self.contact([(*self.BOSS, "Ann@Acme.test"), (*self.HR, "Rita@Acme.test")], {"*": "yes", "ann.roe@acme.test": "no", "aroe@acme.test": "no"}, {"name": "Ann Roe", "bad": "ANN@acme.test"}, inbox="Jobs@acme.test")
        self.assertEqual((got["email"], [p.get("email") for p in others]), ("rita@acme.test", ["jobs@acme.test", None]))
        r = pipeline.new(company="Acme", contact={"email": "Jobs@Acme.test"}, people=[{"email": "RITA@acme.test"}])
        again = outreach.find_contact(r, ME)
        self.assertEqual(sorted(p["email"] for p in [again["contact"], *again["people"]] if p.get("email")), ["ann@acme.test", "jobs@acme.test", "rita@acme.test"])

    def test_an_address_the_ai_named_without_a_page(self):
        for answer, want in (("yes", ("made.up@acme.test", True)), ("any", ("made.up@acme.test", False)), ("no", (None, None))):
            got, _ = self.contact([(*self.BOSS, "made.up@acme.test")], {"*": answer})
            self.assertEqual((got.get("email"), got.get("checked")), want)
        self.assertEqual(self.contact([(*self.BOSS, "made.up@acme.test")], {"*": "any"}, inbox="info@acme.test")[0]["email"], "info@acme.test")

    def test_the_free_checks_are_not_wasted(self):
        people = [(f"P{c} Roe", "Engineer", "") for c in "abcde"]
        self.contact(people, {}, form="first")
        self.assertEqual(len(self.asked), 3)
        self.contact(people, {"*": "any"}, form="first")
        self.assertEqual(len(self.asked), 1)  # one answer holds for all names there
        _, others = self.contact([(*self.BOSS, "ann@acme.test"), (*self.HR, "rita@acme.test"), ("Max Lee", "CTO", "")], {"*": "yes"}, form="first")
        self.assertEqual((self.asked, [p.get("email") for p in others]), (["ann@acme.test"], ["rita@acme.test", None]))

    def test_whom_you_already_know_stays(self):
        ann = {"name": "Roe Ann", "role": "CEO", "profile": "https://www.linkedin.com/in/annroe"}
        got, _ = self.contact([(*self.BOSS, "ann@acme.test")], {"*": "yes"}, ann)
        self.assertEqual(got, ann | {"email": "ann@acme.test", "from": "https://x.test/", "checked": True})
        got, others = self.contact([(*self.HR, "rita@acme.test")], {"*": "yes"}, ann)  # an address never goes with somebody else's name
        self.assertEqual((got["name"], got["email"], others), ("Rita Hall", "rita@acme.test", [ann]))
        mine = {"name": "Jo", "email": "jo@acme.test", "checked": True}
        got, others = self.contact([(*self.HR, "rita@acme.test")], {"*": "yes"}, mine)
        self.assertEqual((got, others[0]["email"]), (mine, "rita@acme.test"))
        got, others = self.contact([(*self.BOSS, "ann@acme.test"), (*self.HR, "contact@acme.test")], {"*": "yes"}, {"name": "Ann Roe", "email": "contact@acme.test", "checked": True}, inbox="contact@acme.test")
        self.assertEqual((got["email"], others), ("ann@acme.test", [{"email": "contact@acme.test", "checked": True}, {"name": "Rita Hall", "role": "HR Business Partner"}]))
        got, _ = self.contact([(*self.BOSS, "ann@acme.test"), (*self.HR, "rita@acme.test")], {"rita@acme.test": "yes"}, {"name": "Ann Roe", "bad": "ann@acme.test"})
        self.assertEqual((got["email"], "ann@acme.test" in self.asked), ("rita@acme.test", False))  # the one that came back is not tried again

    def test_a_second_search_adds_to_the_first(self):
        self.contact([(*self.HR, "rita@acme.test")], {"*": "yes"}, about="Acme makes tools.")
        r = pipeline.new(company="Acme", contact={"email": "ann@acme.test"}, people=[{"email": "max@acme.test"}, {"email": "rita@acme.test"}, {"name": "Lee Park"}], about="Old text")
        first, second = outreach.find_contact(r, ME), outreach.find_contact(r | {"searched": True}, ME)
        self.assertEqual([p["email"] for p in first["people"]], ["rita@acme.test", "max@acme.test"])
        self.assertEqual((first["about"], second.get("about")), ("Acme makes tools.\n\nOld text", None))
        asks = lambda **contact: outreach._research(pipeline.new(company="Acme", contact=contact))  # noqa: E731
        self.assertIn("They can already write to Ann. Find other people.", asks(name="Ann", email="ann@acme.test"))
        self.assertIn("They know this name already: Ann (CEO). Look for this person first.", asks(name="Ann", role="CEO", email="contact@acme.test"))
        self.assertIn("The address ann@acme.test does not work.", asks(name="Ann", bad="ann@acme.test"))
        self.assertNotIn("They ", asks().split("What we know")[1].split("\n")[0])

    def test_the_hiring_address_on_their_website(self):
        self.web({"https://acme.test/": '<meta name="description" content="Acme makes tools."><a href="/contact">Contact</a><a href="https://other.test/jobs">Jobs</a>',
                  "https://acme.test/contact": "sales@acme.test info@acme.test careers [at] acme [dot] test jo@partner.test", "https://other.test/jobs": "x@acme.test"})
        got = outreach.look("acme.test")
        self.assertEqual((got["about"], [a for a, _ in got["found"]]), ("Acme makes tools.", ["careers@acme.test", "info@acme.test"]))
        self.web({"https://acme.test/robots.txt": "User-agent: *\nDisallow: /", "https://acme.test/": "careers@acme.test"})
        with self.assertRaisesRegex(RuntimeError, "asks programs not to read it"):
            outreach.look("acme.test")

    def test_an_address_the_ai_made_up_is_not_trusted(self):
        said = {"website": "https://acme.test", "people": [{"name": "Ann Roe", "email": "ann@acme.test", "email_page": "https://acme.test/team"}]}
        self.patch(outreach, "chosen_ai", lambda you, web=False: "claude")
        self.patch(outreach, "ask", lambda *a, **kw: said)
        self.patch(outreach, "mailbox", lambda email: "")
        for team, want in (("Ann Roe, founder", ("ann@acme.test", False)), ("Ann Roe: ann@acme.test", ("ann@acme.test", True)), ("Write to hello@acme.test", ("hello@acme.test", True))):
            self.web({"https://acme.test/": '<a href="/team">Team</a>', "https://acme.test/team": team})
            contact = pipeline.clean(outreach.find_contact(pipeline.new(company="Acme"), ME))["contact"]
            self.assertEqual((contact["email"], contact["checked"]), want)

    def test_pages_on_this_computer_and_network_are_never_read(self):
        at = lambda ip: [(0, 0, 0, "", (ip, 0))]  # noqa: E731
        moved = mock.Mock(is_redirect=True, headers={"Location": "http://router.test/"})
        for ips, asked in ((["127.0.0.1"], 0), (["192.168.1.1"], 0), (["169.254.169.254"], 0), (["::1"], 0), (["93.184.216.34", "10.0.0.1"], 1)):
            with mock.patch.object(outreach.socket, "getaddrinfo", side_effect=map(at, ips)), mock.patch.object(requests, "get", return_value=moved) as get, \
                    self.assertRaises(requests.RequestException):
                outreach._get("https://acme.test/")
            self.assertEqual(get.call_count, asked, ips)

    def prepare(self, find, goal=2):
        store.save("profile.json", {"one_line": "I build tools.", "goal": goal})
        self.patch(outreach, "chosen_ai", lambda you, web=False: "claude")
        self.patch(outreach, "find_contact", find)
        self.patch(outreach, "write", lambda r, me: {"subject": "Hello", "body": f"Hi {r['company']}"})
        app.do_prepare()

    def test_prepares_as_many_as_are_left_for_today(self):
        ids = [self.row(company=c, role=role, contact=contact) for c, role, contact in (
            ("Has address", "AI engineer", {"email": "a@a.test", "checked": True}), ("Nobody there", "AI engineer", {}), ("Found", "AI engineer", {}), ("Later", "Cook", {}))]

        store.save("keys.json", {"emailfinder_key": "k"})

        def find(r, me, key):
            self.assertEqual(key, "k")
            if r["company"] == "Nobody there":
                raise RuntimeError("Nobody found")
            return {"contact": {"email": "b@b.test"}, "searched": True}
        self.prepare(find)
        self.assertEqual([(bool(self.now(i)["draft"]), bool(self.now(i).get("searched"))) for i in ids], [(True, False), (False, True), (True, True), (False, False)])

    def test_a_shared_inbox_is_replaced_before_it_counts_as_ready(self):
        inbox = {"email": "careers@a.test", "checked": True}
        ids = [self.row(company=c, contact=inbox | {"email": f"careers@{c.lower()}.test"}, draft={"subject": "Hello", "body": "Hi there,\n\nHi there, again."}) for c in "AB"]
        find = mock.Mock(side_effect=[{"contact": {"name": "Rita Hall", "email": "rita@a.test"}, "searched": True}, RuntimeError("Nobody found")])
        self.prepare(find)
        self.assertEqual([self.now(i)["contact"]["email"] for i in ids], ["rita@a.test", "careers@b.test"])
        self.assertEqual([self.now(i)["draft"]["body"] for i in ids], ["Hi Rita,\n\nHi there, again.", "Hi there,\n\nHi there, again."])  # what you wrote stays
        app.do_prepare()
        self.assertEqual(find.call_count, 2)  # nobody is looked for twice

    def test_nobody_is_looked_for_at_a_company_without_a_name(self):
        self.row(company="Company not stated (via Some Agency)", contact={})
        find = mock.Mock()
        with self.assertRaisesRegex(RuntimeError, "No email could be prepared"):
            self.prepare(find)
        find.assert_not_called()

    def test_an_ai_that_does_not_work_stops_the_preparing(self):
        ids = [self.row(company=c, contact={}) for c in "ABC"]
        find = mock.Mock(side_effect=outreach.AiError("Limit reached"))
        with self.assertRaisesRegex(RuntimeError, "Limit reached"):
            self.prepare(find)
        self.assertEqual((find.call_count, [self.now(i).get("searched") for i in ids]), (2, [None] * 3))  # they are looked for again next time


class Mail(unittest.TestCase):
    def incoming(self, text="Yes", kind="plain", **headers):
        m = EmailMessage()
        for name, value in headers.items():
            m[name.replace("_", "-")] = value
        m.set_content(text, subtype=kind)
        return m

    def test_what_an_email_in_the_inbox_is(self):
        kind = lambda **headers: (mail.classify(self.incoming(**headers), {"<sent1>"}, {"ann@acme.test"}) or {}).get("kind")  # noqa: E731
        ann, robot = "Ann <ann@acme.test>", "mailer-daemon@googlemail.com"
        self.assertEqual([kind(From=ann), kind(From="Roe, Ann <ann@acme.test>"), kind(From="boss@acme.test", References="<x> <sent1>")], ["reply"] * 3)
        self.assertEqual([kind(From="shop@shop.test"), kind(From='"ann@acme.test" <note@social.test>'), kind(From=ann, Precedence="bulk"), kind(From=robot, X_Failed_Recipients="else@x.test"),
                          kind(From=ann, Message_ID="<sent1>")], [None] * 5)  # the last one is your own email
        self.assertEqual([kind(From=ann, Auto_Submitted="auto-replied"), kind(From=ann, Subject="Out of office: Hello")], ["away", "away"])
        self.assertEqual(kind(From=robot, X_Failed_Recipients="ann@acme.test"), "bounce")

    def test_an_email_from_somebody_new(self):
        kind = lambda **headers: (mail.classify(self.incoming(**{"From": "Joe <joe@agency.test>", "Subject": "A job"} | headers), set(), {"ann@acme.test"}, lambda sender, subject: "job" in subject) or {}).get("kind")  # noqa: E731
        self.assertEqual([kind(), kind(Subject="Lunch"), kind(List_Unsubscribe="<https://x.test>"), kind(Auto_Submitted="auto-generated"), kind(From="Naukri <info@naukri.com>")], ["offer"] + [None] * 4)
        calendar = {"Sender": "Google Calendar <calendar-notification@google.com>", "Auto_Submitted": "auto-generated"}
        self.assertEqual([kind(**calendar), kind(From="Ann <ann@acme.test>", **calendar)], ["offer", "reply"])  # a person made the invitation

    def test_when_a_meeting_is(self):
        def when(start, method="REQUEST"):
            m = self.incoming("See you")
            m.add_alternative(f"BEGIN:VCALENDAR\r\nMETHOD:{method}\r\nBEGIN:VTIMEZONE\r\nDTSTART:19700101T000000\r\nEND:VTIMEZONE\r\nBEGIN:VEVENT\r\nDTSTART{start}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", subtype="calendar")
            return mail.invited(m)
        here = datetime.fromisoformat("2027-01-05T09:30+00:00").astimezone().strftime("%Y-%m-%dT%H:%M")
        self.assertEqual([when(":20270105T093000Z"), when(";TZID=Asia/Kolkata:20270105T150000"), when(';TZID="India\r\n  Standard Time":20270105T150000')], [here, here, "2027-01-05T15:00"])
        self.assertEqual([when(":20270105T093000Z", "CANCEL"), when(";VALUE=DATE:20270105"), when(":20271399T093000Z"), mail.invited(self.incoming())], [""] * 4)

    def test_the_jobs_in_an_alert(self):
        card = '<a href="{0}?token=mine"><img></a><a href="{0}?token=mine"><b>{1}</b></a>{2}'
        linkedin = "<style>a { color: red }</style><a href='https://www.linkedin.com/comm/feed/'>Home</a>" + "".join(card.format(f"https://www.linkedin.com/comm/jobs/view/{n}/", title, rest) for n, title, rest in (
            (4000000001, "AI Engineer", "<p>Acme &middot; Pune (Remote)</p><p>₹20L/yr - ₹30L/yr</p><p>Easy Apply</p>"), (4000000002, "ML Engineer", "<p>Beta · Delhi</p>"))) + "<a href='https://www.linkedin.com/comm/jobs/alerts'>Manage</a>"
        naukri = ('<a href="https://dl.naukri.com?data=1&redirect=https%3A%2F%2Fwww.naukri.com%2Fjob-listings-ai-engineer-acme-141226001122%3Fsid%3Dmine">'
                  '<div>AI Engineer</div><div>Acme</div><div>4.3</div><div>(12 Reviews)</div><div>3-5 Yrs</div><div>Pune</div><div>12-18 Lacs PA</div></a>')
        read = lambda page, site: [tuple(j.values()) for j in mail.jobs_in(page, mail.ALERTS[site][1])]  # noqa: E731
        self.assertEqual(read(linkedin, "LinkedIn"), [("AI Engineer", "https://www.linkedin.com/jobs/view/4000000001", "Acme", "Pune (Remote)", "", "₹20L/yr - ₹30L/yr"),
                                                      ("ML Engineer", "https://www.linkedin.com/jobs/view/4000000002", "Beta", "Delhi", "", "")])
        self.assertEqual(read(naukri, "Naukri"), [("AI Engineer", "https://www.naukri.com/job-listings-ai-engineer-acme-141226001122", "Acme", "Pune", "3-5 Yrs", "12-18 Lacs PA")])

    def test_reads_alerts_that_you_archived(self):
        letter = self.incoming('<a href="https://www.naukri.com/job-listings-ai-engineer-1412260011">AI Engineer</a><p>Acme</p>', "html", From="Naukri <alerts@naukri.com>", Date="Mon, 04 May 2026 12:00:00 +0530")
        box = mock.MagicMock()
        box.__enter__.return_value = box
        box.list.return_value = "OK", [rb'(\HasNoChildren) "/" "INBOX"', rb'(\All \HasNoChildren) "/" "[Gmail]/Alle Nachrichten"']
        box.search.return_value, box.fetch.return_value = ("OK", [b"7"]), ("OK", [(b"7 (BODY[]<0> {9}", letter.as_bytes()), b")"])
        with mock.patch.object(mail, "_imap", return_value=box):
            [(site, day, jobs)] = mail.alerts("sam@x.test", "p", date(2026, 5, 1))
        self.assertEqual((site, day, jobs[0]["title"], jobs[0]["company"]), ("Naukri", date(2026, 5, 4), "AI Engineer", "Acme"))
        box.select.assert_called_once_with('"[Gmail]/Alle Nachrichten"', readonly=True)
        self.assertIn("PEEK", box.fetch.call_args.args[1])

    def test_reads_the_inbox_without_changing_it(self):
        head, rest = b"From: Ann <ann@acme.test>\r\nMessage-ID: <r1>\r\n\r\n", b"Yes!\r\n> Hi Ann"
        box = mock.MagicMock()
        box.__enter__.return_value = box
        box.search.return_value = "OK", [b"1 2"]
        box.fetch.side_effect = [("OK", [(b"1 (BODY[HEADER.FIELDS (FROM)] {23}", b"From: shop@shop.test\r\n\r\n"), b")", (b"2 (BODY[HEADER.FIELDS (FROM)] {47}", head), b")"]),
                                 ("OK", [b"2 (FLAGS ())", (b"2 (BODY[]<0> {61}", head + rest), b")"])]  # servers may add news of their own to an answer
        with mock.patch.object(mail, "_imap", return_value=box):
            got = mail.answers("sam@x.test", "p", date.today(), set(), {"ann@acme.test"})
        self.assertEqual([(m["kind"], m["id"], m["text"]) for m in got], [("reply", "<r1>", "Yes!")])
        box.select.assert_called_once_with("INBOX", readonly=True)
        self.assertTrue(all("PEEK" in c.args[1] for c in box.fetch.call_args_list))  # so that nothing is marked as read

    def test_only_the_new_words_of_an_answer(self):
        for text in ("Yes!\n\nOn Mon, 4 May 2026 at 10:00, Sam Poe <sam@x.test>\nwrote:\n> Hi", "Yes!\n-----Original Message-----\nFrom: Sam", "Yes!\n> Hi Ann"):
            self.assertEqual(mail.said(self.incoming(text)), "Yes!", text)
        self.assertEqual(mail.said(self.incoming('<div>Yes!<br></div><div class="gmail_quote">Hi</div>', "html")), "Yes!")

    def test_whether_it_is_safe_to_send_again(self):
        def send(sign_in=None, take=None, leave=None):
            s = mock.Mock(login=mock.Mock(side_effect=sign_in), send_message=mock.Mock(side_effect=take), quit=mock.Mock(side_effect=leave))
            with mock.patch.object(mail.smtplib, "SMTP_SSL", return_value=s):
                try:
                    return mail.send({"Message-ID": "<sent1>"}, "sam@x.test", "p")
                except RuntimeError as e:
                    return type(e).__name__, str(e)
        gone, busy, refused = mail.smtplib.SMTPServerDisconnected("gone"), mail.smtplib.SMTPDataError(421, b"Try later"), mail.smtplib.SMTPDataError(550, b"Daily limit")
        login = mail.smtplib.SMTPAuthenticationError
        self.assertEqual((send(), send(leave=gone), send(leave=TimeoutError())), ("<sent1>",) * 3)  # a bad goodbye does not take the email back
        self.assertEqual([send(**x)[0] for x in ({"sign_in": gone}, {"sign_in": TimeoutError()}, {"sign_in": login(454, b"")}, {"take": busy})], ["Unreachable"] * 4)
        self.assertEqual([send(**x)[0] for x in ({"sign_in": login(535, b"")}, {"take": refused}, {"take": gone}, {"take": TimeoutError()})], ["RuntimeError"] * 4)
        self.assertIn("Daily limit", send(take=refused)[1])
        self.assertIn("Look in your Sent folder", send(take=gone)[1])
        with mock.patch.object(mail.smtplib, "SMTP_SSL", side_effect=OSError):
            self.assertRaises(mail.Unreachable, mail.send, {}, "sam@x.test", "p")

    def test_a_follow_up_stays_in_the_thread(self):
        m = mail.build(("Sam Poe", "sam@x.test"), "ann@acme.test", "Re: Hello", "1 < 2\nBye", ["<a>", "<b>"])
        self.assertEqual((m["In-Reply-To"], m["References"]), ("<b>", "<a> <b>"))
        self.assertIn("1 &lt; 2<br>Bye", m.get_body(("html",)).get_content())


class Page(Data):
    """The real server on a free port."""

    def setUp(self):
        super().setUp()
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Page)
        self.patch(app, "PORT", self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, path, body=None, **headers):
        """(status, answer)"""
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"Content-Type": "application/json"} | headers)
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, json.loads(text) if text.startswith("{") else text

    def test_only_this_page_gets_in(self):
        store.save("keys.json", {"gmail": "sam@x.test", "gmail_password": "secret-word"})
        self.assertEqual(self.ask("/")[0], 200)
        self.assertNotIn("secret-word", json.dumps(self.ask("/api/setup")))
        for path, body, headers, want in (("/", None, {"Host": "evil.test"}, 403), ("/api/add", {"company": "X"}, {"Origin": "https://evil.test"}, 403),
                                          ("/api/add", {"company": "X"}, {"Content-Type": "text/plain"}, 415), ("/../data/keys.json", None, {}, 404), ("/app.py", None, {}, 404)):
            self.assertEqual(self.ask(path, body, **headers)[0], want, (path, headers))
        self.assertEqual(pipeline.rows(), [])

    def test_notion_on_and_off(self):
        there = NotionServer()
        self.patch(requests.Session, "request", mock.Mock(side_effect=there.request))
        id = self.row()
        self.assertEqual(self.ask("/api/sync", {"notion_token": " secret-token "}), (200, {"ok": True, "came": 0}))
        sync.look()
        setup = self.ask("/api/setup")[1]
        self.assertNotIn("secret-token", json.dumps(setup))
        self.assertEqual((setup["sync"], setup["tracker"], len(there.cells(id))), ("https://www.notion.so/database0", False, 1))
        self.assertEqual(self.ask("/api/sync", {"notion_token": ""})[0], 200)  # keeps the saved one
        self.ask("/api/sync", {"forget": True})
        self.assertEqual((self.ask("/api/setup")[1]["sync"], len(pipeline.rows()), len(there.tables)), ("", 1, 1))

    def test_the_news_is_not_read_every_time(self):
        news = mock.Mock(return_value=[{"company": "Acme"}])
        self.patch(finder.sites, "just_raised", news)
        self.assertEqual([self.ask("/api/funded")[1]["startups"] for _ in "ab"], [[{"company": "Acme"}]] * 2)
        store.save("form.json", {"countries": ["DE"]})
        self.ask("/api/funded")
        self.assertEqual([c.args for c in news.call_args_list], [([],), (["DE"],)])

    def test_new_people_are_left_out_if_you_want(self):
        store.save("keys.json", {"gmail": "sam@x.test", "gmail_password": "p"})
        self.row()
        self.patch(mail, "answers", mock.Mock(return_value=[]))
        app.check_answers()
        stranger = mail.answers.call_args.args[-1]
        self.assertEqual([stranger("joe@agency.test", "A job for you"), stranger("sam@x.test", "A job for you")], [True, False])  # the second is a note to yourself
        app.save_you({"letters": False})
        app.check_answers()
        self.assertFalse(mail.answers.call_args.args[-1])

    def test_a_double_click_sends_once(self):
        store.save("keys.json", {"gmail": "sam@x.test", "gmail_password": "p"})
        self.patch(mail, "send", mock.Mock(return_value="<sent1>"))
        message = {"id": self.row(), "after": 0, "how": "gmail", "subject": "Hello", "body": "Hi Ann"}
        with ThreadPoolExecutor(5) as pool:
            codes = sorted(pool.map(lambda _: self.ask("/api/send", message)[0], range(5)))
        self.assertEqual((codes, mail.send.call_count, len(pipeline.rows()[0]["sent"])), ([200, 400, 400, 400, 400], 1, 1))

    def test_what_is_not_ready_is_not_sent(self):
        self.patch(mail, "send", mock.Mock())
        id = self.row()
        for how, body, want in (("gmail", "Hi [your question]", "First replace [your question]"), ("gmail", "Hi", "Connect Gmail first."), ("browser", " ", "The email is empty.")):
            status, said = self.ask("/api/send", {"id": id, "after": 0, "how": how, "subject": "Hello", "body": body})
            self.assertEqual((status, said["error"][:len(want)]), (400, want))
        self.assertEqual((mail.send.called, self.now(id)["stage"]), (False, "To apply"))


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

    @staticmethod
    def paper(n, *authors):
        """authors: (id, workplace, what kind of place)"""
        return {"id": n, "title": n, "authors": [researchers._author({"author": {"id": i, "display_name": f"Person {i}"}, "institutions": [
            {"display_name": w, "type": t} for w, t in places]}, n) for i, *places in authors]}

    def test_what_kind_of_researcher(self):
        school, firm = ("X University", "education"), ("Acme (India)", "company")
        works = [self.paper("One", ("ann", school), ("bo", school), ("cy", firm), ("dee", firm, school), ("eve", school)), self.paper("Two", ("dee", school), ("bo", school), ("eve", school))]
        people = {p["id"]: p for p in researchers.rank(works)}
        self.assertEqual({i: researchers.kind(p) for i, p in people.items()}, {"ann": "student", "eve": "professor", "cy": "company", "dee": "student", "bo": ""})
        self.assertEqual((people["cy"]["where"], people["dee"]["where"]), ("Acme", "X University"))

    def test_two_people_with_one_name(self):
        x, y, z = (f"{c} University" for c in "XYZ")
        works = [self.paper("One", ("ann", (x, "education")), ("bo", (x, "education"))), self.paper("Two", ("cy", (z, "education")), ("ann", (z, "education"))),
                 self.paper("Three", ("bo", (y, "education")), ("ann", (y, "education"))), self.paper("Four", ("dee", (z, "education")), ("ann",))]
        ann = next(p for p in researchers.rank(works) if p["id"] == "ann")
        self.assertEqual([p["paper"]["title"] for p in ann["papers"]], ["One", "Three"])  # with Bo on both. The Ann at Z University is someone else, or nobody can tell

    def test_what_they_did(self):
        text = "Abstract Models are slow. We find that caches help, e.g. Redis. To fix this, we propose Quick, a \\emph{fast} cache. It wins."
        about = researchers._abstract({w: [i for i, x in enumerate(text.split()) if x == w] for w in text.split()} | {"<p>": [99]})
        self.assertEqual((about[:16], researchers.did(about)), ("Models are slow.", "To fix this, we propose Quick, a fast cache."))
        self.assertEqual(researchers.did("Models are slow. We find that caches help, e.g. Redis. It wins."), "We find that caches help, e.g. Redis.")
        self.assertEqual((researchers.did("Models are slow."), researchers.did(""), researchers._abstract(None)), ("", "", ""))
        self.assertEqual(researchers._abstract({"Abstract": [0], "reasoning": [1], "is": [2], "hard.": [3]}), "Abstract reasoning is hard.")

    def test_address_at_the_end_of_a_sentence(self):
        self.assertEqual(researchers.emails("Write to jane@cs.x.edu.We thank {ann, bo.li}@y.ac.in. or <ann|bo> @z.org"),
                         ["jane@cs.x.edu", "ann@y.ac.in", "bo.li@y.ac.in", "ann@z.org", "bo@z.org"])

    def test_a_pattern_is_nobodys_address(self):
        forms = "firstname.lastname@x.edu {first.last}@x.edu f.lastname@x.edu name.surname@x.edu {firstname_lastname, ann.firth}@x.edu prenom.nom@x.fr lastname@x.edu"
        self.assertEqual(researchers.emails(forms + " f.last@x.edu nomi@x.edu a.lastman@x.edu"), ["ann.firth@x.edu", "nomi@x.edu", "a.lastman@x.edu"])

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
        self.assertEqual({k: people[0]["papers"][0][k] for k in ("role", "url", "pdf")}, {"role": "first author", "url": "https://arxiv.org/abs/2601.00001", "pdf": "https://arxiv.org/pdf/2601.00001"})
        with mock.patch.object(researchers.requests, "get", side_effect=get), mock.patch.object(researchers.time, "sleep"):
            self.assertEqual({p["name"] for p in researchers.find("inference", cache=cache, who="professor")}, {"Raj Rao", "Ann Lee"})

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

    def test_asks_for_every_column(self):
        t = self.tracker()
        self.replies += [{"results": []}]
        self.assertEqual(list(t.rows()), [])
        self.assertEqual(parse_qs(self.calls[-1][2]["params"])["filter_properties"], list(self.COLUMNS))  # else Notion only sends the first one

    def test_bad_token_is_explained(self):
        self.replies[:] = [401]
        with self.assertRaisesRegex(notion.NotionError, "token"):
            self.tracker()


class NotionServer:
    """As much of Notion as the shared list needs, with the limits in its documentation."""

    def __init__(self):
        self.clock = datetime.now(timezone.utc)
        self.tables, self.pages, self.writes, self.search_lags, self.late, self.lost, self.down, self.hidden = [], {}, 0, False, {}, 0, False, []

    def request(self, method, url, timeout, params=None, json=None):
        if self.down:
            raise requests.ConnectionError
        path = url.removeprefix(notion.API)
        code, answer = getattr(self, f"{method.lower()}_{path.split('/')[1]}")(path, params, json or {})
        if self.lost and method == "POST" and path == "/pages":  # it was saved, but nobody hears of it
            self.lost -= 1
            raise requests.ConnectionError
        return mock.Mock(status_code=code, ok=code == 200, headers={"Date": format_datetime(self.clock, usegmt=True)}, json=lambda: copy.deepcopy(answer))

    def now(self):
        return self.clock.replace(second=0).strftime("%Y-%m-%dT%H:%M:00.000Z")  # Notion rounds it down

    def post_search(self, path, params, body):
        return 200, {"results": [t for t in self.tables if not t["in_trash"]] if not self.search_lags else []}

    def post_databases(self, path, params, body):
        n = len(self.tables)
        self.tables.append({"id": f"source-{n}", "created_time": self.now(), "properties": body["initial_data_source"]["properties"], "in_trash": False,
                            "parent": {"type": "database_id", "database_id": f"data-base-{n}"}})
        return 200, {"id": f"data-base-{n}", "created_time": self.now(), "data_sources": [{"id": f"source-{n}"}]}

    def get_data_sources(self, path, params, body):
        return 200, {"properties": {c: {"id": f"id of {c}"} for c in sync.COLUMNS}}

    def get_views(self, path, params, body):
        return 200, {"results": [{"id": "view"}]}

    def patch_views(self, path, params, body):
        self.hidden = [p["property_id"] for p in body["configuration"]["properties"] if not p["visible"]]
        return 200, {}

    def post_data_sources(self, path, params, body):
        since = body.get("filter", {}).get("last_edited_time", {}).get("on_or_after", "")
        rows = sorted((p for p in self.pages.values() if p["table"] == path.split("/")[2] and not p["in_trash"] and p["last_edited_time"][:16] >= since[:16]), key=lambda p: p["created_time"])
        at, asked = int(body.get("start_cursor", 0)), parse_qs(params)["filter_properties"]
        answer = [p | {"properties": {c: self.late.pop((p["id"], c), p["properties"][c]) for c in asked}} for p in rows[at:at + 2]]  # never as many as you ask for
        return 200, {"results": answer, "next_cursor": str(at + 2) if at + 2 < len(rows) else None}

    def saved(self, page, body):
        for name, value in body.get("properties", {}).items():
            [(kind, v)] = value.items()
            if kind in ("title", "rich_text"):
                if len(v) > 100 or any(len(t["text"]["content"].encode("utf-16-le")) > 4000 for t in v):
                    return 400, {"message": "too long"}
                v = [{"plain_text": t["text"]["content"]} for t in v]
            page["properties"][name] = {"type": kind, kind: v}
        self.writes += 1
        page |= {"in_trash": body.get("in_trash", page["in_trash"]), "last_edited_time": self.now()}
        self.pages[page["id"]] = page
        return 200, page

    def post_pages(self, path, params, body):
        empty = {c: {"type": next(iter(kind)), next(iter(kind)): None} for c, kind in sync.COLUMNS.items()}
        return self.saved({"id": f"page-{len(self.pages)}", "table": body["parent"]["data_source_id"], "created_time": self.now(), "in_trash": False, "properties": empty}, body)

    def patch_pages(self, path, params, body):
        page = self.pages.get(path.split("/")[2])
        return self.saved(copy.deepcopy(page), body) if page else (404, {"message": "gone"})

    def cells(self, id):
        """Every page that holds this entry, as {column: what it shows}."""
        found = [{"page": p["id"]} | {c: notion.shown(v) for c, v in p["properties"].items()} for p in self.pages.values() if not p["in_trash"]]
        return [c for c in found if c[sync.DATA] and json.loads(c[sync.DATA])["id"] == id]


class OneList(Data):
    """Two computers, "a" and "b", with one Notion between them."""

    def setUp(self):
        super().setUp()
        self.notion, self.memory, self.folder = NotionServer(), {}, store.DATA
        self.patch(requests.Session, "request", mock.Mock(side_effect=self.notion.request))

    @contextlib.contextmanager
    def on(self, name):
        folder = self.folder / name
        folder.mkdir(exist_ok=True)
        with (mock.patch.object(store, "DATA", folder), mock.patch.object(sync, "COMPUTER", folder / ".computer"),
              mock.patch.object(sync, "_memory", self.memory.setdefault(name, {"since": None, "refused": {}}))):
            yield

    def look(self, *names):
        for name in names:
            self.notion.clock += timedelta(minutes=1)
            with self.on(name):
                sync.look()

    def both(self, **given):
        """One entry that both computers have."""
        with self.on("a"):
            store.save("form.json", FORM)
            id = self.row(**given)
            sync.connect("t")
        with self.on("b"):
            sync.connect("t")
        self.look("a", "b")
        return id

    def lists(self):
        out = []
        for name in "ab":
            with self.on(name):
                out.append(sorted(pipeline.rows(), key=lambda r: r["id"]))
        return out

    def same(self):
        """What both have by now. Fails when it is not the same, or when they would go on writing."""
        self.look("a", "b", "a", "b")
        writes, (a, b) = self.notion.writes, self.lists()
        self.look("a", "b")
        self.assertEqual((a, self.notion.writes), (b, writes))
        return a

    def test_a_new_computer_gets_everything(self):
        text = "Résumé 🚀\nनमस्ते " * 500
        with self.on("a"):
            store.save("keys.json", {"gmail": "sam@x.test", "gmail_password": "secret-word", "notion_database": "https://notion.so/old"})
            store.save("profile.json", {"name": "Sam Poe", "resume": {"name": "cv.pdf"}, "ai": "codex"})
            store.save("form.json", FORM)
            for n in range(5):
                self.row(company=f"Firm {n}", notes=text, draft={"subject": "Hi", "body": text})
            with pipeline.changing() as have:
                del have[0]["ideas"]  # from a version that did not have it yet
            self.assertEqual(sync.connect("t"), 0)
            self.assertIsNone(app.tracker())  # the link was left over from a tracker that is no longer connected
        self.look("a")
        with self.on("b"):
            store.save("form.json", {"roles": ["Cook"], "days": 3})  # you looked around there first
            self.assertEqual(sync.connect("t"), 5)
            me, writes = app.you(), self.notion.writes
            self.assertEqual((me["name"], me["resume"], me["ai"], app.form()["roles"]), ("Sam Poe", None, "auto", FORM["roles"]))
            sync.look()
            self.assertEqual(self.notion.writes, writes)  # there is nothing to send back
            app.save_you({"goal": 7})
        self.assertEqual([r["notes"] for r in self.same()], [text] * 5)
        with self.on("a"):
            self.assertEqual((app.you()["goal"], app.you()["resume"]), (7, {"name": "cv.pdf"}))
        self.assertNotIn("secret-word", json.dumps(self.notion.pages))
        self.assertEqual((len(self.notion.tables), len(self.notion.pages), self.notion.hidden), (1, 6, [f"id of {sync.DATA}"]))  # the entries and the settings

    def test_changes_on_both_are_put_together(self):
        id = self.both()
        with self.on("a"):
            pipeline.update([id], {"stage": "Applied"})
            other = self.row(company="Beta")
        with self.on("b"):
            pipeline.update([id], {"notes": "Ask about the team"})
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["stage"], r["notes"], [x["what"] for x in r["log"]], len(self.lists()[1])), ("Applied", "Ask about the team", ["Applied"], 2))
        for name, at, stage in (("a", "2030-01-01T10:00:00", "Rejected"), ("b", "2030-01-01T10:00:05", "Interview")):
            with self.on(name), mock.patch.object(pipeline, "stamp", return_value=at):
                pipeline.update([id], {"stage": stage})
                pipeline.update([other], {"stage": stage} if name == "a" else {"role": "ML engineer"})
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["stage"], [x["what"] for x in r["log"]]), ("Interview", ["Applied", "Rejected", "Interview"]))  # the last one counts, and nothing is lost

    def shows_again(self, old):
        """The next look at Notion still gets this row as it was before."""
        for c in sync.COLUMNS:
            self.notion.late[old["page"], c] = {"type": "rich_text", "rich_text": [{"plain_text": old[c]}]}

    def test_a_late_answer_undoes_nothing(self):
        id = self.both()
        [old] = self.notion.cells(id)
        with self.on("a"):
            pipeline.record_sent(id, "Hello", "Hi Ann", "gmail", "<1>")
        self.look("a")
        self.shows_again(old)
        self.look("a")
        self.shows_again(old)  # and "b" saves something without having seen the email
        with self.on("b"):
            pipeline.update([id], {"notes": "Ask about the team"})
        self.look("b")
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["stage"], len(r["sent"]), r["notes"]), ("Contacted", 1, "Ask about the team"))

    def test_back_to_an_earlier_value(self):
        self.both()
        for name, goal in (("a", 5), ("a", 7), ("b", 5), ("a", 9), ("a", 5)):  # settings have no time of their own
            with self.on(name):
                app.save_you({"goal": goal})
            self.look(name)
        self.same()
        for name in "ab":
            with self.on(name):
                self.assertEqual(app.you()["goal"], 5)

    def test_a_change_that_arrives_much_later(self):
        id = self.both()
        [old] = self.notion.cells(id)
        page = copy.deepcopy(self.notion.pages[old["page"]])
        with self.on("a"):
            pipeline.update([id], {"stage": "Applied"})
        self.same()
        self.notion.pages[old["page"]] = page | {"last_edited_time": self.notion.now()}  # the row in Notion is the old one again
        self.memory["b"]["since"] = None  # the next start puts it right
        self.assertEqual(pipeline.find(self.same(), id)["stage"], "Applied")
        self.assertEqual(self.notion.cells(id)[0]["Stage"], "Applied")

    def test_both_read_the_same_inbox(self):
        id = self.both(sent=[{"at": days_ago(3), "to": "ann@acme.test", "subject": "Hello", "body": "Hi", "how": "gmail", "id": "<1>"}], stage="Contacted")
        answer = {"id": "<2>", "refs": ["<1>"], "from": "ann@acme.test", "name": "Ann", "subject": "Re: Hello", "at": days_ago(0), "text": "Yes!", "kind": "reply"}
        stranger = {"id": "<3>", "refs": [], "from": "bo@agency.test", "name": "Bo", "subject": "A job for you", "at": days_ago(0), "text": "Hi", "kind": "offer"}
        for name, at in (("a", "2030-01-01T10:00:00"), ("b", "2030-01-01T10:00:07")):
            with self.on(name), mock.patch.object(pipeline, "stamp", return_value=at):
                pipeline.take_answers([answer, stranger])
        have = self.same()
        r = pipeline.find(have, id)
        self.assertEqual((len(have), r["stage"], r["seen"], [x["what"] for x in r["log"]]), (2, "Replied", ["<2>"], ["Ann Roe answered"]))

    def test_a_lost_answer_leaves_no_second_row(self):
        with self.on("a"):
            id = self.row()
            sync.connect("t")
            self.notion.lost = 1
            with self.assertRaises(notion.Unreachable):
                sync.look()
        self.look("a", "a")
        self.assertEqual((len(self.notion.cells(id)), len(self.notion.cells(sync.SETTINGS))), (1, 0))
        with self.on("b"):
            sync.connect("t")
        [first] = [p for p in self.notion.pages.values() if not p["in_trash"]]
        for copy_id in ("a copy", "z copy"):  # or Notion showed the first one too late. Every computer goes on with the same one
            self.notion.pages[copy_id] = copy.deepcopy(first) | {"id": copy_id, "last_edited_time": self.notion.now(), "in_trash": False}
            self.same()
            self.assertEqual([c["page"] for c in self.notion.cells(id)], ["a copy"])

    def test_the_same_job_found_on_both(self):
        self.both()
        found = {"stage": "Found", "contact": {}, "role": "ML engineer"}
        with self.on("a"):
            self.row(**found, id="1", company="Beta"), self.row(**found, id="3", company="Gamma")
        with self.on("b"):
            self.row(**found, id="2", company="Beta"), self.row(**found, id="4", company="Gamma")
            pipeline.update(["4"], {"stage": "Applied"})
        self.assertEqual({r["id"]: r["stage"] for r in self.same() if r["role"] == "ML engineer"}, {"1": "Found", "4": "Applied"})  # the one that you worked on stays
        self.assertEqual([len(self.notion.cells(id)) for id in "1234"], [1, 0, 0, 1])

    def test_a_change_in_notion_itself(self):
        id = self.both()
        [row] = self.notion.cells(id)
        cells = self.notion.pages[row["page"]]
        cells["properties"] |= {"Stage": {"type": "select", "select": {"name": "Applied"}}, "Notes": {"type": "rich_text", "rich_text": [{"plain_text": "Sent from my phone"}]}}
        cells["last_edited_time"] = self.notion.now()
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["stage"], r["notes"], bool(r["applied"]), [x["what"] for x in r["log"]]), ("Applied", "Sent from my phone", True, ["Applied"]))
        cells = self.notion.pages[row["page"]]
        cells["properties"]["Stage"] = {"type": "select", "select": {"name": "My own word"}}
        cells["last_edited_time"] = self.notion.now()
        self.assertEqual(pipeline.find(self.same(), id)["stage"], "Applied")

    def test_deleted_in_notion(self):
        id = self.both()
        with self.on("a"):
            found = self.row(company="Beta", stage="Found")
        self.same()
        for x in (id, found):
            self.notion.pages[self.notion.cells(x)[0]["page"]]["in_trash"] = True
        for memory in self.memory.values():  # both start again
            memory["since"] = None
        self.assertEqual([r["id"] for r in self.same()], [id])  # what you work on is never lost by accident
        self.assertEqual((len(self.notion.cells(id)), len(self.notion.cells(found))), (1, 0))
        for p in self.notion.pages.values():
            p["in_trash"] = True
        self.memory["a"]["since"] = None
        with self.on("a"):
            with self.assertRaisesRegex(notion.NotionError, "trash"):  # the whole table: the list here stays
                sync.look()
            self.assertEqual(len(pipeline.rows()), 1)
            sync.disconnect()
            sync.connect("t")
        self.look("a")
        self.assertEqual(len(self.notion.cells(id)), 1)

    def test_old_search_results_go_everywhere(self):
        self.both()
        with self.on("a"):
            id = self.row(company="Beta", stage="Found")
            kept = self.row(company="Gamma", stage="Found", created=days_ago(1))
        self.same()
        with mock.patch.object(pipeline, "date", mock.Mock(today=lambda: date.today() + timedelta(days=40))):
            with self.on("a"):
                pipeline.add_found([])
            self.look("a")
            self.memory["b"]["since"] = None
            self.assertEqual({r["id"] for r in self.same()} & {id, kept}, {kept})
        self.assertEqual(self.notion.cells(id), [])
        with self.on("a"):
            store.save(pipeline.FILE, [])  # the file got lost: Notion still has everything
        self.assertEqual(len(self.same()), 2)

    def test_two_tables_become_one(self):
        self.notion.search_lags = True
        self.both()
        with self.on("b"):
            self.row(company="Beta")
        self.look("b")
        self.assertEqual((len(self.notion.tables), len(self.lists()[1])), (2, 1))
        self.notion.search_lags = False
        self.assertEqual(len(self.same()), 2)

    def test_one_bad_entry_does_not_stop_the_others(self):
        with self.on("a"):
            bad, good = self.row(company="Bad", about="x" * 210_000), self.row(company="Good")
            sync.connect("t")
            sync.look()
            self.assertIn("“Bad”", sync.status["error"])
            writes = self.notion.writes
            sync.look()
            self.assertEqual((len(self.notion.cells(good)), len(self.notion.cells(bad)), self.notion.writes), (1, 0, writes))
            pipeline.update([bad], {"about": "short"})
            sync.look()
            self.assertEqual((len(self.notion.cells(bad)), sync.status["error"]), (1, ""))

    # ---- no email goes out twice ----

    def due(self, name, hours=0):
        """Look for scheduled emails on this computer, so many hours from now. Returns how many went out."""
        before = mail.send.call_count
        with self.on(name), mock.patch.object(app, "datetime", mock.Mock(now=lambda: datetime.now() + timedelta(hours=hours), fromisoformat=datetime.fromisoformat)):
            app.send_due()
        return mail.send.call_count - before

    def planned(self, **given):
        """An entry with an email that computer "a" sends in an hour."""
        self.patch(mail, "send", mock.Mock(side_effect=lambda *a: f"<sent{mail.send.call_count}>"))
        self.patch(app, "check_answers", mock.Mock())
        id = self.both(**given)
        for name in "ab":
            with self.on(name):
                store.save("keys.json", store.load("keys.json", {}) | {"gmail": "sam@x.test", "gmail_password": "p"})
        with self.on("a"):
            app.schedule({"id": id, "after": 0, "on": (datetime.now() + timedelta(hours=1)).isoformat(timespec="minutes"), "subject": "Hello", "body": "Hi Ann"})
        self.look("a", "b")
        return id

    def test_only_one_computer_sends(self):
        id = self.planned()
        self.assertEqual([self.due("b", 2), self.due("a", 2), self.due("a", 2), self.due("b", 2)], [0, 1, 0, 0])
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["stage"], len(r["sent"]), r["later"]), ("Contacted", 1, None))

    def test_the_other_computer_stays_off(self):
        id = self.planned()
        self.assertEqual((self.due("b", 2), self.due("b", 6)), (0, 0))
        with self.on("b"):
            self.assertIn("other computer", self.now(id)["missed"])
        self.look("b")
        self.assertEqual(self.due("a", 2), 0)

    def test_what_happens_elsewhere_stops_it(self):
        for what in ({"stage": "Rejected"}, "off", "sent"):
            id = self.planned(company=f"Firm {what}")
            with self.on("b"):
                if what == "off":
                    app.schedule({"id": id, "on": ""})
                elif what == "sent":
                    pipeline.record_sent(id, "Hello", "Hi Ann", "linkedin")
                else:
                    pipeline.update([id], what)
            self.look("b")
            self.assertEqual(self.due("a", 2), 0, what)
            self.assertIsNone(pipeline.find(self.same(), id)["later"], what)

    def test_planned_and_sent_at_the_same_time(self):
        self.patch(mail, "send", mock.Mock(return_value="<sent>"))
        id = self.both()
        with self.on("a"):
            store.save("keys.json", store.load("keys.json", {}) | {"gmail": "sam@x.test", "gmail_password": "p"})
            app.schedule({"id": id, "after": 0, "on": (datetime.now() + timedelta(hours=1)).isoformat(timespec="minutes"), "subject": "Hello", "body": "Hi Ann"})
        with self.on("b"):
            pipeline.record_sent(id, "Hello", "Hi Ann", "linkedin")
        r = pipeline.find(self.same(), id)
        self.assertEqual((r["later"], len(r["sent"]), r["log"][-1]["what"]), (None, 1, "Cancelled the scheduled email"))

    def test_without_notion_it_waits(self):
        self.planned()
        self.notion.down = True
        self.assertEqual(self.due("a", 2), 0)
        self.notion.down = False
        self.assertEqual(self.due("a", 2), 1)

    def test_a_copy_of_the_folder_is_another_computer(self):
        id = self.planned()
        for file in ("keys.json", pipeline.FILE, sync.FILE, ".computer"):
            (self.folder / "b" / file).write_bytes((self.folder / "a" / file).read_bytes())
        self.assertEqual((self.due("b", 2), self.due("a", 2)), (0, 1))
        self.assertEqual(len(pipeline.find(self.same(), id)["sent"]), 1)

    def test_already_sent_from_the_other(self):
        id = self.both()
        self.patch(mail, "send", mock.Mock(return_value="<sent>"))
        for name in "ab":
            with self.on(name):
                store.save("keys.json", store.load("keys.json", {}) | {"gmail": "sam@x.test", "gmail_password": "p"})
        message = {"id": id, "after": 0, "how": "gmail", "subject": "Hello", "body": "Hi Ann"}
        with self.on("a"):
            app.send_now(message)
        self.look("a")
        with self.on("b"), self.assertRaisesRegex(ValueError, "already sent"):
            app.send_now(message)
        self.assertEqual(mail.send.call_count, 1)

    def test_off_again(self):
        self.both()
        with self.on("a"):
            sync.disconnect()
            calls = requests.Session.request.call_count
            sync.catch_up(), sync.push(), sync.pull()
            self.assertEqual((requests.Session.request.call_count, len(pipeline.rows()), sync.table(), store.load("keys.json", {})), (calls, 1, {}, {}))


if __name__ == "__main__":
    unittest.main()
