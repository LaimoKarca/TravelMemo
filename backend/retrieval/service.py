"""SearchService orchestrating BM25, Vector Search, RRF Fusion, and Graph Reranking."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from backend.retrieval.directional_retrieval import (
    RecallIntent,
    RetrievalOptions,
    classify_recall_intent,
    explicit_date,
    mentions_anchor_name,
    normalize_hint,
)
from backend.retrieval.embedding import EmbeddingModel, event_to_passage_text
from backend.retrieval.store import (
    MemorySearchStore,
    Neo4jSearchStore,
    passes_filters,
)
from backend.travel.store import format_event

logger = logging.getLogger(__name__)

# Direction parsing regexes for Chinese and English
_CHINESE_DIRECTIONAL_RE = re.compile(
    r"(?:在|去完|參觀完|抵達|離開)?\s*(?P<anchor>[^\s,，。?]+?)\s*"
    r"(?P<dir>之後|後來|接著|緊接著|然後|下一站|下一個|之前|先前|前面|上一站|上一個)"
    r"(?:\s*(?:去|吃|玩|看|住|買|的)?\s*(?P<target>[^\s,，。?]+))?"
)

_CHINESE_SEPARATED_DIRECTION_RE = re.compile(
    r"(?P<anchor>[^。！？!?]{2,240}?)\s*[,，。…]+\s*(?:那|我|所以我)?\s*"
    r"(?P<dir>下一站|上一站|下一個|上一個|前一站|前一個|緊接著|接著)"
    r"\s*(?P<target>[^,，。!?！？]*)"
)
_CHINESE_OPEN_TARGET_RE = re.compile(
    r"^(?:(?:我|的|是|去|在|到|哪|裡|裏|兒|邊|何處|什麼|地方|地點|啊|呀|呢|嗎)\s*)*$"
)

_ENGLISH_WHICH_RE = re.compile(
    r"^(?:Which|What)\s+(?P<target>.+?)\s+did\s+I\s+(?:visit|go\s+to)\s+"
    r"(?P<dir>immediately\s+after|immediately\s+before|after|before)\s+"
    r"(?P<anchor>[^?]+)\??$",
    re.IGNORECASE,
)

_ENGLISH_WHAT_WHERE_RE = re.compile(
    r"^(?:What|Where)(?:\s+place|\s+spot)?\s+(?:did\s+I\s+(?:visit|go)(?:\s+to)?\s+)?"
    r"(?P<dir>immediately\s+after|immediately\s+before|after|before)\s+"
    r"(?P<anchor>[^?]+)\??$",
    re.IGNORECASE,
)

_ENGLISH_STOP_RE = re.compile(
    r"^(?:what\s+(?:is|was)\s+the\s+)?(?P<dir>next\s+stop|previous\s+stop|next\s+place|previous\s+place)\s+"
    r"(?:after|before|from)?\s*(?P<anchor>[^?]+)\??$",
    re.IGNORECASE,
)

_ENGLISH_AFTER_BEFORE_PREFIX_RE = re.compile(
    r"^(?P<dir>immediately\s+after|immediately\s+before|after|before)\s+"
    r"(?P<anchor>[^,，?]+)(?:,\s*(?:which|what)?\s*(?P<target>[^?]+))?\??$",
    re.IGNORECASE,
)

_FORWARD_KEYWORDS = {
    "之後",
    "後來",
    "接著",
    "緊接著",
    "然後",
    "下一站",
    "下一個",
    "after",
    "immediately after",
    "next",
    "next stop",
    "next place",
}
_AMBIGUOUS_KEYWORDS = {"之後", "後來", "after", "before"}


def parse_directional_query(query: str) -> dict[str, Any] | None:
    q = query.strip()
    anchor = None
    dir_word = None
    target = ""

    # 1. Try English WHICH pattern
    m = _ENGLISH_WHICH_RE.match(q)
    if m:
        anchor = m.group("anchor").strip().rstrip("?")
        dir_word = m.group("dir").strip().lower()
        target = m.group("target").strip()
        if target.lower() in ("place", "spot", "attraction", "site"):
            target = ""
    elif (m := _ENGLISH_WHAT_WHERE_RE.match(q)) is not None or (
        m := _ENGLISH_STOP_RE.match(q)
    ) is not None:
        anchor = m.group("anchor").strip().rstrip("?")
        dir_word = m.group("dir").strip().lower()
        target = ""
    elif (m := _ENGLISH_AFTER_BEFORE_PREFIX_RE.match(q)) is not None:
        anchor = m.group("anchor").strip().rstrip("?")
        dir_word = m.group("dir").strip().lower()
        raw_target = (m.group("target") or "").strip().rstrip("?")
        # Clean target: "which Cafe did I visit" -> "Cafe"
        raw_target = re.sub(
            r"^(?:which|what)\s+(?:place\s+|spot\s+)?", "", raw_target, flags=re.IGNORECASE
        )
        target = re.sub(
            r"\s+did\s+I\s+(?:visit|go).*$", "", raw_target, flags=re.IGNORECASE
        ).strip()
        if target.lower() in ("place", "spot", "attraction", "site"):
            target = ""
    elif (m := _CHINESE_SEPARATED_DIRECTION_RE.search(q)) is not None:
        anchor = m.group("anchor").strip()
        dir_word = m.group("dir").strip()
        target = m.group("target").strip()
        if _CHINESE_OPEN_TARGET_RE.fullmatch(target):
            target = ""
    elif (m := _CHINESE_DIRECTIONAL_RE.search(q)) is not None:
        anchor = m.group("anchor").strip().rstrip("?")
        dir_word = m.group("dir").strip()
        target = (m.group("target") or "").strip().rstrip("?")
        if target in ("行程", "地點", "地方", "景點"):
            target = ""

    if not anchor or not dir_word:
        return None

    direction = "next" if dir_word in _FORWARD_KEYWORDS else "prev"
    is_ambiguous = dir_word in _AMBIGUOUS_KEYWORDS

    return {
        "anchor_query": anchor,
        "direction": direction,
        "direction_word": dir_word,
        "target_query": target,
        "is_ambiguous_after": is_ambiguous,
    }


def compute_rrf(
    bm25_items: list[tuple[dict[str, Any], float]],
    vector_items: list[tuple[dict[str, Any], float]],
    k: int = 60,
) -> list[tuple[dict[str, Any], float, list[str]]]:
    """Combines BM25 and Vector search results using Reciprocal Rank Fusion (k=60).

    Tie-breaking is strictly stable by event ID ascending.
    """
    scores: dict[str, float] = {}
    events: dict[str, dict[str, Any]] = {}
    reasons_map: dict[str, list[str]] = {}

    for rank, (ev, _raw_score) in enumerate(bm25_items, start=1):
        ev_id = ev["id"]
        events[ev_id] = ev
        scores[ev_id] = scores.get(ev_id, 0.0) + (1.0 / (k + rank))
        reasons_map.setdefault(ev_id, []).append(f"BM25 關鍵字匹配 (名次 {rank})")

    for rank, (ev, _raw_score) in enumerate(vector_items, start=1):
        ev_id = ev["id"]
        events[ev_id] = ev
        scores[ev_id] = scores.get(ev_id, 0.0) + (1.0 / (k + rank))
        reasons_map.setdefault(ev_id, []).append(f"語意相似向量匹配 (名次 {rank})")

    ranked = [(events[ev_id], scores[ev_id], reasons_map[ev_id]) for ev_id in scores]
    # Sort descending by score, tie-break by event ID ascending
    ranked.sort(key=lambda item: (-item[1], item[0]["id"]))
    return ranked


class SearchService:
    """Core search service coordinating BM25, E5 embeddings, and 1-hop relationship reranking."""

    def __init__(
        self, settings: Any, travel_repository: Any, embedder: Any = None, *,
        retrieval_options: RetrievalOptions | None = None,
    ):
        self.settings = settings
        self.repository = travel_repository
        self.embedder = embedder or EmbeddingModel(settings)
        self.model = self.embedder  # CLI and evaluator compatibility attribute
        self.top_k = getattr(settings, "retrieval_top_k", 50)
        self.rrf_k = getattr(settings, "rrf_k", 60)
        self.relation_weight = getattr(settings, "relation_weight", 0.5)
        self.retrieval_options = retrieval_options

        # Select appropriate search store
        if hasattr(travel_repository, "driver") and hasattr(travel_repository, "database"):
            self.store = Neo4jSearchStore(
                travel_repository.driver,
                database=travel_repository.database,
                embedder=self.embedder,
            )
        else:
            self.store = MemorySearchStore(travel_repository, embedder=self.embedder)

        self._running = False

    def initialize(self):
        self.store.initialize()

    def process_pending(self, batch_size: int = 8) -> int:
        """Synchronously processes pending events and indexes them.

        Returns the number of events attempted.
        """
        retry_seconds = float(getattr(self.settings, "embedding_retry_seconds", 60.0))
        pending = self.store.get_pending_events(limit=batch_size, retry_seconds=retry_seconds)
        if not pending:
            return 0

        texts = [event_to_passage_text(ev) for ev in pending]
        try:
            if hasattr(self.embedder, "encode_passages_with_metadata"):
                embeddings, metadata_list = self.embedder.encode_passages_with_metadata(texts)
            else:
                embeddings = self.embedder.encode_passages(texts)
                metadata_list = [{"token_count": len(t), "truncated": False} for t in texts]

            updates = []
            for ev, emb, meta in zip(pending, embeddings, metadata_list):
                updates.append(
                    {
                        "id": ev["id"],
                        "owner_id": ev["owner_id"],
                        "version": ev["version"],
                        "embedding": emb,
                        "revision": getattr(self.embedder, "revision", "default"),
                        "token_count": meta.get("token_count", 0),
                        "truncated": meta.get("truncated", False),
                    }
                )
            self.store.update_embeddings(updates)
            logger.info("Indexed %d pending events into vector store.", len(updates))
            return len(pending)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed processing pending embeddings: %s", type(exc).__name__)
            failed = [
                {
                    "id": ev["id"],
                    "owner_id": ev["owner_id"],
                    "version": ev["version"],
                    "error": type(exc).__name__,
                }
                for ev in pending
            ]
            self.store.mark_embeddings_failed(failed)
            return len(pending)

    def index_status(self, owner_id: str | None = None) -> dict[str, int]:
        """Returns counts of pending, ready, and failed indexed events."""
        return self.store.index_status(owner_id)

    def rebuild(self, owner_id: str | None = None) -> None:
        """Resets all events to pending state and clears stale embeddings."""
        self.store.rebuild(owner_id)

    async def run_worker(self):
        """Background asynchronous worker ensuring pending and updated events get embedded."""
        self._running = True
        logger.info("SearchService background worker started.")
        poll_interval = getattr(self.settings, "embedding_poll_seconds", 3.0)
        try:
            while self._running:
                try:
                    count = await asyncio.to_thread(self.process_pending)
                    if count == 0:
                        await asyncio.sleep(poll_interval)
                    else:
                        await asyncio.sleep(0.05)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Error in embedding worker loop: %s", type(exc).__name__)
                    await asyncio.sleep(poll_interval)
        except asyncio.CancelledError:
            self._running = False
            logger.info("SearchService background worker cancelled.")
            raise

    def search(
        self,
        owner_id: str,
        query: str,
        filters: dict[str, Any] | None = None,
        limit: int = 10,
        method: str = "next",
        anchor_id: str | None = None,
        *,
        trace: dict[str, Any] | None = None,
        anchor_probe_depth: int = 0,
    ) -> dict[str, Any]:
        """Searches events for owner_id.

        Supported methods:
        - "bm25": BM25 retrieval only (MUST NOT invoke embedder).
        - "e5": Dense vector retrieval only.
        - "rrf": BM25 + Vector fused via Reciprocal Rank Fusion without graph reranking.
        - "next": Full hybrid retrieval with 1-hop relation reranking and clarification.
        """
        filters = filters or {}
        limit = max(1, min(limit, 50))
        method = method.lower()

        # 1. BM25 baseline: Must not invoke embedder
        if method == "bm25":
            bm25_items = self.store.query_bm25(owner_id, query, filters=filters, limit=limit)
            final_items = [
                {
                    "event": format_event(ev),
                    "score": round(float(sc), 4),
                    "reasons": [f"BM25 關鍵字匹配 (分數 {round(float(sc), 4)})"],
                    "relation": None,
                }
                for ev, sc in bm25_items
            ]
            return {
                "items": final_items,
                "clarification": None,
                "vector_status": "disabled",
            }

        # 2. Dense vector baseline (e5 only)
        if method == "e5":
            query_vector = self.embedder.encode_query(query)
            vector_items = self.store.query_vector(
                owner_id, query_vector, filters=filters, limit=limit
            )
            final_items = [
                {
                    "event": format_event(ev),
                    "score": round(float(sc), 4),
                    "reasons": [f"語意相似向量匹配 (分數 {round(float(sc), 4)})"],
                    "relation": None,
                }
                for ev, sc in vector_items
            ]
            return {
                "items": final_items,
                "clarification": None,
                "vector_status": "ready",
            }

        # 3. Hybrid RRF baseline (bm25 + e5 fused via RRF, no graph)
        if method == "rrf":
            bm25_items = self.store.query_bm25(owner_id, query, filters=filters, limit=self.top_k)
            vector_items: list[tuple[dict[str, Any], float]] = []
            vector_status = "degraded"
            try:
                query_vector = self.embedder.encode_query(query)
                vector_items = self.store.query_vector(
                    owner_id, query_vector, filters=filters, limit=self.top_k
                )
                vector_status = "ready"
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Vector search unavailable in RRF mode (%s); falling back to BM25.", exc
                )
                vector_status = "degraded"

            hybrid_ranked = compute_rrf(bm25_items, vector_items, k=self.rrf_k)
            final_items = [
                {
                    "event": format_event(ev),
                    "score": round(float(sc), 4),
                    "reasons": rsn,
                    "relation": None,
                }
                for ev, sc, rsn in hybrid_ranked[:limit]
            ]
            return {
                "items": final_items,
                "clarification": None,
                "vector_status": vector_status,
            }

        # 4. Default "next" method: BM25 + Vector + Graph Reranking
        bm25_items = self.store.query_bm25(owner_id, query, filters=filters, limit=self.top_k)
        vector_items = []
        vector_status = "degraded"

        try:
            query_vector = self.embedder.encode_query(query)
            vector_items = self.store.query_vector(
                owner_id, query_vector, filters=filters, limit=self.top_k
            )
            vector_status = "ready"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Vector search unavailable (%s); falling back to BM25.", exc)
            vector_status = "degraded"

        # RRF Fusion
        hybrid_ranked = compute_rrf(bm25_items, vector_items, k=self.rrf_k)

        options = self.retrieval_options
        if options is not None and options.intent_gate:
            intent = classify_recall_intent(query, has_anchor=bool(anchor_id))
            return self._search_directional(
                owner_id, query, intent, hybrid_ranked, filters, limit, anchor_id, vector_status,
                options, trace, anchor_probe_depth,
            )

        # Preserve the benchmark baseline, including its historic follow-up parser.
        dir_info = parse_directional_query(query)
        if not dir_info and anchor_id:
            q_lower = query.casefold().strip()
            next_word = re.search(r"下一站|下一個|緊接著|接著|然後|\b(?:next|after)\b", q_lower)
            previous_word = re.search(r"上一站|上一個|之前|先前|\b(?:prev(?:ious)?|before)\b", q_lower)
            if next_word:
                dir_info = {
                    "anchor_query": "",
                    "direction": "next",
                    "direction_word": next_word[0],
                    "is_ambiguous_after": False,
                    "target_query": "",
                }
            elif previous_word:
                dir_info = {
                    "anchor_query": "",
                    "direction": "prev",
                    "direction_word": previous_word[0],
                    "is_ambiguous_after": False,
                    "target_query": "",
                }

        if options is not None:
            if dir_info:
                broad = dir_info["is_ambiguous_after"]
                word = dir_info["direction_word"]
                intent = RecallIntent(
                    "broad_relation" if broad else "explicit_relation", dir_info["direction"],
                    dir_info["anchor_query"], dir_info["target_query"],
                    "en" if word.isascii() else "zh",
                )
            else:
                intent = RecallIntent("semantic")
            return self._search_directional(
                owner_id, query, intent, hybrid_ranked, filters, limit, anchor_id, vector_status,
                options, trace, anchor_probe_depth,
            )

        if trace is not None:
            trace.clear()
            trace.update(
                intent=(
                    "semantic" if not dir_info else
                    "broad_relation" if dir_info["is_ambiguous_after"] else "explicit_relation"
                ),
                direction=dir_info["direction"] if dir_info else None,
                anchor_ids=[], diagnostic_anchor_ids=[], adjacency=[],
                outcome="semantic" if not dir_info else "no_edge",
            )
        clarification: str | None = None
        final_items: list[dict[str, Any]] = []

        if dir_info:
            anchor_query = dir_info["anchor_query"]
            direction = dir_info["direction"]
            target_query = dir_info["target_query"]
            is_eng_query = any(
                w in dir_info.get("direction_word", "") for w in ("after", "before", "next", "prev")
            )
            independent_visit = {
                "items": [],
                "clarification": (
                    "Independent visits do not have previous or next stops."
                    if is_eng_query
                    else "日常足跡各自獨立，沒有上一站或下一站。"
                ),
                "vector_status": vector_status,
            }
            if filters.get("record_scope") == "standalone":
                if trace is not None:
                    trace["outcome"] = "standalone"
                return independent_visit
            if dir_info["is_ambiguous_after"]:
                if trace is not None:
                    trace["outcome"] = "scope_ambiguous"
                clarification = (
                    "Do you mean the immediately adjacent stop, or later events after this place?"
                    if is_eng_query
                    else "您是指該地點緊接著的下一個行程，還是之後的其他行程？"
                )
                return {
                    "items": [
                        {
                            "event": format_event(ev),
                            "score": round(score, 8),
                            "reasons": reasons,
                            "relation": None,
                        }
                        for ev, score, reasons in hybrid_ranked[:limit]
                    ],
                    "clarification": clarification,
                    "vector_status": vector_status,
                }

            # Match target category from actual owned category labels
            owned_categories = self.store.get_owned_categories(owner_id)
            target_category: str | None = None
            if target_query:
                t_lower = target_query.casefold().strip()
                for cat in sorted(owned_categories, key=len, reverse=True):
                    c_lower = cat.casefold().strip()
                    if c_lower and (c_lower in t_lower or t_lower in c_lower):
                        target_category = cat
                        break

            # If a specific target query/category was specified, also run hybrid retrieval on it
            if target_query:
                target_bm25 = self.store.query_bm25(
                    owner_id, target_query, filters=filters, limit=self.top_k
                )
                target_vec: list[tuple[dict[str, Any], float]] = []
                if vector_status == "ready":
                    try:
                        t_vec = self.embedder.encode_query(target_query)
                        target_vec = self.store.query_vector(
                            owner_id, t_vec, filters=filters, limit=self.top_k
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Target vector query fallback: %s", exc)
                target_fused = compute_rrf(target_bm25, target_vec, k=self.rrf_k)
                target_dict = {ev["id"]: (ev, sc, rsn) for ev, sc, rsn in target_fused}
                for ev, sc, rsn in hybrid_ranked:
                    if ev["id"] not in target_dict:
                        target_dict[ev["id"]] = (ev, sc * 0.5, rsn)
                hybrid_ranked = sorted(target_dict.values(), key=lambda x: (-x[1], x[0]["id"]))

            # Retrieve anchor events:
            # If explicit internal anchor_id provided, resolve that exact owned event without re-searching same-name places
            anchors: list[dict[str, Any]] = []
            if anchor_id:
                ev = self.get_event(owner_id, anchor_id)
                if ev:
                    if not ev.get("trip_id"):
                        return independent_visit
                    selected_trip = filters.get("trip_id") if filters else None
                    if not selected_trip or ev.get("trip_id") == selected_trip:
                        anchors = [ev]

            # When anchor_id is absent, execute standard query-only anchor search
            if not anchors and not anchor_id:
                # Location, category and date filters constrain the target, not the anchor.
                anchor_filters = {key: filters[key] for key in ("trip_id", "record_scope") if filters.get(key)}
                anchor_bm25 = self.store.query_bm25(
                    owner_id, anchor_query, filters=anchor_filters, limit=5
                )
                anchor_vector: list[tuple[dict[str, Any], float]] = []
                if vector_status == "ready":
                    try:
                        anchor_vec = self.embedder.encode_query(anchor_query)
                        anchor_vector = self.store.query_vector(
                            owner_id, anchor_vec, filters=anchor_filters, limit=5
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Anchor vector query fallback: %s", exc)
                anchors_fused = compute_rrf(anchor_bm25, anchor_vector, k=self.rrf_k)[:5]
                anchors = [item[0] for item in anchors_fused]
                exact_anchors = [
                    ev for ev in anchors
                    if str(ev.get("place_name", "")).casefold() == anchor_query.casefold()
                ]
                if exact_anchors and all(not ev.get("trip_id") for ev in exact_anchors):
                    if trace is not None:
                        trace["outcome"] = "standalone"
                    return independent_visit
                if trace is not None and anchor_probe_depth > 5:
                    ranked_probe = self._query_hybrid_candidates(
                        owner_id, anchor_query, anchor_filters, vector_status, min(anchor_probe_depth, 20),
                    )[0]
                    trace["diagnostic_anchor_ids"] = [ev["id"] for ev, _, _ in ranked_probe]

            if trace is not None:
                trace["anchor_ids"] = [ev["id"] for ev in anchors if ev.get("trip_id")]
                if not trace["diagnostic_anchor_ids"]:
                    trace["diagnostic_anchor_ids"] = trace["anchor_ids"]

            # Find 1-hop adjacent candidates from anchors (enforcing target_category if recognized)
            relation_candidates: dict[str, dict[str, Any]] = {}
            for rank_idx, anchor_ev in enumerate(anchors, start=1):
                if not anchor_ev.get("trip_id"):
                    continue
                adj_list = self.store.get_adjacent_events(
                    owner_id, anchor_ev["id"], direction=direction
                )
                for cand in adj_list:
                    category_mismatch = (
                        target_category
                        and cand.get("category", "").casefold() != target_category.casefold()
                    )
                    if trace is not None:
                        trace["adjacency"].append({
                            "anchor_id": anchor_ev["id"], "target_id": cand["id"],
                            "direction": direction,
                            "eligible": not category_mismatch and passes_filters(cand, filters),
                        })
                    if category_mismatch:
                        continue
                    cand_id = cand["id"]
                    if cand_id not in relation_candidates:
                        relation_candidates[cand_id] = {
                            "event": cand,
                            "anchor": anchor_ev,
                            "r_score": 1.0 / rank_idx,
                            "direction": direction,
                        }

            # If relation candidates found, apply (1-w) H + w R reranking
            if relation_candidates:
                if trace is not None and any(path["eligible"] for path in trace["adjacency"]):
                    trace["outcome"] = "ranked"
                w = self.relation_weight
                h_weight = 1.0 - w

                h_scores = {ev["id"]: score for ev, score, _ in hybrid_ranked}
                max_h = max(h_scores.values()) if h_scores else 1.0
                min_h = min(h_scores.values()) if h_scores else 0.0

                max_r = max(c["r_score"] for c in relation_candidates.values())
                min_r = min(c["r_score"] for c in relation_candidates.values())

                scored_pool: dict[str, dict[str, Any]] = {}

                for ev, score, reasons in hybrid_ranked:
                    ev_id = ev["id"]
                    h_norm = (score - min_h) / (max_h - min_h) if max_h > min_h else 1.0
                    scored_pool[ev_id] = {
                        "event": ev,
                        "h_norm": h_norm,
                        "r_norm": 0.0,
                        "reasons": list(reasons),
                        "relation": None,
                    }

                for cand_id, rel_data in relation_candidates.items():
                    cand_ev = rel_data["event"]
                    anchor_ev = rel_data["anchor"]
                    r_norm = (
                        (rel_data["r_score"] - min_r) / (max_r - min_r) if max_r > min_r else 1.0
                    )

                    if cand_id in scored_pool:
                        scored_pool[cand_id]["r_norm"] = r_norm
                    else:
                        scored_pool[cand_id] = {
                            "event": cand_ev,
                            "h_norm": 0.0,
                            "r_norm": r_norm,
                            "reasons": [],
                            "relation": None,
                        }

                    scored_pool[cand_id]["relation"] = {
                        "anchor_id": anchor_ev["id"],
                        "direction": rel_data["direction"],
                        "anchor_date": anchor_ev.get("date", ""),
                        "target_date": cand_ev.get("date", ""),
                    }
                    if is_eng_query:
                        dir_text = "after" if rel_data["direction"] == "next" else "before"
                        reason_text = (
                            f"Relation candidate: 1-hop stop {dir_text} "
                            f"[{anchor_ev.get('place_name', '')}] ({anchor_ev.get('date', '')})"
                        )
                    else:
                        dir_text = "之後" if rel_data["direction"] == "next" else "之前"
                        reason_text = (
                            f"關係候選：在 [{anchor_ev.get('place_name', '')}] "
                            f"({anchor_ev.get('date', '')}) {dir_text}的一跳行程"
                        )
                    scored_pool[cand_id]["reasons"].append(reason_text)

                reranked_list = []
                for item_info in scored_pool.values():
                    ev = item_info["event"]
                    if not passes_filters(ev, filters):
                        continue
                    if item_info["relation"] is not None:
                        combined_score = h_weight * item_info["h_norm"] + w * item_info["r_norm"]
                    else:
                        combined_score = h_weight * item_info["h_norm"]

                    reranked_list.append(
                        (ev, combined_score, item_info["reasons"], item_info["relation"])
                    )

                reranked_list.sort(key=lambda x: (-x[1], 0 if x[3] is not None else 1, x[0]["id"]))
                final_items = [
                    {
                        "event": format_event(ev),
                        "score": round(float(sc), 4),
                        "reasons": rsn,
                        "relation": rel,
                    }
                    for ev, sc, rsn, rel in reranked_list[:limit]
                ]
            else:
                final_items = [
                    {
                        "event": format_event(ev),
                        "score": round(float(sc), 4),
                        "reasons": rsn,
                        "relation": None,
                    }
                    for ev, sc, rsn in hybrid_ranked[:limit]
                ]
        else:
            final_items = [
                {
                    "event": format_event(ev),
                    "score": round(float(sc), 4),
                    "reasons": rsn,
                    "relation": None,
                }
                for ev, sc, rsn in hybrid_ranked[:limit]
            ]

        return {
            "items": final_items,
            "clarification": clarification,
            "vector_status": vector_status,
        }

    def _query_hybrid_candidates(
        self, owner_id, query, filters, vector_status, depth, *, include_named=False,
    ):
        lexical_rows = self.store.query_bm25(
            owner_id, query, filters=filters,
            limit=None if include_named else depth, include_zero_scores=include_named,
        )
        named = [
            event for event, _ in lexical_rows
            if include_named and mentions_anchor_name(query, event.get("place_name") or "")
        ]
        lexical = [(event, score) for event, score in lexical_rows if score > 0][:depth]
        dense = []
        if vector_status == "ready":
            try:
                vector = self.embedder.encode_query(query)
                dense = self.store.query_vector(owner_id, vector, filters=filters, limit=depth)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Directional vector query fallback: %s", exc)
        return compute_rrf(lexical, dense, k=self.rrf_k)[:depth], lexical, dense, named

    def _rank_anchors(self, owner_id, query, filters, vector_status, depth, rerank):
        ranked, lexical, dense, named = self._query_hybrid_candidates(
            owner_id, query, filters, vector_status, depth, include_named=rerank,
        )
        ranked_ids = {event["id"] for event, _, _ in ranked}
        ranked += [(event, 0.0, []) for event in named if event["id"] not in ranked_ids]
        lexical_scores = {event["id"]: score for event, score in lexical}
        dense_scores = {event["id"]: score for event, score in dense}
        anchors = []
        for event, rrf_score, _ in ranked:
            exact = mentions_anchor_name(query, event.get("place_name") or "")
            city = mentions_anchor_name(query, event.get("city") or "")
            channels = int(event["id"] in lexical_scores) + int(event["id"] in dense_scores)
            lexical_score = lexical_scores.get(event["id"], 0.0)
            dense_score = dense_scores.get(event["id"])
            strength = 1.0 if exact else 0.7 if channels == 2 else 0.35
            anchors.append((event, strength, exact, city, rrf_score, lexical_score, dense_score))
        if rerank:
            anchors.sort(key=lambda row: (-row[2], -row[3], -row[4], row[0]["id"]))
        return anchors[:depth]

    @staticmethod
    def _clarify_anchor(anchors, language):
        choices = []
        for event in anchors[:2]:
            detail = " ".join(
                str(event[field]) for field in ("date", "time", "city") if event.get(field)
            )
            choices.append(f"{event.get('place_name', '')} ({detail})" if detail else event.get("place_name", ""))
        if language == "en":
            if len(set(choices)) < 2:
                return "Which visit did you mean? An approximate date, time, or trip would help."
            return f"Which visit did you mean: {choices[0]} or {choices[1]}?"
        if len(set(choices)) < 2:
            return "你指的是哪次到訪？可以補充大約日期、時間或是哪一趟手記。"
        return f"你指的是哪次到訪？是 {choices[0]}，還是 {choices[1]}？"

    def _search_directional(
        self, owner_id, query, intent, hybrid, filters, limit, anchor_id, vector_status,
        options, trace, anchor_probe_depth,
    ):
        def result(items=hybrid, *, clarification=None, outcome):
            if trace is not None:
                trace["outcome"] = outcome
            return {
                "items": [
                    {"event": format_event(event), "score": round(score, 4), "reasons": reasons, "relation": None}
                    for event, score, reasons in items[:limit]
                ],
                "clarification": clarification,
                "vector_status": vector_status,
            }

        if trace is not None:
            trace.clear()
            trace.update(
                intent=intent.kind, direction=intent.direction, anchor_ids=[],
                diagnostic_anchor_ids=[], adjacency=[],
            )
        if intent.kind == "semantic":
            return result(outcome="semantic")
        if filters.get("record_scope") == "standalone":
            return result([], clarification=(
                "Independent visits do not have previous or next stops." if intent.language == "en"
                else "日常足跡各自獨立，沒有上一站或下一站。"
            ), outcome="standalone")
        if intent.kind == "broad_relation":
            return result(clarification=(
                "Do you mean the adjacent stop, or another visit in the itinerary?" if intent.language == "en"
                else "你想找緊鄰的一站，還是同一趟行程中的其他足跡？"
            ), outcome="scope_ambiguous")

        anchor_query = intent.anchor_query if options.decompose_query else query
        target_query = intent.target_query if options.decompose_query else ""
        anchor_filters = {"record_scope": "trip"}
        if filters.get("trip_id"):
            anchor_filters["trip_id"] = filters["trip_id"]
        if anchor_date := explicit_date(intent.anchor_query if options.decompose_query else ""):
            anchor_filters.update(date_from=anchor_date, date_to=anchor_date)
        if anchor_id:
            anchor = self.get_event(owner_id, anchor_id)
            anchors = [(anchor, 1.0, True, False, 0.0, 0.0, None)] if anchor and passes_filters(anchor, anchor_filters) else []
        elif anchor_query:
            anchors = self._rank_anchors(
                owner_id, anchor_query, anchor_filters, vector_status, options.anchor_limit,
                options.rerank_anchors,
            )
        else:
            anchors = []

        if trace is not None:
            probe = anchors
            if not anchor_id and anchor_query and anchor_probe_depth > options.anchor_limit:
                probe = self._rank_anchors(
                    owner_id, anchor_query, anchor_filters, vector_status, min(anchor_probe_depth, 20),
                    options.rerank_anchors,
                )
            trace["diagnostic_anchor_ids"] = [row[0]["id"] for row in probe]

        if options.rerank_anchors:
            exact = [row for row in anchors if row[2]]
            if exact:
                anchors = [row for row in exact if row[3]] or exact
        if trace is not None:
            trace["anchor_ids"] = [row[0]["id"] for row in anchors]
        if not anchors or not options.use_edges:
            if target_query and not options.use_edges:
                hybrid = self._directional_target_pool(owner_id, target_query, filters, vector_status, hybrid)
            return result(hybrid, outcome="no_anchor" if not anchors else "edges_disabled")

        target_filters = dict(filters)
        target_date = explicit_date(target_query)
        if target_date:
            if not passes_filters({"date": target_date}, {
                name: target_filters[name] for name in ("date_from", "date_to") if target_filters.get(name)
            }):
                return result(outcome="no_edge")
            target_filters.update(date_from=target_date, date_to=target_date)
        if target_query and not target_filters.get("category"):
            target = normalize_hint(target_query)
            category = next((
                value for value in sorted(self.store.get_owned_categories(owner_id))
                if normalize_hint(value) == target
            ), None)
            if category:
                target_filters["category"] = category

        neighbors = self.store.get_adjacent_events_batch(
            owner_id, [row[0]["id"] for row in anchors], intent.direction,
        )
        choices = []
        relations = {}
        for rank, (anchor, strength, exact_match, city_match, _, lexical_score, dense_score) in enumerate(anchors, 1):
            eligible_neighbors = []
            for target in neighbors.get(anchor["id"], []):
                eligible = target.get("trip_id") == anchor.get("trip_id") and passes_filters(target, target_filters)
                if trace is not None:
                    trace["adjacency"].append({
                        "anchor_id": anchor["id"], "target_id": target["id"],
                        "direction": intent.direction, "eligible": eligible,
                    })
                if eligible:
                    eligible_neighbors.append(target)
                    relations.setdefault(target["id"], (target, anchor, strength / rank))
            if eligible_neighbors:
                choices.append((anchor, exact_match, city_match, lexical_score, dense_score))
        if not relations:
            return result(outcome="no_edge")
        if options.rerank_anchors and len(choices) > 1:
            first, second = choices[:2]
            lexical_close = first[3] > 0 and abs(first[3] - second[3]) <= 0.03 * max(first[3], second[3])
            dense_close = first[4] is not None and second[4] is not None and abs(first[4] - second[4]) <= 0.01
            if (first[1] and second[1]) or (first[2] == second[2] and lexical_close and dense_close):
                return result(clarification=self._clarify_anchor([first[0], second[0]], intent.language),
                              outcome="anchor_ambiguous")

        if target_query:
            hybrid = self._directional_target_pool(owner_id, target_query, target_filters, vector_status, hybrid)
        pool = {event["id"]: (event, score, reasons) for event, score, reasons in hybrid if passes_filters(event, target_filters)}
        hybrid_ceiling = max((value[1] for value in pool.values()), default=1.0)
        for event_id, (event, _, _) in relations.items():
            pool.setdefault(event_id, (event, 0.0, []))
        rows = []
        for event, score, reasons in pool.values():
            relation = None
            score = (1.0 - self.relation_weight) * score / hybrid_ceiling
            if match := relations.get(event["id"]):
                _, anchor, strength = match
                score += self.relation_weight * strength
                relation = {
                    "anchor_id": anchor["id"], "direction": intent.direction,
                    "anchor_date": anchor.get("date", ""), "target_date": event.get("date", ""),
                }
                label = "Verified adjacent visit" if intent.language == "en" else "已核對相鄰足跡"
                reasons = [*reasons, f"{label} · {anchor.get('place_name', '')}"]
            rows.append({"event": format_event(event), "score": round(score, 4), "reasons": reasons, "relation": relation})
        rows.sort(key=lambda row: (-row["score"], row["relation"] is None, row["event"]["id"]))
        if trace is not None:
            trace["outcome"] = "ranked"
        return {"items": rows[:limit], "clarification": None, "vector_status": vector_status}

    def _directional_target_pool(self, owner_id, query, filters, vector_status, hybrid):
        ranked, _, _, _ = self._query_hybrid_candidates(
            owner_id, query, filters, vector_status, self.top_k
        )
        pool = {event["id"]: (event, score, reasons) for event, score, reasons in ranked}
        for event, score, reasons in hybrid:
            pool.setdefault(event["id"], (event, score * 0.5, reasons))
        return sorted(pool.values(), key=lambda row: (-row[1], row[0]["id"]))

    def get_event(self, owner_id: str, event_id: str) -> dict[str, Any] | None:
        """Reads current event with owner verification and attaches trip_name if available."""
        if hasattr(self.repository, "get_event"):
            return self.repository.get_event(owner_id, event_id)

        # Fallback via get_trip_detail or store
        if hasattr(self.repository, "events"):
            with self.repository.lock:
                ev = self.repository.events.get(event_id)
                if not ev or ev.get("owner_id") != owner_id:
                    return None
                formatted = format_event(ev)
                trip = self.repository.trips.get(ev.get("trip_id"))
                if trip:
                    formatted["trip_name"] = trip.get("name", "")
                return formatted

        return None

    def verify_relation(
        self,
        owner_id: str,
        anchor_id: str,
        target_id: str,
        direction: str = "next",
    ) -> bool:
        """Verifies whether target_id is currently 1-hop adjacent to anchor_id in the graph.

        Uses current actual owned NEXT/previous adjacency within the same trip.
        Returns False if graph has been reordered or does not match.
        """
        adj_events = self.store.get_adjacent_events(owner_id, anchor_id, direction=direction)
        return any(ev.get("id") == target_id for ev in adj_events)
