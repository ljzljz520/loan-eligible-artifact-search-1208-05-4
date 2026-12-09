"""从数据目录加载藏品与查询，构建分片引擎。"""
from __future__ import annotations

import json
import os

from .engine import CrossLibrarySearcher, Shard
from .model import EligibilityEvent, Item


def _load_items(path: str, shard_id: int) -> list[Item]:
    items: list[Item] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            events = tuple(
                EligibilityEvent(at_ms=e[0], borrowable=e[1]) for e in rec["events"]
            )
            items.append(
                Item(
                    item_id=rec["item_id"],
                    shard_id=shard_id,
                    title=rec["title"],
                    terms=tuple(rec["terms"]),
                    events=events,
                )
            )
    return items


def load_catalog(data_dir: str) -> tuple[CrossLibrarySearcher, dict, list[str]]:
    with open(os.path.join(data_dir, "meta.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    shards: list[Shard] = []
    for shard_id in range(meta["shards"]):
        path = os.path.join(data_dir, f"shard_{shard_id}.jsonl")
        shards.append(Shard(shard_id, _load_items(path, shard_id)))
    with open(os.path.join(data_dir, "queries.json"), encoding="utf-8") as fh:
        queries = json.load(fh)["queries"]
    return CrossLibrarySearcher(shards), meta, queries
