from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from gitlab_team_pulse import store
from gitlab_team_pulse.config import Settings
from gitlab_team_pulse.fake_gitlab import add_event
from gitlab_team_pulse.models import (
    ActivityEventRecord,
    ErrorRecord,
    Project,
    TimelogRecord,
    User,
    WorkItemAssignee,
    WorkItemRecord,
)
from gitlab_team_pulse.sync import SyncService, default_client_factory

from .conftest import Clock

ALEX = 2  # first human in the fake instance, with work, events and timelogs


async def select_users(
    service: SyncService, session_factory: sessionmaker[Session], *ids: int
) -> None:
    await service.sync_directory("startup")
    with session_factory() as session:
        for uid in ids:
            store.set_selected(session, uid, True, service.clock())
        session.commit()


def count(session: Session, model: type, **where: object) -> int:
    statement = select(func.count()).select_from(model)
    for name, value in where.items():
        statement = statement.where(getattr(model, name) == value)
    return int(session.scalar(statement) or 0)


async def test_selected_sync_fetches_all_categories(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    await select_users(service, session_factory, ALEX, 3)
    assert await service.sync_selected("manual") == "ok"
    data = fake_app.state.data
    with session_factory() as session:
        cutoff = (service.clock() - timedelta(days=service.settings.work_window_days)).isoformat()
        expected_work = [
            i
            for i in data.issues
            if i["assignees"][0]["id"] == ALEX
            and (i["state"] == "opened" or i["updated_at"] >= cutoff)
        ]
        assert count(session, WorkItemAssignee, user_id=ALEX, relation="assignee") >= len(
            expected_work
        )
        states = {r.state for r in session.scalars(select(WorkItemRecord))}
        assert "closed" in states or "merged" in states  # not open-only
        assert count(session, ActivityEventRecord, user_id=ALEX) > 0
        assert count(session, TimelogRecord, user_id=ALEX) > 0
        assert count(session, Project) > 0
        for category in ("work", "activity", "timelogs"):
            state = store.get_state(session, category, ALEX)
            assert state.status == "ok"
        run = store.latest_run(session, "selected")
        assert run is not None
        assert run.users_attempted == 2
        assert run.users_succeeded == 2
        assert run.status == "ok"
        global_state = store.get_state(session, "selected")
        assert global_state.status == "ok"
        assert global_state.last_success_at is not None


async def test_only_selected_users_are_crawled(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    await select_users(service, session_factory, ALEX)
    fake_app.state.request_log.clear()
    await service.sync_selected("scheduled")
    paths = [path for path, _ in fake_app.state.request_log]
    queries = [query for _, query in fake_app.state.request_log]
    user_paths = [p for p in paths if p.startswith("/api/v4/users/")]
    assert user_paths
    assert all(p == f"/api/v4/users/{ALEX}/events" for p in user_paths)
    assert all(
        f"assignee_id={ALEX}" in q or f"reviewer_id={ALEX}" in q or f"author_id={ALEX}" in q
        for p, q in zip(paths, queries, strict=True)
        if p in {"/api/v4/issues", "/api/v4/merge_requests"}
    )
    assert "/api/v4/users" not in paths  # the directory is not crawled by the selected refresh
    with session_factory() as session:
        assert count(session, ActivityEventRecord, user_id=3) == 0


async def test_activity_is_incremental(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        before = count(session, ActivityEventRecord, user_id=ALEX)
        cursor = store.get_state(session, "activity", ALEX).cursor
    assert cursor is not None
    clock.advance(minutes=10)
    add_event(fake_app.state.data, ALEX, clock.now)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        assert count(session, ActivityEventRecord, user_id=ALEX) == before + 1
        new_cursor = store.get_state(session, "activity", ALEX).cursor
    assert new_cursor is not None
    assert datetime.fromisoformat(new_cursor) == clock.now


async def test_quiet_user_still_gets_twelve_events(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    data = fake_app.state.data
    quiet = 4
    data.events = [e for e in data.events if e["author_id"] != quiet]
    for days in range(20, 40):
        add_event(data, quiet, clock.now - timedelta(days=days))
    await select_users(service, session_factory, quiet)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        assert count(session, ActivityEventRecord, user_id=quiet) == 12


async def test_newly_selected_subset_run_leaves_global_state(
    service: SyncService, session_factory: sessionmaker[Session]
) -> None:
    await select_users(service, session_factory, ALEX, 3)
    assert await service.sync_selected("selection", [3]) == "ok"
    assert service.runtime.selected_scope is None  # cleared after the run
    with session_factory() as session:
        assert store.find_state(session, "selected") is None
        assert store.find_state(session, "work", ALEX) is None
        assert store.get_state(session, "work", 3).status == "ok"


async def test_no_selected_users_is_cheap(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    before = fake_app.state.requests
    assert await service.sync_selected("scheduled") == "ok"
    assert fake_app.state.requests == before


async def test_outage_keeps_last_known_good(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        snapshot = (
            count(session, WorkItemAssignee, user_id=ALEX),
            count(session, ActivityEventRecord, user_id=ALEX),
            count(session, TimelogRecord, user_id=ALEX),
        )
        good = store.get_state(session, "work", ALEX).last_success_at
    fake_app.state.down = True
    clock.advance(minutes=10)
    assert await service.sync_selected("manual") == "error"
    with session_factory() as session:
        assert (
            count(session, WorkItemAssignee, user_id=ALEX),
            count(session, ActivityEventRecord, user_id=ALEX),
            count(session, TimelogRecord, user_id=ALEX),
        ) == snapshot
        work_state = store.get_state(session, "work", ALEX)
        assert work_state.status == "error"
        assert work_state.last_success_at == good
        global_state = store.get_state(session, "selected")
        assert global_state.status == "error"
        assert global_state.last_success_at == good
        assert store.unresolved_error_count(session) == 3


async def test_partial_failure_is_per_category(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    await select_users(service, session_factory, ALEX)

    fake_app.state.graphql_error = "timelogs require admin access"
    assert await service.sync_selected("scheduled") == "partial"
    with session_factory() as session:
        assert store.get_state(session, "work", ALEX).status == "ok"
        assert store.get_state(session, "activity", ALEX).status == "ok"
        timelogs = store.get_state(session, "timelogs", ALEX)
        assert timelogs.status == "error"
        assert "timelogs require admin" in (timelogs.last_error or "")
        assert store.get_state(session, "selected").status == "partial"


async def test_unexpected_exception_is_contained(
    service: SyncService, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    await select_users(service, session_factory, ALEX)

    async def explode(*_args: object, **_kwargs: object) -> list[object]:
        raise RuntimeError("bug")

    monkeypatch.setattr(service.client(), "get_user_recent_activity", explode)
    assert await service.sync_selected("scheduled") == "partial"
    with session_factory() as session:
        state = store.get_state(session, "activity", ALEX)
        assert "internal error" in (state.last_error or "")


async def test_database_error_during_write_is_contained(
    service: SyncService, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    await select_users(service, session_factory, ALEX)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("INSERT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(store, "replace_user_timelogs", broken)
    assert await service.sync_selected("scheduled") == "partial"
    with session_factory() as session:
        errors = store.list_errors(session)
        assert any(e.subsystem == "database" for e in errors)


async def test_unconfigured_selected_sync(
    settings: Settings, session_factory: sessionmaker[Session], clock: Clock
) -> None:
    unconfigured = settings.model_copy(update={"gitlab_url": ""})
    svc = SyncService(
        unconfigured, session_factory, client_factory=default_client_factory, clock=clock
    )
    with session_factory() as session:
        store.upsert_users(session, [], clock.now)
        from gitlab_team_pulse.models import User

        session.add(
            User(
                id=9,
                username="x",
                name="X",
                selected=True,
                first_seen_at=clock.now,
                last_seen_at=clock.now,
            )
        )
        session.commit()
    assert await svc.sync_selected("scheduled") == "error"
    with session_factory() as session:
        assert store.get_state(session, "selected").status == "error"
        assert any("not configured" in e.message for e in store.list_errors(session))


async def test_project_metadata_failures_are_tolerated(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    fake_app.state.data.projects.pop(1)
    fake_app.state.data.issues = [i for i in fake_app.state.data.issues if i["project_id"] != 1]
    fake_app.state.data.merge_requests = [
        m for m in fake_app.state.data.merge_requests if m["project_id"] != 1
    ]
    fake_app.state.data.timelogs = [
        t for t in fake_app.state.data.timelogs if t["issue"]["project_id"] != 1
    ]
    await select_users(service, session_factory, ALEX)
    assert await service.sync_selected("scheduled") == "ok"
    with session_factory() as session:
        assert session.get(Project, 1) is None
        assert count(session, Project) > 0


async def test_projects_are_not_refetched_while_fresh(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    before = fake_app.state.requests
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    # 6 work lists, events and timelogs, plus two small epic queries (recent and open) per
    # top-level group; history is hourly and project metadata stays cached
    groups = {p["path_with_namespace"].split("/")[0] for p in fake_app.state.data.projects.values()}
    assert 8 <= fake_app.state.requests - before <= 8 + 2 * len(groups)


async def test_work_snapshot_drops_unassigned_items(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    data = fake_app.state.data
    moved = next(i for i in data.issues if i["assignees"][0]["id"] == ALEX)
    moved["assignees"] = [{"id": 3, "username": "someone"}]
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        gone = session.scalar(select(WorkItemRecord).where(WorkItemRecord.gitlab_id == moved["id"]))
        assert gone is None


def test_timelog_window_is_seven_local_days(service: SyncService) -> None:
    berlin = service.settings.model_copy(update={"timezone": "Europe/Berlin"})
    service.settings = berlin
    now = datetime(2026, 9, 24, 10, 0, tzinfo=UTC)
    assert service.timelog_window_start(now) == datetime(2026, 9, 17, 22, 0, tzinfo=UTC)


def test_selected_due(
    service: SyncService, session_factory: sessionmaker[Session], clock: Clock
) -> None:
    assert service.selected_due(clock.now)
    assert service.selected_next_due(clock.now) is None
    with session_factory() as session:
        state = store.get_state(session, "selected")
        state.last_attempt_at = clock.now
        session.commit()
    assert not service.selected_due(clock.now)
    assert service.selected_due(clock.now + timedelta(minutes=10))


async def test_epics_are_included_when_available(
    service: SyncService, session_factory: sessionmaker[Session]
) -> None:
    await select_users(service, session_factory, ALEX)
    assert await service.sync_selected("scheduled") == "ok"
    assert service.runtime.epics == "available"
    with session_factory() as session:
        epics = list(session.scalars(select(WorkItemRecord).where(WorkItemRecord.kind == "epic")))
        assert [e.reference for e in epics] == ["platform&1"]
        assert epics[0].priority == "high"
        assert epics[0].project_id is None


async def test_missing_epic_capability_is_a_diagnostic_not_a_failure(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    fake_app.state.epics_supported = False
    await select_users(service, session_factory, ALEX)
    assert await service.sync_selected("scheduled") == "ok"
    assert service.runtime.epics == "unavailable"
    with session_factory() as session:
        errors = store.list_errors(session, include_resolved=False)
        assert [(e.operation, e.severity) for e in errors] == [("epics", "warning")]
        assert store.get_state(session, "work", ALEX).status == "ok"
    before = fake_app.state.requests
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    assert fake_app.state.requests - before == 8  # no epic query until the recheck interval
    fake_app.state.epics_supported = True
    clock.advance(hours=1)
    await service.sync_selected("scheduled")
    assert service.runtime.epics == "available"
    with session_factory() as session:
        assert store.unresolved_error_count(session) == 0


async def test_failed_project_lookups_are_not_repeated_every_run(
    service: SyncService,
    session_factory: sessionmaker[Session],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gitlab_team_pulse.gitlab.errors import GitLabForbiddenError

    client = service.client()
    real_get_project = client.get_project
    lookups: list[int] = []

    async def get_project(project_id: int):  # type: ignore[no-untyped-def]
        lookups.append(project_id)
        if project_id == 1:
            raise GitLabForbiddenError("forbidden (403)", status=403)
        return await real_get_project(project_id)

    monkeypatch.setattr(client, "get_project", get_project)
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    assert 1 in lookups
    first_failure = service._project_failures[1]
    lookups.clear()
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    assert 1 not in lookups  # not requested again within the retention period
    assert service._project_failures[1] == first_failure
    clock.advance(hours=25)
    await service.sync_selected("scheduled")
    assert 1 in lookups  # retried after the retention period
    assert service._project_failures[1] == clock.now


async def test_transient_graphql_error_keeps_last_known_good_epics(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")

    def epic_count() -> int:
        with session_factory() as session:
            return count(session, WorkItemRecord, kind="epic")

    assert epic_count() == 1
    fake_app.state.graphql_error = "Internal server error"  # transient, not a capability gap
    clock.advance(minutes=10)
    # Epics are optional: issues and merge requests still refresh, the epics stay as they were.
    assert await service.sync_selected("scheduled") == "partial"  # timelogs use GraphQL too
    assert epic_count() == 1
    assert service.runtime.epics == "available"
    with session_factory() as session:
        assert store.get_state(session, "work", ALEX).status == "ok"
        warning = session.scalars(
            select(ErrorRecord).where(
                ErrorRecord.operation == "epics_read", ErrorRecord.resolved_at.is_(None)
            )
        ).one()
        assert warning.severity == "warning"
    fake_app.state.graphql_error = None
    clock.advance(minutes=10)
    assert await service.sync_selected("scheduled") == "ok"
    with session_factory() as session:
        assert not session.scalars(
            select(ErrorRecord).where(
                ErrorRecord.operation == "epics_read", ErrorRecord.resolved_at.is_(None)
            )
        ).all()


async def test_epics_that_worked_before_are_kept_while_work_still_refreshes(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI, clock: Clock
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    fake_app.state.epics_supported = False
    issue = next(i for i in fake_app.state.data.issues if i["assignees"][0]["id"] == ALEX)
    issue["title"] = "Renamed while epics fail"
    clock.advance(minutes=10)
    assert await service.sync_selected("scheduled") == "ok"
    with session_factory() as session:
        assert count(session, WorkItemRecord, kind="epic") == 1  # last known good epics kept
        assert store.get_state(session, "work", ALEX).status == "ok"  # issues/MRs refreshed
        titles = set(session.scalars(select(WorkItemRecord.title)))
        assert "Renamed while epics fail" in titles
    assert service.runtime.epics == "available"

    clock.advance(hours=1)  # still failing after the recheck window: the capability is gone
    await service.sync_selected("scheduled")
    assert service.runtime.epics == "unavailable"
    with session_factory() as session:
        assert count(session, WorkItemRecord, kind="epic") == 0
        assert any(
            e.operation == "epics" for e in store.list_errors(session, include_resolved=False)
        )


async def test_transient_project_lookup_failures_are_retried_next_run(
    service: SyncService,
    session_factory: sessionmaker[Session],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gitlab_team_pulse.gitlab.errors import GitLabUnavailableError

    client = service.client()
    real_get_project = client.get_project
    failing = {"on": True}

    async def get_project(project_id: int):  # type: ignore[no-untyped-def]
        if failing["on"]:
            raise GitLabUnavailableError("server error (503)", status=503)
        return await real_get_project(project_id)

    monkeypatch.setattr(client, "get_project", get_project)
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    assert service._project_failures == {}  # not negative-cached
    with session_factory() as session:
        assert count(session, Project) == 0
    failing["on"] = False
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        assert count(session, Project) > 0


async def test_stalled_open_epics_stay_and_closed_old_ones_go(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    clock: Clock,
) -> None:
    epics = fake_app.state.data.epics
    alex = next(e for e in epics if e["assignee"] == "alex.berger")
    old = (clock.now - timedelta(days=90)).isoformat()
    alex["updatedAt"] = old
    alex["state"] = "OPEN"
    closed = {**alex, "id": "gid://gitlab/WorkItem/9999", "iid": 99, "state": "CLOSED"}
    closed["reference"] = "platform&99"
    epics.append(closed)
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        stored = {
            r.reference
            for r in session.scalars(select(WorkItemRecord).where(WorkItemRecord.kind == "epic"))
        }
    assert alex["reference"] in stored  # open, untouched for 90 days: stalled, still shown
    assert "platform&99" not in stored  # closed long ago: outside the work window


async def test_no_known_group_keeps_the_stored_epics(service: SyncService) -> None:
    assert await service._epics(service.client(), "alex.berger", [], service.clock()) is None


async def test_open_epics_use_the_state_filter_and_recent_ones_the_cutoff(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    queries = fake_app.state.epic_queries
    assert any(q.get("state") == "opened" and q.get("updatedAfter") is None for q in queries)
    assert any("state" not in q and q.get("updatedAfter") for q in queries)
    assert all(q.get("updatedAfter") or q.get("state") for q in queries)  # never all history
    assert service.runtime.epics_open_filter is True


async def test_unsupported_state_filter_falls_back_to_local_filtering(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    clock: Clock,
) -> None:
    fake_app.state.epic_state_filter = False
    epics = fake_app.state.data.epics
    stalled = next(e for e in epics if e["assignee"] == "alex.berger")
    stalled["state"] = "OPEN"
    stalled["updatedAt"] = (clock.now - timedelta(days=90)).isoformat()
    await select_users(service, session_factory, ALEX)
    assert await service.sync_selected("scheduled") == "ok"
    assert service.runtime.epics_open_filter is False
    assert service.runtime.epics == "available"
    with session_factory() as session:
        refs = set(session.scalars(select(WorkItemRecord.reference)))
    assert stalled["reference"] in refs  # still found through the local filter
    fake_app.state.epic_queries.clear()
    clock.advance(minutes=10)
    await service.sync_selected("scheduled")
    assert not any("state" in q for q in fake_app.state.epic_queries)  # not asked again


async def test_state_filter_failing_after_it_worked_keeps_stored_epics(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    clock: Clock,
) -> None:
    await select_users(service, session_factory, ALEX)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        before = set(
            session.scalars(select(WorkItemRecord.reference).where(WorkItemRecord.kind == "epic"))
        )
    assert before
    fake_app.state.epic_state_filter = False  # e.g. a transient server-side problem
    clock.advance(minutes=10)
    assert await service.sync_selected("scheduled") == "ok"  # the epics keep last good data
    with session_factory() as session:
        after = set(
            session.scalars(select(WorkItemRecord.reference).where(WorkItemRecord.kind == "epic"))
        )
        assert store.get_state(session, "work", ALEX).status == "ok"
    assert after == before
    assert service.runtime.epics_open_filter is True


def epic_owner_ids(fake_app: FastAPI) -> list[int]:
    by_name = {u["username"]: u["id"] for u in fake_app.state.data.users}
    return sorted({by_name[e["assignee"]] for e in fake_app.state.data.epics})


async def test_epics_of_several_people_share_one_query_per_group(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    owners = epic_owner_ids(fake_app)
    assert len(owners) == 3
    await select_users(service, session_factory, *owners)
    assert await service.sync_selected("scheduled") == "ok"
    queries = fake_app.state.epic_queries
    assert queries
    assert all(len(q["usernames"]) == 3 and "username" not in q for q in queries)
    keys = [(q["fullPath"], "state" in q, bool(q.get("updatedAfter"))) for q in queries]
    assert len(keys) == len(set(keys))  # each group and kind asked once for everyone
    assert service.runtime.epics_batch is True
    expected = {(e["reference"], e["assignee"]) for e in fake_app.state.data.epics}
    with session_factory() as session:
        rows = session.execute(
            select(WorkItemRecord.reference, User.username)
            .join(WorkItemAssignee, WorkItemAssignee.work_item_id == WorkItemRecord.id)
            .join(User, User.id == WorkItemAssignee.user_id)
            .where(WorkItemRecord.kind == "epic")
        )
        stored = {(reference, username) for reference, username in rows}
    assert stored == expected  # every person keeps exactly their own epics


async def test_unsupported_shared_epic_query_falls_back_to_one_per_person(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    clock: Clock,
) -> None:
    fake_app.state.epic_or_filter = False
    await select_users(service, session_factory, *epic_owner_ids(fake_app))
    assert await service.sync_selected("scheduled") == "ok"
    assert service.runtime.epics_batch is False
    with session_factory() as session:
        assert count(session, WorkItemRecord, kind="epic") == len(fake_app.state.data.epics)
    fake_app.state.epic_queries.clear()
    clock.advance(minutes=10)
    assert await service.sync_selected("scheduled") == "ok"
    assert fake_app.state.epic_queries
    assert all("usernames" not in q for q in fake_app.state.epic_queries)  # not tried again


async def test_shared_epic_query_failing_after_it_worked_keeps_stored_epics(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    clock: Clock,
) -> None:
    await select_users(service, session_factory, *epic_owner_ids(fake_app))
    await service.sync_selected("scheduled")
    assert service.runtime.epics_batch is True
    fake_app.state.epic_or_filter = False  # e.g. a transient server-side problem
    clock.advance(minutes=10)
    assert await service.sync_selected("scheduled") == "ok"  # work refreshes, epics are kept
    with session_factory() as session:
        assert count(session, WorkItemRecord, kind="epic") == len(fake_app.state.data.epics)
    assert service.runtime.epics_batch is True


async def test_epics_without_a_running_batch_are_asked_per_person(
    service: SyncService, session_factory: sessionmaker[Session], fake_app: FastAPI
) -> None:
    await select_users(service, session_factory, ALEX)
    epics = await service._group_epics(service.client(), "alex.berger", {"platform"}, None)
    assert all("username" in q for q in fake_app.state.epic_queries)
    assert {e.reference for e in epics} <= {e["reference"] for e in fake_app.state.data.epics}


async def test_a_transient_failure_of_the_first_shared_epic_query_keeps_sharing(
    service: SyncService,
    session_factory: sessionmaker[Session],
    fake_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gitlab_team_pulse.gitlab.errors import GitLabUnavailableError

    await select_users(service, session_factory, *epic_owner_ids(fake_app))
    client = service.client()
    shared = client.get_epics
    failures = iter([GitLabUnavailableError("graphql: server error (502)")])

    async def flaky(usernames: list[str], *args: object, **kwargs: object) -> object:
        if len(usernames) > 1 and (error := next(failures, None)) is not None:
            raise error
        return await shared(usernames, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(client, "get_epics", flaky)
    assert await service.sync_selected("scheduled") == "ok"
    with session_factory() as session:
        assert count(session, WorkItemRecord, kind="epic") == len(fake_app.state.data.epics)
    assert service.runtime.epics_batch is not False  # not mistaken for a missing feature


async def test_an_auth_failure_of_the_epic_query_still_fails_the_work_dataset(
    service: SyncService,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gitlab_team_pulse.gitlab.errors import GitLabAuthError

    await select_users(service, session_factory, ALEX)

    async def refused(*_args: object, **_kwargs: object) -> list[object]:
        raise GitLabAuthError("graphql: authentication failed (401)", status=401)

    monkeypatch.setattr(service.client(), "get_user_epics", refused)
    await service.sync_selected("scheduled")
    with session_factory() as session:
        assert store.get_state(session, "work", ALEX).status == "error"


async def test_failed_project_lookups_do_not_bump_the_data_version(
    service: SyncService, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from gitlab_team_pulse.gitlab.errors import GitLabUnavailableError

    async def down(_project_id: int) -> object:
        raise GitLabUnavailableError("projects: server error (503)")

    client = service.client()
    monkeypatch.setattr(client, "get_project", down)
    with session_factory() as session:
        before = store.data_version(session)
    await service._resolve_projects(client, {101, 102})
    with session_factory() as session:
        assert store.data_version(session) == before


async def test_gather_or_cancel_stops_the_sibling_request() -> None:
    import asyncio

    from gitlab_team_pulse.sync import gather_or_cancel

    cancelled = asyncio.Event()

    async def fails() -> int:
        await asyncio.sleep(0)
        raise ValueError("401")

    async def pages_forever() -> int:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return 1

    with pytest.raises(ValueError, match="401"):
        await gather_or_cancel(fails(), pages_forever())
    assert cancelled.is_set()

    async def value(result: int) -> int:
        return result

    assert await gather_or_cancel(value(1), value(2)) == (1, 2)


async def test_a_vanished_run_row_does_not_break_the_selected_sync(
    service: SyncService, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_sync_directory import _runs_vanish

    await select_users(service, session_factory, ALEX)
    _runs_vanish(service, session_factory, monkeypatch)
    assert await service.sync_selected("scheduled") == "ok"
    with session_factory() as session:
        assert store.latest_run(session, "selected") is None
        state = store.get_state(session, "selected")
        assert state.status == "ok"
        assert state.last_attempt_at is None  # the attempt time came from the vanished run
        assert state.last_success_at == service.clock()
        assert count(session, WorkItemAssignee, user_id=ALEX) > 0
