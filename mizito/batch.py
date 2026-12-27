"""Batch read tools: fetch many entities of one kind with bounded concurrency."""
from __future__ import annotations

import asyncio
from typing import Annotated, Callable, Literal

from pydantic import Field

from mizito.app import client, compact, tool
from mizito_client import MizitoError

EntityKind = Annotated[Literal["task", "user", "conversation", "project", "letter_thread", "note"], Field(
    description="Entity kind to fetch: task, workspace member (user), conversation, project, letter thread, or personal note."
)]
EntityIds = Annotated[list[str], Field(min_length=1, max_length=50, description=(
    "Entity ids from the matching list tool: task `_id`, member `id`, conversation `id`, project `project_id`, "
    "letter `thread`, or personal note `_id`. Empty ids and duplicates are rejected."
))]
MAX_CONCURRENCY = 5


def _failed(entity_id: str, error: Exception) -> dict:
    return compact({"id": entity_id, "error": str(error) or type(error).__name__})


def _task(entity_id: str) -> dict:
    from mizito.tasks import mizito_get_task
    return compact({"id": entity_id, "task": mizito_get_task(entity_id)})


def _user(entity_id: str) -> dict:
    users = client.users(refresh=True)
    if entity_id not in users:
        raise MizitoError(f"Workspace member {entity_id!r} not found")
    return compact({"id": entity_id, "user": client.user_name(entity_id)})


def _conversation(entity_id: str) -> dict:
    from mizito.chat import mizito_get_conversation
    return compact({"id": entity_id, "conversation": mizito_get_conversation(entity_id)})


def _project(entity_id: str) -> dict:
    from mizito.projects import mizito_get_project
    return compact({"id": entity_id, "project": mizito_get_project(entity_id)})


def _letter_thread(entity_id: str) -> dict:
    from mizito.letters import mizito_get_letter_thread
    return compact({"id": entity_id, "letter_thread": mizito_get_letter_thread(entity_id)})


def _note(entity_id: str) -> dict:
    from mizito.notes import _find_note
    return compact({"id": entity_id, "note": _find_note(entity_id)})


_FETCHERS: dict[str, Callable[[str], dict]] = {
    "task": _task,
    "user": _user,
    "conversation": _conversation,
    "project": _project,
    "letter_thread": _letter_thread,
    "note": _note,
}


async def _fetch_many(entity_kind: str, ids: list[str]) -> list[dict]:
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    fetcher = _FETCHERS[entity_kind]

    async def fetch(entity_id: str) -> dict:
        async with semaphore:
            try:
                return await asyncio.to_thread(fetcher, entity_id)
            except Exception as exc:  # one invalid/inaccessible id must not fail the batch
                return _failed(entity_id, exc)

    return list(await asyncio.gather(*(fetch(entity_id) for entity_id in ids)))


@tool("خواندن گروهی موجودیت‌ها")
async def mizito_batch_get(
    kind: EntityKind,
    ids: EntityIds,
) -> dict:
    """Read many entities of one kind in one call, preserving input order. Supports tasks, workspace members,
    conversations, projects, letter threads, and personal notes. Up to 50 ids are fetched with at most 5
    concurrent requests; each item returns either the same details as its single-get tool or an `error` for
    that id only."""
    if len(set(ids)) != len(ids):
        raise MizitoError("Batch ids must be unique")
    if any(not isinstance(entity_id, str) or not entity_id.strip() for entity_id in ids):
        raise MizitoError("Batch ids must be non-empty strings")
    normalized_ids = [entity_id.strip() for entity_id in ids]
    items = await _fetch_many(kind, normalized_ids)
    failures = sum("error" in item for item in items)
    return compact({
        "kind": kind,
        "requested": len(normalized_ids),
        "succeeded": len(items) - failures,
        "failed": failures,
        "items": items,
    })
