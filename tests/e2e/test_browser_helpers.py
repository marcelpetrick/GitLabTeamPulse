"""Browser contracts for the local JSON client and common rendering helpers."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, Route

pytestmark = pytest.mark.e2e

STATIC = Path(__file__).resolve().parents[2] / "src/gitlab_team_pulse/static"
ORIGIN = "http://team-pulse.test"


@pytest.fixture
def module_page(page: Page) -> Page:
    """Load real ES modules in an isolated document without starting the app's polling."""

    def serve_module(route: Route) -> None:
        path = urlsplit(route.request.url).path
        if path == "/":
            route.fulfill(
                content_type="text/html", body="<!doctype html><title>Module tests</title>"
            )
        elif path.startswith("/static/js/"):
            route.fulfill(
                content_type="application/javascript",
                path=STATIC / "js" / Path(path).name,
            )
        else:
            route.abort()

    page.route("**/*", serve_module)
    page.goto(ORIGIN)
    return page


def test_api_sends_json_requests_to_the_local_backend(module_page: Page) -> None:
    requests: list[tuple[str, str, dict[str, str], str | None]] = []

    def respond(route: Route) -> None:
        request = route.request
        requests.append(
            (
                request.method,
                request.url.removeprefix(ORIGIN),
                request.headers,
                request.post_data,
            )
        )
        route.fulfill(status=202 if request.url.endswith("/refresh") else 200, json={"ok": True})

    module_page.route("**/api/**", respond)
    results = module_page.evaluate(
        """async () => {
          const {api} = await import('/static/js/api.js');
          const team = {name: 'Platform', user_ids: [3, 5]};
          return await Promise.all([
            api.status(), api.about(), api.users(), api.dashboard(),
            api.errors(false), api.errors(true), api.select('a/b', false),
            api.refresh(), api.teams(), api.createTeam(team), api.updateTeam('a/b', team),
            api.deleteTeam('a/b'), api.applyTeam('a/b'), api.teamReport('a/b', 'day & week', -2),
            api.teamDigest('a/b'), api.projects(), api.meetingSummary([3, 5], 30),
          ]);
        }"""
    )
    team = {"name": "Platform", "user_ids": [3, 5]}
    assert results == [{"ok": True}] * 17
    assert {(method, path) for method, path, _, _ in requests} == {
        ("GET", "/api/status"),
        ("GET", "/api/about"),
        ("GET", "/api/users"),
        ("GET", "/api/dashboard"),
        ("GET", "/api/errors?include_resolved=false"),
        ("GET", "/api/errors?include_resolved=true"),
        ("PATCH", "/api/users/a%2Fb/selection"),
        ("POST", "/api/refresh"),
        ("GET", "/api/teams"),
        ("POST", "/api/teams"),
        ("PUT", "/api/teams/a%2Fb"),
        ("DELETE", "/api/teams/a%2Fb"),
        ("POST", "/api/teams/a%2Fb/apply"),
        ("GET", "/api/teams/a%2Fb/report?period=day%20%26%20week&offset=-2"),
        ("GET", "/api/teams/a%2Fb/digest"),
        ("GET", "/api/projects"),
        ("GET", "/api/meeting-summary?user_ids=3%2C5&days=30"),
    }
    assert len(requests) == 17
    assert all(headers.get("accept") == "application/json" for _, _, headers, _ in requests)
    assert all(
        headers.get("content-type") == "application/json"
        for _, _, headers, body in requests
        if body is not None
    )
    assert {
        (method, path): json.loads(body) for method, path, _, body in requests if body is not None
    } == {
        ("PATCH", "/api/users/a%2Fb/selection"): {"selected": False},
        ("POST", "/api/teams"): team,
        ("PUT", "/api/teams/a%2Fb"): team,
    }


def test_api_reports_validation_timeout_and_connection_failures(module_page: Page) -> None:
    cases = module_page.evaluate(
        """async () => {
          const {api, ApiError} = await import('/static/js/api.js');
          const validate = {detail: [{msg: 'Name is required'}, {type: 'bad'}, 'Try again']};
          const results = [];
          const handlers = [
            () => Response.json(validate, {status: 422}),
            () => Response.json({status: 'busy'}, {status: 503}),
            () => new Response('broken', {status: 502}),
            () => new Response('broken'),
            () => { throw new DOMException('timeout', 'TimeoutError'); },
            () => { throw new DOMException('aborted', 'AbortError'); },
            () => { throw new TypeError('network'); },
            () => ({ json: async () => { throw new DOMException('aborted', 'AbortError'); } }),
            () => ({ json: async () => { throw new DOMException('timeout', 'TimeoutError'); } }),
          ];
          for (const handle of handlers) {
            globalThis.fetch = handle;
            try {
              results.push(await api.status());
            } catch (error) {
              results.push({
                apiError: error instanceof ApiError,
                message: error.message,
                status: error.status,
                body: error.body,
              });
            }
          }
          return results;
        }"""
    )
    timeout = {
        "apiError": True,
        "message": "The dashboard server did not answer in time",
        "status": 0,
        "body": None,
    }
    assert cases == [
        {
            "apiError": True,
            "message": 'Name is required; {"type":"bad"}; Try again',
            "status": 422,
            "body": {"detail": [{"msg": "Name is required"}, {"type": "bad"}, "Try again"]},
        },
        {"apiError": True, "message": "busy", "status": 503, "body": {"status": "busy"}},
        {"apiError": True, "message": "HTTP 502", "status": 502, "body": None},
        None,
        timeout,
        timeout,
        {
            "apiError": True,
            "message": "The dashboard server is unreachable",
            "status": 0,
            "body": None,
        },
        timeout,
        timeout,
    ]


def test_format_helpers_preserve_duration_and_date_boundaries(module_page: Page) -> None:
    result = module_page.evaluate(
        """async () => {
          const f = await import('/static/js/format.js');
          const now = new Date(Date.UTC(2026, 8, 22, 12));
          const offsets = [
            -31536000, -2592000, -604800, -86400, -3600, -60, -59, -5, -4, 4, 5, 59, 60,
          ];
          return {
            relative: offsets.map(s => f.relativeTime(new Date(now.getTime() + 1000*s), now)),
            invalid: [f.toDate('x'), f.exactTime('x'), f.shortDateTime('x'), f.formatDate('x')],
            date: [f.formatDate('2026-09-22'), f.dayLabel('2026-09-22'), f.dayLabel('2026-09-23')],
            cached: f.dayLabel('2026-09-22') === f.dayLabel('2026-09-22'),
            durations: [null, -30, 0, 29, 30, 3599, 3600, 3660].map(f.formatDuration),
            initials: [null, '', '  ', 'a', ' Ada ', 'Ada King Lovelace'].map(f.initials),
            plural: [f.plural(0, 'event'), f.plural(1, 'event'), f.plural(2, 'person', 'people')],
          };
        }"""
    )
    assert result == {
        "relative": [
            "last year",
            "last month",
            "last week",
            "yesterday",
            "1 hour ago",
            "1 minute ago",
            "59 seconds ago",
            "5 seconds ago",
            "just now",
            "just now",
            "in 5 seconds",
            "in 59 seconds",
            "in 1 minute",
        ],
        "invalid": [None, "—", "—", "—"],
        "date": [
            "22 Sept 2026",
            {"weekday": "Tue", "day": "22 Sept"},
            {"weekday": "Wed", "day": "23 Sept"},
        ],
        "cached": True,
        "durations": ["0m", "0m", "0m", "0m", "1m", "60m", "1h", "1h 1m"],
        "initials": ["?", "?", "?", "A", "AD", "AL"],
        "plural": ["0 events", "1 event", "2 people"],
    }


def test_dom_helpers_keep_text_literal_and_distinguish_link_types(module_page: Page) -> None:
    result = module_page.evaluate(
        """async () => {
          const {h, s, icon, clear, safeLink} = await import('/static/js/dom.js');
          let clicks = 0;
          const text = '<em>GitLab title</em>';
          const element = h('button', {
            class: 'card', text, dataset: {workId: 7}, disabled: true, tabindex: 0,
            onclick: () => clicks++, title: null, hidden: false,
          }, [null, undefined, false, [0, h('span', {text: ' child'})]]);
          element.dispatchEvent(new Event('click'));
          const regular = safeLink('https://gitlab.example/work', text);
          const email = safeLink('mailto:team@example.com', 'Mail');
          const missing = safeLink(null, 'Unavailable', {title: 'No destination'});
          const fallback = icon('missing', 'status-icon');
          const snapshot = {
            text: element.textContent, children: element.children.length, clicks,
            attrs: Object.fromEntries([...element.attributes].map(a => [a.name, a.value])),
            links: [regular, email, missing].map(e => [
              e.tagName, e.getAttribute('href'), e.getAttribute('target'),
              e.getAttribute('rel'), e.title, e.textContent,
            ]),
            svg: [s('g').namespaceURI, fallback.getAttribute('viewBox'),
                  fallback.getAttribute('aria-hidden'), fallback.getAttribute('class'),
                  fallback.querySelectorAll('path').length],
          };
          const same = clear(element) === element;
          return {...snapshot, cleared: [same, element.childNodes.length]};
        }"""
    )
    assert result == {
        "text": "<em>GitLab title</em>0 child",
        "children": 1,
        "clicks": 1,
        "attrs": {"class": "card", "data-work-id": "7", "disabled": "", "tabindex": "0"},
        "links": [
            [
                "A",
                "https://gitlab.example/work",
                "_blank",
                "noopener noreferrer",
                "Open in GitLab (new tab)",
                "<em>GitLab title</em>",
            ],
            [
                "A",
                "mailto:team@example.com",
                None,
                None,
                "Write an e-mail to team@example.com",
                "Mail",
            ],
            ["SPAN", None, None, None, "No destination", "Unavailable"],
        ],
        "svg": ["http://www.w3.org/2000/svg", "0 0 24 24", "true", "status-icon", 3],
        "cleared": [True, 0],
    }
