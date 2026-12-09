"""生成示例库：8 万件藏品分两馆、500 个查询、30 天资格变更时间线。

纯标准库、固定随机种子，重复运行产出完全一致的数据。
"""
from __future__ import annotations

import argparse
import json
import os
import random

DAY_MS = 86_400_000
WINDOW_DAYS = 30
# 固定锚点：2026-12-09T00:00:00Z，保证可复现
ANCHOR_MS = 1_796_726_400_000
WINDOW_START = ANCHOR_MS - WINDOW_DAYS * DAY_MS

DOMAIN = [
    "书画", "陶瓷", "玉器", "青铜", "碑帖", "钱币", "织绣", "家具",
    "漆器", "珐琅", "雕塑", "古籍", "手稿", "照片", "舆图", "玺印",
    "文房", "兵器", "乐器", "服饰",
]
FORM = [
    "手卷", "立轴", "册页", "扇面", "拓片", "善本", "抄本", "印谱",
    "铜镜", "造像", "瓶", "罐", "碗", "盘", "壶", "杯", "炉", "盒",
    "砚台", "笔筒", "挂屏", "经卷", "书札", "版画", "壁画",
]
ERA = [
    "西周", "东汉", "南北朝", "隋", "唐", "五代", "宋", "元",
    "明", "清", "民国", "当代",
]
REGION = ["中原", "江南", "岭南", "巴蜀", "西域", "塞北", "齐鲁", "燕赵", "荆楚", "闽越"]
DESCRIPTOR = [
    "山水", "花鸟", "人物", "佛像", "铭文", "彩绘", "青花", "粉彩",
    "斗彩", "冰裂", "缠枝", "云纹", "龙纹", "凤纹", "瑞兽", "仕女",
    "楼阁", "溪山", "行草", "楷书", "篆书", "隶书", "鎏金", "浮雕",
    "镂空", "素面", "开片", "窑变", "描金", "珐琅彩",
]
MATERIAL = [
    "纸本", "绢本", "宣纸", "绢帛", "瓷胎", "木胎", "青铜质",
    "和田玉", "翡翠", "金箔", "银质", "漆器胎", "牙雕", "竹雕", "紫檀",
]
BASE_TERMS = DOMAIN + FORM + ERA + REGION + DESCRIPTOR + MATERIAL


def build_vocabulary(rng: random.Random, target_size: int = 1800) -> tuple[list[str], list[int]]:
    vocab = list(dict.fromkeys(BASE_TERMS))  # 去重保序
    weights = [20] * len(vocab)
    # 高频复合词
    for d in DESCRIPTOR:
        for f in ("手卷", "立轴", "册页", "瓷罐", "造像"):
            term = f"{d}{f}"
            if term not in vocab:
                vocab.append(term)
                weights.append(6)
    # 长尾编号关键词，补足词表规模
    i = 0
    while len(vocab) < target_size:
        term = f"馆藏关键词{i:04d}"
        i += 1
        if term in vocab:
            continue
        vocab.append(term)
        weights.append(1)
    rng.shuffle(vocab)
    return vocab, weights


def make_events(rng: random.Random) -> list[tuple[int, bool]]:
    state = rng.random() < 0.85
    t = WINDOW_START + rng.randrange(DAY_MS)
    events = [(t, state)]
    extra = rng.choices((0, 1, 2, 3), weights=(35, 30, 25, 10))[0]
    for _ in range(extra):
        t += rng.randrange(1, 6) * DAY_MS // 2
        if t >= ANCHOR_MS:
            break
        state = not state
        events.append((t, state))
    events.sort(key=lambda e: e[0])
    return events


def generate_items(
    rng: random.Random,
    vocab: list[str],
    weights: list[int],
    total: int,
    shards: int,
) -> list[dict]:
    records: list[dict] = []
    per_shard = total // shards
    for shard_id in range(shards):
        for n in range(per_shard):
            term_count = rng.randint(8, 14)
            chosen = set(rng.choices(vocab, weights=weights, k=term_count * 2))
            chosen.update(rng.sample(DOMAIN, 1))
            chosen.update(rng.sample(FORM, 1))
            chosen.update(rng.sample(ERA, 1))
            terms = list(chosen)[:term_count]
            rng.shuffle(terms)
            title_terms = [
                rng.choice(ERA),
                rng.choice(DESCRIPTOR),
                rng.choice(DOMAIN),
                rng.choice(FORM),
            ]
            records.append(
                {
                    "item_id": f"S{shard_id}-{n:06d}",
                    "shard_id": shard_id,
                    "title": "·".join(title_terms),
                    "terms": terms,
                    "events": make_events(rng),
                }
            )
    return records


def term_frequencies(records: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in records:
        for term in set(rec["terms"]):
            counts[term] = counts.get(term, 0) + 1
    return counts


def hit_count(records: list[dict], terms: list[str]) -> int:
    wanted = set(terms)
    total = 0
    for rec in records:
        if wanted.issubset(set(rec["terms"])):
            total += 1
    return total


def generate_queries(
    rng: random.Random,
    vocab: list[str],
    weights: list[int],
    records: list[dict],
    count: int,
) -> list[str]:
    queries: list[str] = []
    freq = term_frequencies(records)

    # 常规查询：1~3 个加权词
    normal = count - 45
    for _ in range(normal):
        k = rng.choices((1, 2, 3), weights=(50, 35, 15))[0]
        terms = rng.choices(vocab, weights=weights, k=k)
        queries.append(" ".join(dict.fromkeys(terms)))

    # 稀有词查询：总频次 1~15
    rare_terms = [t for t, c in freq.items() if 1 <= c <= 15]
    for term in rng.sample(rare_terms, min(20, len(rare_terms))):
        queries.append(term)

    # 小结果集查询：命中 1~12 件
    low_terms = [t for t, c in freq.items() if 2 <= c <= 400]
    tiny: list[str] = []
    attempts = 0
    while len(tiny) < 20 and attempts < 3000:
        attempts += 1
        k = rng.choice((2, 3, 3, 4))
        terms = rng.sample(low_terms, k)
        hits = hit_count(records, terms)
        if 1 <= hits <= 12:
            q = " ".join(terms)
            if q not in tiny:
                tiny.append(q)
    queries.extend(tiny)

    # 零命中查询：词表外的哨兵词
    for i in range(5):
        queries.append(f"不存在词条_{i:02d}")

    rng.shuffle(queries)
    if len(queries) < count:
        raise RuntimeError(
            f"只生成了 {len(queries)} 个查询（目标 {count}），请放宽小结果集条件"
        )
    return queries[:count]


def main() -> None:
    parser = argparse.ArgumentParser(description="生成跨馆检索示例库")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--items", type=int, default=80_000)
    parser.add_argument("--queries", type=int, default=500)
    parser.add_argument("--shards", type=int, default=2)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    vocab, weights = build_vocabulary(rng)
    records = generate_items(rng, vocab, weights, args.items, args.shards)
    queries = generate_queries(rng, vocab, weights, records, args.queries)

    os.makedirs(args.data_dir, exist_ok=True)
    for shard_id in range(args.shards):
        path = os.path.join(args.data_dir, f"shard_{shard_id}.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for rec in records:
                if rec["shard_id"] == shard_id:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    meta = {
        "seed": args.seed,
        "shards": args.shards,
        "items": len(records),
        "vocabulary_size": len(vocab),
        "window_start_ms": WINDOW_START,
        "anchor_ms": ANCHOR_MS,
        "snapshot_ms": [
            WINDOW_START + 3 * DAY_MS,
            WINDOW_START + 10 * DAY_MS,
            WINDOW_START + 20 * DAY_MS,
            ANCHOR_MS - 1,
        ],
    }
    with open(os.path.join(args.data_dir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(args.data_dir, "queries.json"), "w", encoding="utf-8") as fh:
        json.dump({"queries": queries}, fh, ensure_ascii=False, indent=2)

    print(
        f"已生成 {len(records)} 件藏品（{args.shards} 馆）、"
        f"{len(queries)} 个查询、词表 {len(vocab)} 词 -> {args.data_dir}"
    )


if __name__ == "__main__":
    main()
