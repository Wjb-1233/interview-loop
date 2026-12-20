"""Lexical retrieval over curated technical notes. No remote or candidate-supplied URLs."""

from dataclasses import asdict, dataclass
from typing import Iterable

from app.features.training.answer_turns import AnswerTurn


@dataclass(frozen=True)
class Reference:
    title: str
    url: str
    note: str
    terms: tuple[str, ...]


CATALOG = (
    Reference(
        "MySQL 8.4 · InnoDB 事务隔离",
        "https://dev.mysql.com/doc/refman/8.4/en/innodb-transaction-isolation-levels.html",
        "讨论并发可见性时，需明确隔离级别、读操作类型及事务边界。InnoDB 的默认隔离级别是可重复读。",
        ("事务隔离", "隔离级别", "可重复读", "脏读", "幻读", "repeatable read", "read committed"),
    ),
    Reference(
        "Microsoft Azure · 旁路缓存",
        "https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside",
        "典型旁路缓存先更新数据源，再使对应缓存失效。并发读写仍可能造成短时不一致，需要说明可接受的延迟。",
        (
            "缓存一致性",
            "缓存失效",
            "删除缓存",
            "更新缓存",
            "缓存和数据库",
            "旁路缓存",
            "cache-aside",
        ),
    ),
    Reference(
        "Python · asyncio 与阻塞调用",
        "https://docs.python.org/3/library/asyncio-task.html#running-in-threads",
        "在协程中直接执行阻塞式 I/O 会占住事件循环。可用 asyncio.to_thread 将阻塞操作移到工作线程。",
        ("asyncio", "事件循环", "阻塞式 i/o", "阻塞 io", "to_thread"),
    ),
    Reference(
        "MySQL 8.4 · 查询执行计划",
        "https://dev.mysql.com/doc/refman/8.4/en/explain.html",
        "EXPLAIN 展示优化器选择的执行计划。排查慢查询时可检查访问方式、索引选择和预计扫描行数。",
        ("explain", "执行计划", "慢查询", "慢 sql", "索引失效", "扫描行数"),
    ),
)


def catalog_for(position: str) -> list[dict]:
    if "python" not in position.casefold() or "后端" not in position:
        return []
    return [asdict(entry) for entry in CATALOG]


def retrieve(context: dict | None, turns: Iterable[AnswerTurn]) -> list[dict]:
    """One best matching source per answered turn. Show each reference once."""
    catalog = (context or {}).get("referenceCatalog") or []
    found = {}
    for turn in turns:
        query = f"{turn.question.content} {turn.answer.content}".casefold()
        scored = [(sum(term in query for term in doc["terms"]), doc) for doc in catalog]
        score, doc = max(scored, default=(0, None), key=lambda item: item[0])
        if not score:
            continue
        entry = found.setdefault(
            doc["url"],
            {
                "title": doc["title"],
                "url": doc["url"],
                "note": doc["note"],
                "rounds": [],
            },
        )
        entry["rounds"].append(turn.round_no)
    return list(found.values())
