from siwah.core.checkpoints import is_turn_checkpoint
from siwah.core.storage import Store


def test_history_filters_children_before_limit_without_deleting_them(store: Store):
    parent = store.create_session(cwd=".", model="mock/model-a")
    child = store.create_session(cwd=".", model="mock/model-a")
    store.update_session(child.id, metadata={"subagent": "explore", "parent_session_id": parent.id})
    assert [session.id for session in store.list_sessions(limit=1, include_subagents=False)] == [
        parent.id
    ]
    assert store.get_session(child.id) is not None
    assert child.id in {session.id for session in store.list_sessions()}


def test_recent_checkpoints_stay_in_chronological_order(store: Store):
    session = store.create_session(cwd=".", model="mock/model-a")
    first = store.record_checkpoint(session_id=session.id, commit_hash="first", label="initial")
    second = store.record_checkpoint(
        session_id=session.id, commit_hash="second", label="initial:msg_test"
    )
    third = store.record_checkpoint(
        session_id=session.id, commit_hash="third", label="edit_file:test"
    )
    assert [item["id"] for item in store.list_checkpoints(session.id, limit=2)] == [second, third]
    assert store.get_checkpoint(first) is not None
    assert is_turn_checkpoint("initial")
    assert is_turn_checkpoint("initial:msg_test")
    assert not is_turn_checkpoint("edit_file:test")
