"""共享数据模型：藏品、资格快照与排序键。"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class EligibilityEvent:
    """资格变更事件：自 at_ms（含）起，可外借状态为 borrowable。"""

    at_ms: int
    borrowable: bool


@dataclass(slots=True)
class Item:
    item_id: str
    shard_id: int
    title: str
    terms: tuple[str, ...]
    # 按时间升序的资格事件；首条之前视为不可外借
    events: tuple[EligibilityEvent, ...]
    _time_cache: list[int] = field(default_factory=list, init=False, repr=False, compare=False)

    def borrowable_at(self, at_ms: int) -> bool:
        """受理时刻 at_ms 的资格快照（取该时刻之前最后一条事件的状态）。"""
        if not self._time_cache:
            self._time_cache[:] = [e.at_ms for e in self.events]
        idx = bisect.bisect_right(self._time_cache, at_ms) - 1
        if idx < 0:
            return False
        return self.events[idx].borrowable


@dataclass(slots=True)
class ScoredItem:
    item: Item
    score: int

    @property
    def sort_key(self) -> tuple[int, str]:
        # 分数降序、编号升序，保证全局确定性
        return (-self.score, self.item.item_id)


@dataclass(slots=True)
class SearchResponse:
    query: str
    only_borrowable: bool
    at_ms: int
    page: int
    page_size: int
    total_hits: int
    total_matched: int
    rows: list[dict] = field(default_factory=list)
    elapsed_ms: float = 0.0
    mode: str = "parallel"
