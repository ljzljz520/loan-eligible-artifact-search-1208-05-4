"""正确性测试：以全表暴力扫描为基准，验证并行引擎的全部承诺。

运行：python -m tests.test_correctness
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine import TOP_K
from app.model import Item
from app.storage import load_catalog

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def brute_force(items: list[Item], query: str, only_borrowable: bool, at_ms: int):
    """不使用任何索引，直接全表扫描得出基准答案（任一词命中即入选，分数为词频之和）。"""
    terms = list(dict.fromkeys(query.split()))
    wanted = set(terms)
    out: list[tuple[tuple[int, str], str, int]] = []
    for item in items:
        score = sum(1 for t in item.terms if t in wanted)
        if score == 0:
            continue
        if only_borrowable and not item.borrowable_at(at_ms):
            continue
        out.append(((-score, item.item_id), item.item_id, score))
    out.sort(key=lambda x: x[0])
    return out


class CrossLibraryCorrectness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.searcher, cls.meta, cls.queries = load_catalog(DATA_DIR)
        cls.all_items: list[Item] = [it for shard in cls.searcher.shards for it in shard.items]
        cls.snapshots = cls.meta["snapshot_ms"]

    def _ids(self, query, only, at_ms, page=1, parallel=True, page_size=TOP_K):
        rows, total, _ = self.searcher.search(
            query, only, at_ms, page=page, page_size=page_size, parallel=parallel
        )
        return [s.item.item_id for s in rows], total

    def test_parallel_matches_sequential_and_bruteforce(self):
        """两馆并行结果 == 逐馆独查 == 暴力全局前七（含不足七件的场景）。"""
        cases = 0
        for query in self.queries[:120]:
            for only in (False, True):
                at_ms = self.snapshots[2]
                par_ids, par_total = self._ids(query, only, at_ms, parallel=True)
                seq_ids, seq_total = self._ids(query, only, at_ms, parallel=False)
                self.assertEqual(par_ids, seq_ids, f"并行/逐馆不一致: {query}")
                self.assertEqual(par_total, seq_total)

                expected = brute_force(self.all_items, query, only, at_ms)
                self.assertEqual(par_total, len(expected), f"总数不一致: {query}")
                expected_ids = [item_id for _, item_id, _ in expected[:TOP_K]]
                self.assertEqual(par_ids, expected_ids, f"全局前七不一致: {query}")
                # 少于七件时显示实数
                self.assertLessEqual(len(par_ids), TOP_K)
                cases += 1
        self.assertGreater(cases, 0)

    def test_tiny_result_sets(self):
        """小结果集查询：返回实数，绝不凑满七件，且与暴力扫描逐件一致。"""
        checked = 0
        for query in self.queries:
            expected = brute_force(self.all_items, query, True, self.snapshots[1])
            if len(expected) >= TOP_K:
                continue
            ids, total = self._ids(query, True, self.snapshots[1])
            self.assertEqual(total, len(expected))
            self.assertEqual(len(ids), len(expected))
            self.assertEqual(ids, [item_id for _, item_id, _ in expected])
            checked += 1
            if checked >= 15:
                break
        self.assertGreater(checked, 0, "数据中缺少小结果集查询")

    def test_pagination_covers_every_hit_once(self):
        """翻页拼接后覆盖全部命中，无重复无遗漏，顺序与全局排序一致。"""
        at_ms = self.snapshots[2]
        query = None
        for candidate in self.queries:
            if len(candidate.split()) != 1:
                continue
            if 14 <= len(brute_force(self.all_items, candidate, True, at_ms)) <= 140:
                query = candidate
                break
        self.assertIsNotNone(query, "缺少适合翻页测试的中等结果集查询")
        for only in (False, True):
            expected = brute_force(self.all_items, query, only, at_ms)
            expected_ids = [item_id for _, item_id, _ in expected]
            seen: list[str] = []
            page = 1
            while True:
                ids, total = self._ids(query, only, at_ms, page=page)
                if not ids:
                    break
                seen.extend(ids)
                page += 1
                if page > 500:
                    self.fail("翻页异常超出上限")
            self.assertEqual(total, len(expected_ids))
            self.assertEqual(seen, expected_ids)
            self.assertEqual(len(seen), len(set(seen)))

    def test_borrowable_filter_only_returns_eligible(self):
        """开启“只看可外借”后，每条返回在快照时刻确实可外借；关闭时允许不可外借。"""
        at_ms = self.snapshots[2]
        for query in self.queries[:80]:
            ids, _ = self._ids(query, True, at_ms)
            for item_id in ids:
                item = next(it for it in self.all_items if it.item_id == item_id)
                self.assertTrue(item.borrowable_at(at_ms), f"{item_id} 快照时刻不可外借")

        # 用高频词验证：过滤后总数不超过全量，且每条在快照时刻确实可外借
        freq_term = max(
            {t for it in self.all_items for t in it.terms},
            key=lambda t: sum(1 for it in self.all_items if t in it.terms),
        )
        _, total_all = self._ids(freq_term, False, at_ms)
        filtered_ids, total_only = self._ids(freq_term, True, at_ms)
        self.assertGreater(total_all, total_only, "数据中应同时存在两种资格")
        by_id = {it.item_id: it for it in self.all_items}
        self.assertTrue(all(by_id[i].borrowable_at(at_ms) for i in filtered_ids))

    def test_snapshot_changes_with_acceptance_time(self):
        """同一查询同一开关，受理时刻不同，资格快照结果可不同但各自与暴力扫描一致。"""
        query = self.queries[0]
        per_snapshot = []
        for at_ms in self.snapshots:
            ids, total = self._ids(query, True, at_ms)
            expected = brute_force(self.all_items, query, True, at_ms)
            self.assertEqual(ids, [item_id for _, item_id, _ in expected[:TOP_K]])
            self.assertEqual(total, len(expected))
            per_snapshot.append(total)
        # 30 天窗口内资格在变化，至少两个快照的命中数应当不同
        self.assertGreater(len(set(per_snapshot)), 1, "资格快照未随受理时刻变化")

    def test_zero_hit_query(self):
        """哨兵查询零命中，返回空页与总数 0。"""
        ids, total = self._ids("不存在词条_00", True, self.snapshots[0])
        self.assertEqual(ids, [])
        self.assertEqual(total, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
