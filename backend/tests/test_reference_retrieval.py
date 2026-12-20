from types import SimpleNamespace

import pytest

from app.features.evaluations.references import retrieve
from app.features.training.rubrics import new_context, fresh_context


@pytest.mark.parametrize(
    "text,source",
    [
        ("我用 EXPLAIN 分析了慢查询", "执行计划"),
        ("事务隔离级别怎么选？", "事务隔离"),
        ("什么情况下需要删除缓存？", "旁路缓存"),
        ("事件循环被同步请求阻塞", "asyncio"),
    ],
)
def test_retrieval_is_bounded_and_deduplicated(text, source):
    scene = SimpleNamespace(position="Python 后端开发", category="技术一面")
    context = new_context(scene, [])
    turns = [
        SimpleNamespace(
            round_no=n,
            question=SimpleNamespace(content=text),
            answer=SimpleNamespace(content="https://untrusted.invalid/"),
        )
        for n in (1, 2)
    ]
    result = retrieve(fresh_context(context), turns)
    assert len(result) == 1 and result[0]["rounds"] == [1, 2]
    assert source in result[0]["title"] and "untrusted" not in result[0]["url"]
    assert retrieve({}, turns) == []
    assert (
        retrieve(new_context(SimpleNamespace(position="运营", category="HR 初面"), []), turns) == []
    )
    turns[0].question.content = "请介绍自己"
    assert retrieve(context, turns[:1]) == []
