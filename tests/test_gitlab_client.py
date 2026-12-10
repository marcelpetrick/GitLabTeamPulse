from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from pydantic import SecretStr

from gitlab_team_pulse.gitlab.client import GitLabClient
from gitlab_team_pulse.gitlab.errors import (
    GitLabAuthError,
    GitLabCapabilityError,
    GitLabError,
    GitLabForbiddenError,
    GitLabNotFoundError,
    GitLabRateLimitError,
    GitLabResponseError,
    GitLabUnavailableError,
)

BASE = "https://gitlab.test"
API = f"{BASE}/api/v4"
TOKEN = "glpat-super-secret"


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
async def client(sleeps: Sleeps) -> AsyncIterator[GitLabClient]:
    async with GitLabClient(BASE, SecretStr(TOKEN), max_retries=2, sleep=sleeps, max_pages=5) as c:
        yield c


def user(uid: int) -> dict[str, object]:
    return {"id": uid, "username": f"u{uid}", "name": f"User {uid}"}


@respx.mock
async def test_token_header_and_version(client: GitLabClient) -> None:
    route = respx.get(f"{API}/version").mock(
        return_value=httpx.Response(200, json={"version": "17.4.0"})
    )
    assert await client.version() == "17.4.0"
    request = route.calls.last.request
    assert request.headers["PRIVATE-TOKEN"] == TOKEN
    assert request.headers["User-Agent"].startswith("gitlab-team-pulse/")
    assert client.request_count == 1


@respx.mock
async def test_version_rejects_bad_payload(client: GitLabClient) -> None:
    respx.get(f"{API}/version").mock(return_value=httpx.Response(200, json={"nope": 1}))
    with pytest.raises(GitLabResponseError):
        await client.version()


@respx.mock
async def test_list_users_follows_link_pagination(client: GitLabClient) -> None:
    respx.get(f"{API}/users", params={"page": "2"}).mock(
        return_value=httpx.Response(200, json=[user(3)])
    )
    respx.get(f"{API}/users").mock(
        return_value=httpx.Response(
            200,
            json=[user(1), user(2)],
            headers={"Link": f'<{API}/users?page=2&per_page=100>; rel="next"'},
        )
    )
    users = await client.list_users()
    assert [u.id for u in users] == [1, 2, 3]


@respx.mock
async def test_x_next_page_pagination_and_limit(client: GitLabClient) -> None:
    def responder(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        headers = {"X-Next-Page": str(page + 1)} if page < 3 else {}
        return httpx.Response(200, json=[user(page)], headers=headers)

    respx.get(f"{API}/users").mock(side_effect=responder)
    assert [u.id for u in await client.list_users()] == [1, 2, 3]
    assert len(await client.paginate("users", limit=2)) == 2


@respx.mock
async def test_pagination_stops_at_max_pages(client: GitLabClient) -> None:
    respx.get(f"{API}/users").mock(
        side_effect=lambda r: httpx.Response(200, json=[user(1)], headers={"X-Next-Page": "2"})
    )
    assert len(await client.paginate("users")) == 5


@respx.mock
async def test_complete_pagination_fails_at_max_pages(client: GitLabClient) -> None:
    respx.get(f"{API}/users/7/events").mock(
        side_effect=lambda r: httpx.Response(200, json=[], headers={"X-Next-Page": "2"})
    )
    with pytest.raises(GitLabResponseError, match="more than 5 pages"):
        await client.get_user_recent_activity(7, complete=True)


@respx.mock
async def test_pagination_refuses_foreign_host(client: GitLabClient) -> None:
    respx.get(f"{API}/users").mock(
        return_value=httpx.Response(
            200, json=[], headers={"Link": '<https://evil.test/api/v4/users?page=2>; rel="next"'}
        )
    )
    with pytest.raises(GitLabResponseError, match="another host"):
        await client.list_users()


@respx.mock
async def test_pagination_requires_lists_and_json(client: GitLabClient) -> None:
    respx.get(f"{API}/users").mock(return_value=httpx.Response(200, json={"a": 1}))
    with pytest.raises(GitLabResponseError, match="list"):
        await client.list_users()
    respx.get(f"{API}/user").mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(GitLabResponseError, match="JSON"):
        await client.current_user()


@respx.mock
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, GitLabAuthError),
        (403, GitLabForbiddenError),
        (404, GitLabNotFoundError),
        (418, GitLabError),
    ],
)
async def test_client_errors_fail_fast(
    client: GitLabClient, sleeps: Sleeps, status: int, error: type[GitLabError]
) -> None:
    route = respx.get(f"{API}/user").mock(return_value=httpx.Response(status))
    with pytest.raises(error) as info:
        await client.current_user()
    assert route.call_count == 1
    assert sleeps.calls == []
    assert info.value.status == status
    assert TOKEN not in str(info.value)


@respx.mock
async def test_server_errors_are_retried_then_succeed(client: GitLabClient, sleeps: Sleeps) -> None:
    route = respx.get(f"{API}/user").mock(
        side_effect=[httpx.Response(502), httpx.Response(503), httpx.Response(200, json=user(1))]
    )
    assert (await client.current_user()).id == 1
    assert route.call_count == 3
    assert len(sleeps.calls) == 2
    assert 0.5 <= sleeps.calls[0] <= 1.0
    assert 1.0 <= sleeps.calls[1] <= 1.5


@respx.mock
async def test_retries_are_bounded(client: GitLabClient, sleeps: Sleeps) -> None:
    route = respx.get(f"{API}/user").mock(return_value=httpx.Response(500))
    with pytest.raises(GitLabUnavailableError, match="server error"):
        await client.current_user()
    assert route.call_count == 3
    assert len(sleeps.calls) == 2


@respx.mock
async def test_rate_limit_honors_retry_after(client: GitLabClient, sleeps: Sleeps) -> None:
    respx.get(f"{API}/user").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(429, headers={"Retry-After": "9999"}),
            httpx.Response(429, headers={"Retry-After": "soon"}),
        ]
    )
    with pytest.raises(GitLabRateLimitError):
        await client.current_user()
    assert sleeps.calls[:2] == [7.0, 60.0]


@respx.mock
async def test_network_failures_are_retried(client: GitLabClient, sleeps: Sleeps) -> None:
    respx.get(f"{API}/user").mock(
        side_effect=[httpx.ConnectError("boom"), httpx.ReadTimeout("slow"), httpx.ConnectError("x")]
    )
    with pytest.raises(GitLabUnavailableError, match="connection failed"):
        await client.current_user()
    assert len(sleeps.calls) == 2


@respx.mock
async def test_timeout_message(sleeps: Sleeps) -> None:
    respx.get(f"{API}/user").mock(side_effect=httpx.ReadTimeout("slow"))
    async with GitLabClient(BASE, SecretStr(TOKEN), max_retries=0, sleep=sleeps) as c:
        with pytest.raises(GitLabUnavailableError, match="timed out"):
            await c.current_user()


async def test_concurrency_is_bounded() -> None:
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json={"version": "1"})

    transport = httpx.MockTransport(handler)
    async with GitLabClient(BASE, SecretStr(TOKEN), concurrency=2, transport=transport) as c:
        await asyncio.gather(*(c.version() for _ in range(10)))
    assert peak == 2


@respx.mock
async def test_get_project(client: GitLabClient) -> None:
    respx.get(f"{API}/projects/3").mock(
        return_value=httpx.Response(
            200, json={"id": 3, "name": "App", "path_with_namespace": "g/app"}
        )
    )
    project = await client.get_project(3)
    assert project.path_with_namespace == "g/app"


@respx.mock
async def test_get_user_work_queries_all_states(client: GitLabClient) -> None:
    item = {
        "id": 1,
        "iid": 1,
        "title": "t",
        "state": "closed",
        "updated_at": "2026-09-20T10:00:00Z",
    }
    issues = respx.get(f"{API}/issues").mock(return_value=httpx.Response(200, json=[item]))
    assigned = respx.get(f"{API}/merge_requests", params={"assignee_id": "5"}).mock(
        return_value=httpx.Response(200, json=[{**item, "id": 2}])
    )
    review = respx.get(f"{API}/merge_requests", params={"reviewer_id": "5"}).mock(
        return_value=httpx.Response(200, json=[{**item, "id": 3}])
    )
    work = await client.get_user_work(5, datetime(2026, 9, 1, tzinfo=UTC))
    assert [(w.kind, w.relation) for w in work] == [
        ("issue", "assignee"),
        ("merge_request", "assignee"),
        ("merge_request", "reviewer"),
    ]
    calls = [call.request.url.params for call in issues.calls]
    recent = next(params for params in calls if params["state"] == "all")
    assert recent["scope"] == "all"
    assert recent["updated_after"] == "2026-09-01T00:00:00+00:00"
    still_open = next(params for params in calls if params["state"] == "opened")
    assert "updated_after" not in still_open
    assert assigned.call_count == 2
    assert review.call_count == 2


@respx.mock
async def test_get_user_outcomes_lists_merged_mrs_by_author_and_assigned_issues(
    client: GitLabClient,
) -> None:
    item = {
        "id": 1,
        "iid": 1,
        "title": "t",
        "state": "merged",
        "updated_at": "2026-09-20T10:00:00Z",
    }
    merged = respx.get(f"{API}/merge_requests").mock(return_value=httpx.Response(200, json=[item]))
    issues = respx.get(f"{API}/issues").mock(
        return_value=httpx.Response(200, json=[{**item, "id": 2, "state": "closed"}])
    )
    found = await client.get_user_outcomes(5, datetime(2026, 9, 1, tzinfo=UTC))
    assert [(w.kind, w.state) for w in found] == [("merge_request", "merged"), ("issue", "closed")]
    mr_params = merged.calls.last.request.url.params
    assert (mr_params["author_id"], mr_params["state"]) == ("5", "merged")
    issue_params = issues.calls.last.request.url.params
    assert (issue_params["assignee_id"], issue_params["state"]) == ("5", "all")


@respx.mock
async def test_get_milestone_issues_for_project_and_group_milestones(
    client: GitLabClient,
) -> None:
    item = {
        "id": 1,
        "iid": 1,
        "title": "t",
        "state": "opened",
        "updated_at": "2026-09-20T10:00:00Z",
    }
    project = respx.get(f"{API}/projects/3/milestones/7/issues").mock(
        return_value=httpx.Response(200, json=[item])
    )
    group = respx.get(f"{API}/groups/4/milestones/8/issues").mock(
        return_value=httpx.Response(200, json=[item, {**item, "id": 2}])
    )
    assert len(await client.get_milestone_issues(7, project_id=3, group_id=None)) == 1
    assert len(await client.get_milestone_issues(8, project_id=None, group_id=4)) == 2
    assert project.called
    assert group.called
    with pytest.raises(GitLabResponseError):
        await client.get_milestone_issues(9, project_id=None, group_id=None)


@respx.mock
async def test_get_user_recent_activity(client: GitLabClient) -> None:
    route = respx.get(f"{API}/users/5/events").mock(
        return_value=httpx.Response(
            200, json=[{"id": 1, "action_name": "opened", "created_at": "2026-09-20T10:00:00Z"}]
        )
    )
    events = await client.get_user_recent_activity(5, date(2026, 9, 10))
    assert events[0].summary == "Opened"
    assert route.calls.last.request.url.params["after"] == "2026-09-10"


def timelog_node(tid: int, username: str = "alex") -> dict[str, object]:
    return {
        "id": f"gid://gitlab/Timelog/{tid}",
        "spentAt": "2026-09-20T08:00:00Z",
        "timeSpent": 1800,
        "user": {"username": username},
    }


@respx.mock
async def test_timelogs_paginate_and_filter_foreign_users(client: GitLabClient) -> None:
    route = respx.post(f"{BASE}/api/graphql").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "data": {
                        "timelogs": {
                            "nodes": [timelog_node(1), timelog_node(2, "other")],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                },
            ),
            httpx.Response(
                200,
                json={"data": {"timelogs": {"nodes": [timelog_node(3)], "pageInfo": {}}}},
            ),
        ]
    )
    start = datetime(2026, 9, 14, tzinfo=UTC)
    logs = await client.get_user_timelogs("alex", start, datetime(2026, 9, 21, tzinfo=UTC))
    assert [log.id for log in logs] == [1, 3]
    assert b'"after":"c1"' in route.calls.last.request.content


@respx.mock
@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"errors": [{"message": "Field 'timelogs' doesn't exist"}]}, GitLabCapabilityError),
        ({"errors": ["plain"]}, GitLabUnavailableError),
        ({"errors": [{"message": "Request timed out"}]}, GitLabUnavailableError),
        ({"errors": [{"message": "Timelogs require admin access"}]}, GitLabCapabilityError),
        ({"data": None}, GitLabResponseError),
        ({"data": {"timelogs": None}}, GitLabResponseError),
        ([1, 2], GitLabResponseError),
    ],
)
async def test_graphql_failures(client: GitLabClient, body: object, error: type[Exception]) -> None:
    respx.post(f"{BASE}/api/graphql").mock(return_value=httpx.Response(200, json=body))
    now = datetime(2026, 9, 21, tzinfo=UTC)
    with pytest.raises(error):
        await client.get_user_timelogs("alex", now, now)


@respx.mock
async def test_recent_activity_limit_without_date(client: GitLabClient) -> None:
    route = respx.get(f"{API}/users/5/events").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": i, "action_name": "opened", "created_at": "2026-09-01T10:00:00Z"}
                for i in range(12)
            ],
        )
    )
    events = await client.get_user_recent_activity(5, limit=12)
    assert len(events) == 12
    params = route.calls.last.request.url.params
    assert "after" not in params
    assert params["per_page"] == "12"


@respx.mock
async def test_epics_skip_personal_namespaces_and_paginate(client: GitLabClient) -> None:
    node = {
        "id": "gid://gitlab/WorkItem/5",
        "iid": 1,
        "title": "E",
        "updatedAt": "2026-09-20T10:00:00Z",
    }
    route = respx.post(f"{BASE}/api/graphql").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "data": {
                        "g0": None,  # "alex" is a personal namespace, not a group
                        "g1": {
                            "workItems": {
                                "nodes": [node],
                                "pageInfo": {"hasNextPage": True, "endCursor": "c"},
                            }
                        },
                    }
                },
            ),
            httpx.Response(
                200,
                json={"data": {"g0": {"workItems": {"nodes": [node], "pageInfo": {}}}}},
            ),
            httpx.Response(
                200, json={"data": {"g0": {"workItems": {"nodes": [], "pageInfo": {}}}}}
            ),
        ]
    )
    now = datetime(2026, 9, 21, tzinfo=UTC)
    epics = await client.get_user_epics("alex", {"alex", "grp"}, now)
    assert [e.gitlab_id for e in epics] == [5]
    first, second = (json.loads(call.request.content) for call in route.calls)
    assert (first["variables"]["p0"], first["variables"]["p1"]) == ("alex", "grp")
    assert (second["variables"]["p0"], second["variables"]["after"]) == ("grp", "c")
    await client.get_user_epics("alex", {"alex", "grp"}, now)
    third = json.loads(route.calls.last.request.content)
    assert third["variables"]["p0"] == "grp"
    assert "p1" not in third["variables"]  # the personal namespace is not asked again


@respx.mock
async def test_epics_malformed_connection(client: GitLabClient) -> None:
    respx.post(f"{BASE}/api/graphql").mock(
        return_value=httpx.Response(200, json={"data": {"g0": {"workItems": None}}})
    )
    with pytest.raises(GitLabResponseError):
        await client.get_user_epics("alex", {"grp"}, datetime(2026, 9, 21, tzinfo=UTC))


@respx.mock
async def test_redirect_is_a_configuration_error(client: GitLabClient, sleeps: Sleeps) -> None:
    respx.get(f"{API}/user").mock(
        return_value=httpx.Response(301, headers={"Location": "https://gitlab.test/users/sign_in"})
    )
    with pytest.raises(GitLabError, match=r"redirected \(301\).*TEAMPULSE_GITLAB_URL") as info:
        await client.current_user()
    assert info.value.status == 301
    assert sleeps.calls == []


@pytest.mark.parametrize(
    ("message", "capability"),
    [
        ("Field 'workItems' doesn't exist on type 'Group'", True),
        ("Argument 'types' on Field 'workItems' has an invalid value (EPIC)", True),
        ("You don't have permission to perform this action", True),
        ("This feature requires a Premium license", True),
        ("Internal server error", False),
        ("Request timed out", False),
    ],
)
def test_capability_classification(message: str, capability: bool) -> None:
    from gitlab_team_pulse.gitlab.client import is_capability_message

    assert is_capability_message(message) is capability


@respx.mock
async def test_epics_for_several_people_and_groups_share_requests(client: GitLabClient) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        variables = json.loads(request.content)["variables"]
        groups = [key for key in variables if key.startswith("p")]
        empty = {"workItems": {"nodes": [], "pageInfo": {}}}
        return httpx.Response(200, json={"data": {f"g{i}": empty for i in range(len(groups))}})

    route = respx.post(f"{BASE}/api/graphql").mock(side_effect=answer)
    groups = {f"group{n}" for n in range(7)}
    await client.get_epics(["a", "b"], groups, None, open_only=True)
    bodies = [json.loads(call.request.content) for call in route.calls]
    assert len(bodies) == 2  # seven groups in chunks of five, everyone at once
    assert sorted(len([k for k in b["variables"] if k.startswith("p")]) for b in bodies) == [2, 5]
    assert all(b["variables"]["usernames"] == ["a", "b"] for b in bodies)
    assert all("or: {assigneeUsernames: $usernames}" in b["query"] for b in bodies)
    assert all(b["variables"]["state"] == "opened" for b in bodies)
    assert await client.get_epics(["a"], {"group0"}, None) == []
    last = json.loads(route.calls.last.request.content)
    assert last["variables"]["username"] == "a"
    assert "assigneeUsernames: [$username]" in last["query"]


@pytest.mark.parametrize("count", [0, 101])
async def test_epic_batches_have_a_size_limit(client: GitLabClient, count: int) -> None:
    with pytest.raises(ValueError, match="between 1 and 100 usernames"):
        await client.get_epics([f"u{n}" for n in range(count)], {"g"}, None)


@respx.mock
async def test_parallel_pagination_fetches_the_remaining_pages_at_once(
    client: GitLabClient,
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(200, json=[user(page)], headers={"X-Total-Pages": "4"})

    route = respx.get(f"{API}/users").mock(side_effect=answer)
    users = await client.list_users()
    assert sorted(u.id for u in users) == [1, 2, 3, 4]
    assert sorted(call.request.url.params.get("page", "1") for call in route.calls) == [
        "1",
        "2",
        "3",
        "4",
    ]


@respx.mock
async def test_parallel_pagination_respects_the_page_cap(client: GitLabClient) -> None:
    respx.get(f"{API}/things").mock(
        side_effect=lambda request: httpx.Response(
            200,
            json=[{"page": request.url.params.get("page", "1")}],
            headers={"X-Total-Pages": "9"},
        )
    )
    found = await client.paginate("things", parallel=True)
    assert len(found) == 5  # max_pages=5 in this fixture
    with pytest.raises(GitLabResponseError, match="more than 5 pages"):
        await client.paginate("things", parallel=True, complete=True)


@respx.mock
async def test_parallel_pagination_rejects_a_non_list_page(client: GitLabClient) -> None:
    respx.get(f"{API}/things").mock(
        side_effect=lambda request: httpx.Response(
            200,
            json=[] if request.url.params.get("page", "1") == "1" else {"oops": 1},
            headers={"X-Total-Pages": "2"},
        )
    )
    with pytest.raises(GitLabResponseError, match="expected a list page"):
        await client.paginate("things", parallel=True)


@respx.mock
async def test_an_epic_group_with_several_pages_continues_alone(client: GitLabClient) -> None:
    def page(gid: int, more: bool) -> dict[str, object]:
        node = {
            "id": f"gid://gitlab/WorkItem/{gid}",
            "iid": gid,
            "title": "E",
            "updatedAt": "2026-09-20T10:00:00Z",
        }
        info = {"hasNextPage": more, "endCursor": f"c{gid}"}
        return {"workItems": {"nodes": [node], "pageInfo": info}}

    answers = {
        (None, "a"): {"g0": page(1, True), "g1": page(2, True)},
        ("c1", "a"): {"g0": page(3, True)},  # a: second page
        ("c2", "b"): {"g0": None},  # b: gone meanwhile
        ("c3", "a"): {"g0": page(4, False)},  # a: last page
    }

    def answer(request: httpx.Request) -> httpx.Response:
        variables = json.loads(request.content)["variables"]
        return httpx.Response(200, json={"data": answers[(variables["after"], variables["p0"])]})

    route = respx.post(f"{BASE}/api/graphql").mock(side_effect=answer)
    epics = await client.get_epics(["x"], {"a", "b"}, None)
    assert sorted(e.gitlab_id for e in epics) == [1, 2, 3, 4]
    cursors = [json.loads(c.request.content)["variables"]["after"] for c in route.calls]
    assert sorted(cursors, key=str) == [None, "c1", "c2", "c3"]


@respx.mock
async def test_timelogs_beyond_the_page_cap_fail_instead_of_truncating(
    client: GitLabClient,
) -> None:
    respx.post(f"{BASE}/api/graphql").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "timelogs": {
                        "nodes": [timelog_node(1)],
                        "pageInfo": {"hasNextPage": True, "endCursor": "more"},
                    }
                }
            },
        )
    )
    start = datetime(2026, 9, 14, tzinfo=UTC)
    with pytest.raises(GitLabResponseError, match="more than 5 pages"):
        await client.get_user_timelogs("alex", start, datetime(2026, 9, 21, tzinfo=UTC))


@respx.mock
async def test_rate_limit_without_retry_after_backs_off(
    client: GitLabClient, sleeps: Sleeps
) -> None:
    respx.get(f"{API}/user").mock(return_value=httpx.Response(429))
    with pytest.raises(GitLabRateLimitError):
        await client.current_user()
    assert len(sleeps.calls) == 2
    assert all(delay > 0 for delay in sleeps.calls)
    assert sleeps.calls[1] > sleeps.calls[0] / 2  # exponential backoff, not a server hint


@respx.mock
async def test_an_epic_group_stops_at_the_page_cap(client: GitLabClient) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        cursor = json.loads(request.content)["variables"]["after"]
        number = 1 if cursor is None else int(cursor) + 1
        node = {
            "id": f"gid://gitlab/WorkItem/{number}",
            "iid": number,
            "title": "E",
            "updatedAt": "2026-09-20T10:00:00Z",
        }
        info = {"hasNextPage": True, "endCursor": str(number)}
        return httpx.Response(
            200, json={"data": {"g0": {"workItems": {"nodes": [node], "pageInfo": info}}}}
        )

    route = respx.post(f"{BASE}/api/graphql").mock(side_effect=answer)
    epics = await client.get_epics(["x"], {"a"}, None)
    assert sorted(e.gitlab_id for e in epics) == [1, 2, 3, 4, 5]  # max_pages=5
    assert route.call_count == 5
