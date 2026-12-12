"""Conversation and usage storage implementations (Memory and Neo4j)."""

import copy
import json
from contextvars import ContextVar
from threading import RLock
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

CURRENT_CHAT_REQUEST: ContextVar[str | None] = ContextVar("chat_request", default=None)


def _message_id(owner: str, conversation: str, role: str) -> str:
    request_id = CURRENT_CHAT_REQUEST.get()
    return str(uuid5(NAMESPACE_URL, f"travelmemo:{owner}:{conversation}:{request_id}:{role}")) if request_id else str(uuid4())


class MemoryConversationStore:
    """In-memory thread-safe store for conversation history and usage tracking."""

    def __init__(self):
        self.conversations: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.usage: dict[tuple[str, str], dict[str, int]] = {}
        self.user_active: dict[str, int] = {}
        self.global_active: int = 0
        self.lock = RLock()

    def initialize(self) -> None:
        """No-op for in-memory store."""

    def create_conversation(
        self, owner_id: str, title: str | None = None, created_at: str | None = None
    ) -> dict[str, Any]:
        cid = str(uuid4())
        record = {
            "id": cid,
            "owner_id": owner_id,
            "title": title if title and title.strip() else "新對話",
            "created_at": created_at or "",
        }
        with self.lock:
            self.conversations[cid] = copy.deepcopy(record)
            self.messages[cid] = []
        return {
            "id": record["id"],
            "title": record["title"],
            "created_at": record["created_at"],
        }

    def list_conversations(self, owner_id: str) -> list[dict[str, Any]]:
        with self.lock:
            user_convs = [
                copy.deepcopy(c)
                for c in self.conversations.values()
                if c["owner_id"] == owner_id
            ]
        user_convs.sort(key=lambda c: c["created_at"], reverse=True)
        return [
            {"id": c["id"], "title": c["title"], "created_at": c["created_at"]}
            for c in user_convs
        ]

    def get_conversation(self, owner_id: str, conversation_id: str) -> dict[str, Any] | None:
        with self.lock:
            conv = self.conversations.get(conversation_id)
            if not conv or conv["owner_id"] != owner_id:
                return None
            return {
                "id": conv["id"],
                "title": conv["title"],
                "created_at": conv["created_at"],
            }

    def set_conversation_title(self, owner_id: str, conversation_id: str, title: str) -> bool:
        with self.lock:
            conversation = self.conversations.get(conversation_id)
            if not conversation or conversation["owner_id"] != owner_id:
                return False
            conversation["title"] = title
            return True

    def get_memory(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        with self.lock:
            conversation = self.conversations.get(conversation_id)
            if not conversation or conversation["owner_id"] != owner_id:
                return {}
            return copy.deepcopy(conversation.get("memory", {}))

    def set_memory(self, owner_id: str, conversation_id: str, state: dict[str, Any]) -> bool:
        with self.lock:
            conversation = self.conversations.get(conversation_id)
            if not conversation or conversation["owner_id"] != owner_id:
                return False
            conversation["memory"] = copy.deepcopy(state)
            return True

    def delete_conversation(self, owner_id: str, conversation_id: str) -> bool:
        with self.lock:
            conv = self.conversations.get(conversation_id)
            if not conv or conv["owner_id"] != owner_id:
                return False
            del self.conversations[conversation_id]
            self.messages.pop(conversation_id, None)
            if hasattr(self, "chat_jobs"):
                for key in list(self.chat_jobs):
                    if key[:2] == (owner_id, conversation_id):
                        self.chat_jobs.pop(key, None)
            return True

    def add_message(
        self,
        owner_id: str,
        conversation_id: str,
        role: str,
        content: str,
        status: str = "answered",
        citations: list[dict[str, Any]] | None = None,
        created_at: str | None = None,
        photo_ids: list[str] | None = None,
        photo_citations: list[dict[str, Any]] | None = None,
        answer_scope: str = "memory",
        trip_citations: list[dict[str, Any]] | None = None,
        recall_state: dict[str, Any] | None = None,
        draft_references: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        with self.lock:
            conv = self.conversations.get(conversation_id)
            if not conv or conv["owner_id"] != owner_id:
                return None
            msg_id = _message_id(owner_id, conversation_id, role)
            existing = next((m for m in self.messages.get(conversation_id, []) if m["id"] == msg_id), None)
            if existing:
                return copy.deepcopy(existing)
            msg = {
                "id": msg_id,
                "conversation_id": conversation_id,
                "owner_id": owner_id,
                "role": role,
                "content": content,
                "status": status,
                "citations": copy.deepcopy(citations or []),
                "created_at": created_at or "",
                "photo_ids": copy.deepcopy(photo_ids or []),
                "photo_citations": copy.deepcopy(photo_citations or []),
                "answer_scope": answer_scope or "memory",
                "trip_citations": copy.deepcopy(trip_citations or []),
                "request_id": CURRENT_CHAT_REQUEST.get(),
                "recall_state": copy.deepcopy(recall_state),
                **({"draft_references": copy.deepcopy(draft_references)} if draft_references else {}),
            }
            self.messages.setdefault(conversation_id, []).append(msg)
            return {
                "id": msg["id"],
                "role": msg["role"],
                "content": msg["content"],
                "status": msg["status"],
                "citations": copy.deepcopy(msg["citations"]),
                "created_at": msg["created_at"],
                "photo_ids": copy.deepcopy(msg["photo_ids"]),
                "photo_citations": copy.deepcopy(msg["photo_citations"]),
                "answer_scope": msg["answer_scope"],
                "trip_citations": copy.deepcopy(msg["trip_citations"]),
                "request_id": msg.get("request_id"),
                "recall_state": copy.deepcopy(msg.get("recall_state")),
                **({"draft_references": copy.deepcopy(draft_references)} if draft_references else {}),
            }

    def get_messages(
        self, owner_id: str, conversation_id: str
    ) -> list[dict[str, Any]] | None:
        with self.lock:
            conv = self.conversations.get(conversation_id)
            if not conv or conv["owner_id"] != owner_id:
                return None
            msgs = [
                copy.deepcopy(m)
                for m in self.messages.get(conversation_id, [])
            ]
        msgs.sort(key=lambda m: m["created_at"])
        return [
            {
                "id": m["id"],
                "role": m["role"],
                "content": m["content"],
                "status": m["status"],
                "citations": m.get("citations", []),
                "created_at": m["created_at"],
                "photo_ids": m.get("photo_ids", []),
                "photo_citations": m.get("photo_citations", []),
                "answer_scope": m.get("answer_scope", "memory"),
                "trip_citations": m.get("trip_citations", []),
                "request_id": m.get("request_id"),
                "recall_state": m.get("recall_state"),
                **({"draft_references": m["draft_references"]} if m.get("draft_references") else {}),
            }
            for m in msgs
        ]

    def reserve_slot(
        self,
        owner_id: str,
        date_str: str,
        max_daily: int | None = None,
        max_user_concurrent: int = 1,
        max_global_concurrent: int = 2,
    ) -> tuple[bool, str | None]:
        with self.lock:
            key = (owner_id, date_str)
            usage = self.usage.setdefault(
                key, {"requests": 0, "input_tokens": 0, "output_tokens": 0}
            )
            if max_daily is not None and usage["requests"] >= max_daily:
                return False, f"今日對話請求次數已達上限 ({max_daily} 次)。"

            active_user = self.user_active.get(owner_id, 0)
            if active_user >= max_user_concurrent:
                return False, "已有進行中的對話請求，請稍候。"

            if self.global_active >= max_global_concurrent:
                return False, "全站對話請求繁忙，請稍後再試。"

            usage["requests"] += 1
            self.user_active[owner_id] = active_user + 1
            self.global_active += 1
            return True, None

    def release_slot(self, owner_id: str) -> None:
        with self.lock:
            if self.user_active.get(owner_id, 0) > 0:
                self.user_active[owner_id] -= 1
            if self.global_active > 0:
                self.global_active -= 1

    def record_tokens(
        self, owner_id: str, date_str: str, input_tokens: int, output_tokens: int
    ) -> None:
        with self.lock:
            key = (owner_id, date_str)
            usage = self.usage.setdefault(
                key, {"requests": 0, "input_tokens": 0, "output_tokens": 0}
            )
            usage["input_tokens"] += input_tokens
            usage["output_tokens"] += output_tokens

    def get_usage(self, owner_id: str, date_str: str) -> dict[str, int]:
        with self.lock:
            key = (owner_id, date_str)
            usage = self.usage.get(
                key, {"requests": 0, "input_tokens": 0, "output_tokens": 0}
            )
            return copy.deepcopy(usage)


class Neo4jConversationStore:
    """Neo4j persistent store for conversation history and usage tracking."""

    def __init__(self, driver: Any, database: str = "neo4j"):
        self.driver = driver
        self.database = database
        self.user_active: dict[str, int] = {}
        self.global_active: int = 0
        self.lock = RLock()

    def initialize(self) -> None:
        with self.driver.session(database=self.database) as session:
            session.run(
                "CREATE CONSTRAINT conversation_id IF NOT EXISTS FOR (c:Conversation) REQUIRE c.id IS UNIQUE"
            ).consume()
            session.run(
                "CREATE CONSTRAINT message_id IF NOT EXISTS FOR (m:Message) REQUIRE m.id IS UNIQUE"
            ).consume()
            session.run(
                "CREATE CONSTRAINT conv_usage_key IF NOT EXISTS FOR (u:ConversationUsage) REQUIRE u.key IS UNIQUE"
            ).consume()
            session.run(
                "CREATE INDEX conversation_owner IF NOT EXISTS FOR (c:Conversation) ON (c.owner_id)"
            ).consume()
            session.run(
                "CREATE INDEX message_conversation IF NOT EXISTS FOR (m:Message) ON (m.conversation_id)"
            ).consume()

    def create_conversation(
        self, owner_id: str, title: str | None = None, created_at: str | None = None
    ) -> dict[str, Any]:
        cid = str(uuid4())
        norm_title = title if title and title.strip() else "新對話"
        created_at_val = created_at or ""
        with self.driver.session(database=self.database) as session:
            session.run(
                """
                CREATE (c:Conversation {
                    id: $id,
                    owner_id: $owner_id,
                    title: $title,
                    created_at: $created_at
                })
                """,
                id=cid,
                owner_id=owner_id,
                title=norm_title,
                created_at=created_at_val,
            ).consume()
        return {
            "id": cid,
            "title": norm_title,
            "created_at": created_at_val,
        }

    def list_conversations(self, owner_id: str) -> list[dict[str, Any]]:
        with self.driver.session(database=self.database) as session:
            result = session.run(
                """
                MATCH (c:Conversation {owner_id: $owner_id})
                RETURN c.id AS id, c.title AS title, c.created_at AS created_at
                ORDER BY c.created_at DESC
                """,
                owner_id=owner_id,
            )
            return [
                {"id": r["id"], "title": r["title"], "created_at": r["created_at"]}
                for r in result
            ]

    def get_conversation(self, owner_id: str, conversation_id: str) -> dict[str, Any] | None:
        with self.driver.session(database=self.database) as session:
            record = session.run(
                """
                MATCH (c:Conversation {id: $id, owner_id: $owner_id})
                RETURN c.id AS id, c.title AS title, c.created_at AS created_at
                """,
                id=conversation_id,
                owner_id=owner_id,
            ).single()
            if not record:
                return None
            return {
                "id": record["id"],
                "title": record["title"],
                "created_at": record["created_at"],
            }

    def set_conversation_title(self, owner_id: str, conversation_id: str, title: str) -> bool:
        with self.driver.session(database=self.database) as session:
            result = session.run(
                "MATCH (c:Conversation {id:$id, owner_id:$owner}) SET c.title=$title RETURN c.id AS id",
                id=conversation_id, owner=owner_id, title=title,
            ).single()
            return result is not None

    def get_memory(self, owner_id: str, conversation_id: str) -> dict[str, Any]:
        with self.driver.session(database=self.database) as session:
            row = session.run(
                "MATCH (c:Conversation {id:$id, owner_id:$owner}) RETURN c.context_memory AS memory",
                id=conversation_id, owner=owner_id,
            ).single()
            return json.loads(row["memory"]) if row and row["memory"] else {}

    def set_memory(self, owner_id: str, conversation_id: str, state: dict[str, Any]) -> bool:
        with self.driver.session(database=self.database) as session:
            row = session.run(
                "MATCH (c:Conversation {id:$id, owner_id:$owner}) SET c.context_memory=$memory RETURN c.id AS id",
                id=conversation_id, owner=owner_id, memory=json.dumps(state, ensure_ascii=False),
            ).single()
            return row is not None

    def delete_conversation(self, owner_id: str, conversation_id: str) -> bool:
        with self.driver.session(database=self.database) as session:
            record = session.run(
                """
                MATCH (c:Conversation {id: $id, owner_id: $owner_id})
                OPTIONAL MATCH (c)-[:HAS_MESSAGE]->(m:Message)
                OPTIONAL MATCH (c)-[:HAS_REQUEST]->(j:ChatRequest)
                DETACH DELETE c, m, j
                RETURN count(c) AS deleted
                """,
                id=conversation_id,
                owner_id=owner_id,
            ).single()
            return bool(record and record["deleted"] > 0)

    def add_message(
        self,
        owner_id: str,
        conversation_id: str,
        role: str,
        content: str,
        status: str = "answered",
        citations: list[dict[str, Any]] | None = None,
        created_at: str | None = None,
        photo_ids: list[str] | None = None,
        photo_citations: list[dict[str, Any]] | None = None,
        answer_scope: str = "memory",
        trip_citations: list[dict[str, Any]] | None = None,
        recall_state: dict[str, Any] | None = None,
        draft_references: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        msg_id = _message_id(owner_id, conversation_id, role)
        created_at_val = created_at or ""
        citations_json = json.dumps(citations or [])
        photo_ids_json = json.dumps(photo_ids or [])
        photo_citations_json = json.dumps(photo_citations or [])
        answer_scope_val = answer_scope or "memory"
        with self.driver.session(database=self.database) as session:
            record = session.run(
                """
                MATCH (c:Conversation {id: $conversation_id, owner_id: $owner_id})
                SET c.message_seq = coalesce(c.message_seq, 0) + 1
                MERGE (m:Message {id: $id})
                ON CREATE SET m += {
                    id: $id,
                    conversation_id: $conversation_id,
                    owner_id: $owner_id,
                    role: $role,
                    content: $content,
                    status: $status,
                    citations: $citations,
                    created_at: $created_at,
                    sequence: c.message_seq,
                    photo_ids: $photo_ids,
                    photo_citations: $photo_citations,
                    answer_scope: $answer_scope,
                    trip_citations: $trip_citations,
                    request_id: $request_id,
                    recall_state: $recall_state,
                    draft_references: $draft_references
                }
                MERGE (c)-[:HAS_MESSAGE]->(m)
                RETURN m.id AS id, m.draft_references AS draft_references
                """,
                id=msg_id,
                conversation_id=conversation_id,
                owner_id=owner_id,
                role=role,
                content=content,
                status=status,
                citations=citations_json,
                created_at=created_at_val,
                photo_ids=photo_ids_json,
                photo_citations=photo_citations_json,
                answer_scope=answer_scope_val,
                trip_citations=json.dumps(trip_citations or []),
                request_id=CURRENT_CHAT_REQUEST.get(),
                recall_state=json.dumps(recall_state) if recall_state is not None else None,
                draft_references=json.dumps(draft_references) if draft_references else None,
            ).single()
            if not record:
                return None
            return {
                "id": msg_id,
                "role": role,
                "content": content,
                "status": status,
                "citations": copy.deepcopy(citations or []),
                "created_at": created_at_val,
                "photo_ids": copy.deepcopy(photo_ids or []),
                "photo_citations": copy.deepcopy(photo_citations or []),
                "answer_scope": answer_scope_val,
                "trip_citations": copy.deepcopy(trip_citations or []),
                "request_id": CURRENT_CHAT_REQUEST.get(),
                "recall_state": copy.deepcopy(recall_state),
                **({"draft_references": json.loads(record["draft_references"])} if record.get("draft_references") else {}),
            }

    def get_messages(
        self, owner_id: str, conversation_id: str
    ) -> list[dict[str, Any]] | None:
        with self.driver.session(database=self.database) as session:
            conv = session.run(
                """
                MATCH (c:Conversation {id: $conversation_id, owner_id: $owner_id})
                RETURN c.id AS id
                """,
                conversation_id=conversation_id,
                owner_id=owner_id,
            ).single()
            if not conv:
                return None

            result = session.run(
                """
                MATCH (c:Conversation {id: $conversation_id, owner_id: $owner_id})-[:HAS_MESSAGE]->(m:Message)
                RETURN m.id AS id, m.role AS role, m.content AS content, m.status AS status,
                       m.citations AS citations, m.created_at AS created_at,
                       m.photo_ids AS photo_ids, m.photo_citations AS photo_citations,
                       m.answer_scope AS answer_scope, m.trip_citations AS trip_citations,
                       m.request_id AS request_id, m.recall_state AS recall_state,
                       m.draft_references AS draft_references
                ORDER BY coalesce(m.sequence, 0) ASC, m.created_at ASC, m.id ASC
                """,
                conversation_id=conversation_id,
                owner_id=owner_id,
            )
            messages = []
            for r in result:
                citations_raw = r["citations"]
                parsed_citations = json.loads(citations_raw) if citations_raw else []
                photo_ids_raw = r.get("photo_ids") if "photo_ids" in r else None
                parsed_photo_ids = json.loads(photo_ids_raw) if photo_ids_raw else []
                photo_citations_raw = r.get("photo_citations") if "photo_citations" in r else None
                parsed_photo_citations = json.loads(photo_citations_raw) if photo_citations_raw else []
                answer_scope = r.get("answer_scope") or "memory"
                messages.append(
                    {
                        "id": r["id"],
                        "role": r["role"],
                        "content": r["content"],
                        "status": r["status"],
                        "citations": parsed_citations,
                        "created_at": r["created_at"],
                        "photo_ids": parsed_photo_ids,
                        "photo_citations": parsed_photo_citations,
                        "answer_scope": answer_scope,
                        "trip_citations": json.loads(r.get("trip_citations") or "[]"),
                        "request_id": r.get("request_id"),
                        "recall_state": json.loads(r["recall_state"]) if r.get("recall_state") else None,
                        **({"draft_references": json.loads(r["draft_references"])} if r.get("draft_references") else {}),
                    }
                )
            return messages

    def reserve_slot(
        self,
        owner_id: str,
        date_str: str,
        max_daily: int | None = None,
        max_user_concurrent: int = 1,
        max_global_concurrent: int = 2,
    ) -> tuple[bool, str | None]:
        with self.lock:
            active_user = self.user_active.get(owner_id, 0)
            if active_user >= max_user_concurrent:
                return False, "已有進行中的對話請求，請稍候。"

            if self.global_active >= max_global_concurrent:
                return False, "全站對話請求繁忙，請稍後再試。"

            key = f"{owner_id}:{date_str}"

            def _increment_tx(tx):
                record = tx.run(
                    """
                    MERGE (u:ConversationUsage {key: $key})
                    ON CREATE SET u.owner_id = $owner_id, u.date = $date,
                                  u.requests = 0, u.input_tokens = 0, u.output_tokens = 0
                    WITH u
                    WHERE $max_daily IS NULL OR u.requests < $max_daily
                    SET u.requests = u.requests + 1
                    RETURN u.requests AS requests
                    """,
                    key=key,
                    owner_id=owner_id,
                    date=date_str,
                    max_daily=max_daily,
                ).single()
                return bool(record)

            with self.driver.session(database=self.database) as session:
                ok = session.execute_write(_increment_tx)
                if not ok:
                    return False, f"今日對話請求次數已達上限 ({max_daily} 次)。"

            self.user_active[owner_id] = active_user + 1
            self.global_active += 1
            return True, None

    def release_slot(self, owner_id: str) -> None:
        with self.lock:
            if self.user_active.get(owner_id, 0) > 0:
                self.user_active[owner_id] -= 1
            if self.global_active > 0:
                self.global_active -= 1

    def record_tokens(
        self, owner_id: str, date_str: str, input_tokens: int, output_tokens: int
    ) -> None:
        key = f"{owner_id}:{date_str}"

        def _record_tx(tx):
            tx.run(
                """
                MERGE (u:ConversationUsage {key: $key})
                ON CREATE SET u.owner_id = $owner_id, u.date = $date,
                              u.requests = 0, u.input_tokens = $in_tok, u.output_tokens = $out_tok
                ON MATCH SET u.input_tokens = coalesce(u.input_tokens, 0) + $in_tok,
                             u.output_tokens = coalesce(u.output_tokens, 0) + $out_tok
                """,
                key=key,
                owner_id=owner_id,
                date=date_str,
                in_tok=input_tokens,
                out_tok=output_tokens,
            ).consume()

        with self.driver.session(database=self.database) as session:
            session.execute_write(_record_tx)

    def get_usage(self, owner_id: str, date_str: str) -> dict[str, int]:
        key = f"{owner_id}:{date_str}"
        with self.driver.session(database=self.database) as session:
            record = session.run(
                """
                MATCH (u:ConversationUsage {key: $key})
                RETURN u.requests AS requests, u.input_tokens AS input_tokens, u.output_tokens AS output_tokens
                """,
                key=key,
            ).single()
            if not record:
                return {"requests": 0, "input_tokens": 0, "output_tokens": 0}
            return {
                "requests": record["requests"] or 0,
                "input_tokens": record["input_tokens"] or 0,
                "output_tokens": record["output_tokens"] or 0,
            }
