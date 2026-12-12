"""Persistence for private, trip-independent drafts and their one-time conversion."""

from copy import deepcopy
import json

from backend.travel.store import TravelConflictError, TravelNotFoundError, validate_attachment


class MemoryDraftStore:
    def __init__(self, repository):
        self.repository = repository
        self.driver = getattr(repository, "driver", None)
        self.database = getattr(repository, "database", "neo4j")
        if self.driver is None:
            self.lock = repository.lock
            with self.lock:
                if not hasattr(repository, "_memory_drafts"):
                    repository._memory_drafts = {}
                self.records = repository._memory_drafts

    def initialize(self):
        if self.driver is not None:
            with self.driver.session(database=self.database) as session:
                session.run("CREATE CONSTRAINT memory_draft_id IF NOT EXISTS FOR (d:MemoryDraft) REQUIRE d.id IS UNIQUE").consume()
                session.run("CREATE INDEX memory_draft_owner_status IF NOT EXISTS FOR (d:MemoryDraft) ON (d.owner_id, d.status)").consume()
                session.run("CREATE INDEX memory_draft_job IF NOT EXISTS FOR (d:MemoryDraft) ON (d.job_state)").consume()

    @staticmethod
    def _row_json(record):
        return json.dumps(record, ensure_ascii=False)

    @staticmethod
    def _decode(row):
        if not row:
            return None
        record = json.loads(row["record"])
        if row.get("linked") is False:
            record.update(linked_trip_id=None, linked_trip_draft_id=None)
        return record

    def _effective_link(self, record):
        linked_id = record.get("linked_trip_draft_id")
        if linked_id:
            trip_id, owner = record["linked_trip_id"], record["owner_id"]
            linked = getattr(self.repository, "_footprint_drafts", {}).get(linked_id)
            if (not linked or linked["owner_id"] != owner or linked["trip_id"] != trip_id
                    or not self.repository.get_trip(owner, trip_id)):
                return dict(record, linked_trip_id=None, linked_trip_draft_id=None)
        return record

    def create(self, record):
        if self.driver is None:
            with self.lock:
                existing = self.records.setdefault(record["id"], deepcopy(record))
                self._check_fingerprint(existing, record)
                return deepcopy(existing)
        with self.driver.session(database=self.database) as session, session.begin_transaction() as tx:
            row = tx.run("""
                MERGE (d:MemoryDraft {id:$id})
                ON CREATE SET d.owner_id=$owner,d.status=$status,d.job_state=$job_state,
                    d.updated_at=$updated_at,d.record_json=$record
                RETURN d.record_json AS record
                """, id=record["id"], owner=record["owner_id"], status=record["status"],
                job_state=record["job_state"], updated_at=record["updated_at"], record=self._row_json(record)).single()
            existing = self._decode(row)
            self._check_fingerprint(existing, record)
            tx.commit()
            return existing

    @staticmethod
    def _check_fingerprint(existing, requested):
        if existing["owner_id"] != requested["owner_id"] or existing["fingerprint"] != requested["fingerprint"]:
            raise TravelConflictError("這個請求識別碼已用於其他草稿內容。")

    def get(self, owner, draft_id):
        if self.driver is None:
            with self.lock:
                row = self.records.get(draft_id)
                return deepcopy(self._effective_link(row)) if row and row["owner_id"] == owner else None
        with self.driver.session(database=self.database) as session:
            return self._decode(session.run("""
                MATCH (d:MemoryDraft {id:$id, owner_id:$owner})
                RETURN d.record_json AS record, EXISTS {
                    MATCH (:Trip {id:d.linked_trip_id, owner_id:$owner})-[:HAS_FOOTPRINT_DRAFT]->
                          (:FootprintDraft {id:d.linked_trip_draft_id, owner_id:$owner})
                } AS linked
                """, id=draft_id, owner=owner).single())

    def list(self, owner, limit=200, offset=0):
        if self.driver is None:
            with self.lock:
                records = (self._effective_link(record) for record in self.records.values()
                           if record["owner_id"] == owner and record["status"] != "committed")
                records = sorted((r for r in records if not r.get("linked_trip_draft_id")),
                                 key=lambda r: (r["updated_at"], r["id"]), reverse=True)
                return deepcopy(records[offset:offset + limit])
        with self.driver.session(database=self.database) as session:
            return [self._decode(row) for row in session.run("""
                MATCH (d:MemoryDraft {owner_id:$owner}) WHERE d.status <> 'committed' AND NOT EXISTS {
                    MATCH (:Trip {id:d.linked_trip_id, owner_id:$owner})-[:HAS_FOOTPRINT_DRAFT]->
                          (:FootprintDraft {id:d.linked_trip_draft_id, owner_id:$owner})
                }
                RETURN d.record_json AS record, false AS linked
                ORDER BY d.updated_at DESC,d.id DESC SKIP $offset LIMIT $limit
                """, owner=owner, offset=offset, limit=limit)]

    def jobs(self, state, limit=100):
        if self.driver is None:
            with self.lock:
                records = sorted((r for r in self.records.values() if r["job_state"] == state), key=lambda r: r["updated_at"])
                return deepcopy(records[:limit])
        with self.driver.session(database=self.database) as session:
            return [self._decode(row) for row in session.run("""
                MATCH (d:MemoryDraft {job_state:$state}) RETURN d.record_json AS record ORDER BY d.updated_at LIMIT $limit
                """, state=state, limit=limit)]

    def _locked(self, tx, owner, draft_id):
        result = tx.run("""
            MATCH (d:MemoryDraft {id:$id, owner_id:$owner})
            SET d.__lock=coalesce(d.__lock,0)+1
            RETURN d.record_json AS record, EXISTS {
                MATCH (:Trip {id:d.linked_trip_id, owner_id:$owner})-[:HAS_FOOTPRINT_DRAFT]->
                      (:FootprintDraft {id:d.linked_trip_draft_id, owner_id:$owner})
            } AS linked
            """, id=draft_id, owner=owner).single()
        if not result:
            raise TravelNotFoundError("找不到記憶草稿。")
        return self._decode(result)

    def _write(self, tx, record):
        tx.run("""
            MATCH (d:MemoryDraft {id:$id, owner_id:$owner})
            SET d.status=$status,d.job_state=$job_state,d.updated_at=$updated_at,d.record_json=$record,
                d.linked_trip_draft_id=$linked_trip_draft_id,d.linked_trip_id=$linked_trip_id
            """, id=record["id"], owner=record["owner_id"], status=record["status"], job_state=record["job_state"],
            updated_at=record["updated_at"], record=self._row_json(record),
            linked_trip_draft_id=record.get("linked_trip_draft_id"), linked_trip_id=record.get("linked_trip_id")).consume()

    def update(self, owner, draft_id, change):
        if self.driver is None:
            with self.lock:
                record = self.get(owner, draft_id)
                if record is None:
                    raise TravelNotFoundError("找不到記憶草稿。")
                if change(record):
                    self.records[draft_id] = record
                return deepcopy(record)
        with self.driver.session(database=self.database) as session, session.begin_transaction() as tx:
            record = self._locked(tx, owner, draft_id)
            if change(record):
                self._write(tx, record)
                tx.commit()
            return record

    def delete(self, owner, draft_id, validate):
        if self.driver is None:
            with self.lock:
                record = self.get(owner, draft_id)
                if record is None:
                    raise TravelNotFoundError("找不到記憶草稿。")
                validate(record)
                del self.records[draft_id]
                return record
        with self.driver.session(database=self.database) as session, session.begin_transaction() as tx:
            record = self._locked(tx, owner, draft_id)
            validate(record)
            tx.run("MATCH (d:MemoryDraft {id:$id, owner_id:$owner}) DETACH DELETE d", id=draft_id, owner=owner).consume()
            tx.commit()
            return record

    def commit(self, owner, draft_id, prepare, destination, finish):
        trip_id, trip_version, before_event_id = destination
        if self.driver is None:
            with self.lock:
                record = self.get(owner, draft_id)
                if record is None:
                    raise TravelNotFoundError("找不到記憶草稿。")
                data = prepare(record)
                if data is None:
                    return record
                repo = self.repository
                if trip_id:
                    trip = repo.get_trip(owner, trip_id)
                    self._validate_trip(trip, trip_version, data)
                    result = repo.create_event(owner, trip_id, data, before_event_id=before_event_id)
                else:
                    result = repo.create_standalone_event(owner, data)
                repo.events[result["id"]]["memory_source"] = self._source(record)
                finish(record, result)
                self.records[draft_id] = record
                return deepcopy(record)
        with self.driver.session(database=self.database) as session, session.begin_transaction() as tx:
            record = self._locked(tx, owner, draft_id)
            data = prepare(record)
            if data is None:
                return record
            repo = self.repository
            trip = repo._locked_trip(tx, owner, trip_id) if trip_id else None
            if trip_id:
                self._validate_trip(trip, trip_version, data)
            result = repo._write_event(tx, owner, trip_id, trip, data, before_event_id=before_event_id)
            finish(record, result)
            self._write(tx, record)
            tx.run("""
                MATCH (d:MemoryDraft {id:$id, owner_id:$owner}), (e:Event {id:$event, owner_id:$owner})
                SET e.memory_source_json=$source
                CREATE (d)-[:RESULTED_IN]->(e)
                """, id=draft_id, owner=owner, event=result["id"],
                source=json.dumps(self._source(record), ensure_ascii=False)).consume()
            tx.commit()
            return record

    @staticmethod
    def _source(record):
        return {"draft_id": record["id"], "source": record["source"],
                "original_text": record["original_text"], "corrected_text": record["text"]}

    def event_source(self, owner, event_id):
        if self.driver is None:
            with self.lock:
                event = self.repository.events.get(event_id)
                if not event or event["owner_id"] != owner:
                    raise TravelNotFoundError("找不到指定的足跡。")
                return deepcopy(event.get("memory_source"))
        with self.driver.session(database=self.database) as session:
            row = session.run("""
                MATCH (:User {id:$owner})-[:OWNS_EVENT]->(e:Event {id:$id, owner_id:$owner})
                RETURN e.memory_source_json AS source
                """, owner=owner, id=event_id).single()
            if not row:
                raise TravelNotFoundError("找不到指定的足跡。")
            return json.loads(row["source"]) if row["source"] is not None else None

    def link_trip(self, owner, draft_id, trip_id, trip_draft_id, change):
        if self.driver is None:
            with self.lock:
                trip_record = getattr(self.repository, "_footprint_drafts", {}).get(trip_draft_id)
                if (not self.repository.get_trip(owner, trip_id) or not trip_record or
                        trip_record["owner_id"] != owner or trip_record["trip_id"] != trip_id):
                    raise TravelNotFoundError("找不到手記草稿。")
                return self.update(owner, draft_id, lambda record: change(record, trip_record))
        with self.driver.session(database=self.database) as session, session.begin_transaction() as tx:
            record = self._locked(tx, owner, draft_id)
            self.repository._locked_trip(tx, owner, trip_id)
            trip_record = self._decode(tx.run("""
                MATCH (:Trip {id:$trip, owner_id:$owner})-[:HAS_FOOTPRINT_DRAFT]->
                      (f:FootprintDraft {id:$footprint, owner_id:$owner}) RETURN f.record_json AS record
                """, trip=trip_id, owner=owner, footprint=trip_draft_id).single())
            if trip_record is None:
                raise TravelNotFoundError("找不到手記草稿。")
            if change(record, trip_record):
                self._write(tx, record)
                tx.commit()
            return record

    @staticmethod
    def _validate_trip(trip, trip_version, data):
        if not trip:
            raise TravelNotFoundError("找不到指定的手記。")
        if trip["version"] != trip_version:
            raise TravelConflictError("手記已更新，請重新選擇。")
        validate_attachment(data, trip, [], None)
