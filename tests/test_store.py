from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from gitlab_team_pulse import store

NOW = datetime(2026, 9, 24, 12, 0, tzinfo=UTC)


def test_data_version_increments(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        assert store.data_version(session) == 0
        assert store.bump_data_version(session) == 1
        assert store.bump_data_version(session) == 2
        session.commit()
    with session_factory() as session:
        assert store.data_version(session) == 2
        assert store.get_value(session, "missing") is None


def test_sync_state_lifecycle(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        state = store.get_state(session, "directory")
        assert state.status == "never"
        store.mark_attempt(state, NOW, "run-1")
        store.mark_success(state, NOW, cursor="c", next_due_at=NOW + timedelta(hours=1))
        session.commit()
    with session_factory() as session:
        state = store.get_state(session, "directory")
        assert state.status == "ok"
        assert state.cursor == "c"
        store.mark_failure(state, "x" * 5000)
        session.commit()
        assert state.last_success_at == NOW
        assert state.last_error is not None
        assert len(state.last_error) == store.MAX_MESSAGE
        assert store.find_state(session, "activity", 5) is None
        assert store.state_key("activity", 5) == "activity:5"


def test_errors_are_deduplicated_and_resolved(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        first = store.record_error(
            session, subsystem="sync", operation="users", message="down", now=NOW
        )
        session.flush()
        again = store.record_error(
            session,
            subsystem="sync",
            operation="users",
            message="down",
            now=NOW + timedelta(minutes=1),
        )
        assert first is again
        assert again.occurrences == 2
        assert again.first_occurred_at == NOW
        store.record_error(
            session, subsystem="sync", operation="work", message="down", now=NOW, user_id=3
        )
        store.record_error(
            session, subsystem="sync", operation="work", message="down", now=NOW, user_id=4
        )
        session.flush()
        assert store.unresolved_error_count(session) == 3
        assert (
            store.resolve_errors(session, subsystem="sync", operation="work", user_id=3, now=NOW)
            == 1
        )
        assert store.unresolved_error_count(session) == 2
        assert len(store.list_errors(session, include_resolved=False)) == 2
        assert len(store.list_errors(session)) == 3
        assert store.resolve_errors(session, subsystem="sync", now=NOW) == 2
        session.commit()
        assert store.unresolved_error_count(session) == 0


def test_runs(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        assert store.latest_run(session, "selected") is None
        run = store.start_run(session, kind="selected", trigger="manual", now=NOW)
        later = store.start_run(
            session, kind="selected", trigger="scheduled", now=NOW + timedelta(minutes=1)
        )
        store.finish_run(run, status="ok", now=NOW, summary="done")
        session.commit()
        latest = store.latest_run(session, "selected")
        assert latest is not None
        assert latest.id == later.id
        assert run.finished_at == NOW


def _users(session: Session, *ids: int) -> None:
    from gitlab_team_pulse.gitlab.models import GitLabUser

    store.upsert_users(
        session, [GitLabUser(id=i, username=f"u{i}", name=f"U{i}") for i in ids], NOW
    )


def test_replacing_timelogs_with_an_empty_set_clears_the_window(
    session_factory: sessionmaker[Session],
) -> None:
    from gitlab_team_pulse.gitlab.models import Timelog
    from gitlab_team_pulse.models import TimelogRecord

    def entry(log_id: int, days_ago: int) -> Timelog:
        return Timelog(
            id=log_id,
            spent_at=NOW - timedelta(days=days_ago),
            seconds=600,
            summary=None,
            project_id=None,
            project_path=None,
            target_kind=None,
            target_iid=None,
            target_title=None,
            web_url=None,
        )

    window_start = NOW - timedelta(days=7)
    with session_factory() as session:
        _users(session, 1)
        store.replace_user_timelogs(session, 1, [entry(1, 1), entry(2, 30)], window_start, NOW)
        session.commit()
        store.replace_user_timelogs(session, 1, [], window_start, NOW)
        session.commit()
        kept = session.scalars(select(TimelogRecord.id)).all()
    assert kept == [2]  # only the entry before the window survives


def test_apply_outcomes_updates_an_existing_outcome(
    session_factory: sessionmaker[Session],
) -> None:
    from gitlab_team_pulse.gitlab.models import WorkItem
    from gitlab_team_pulse.models import Outcome

    def merged(title: str) -> WorkItem:
        return WorkItem(
            kind="merge_request",
            gitlab_id=7,
            iid=7,
            project_id=None,
            reference="!7",
            title=title,
            state="merged",
            updated_at=NOW,
            merged_at=NOW,
            closed_at=NOW,
        )

    with session_factory() as session:
        _users(session, 1)
        store.apply_outcomes(session, 1, [merged("first")])
        session.commit()
        store.apply_outcomes(session, 1, [merged("renamed")])
        session.commit()
        outcomes = session.scalars(select(Outcome)).all()
    assert [(o.gitlab_id, o.title) for o in outcomes] == [(7, "renamed")]


def test_team_members_and_scopes_without_a_filter_cover_all_teams(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _users(session, 1, 2, 3)
        first = store.save_team(
            session, None, name="A", description="", member_ids=[1, 2], scopes=["b", "a"], now=NOW
        )
        second = store.save_team(
            session, None, name="B", description="", member_ids=[3], scopes=[], now=NOW
        )
        session.commit()
        members = store.team_members(session)
        scopes = store.team_scopes(session)
        only_second = store.team_members(session, [second.id])
    assert {k: sorted(v) for k, v in members.items()} == {first.id: [1, 2], second.id: [3]}
    assert scopes == {first.id: ["a", "b"]}
    assert only_second == {second.id: [3]}
