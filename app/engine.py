"""双馆检索引擎：每馆一个分片，倒排索引 + 受理时刻资格快照。"""
from __future__ import annotations

import heapq
from concurrent.futures import ThreadPoolExecutor

from .model import Item, ScoredItem

TOP_K = 7


class Shard:
    """单个馆的全部藏品与内存倒排索引。"""

    def __init__(self, shard_id: int, items: list[Item]):
        self.shard_id = shard_id
        self.items = items
        self._by_id: dict[str, Item] = {}
        self._postings: dict[str, list[tuple[str, int]]] = {}
        for item in items:
            self._by_id[item.item_id] = item
            tf: dict[str, int] = {}
            for term in item.terms:
                tf[term] = tf.get(term, 0) + 1
            for term, freq in tf.items():
                self._postings.setdefault(term, []).append((item.item_id, freq))

    def get(self, item_id: str) -> Item | None:
        return self._by_id.get(item_id)

    def search(
        self,
        terms: list[str],
        only_borrowable: bool,
        at_ms: int,
        limit: int | None = None,
    ) -> tuple[list[ScoredItem], int]:
        """返回 (排序后的命中列表, 过滤后命中总数)。"""
        scores: dict[str, int] = {}
        for term in terms:
            for item_id, freq in self._postings.get(term, ()):
                scores[item_id] = scores.get(item_id, 0) + freq
        scored: list[ScoredItem] = []
        for item_id, score in scores.items():
            item = self._by_id[item_id]
            if only_borrowable and not item.borrowable_at(at_ms):
                continue
            scored.append(ScoredItem(item, score))
        scored.sort(key=lambda s: s.sort_key)
        total = len(scored)
        if limit is not None:
            scored = scored[:limit]
        return scored, total


class CrossLibrarySearcher:
    """两馆并行检索，归并出全局排序并按页切分。"""

    def __init__(self, shards: list[Shard]):
        if not shards:
            raise ValueError("至少需要一个馆")
        self.shards = shards
        self._pool = ThreadPoolExecutor(
            max_workers=len(shards), thread_name_prefix="shard"
        )

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False)

    @staticmethod
    def _split_terms(query: str) -> list[str]:
        # 空白分词并去重，保持出现顺序
        seen: dict[str, None] = {}
        for term in query.split():
            if term and term not in seen:
                seen[term] = None
        return list(seen)

    def search(
        self,
        query: str,
        only_borrowable: bool,
        at_ms: int,
        page: int = 1,
        page_size: int = TOP_K,
        parallel: bool = True,
    ) -> tuple[list[ScoredItem], int, str]:
        """全局排序命中的当前页，以及过滤后命中总数。"""
        terms = self._split_terms(query)
        page = max(1, page)
        page_size = max(1, page_size)
        need = page * page_size
        mode = "parallel" if parallel else "sequential"

        if parallel:
            futures = [
                self._pool.submit(s.search, terms, only_borrowable, at_ms, need)
                for s in self.shards
            ]
            shard_results = [f.result() for f in futures]
        else:
            shard_results = [
                s.search(terms, only_borrowable, at_ms, need) for s in self.shards
            ]

        total = sum(total for _, total in shard_results)
        streams = [iter(rows) for rows, _ in shard_results]
        merged = heapq.merge(*streams, key=lambda s: s.sort_key)
        start = (page - 1) * page_size
        page_rows = [
            row for idx, row in enumerate(merged) if start <= idx < start + page_size
        ]
        return page_rows, total, mode
