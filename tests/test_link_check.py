"""Links in list answers are opened before anyone sees them. The page snippets are what real dead postings said."""

from __future__ import annotations

import json
from datetime import date

import pytest

from syntra.event_log import EventLog
from syntra.gemini_client import GeminiClient
from syntra.link_check import Blocked, LinkChecker, Page, fetch_page, judge, place_names, usable, wanted
from syntra.orchestrator import Orchestrator
from syntra.search_tool import SearchTool

TODAY = date(2026, 12, 23)
GOAL = "List 10 junior UI/UX designer openings in Bengaluru with apply links"


def posting(title="UI/UX Designer", company="Acme", city="Bengaluru", posted="2026-12-20", until="2027-02-01", **extra) -> str:
    data = {"@type": "JobPosting", "title": title, "datePosted": posted, "validThrough": until,
            "hiringOrganization": {"name": company}, "jobLocation": {"address": {"addressLocality": city}}, **extra}
    return f'<title>{title} at {company}</title><script type="application/ld+json">{json.dumps(data)}</script><p>Apply now</p>'


def state(body: str, *, status=200, url="https://jobs.test/a/1", landed=None, title="", job=True, junior=True):
    return judge(url, Page(landed or url, status, body), job=job, junior=junior, today=TODAY, title=title, places=place_names(GOAL))


@pytest.mark.parametrize("why,check", [
    ("Capco", state("<title>Junior Designer</title> Bengaluru. No longer available. Apply")),
    ("Corrus Cloud", state("This job is no longer available", status=410)),
    ("Phyllo", state("Page not found", status=404)),
    ("Goprotoz", state(posting(posted="2020-08-17T16:37:27+0530", until="2020-10-22"))),
    ("old, but never closed", state(posting(posted="2026-05-14"))),
    ("sent to the home page", state("<title>Jobs</title> Apply now, Bengaluru", landed="https://jobs.test/")),
    ("sent to another job", state("Apply now, Bengaluru", url="https://jobs.test/job/123456", landed="https://jobs.test/job/999999")),
    ("not junior", state(posting(description="Needs 3+ years of experience"))),
    ("senior title", state(posting(title="Senior Designer"))),
    ("wrong city", state(posting(city="Nagpur"))),
    ("filled", state("<title>Designer</title> Bengaluru. This position has been filled. Apply now")),
])
def test_dead_or_unsuitable_openings_are_rejected(why, check):
    assert check.state == "closed", f"{why}: {check}"


def test_open_needs_evidence_and_silence_is_not_enough():
    assert state(posting()).state == "open"
    assert state(posting(city="Bangalore")).state == "open"
    assert state(posting(city="Delhi", jobLocationType="TELECOMMUTE")).posting["location"] == "Remote"
    assert state("<title>Designer, Bengaluru</title> We make chairs.").state == "unknown"
    for blocked in (403, 429, 999, 500):
        assert state("", status=blocked).state == "unknown"


def test_an_unrelated_expired_notice_does_not_kill_a_live_job():
    assert state(posting() + "<p>Your AMCAT subscription expired. Renew.</p>").state == "open"


@pytest.mark.parametrize("title", ["40 Junior UI/UX Designer Jobs in Bangalore", "76 React Internships in Pune - Dec 2026", "UX Designer Jobs | Board"])
def test_pages_of_many_jobs_are_not_openings(title):
    assert state(f"<title>{title}</title> Apply now, Bengaluru").state == "listing"


def test_a_job_site_in_the_title_does_not_make_it_a_list():
    assert state("<title>React Developer at Capco — Bengaluru | LinkedIn Jobs</title> Apply now").state == "open"


@pytest.mark.parametrize("goal,count", [(GOAL, 10), ("List designer jobs", 5), ("Find 3 jobs with 5 years experience", 3), ("jobs with 0-2 years", 5)])
def test_reads_how_many_were_asked_for(goal, count):
    assert wanted(goal) == count


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest/meta-data", "http://10.0.0.1/", "http://[::1]/",
    "http://[::ffff:127.0.0.1]/", "file:///etc/passwd", "http://user:pw@example.com/", "http://example.com:8000/",
])
async def test_private_addresses_are_never_fetched(url):
    with pytest.raises(Blocked):
        await fetch_page(url)


# ---- The whole pipeline, with a model that misbehaves ----

PAGES = {
    "https://a.test/job/1": posting(company="Acme"),
    "https://b.test/job/2": posting(company="Birch", until="2020-10-22"),
    "https://c.test/job/3": posting(company="Cedar"),
}


def orchestrator(items, pages=PAGES):
    log = EventLog()
    fields = ["company_name", "role_title", "location", "apply_link"]
    replies = {
        "Planner Agent": {"goal": "g", "steps": [{"step_id": "s", "title": "t", "description": "d", "risk_level": "low"}], "assumptions": [],
                          "overall_risk_level": "low", "deliverable_type": "list", "required_item_fields": fields},
        "Researcher Agent": {"findings": [{"topic": "t", "summary": "s", "source": "s", "confidence": 0.9}], "open_questions": [], "tool_calls_used": 1},
        "Reviewer Agent": {"approved": True, "requires_hitl": False, "risk_level": "low", "concerns": [], "proposed_action": "List them", "recommended_edits": []},
        "Executor Agent": {"request_id": "r", "action_executed": "List", "status": "succeeded", "result_summary": "Compiled 10 verified openings.",
                           "idempotent": True, "artifacts": [], "items": items},
    }
    prompts: list[str] = []

    async def transport(_key, model, prompt, meta):
        prompts.append(prompt)
        payload = next(v for k, v in replies.items() if k in meta["system_instruction"])
        return {"text": json.dumps({"reasoning": "ok", "risk_level": "low", "payload": payload}), "model": model}

    async def no_grounding(_q):
        raise RuntimeError("429")

    async def found(_q):
        return [{"title": "UI/UX Designer", "url": u, "snippet": "Bengaluru"} for u in pages]

    async def fetch(url):
        return Page(url, 200, pages[url]) if url in pages else Page(url, 404, "")

    orch = Orchestrator(GeminiClient(keys=["k"], event_log=log, transport=transport), event_log=log,
                        search_tool=SearchTool(event_log=log, grounding_fn=no_grounding, tavily_fn=found),
                        link_checker=LinkChecker(event_log=log, fetch=fetch, today=lambda: TODAY))
    return orch, prompts


def item(company, link):
    return {"company_name": company, "role_title": "Designer", "location": "Bengaluru", "apply_link": link}


async def test_the_model_cannot_list_a_dead_invented_or_mislabelled_link():
    orch, prompts = orchestrator([
        item("Acme", "https://a.test/job/1"), item("Acme", "https://a.test/job/1/"), item("Birch", "https://b.test/job/2"),
        item("Ghost", "https://invented.test/job/9"), item("Totally Different", "https://c.test/job/3"),
    ])
    run = await orch.run(GOAL)
    assert run.status == "completed"
    assert [(i["company_name"], i["apply_link"]) for i in run.execution["items"]] == [
        ("Acme", "https://a.test/job/1"), ("Cedar", "https://c.test/job/3")]  # Cedar comes from the page's own data
    assert all(i["link_check"] == "Open on 23 December 2026" for i in run.execution["items"])
    summary = run.execution["result_summary"]
    assert summary.startswith("2 openings open when checked") and "1 closed" in summary and "not padded" in summary
    assert (run.verification["verified_claims"], run.verification["total_claims"]) == (2, 2)
    assert not any("b.test" in p for p in prompts[1:]), "a dead link reached the agents"
    assert [e["url"] for e in run.raw_evidence if e not in usable(run.raw_evidence)] == ["https://b.test/job/2"]


async def test_when_everything_is_closed_it_says_so_instead_of_answering():
    dead = {"https://b.test/job/2": PAGES["https://b.test/job/2"]}
    orch, prompts = orchestrator([item("Birch", "https://b.test/job/2")], dead)
    run = await orch.run(GOAL)
    assert run.status == "degraded" and run.execution is None
    assert "No openings that are still open were found" in run.stop_reason
    assert len(prompts) == 1  # stopped after planning
