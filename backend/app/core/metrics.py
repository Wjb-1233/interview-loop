"""进程内指标：Prometheus 文本格式，不引入额外依赖。

只记录路由模板而不是真实路径，避免用户 ID / 会话 ID 造成标签爆炸。
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

# 指标会被线程池里的同步库写入，跨线程共享字典必须加锁
_lock = threading.Lock()
_started_at = time.time()

_requests: dict[tuple[str, str, str], int] = defaultdict(int)
_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
_duration_count: dict[tuple[str, str], int] = defaultdict(int)
_buckets: dict[tuple[str, str, float], int] = defaultdict(int)
_errors: dict[str, int] = defaultdict(int)

# 业务侧计数（评分降级、任务失败等），由调用方显式增加
_events: dict[tuple[str, str], int] = defaultdict(int)


def observe_request(method: str, route: str, status: int, seconds: float) -> None:
    # 一次请求同时更新计数、耗时累计与直方图桶，保证三处口径一致
    key = (method, route, str(status))
    dur_key = (method, route)
    with _lock:
        _requests[key] += 1
        _duration_sum[dur_key] += seconds
        _duration_count[dur_key] += 1
        # 桶是累积语义：所有 >= seconds 的桶都 +1，与 Prometheus histogram 一致
        for bucket in BUCKETS:
            if seconds <= bucket:
                _buckets[(method, route, bucket)] += 1
        # 只有 5xx 记为错误；4xx 是客户端问题，混进来会让错误率失真
        if status >= 500:
            _errors[route] += 1


def incr_event(name: str, outcome: str = "ok", value: int = 1) -> None:
    # 业务事件计数：评分降级、配额拒绝等由调用方显式打点
    with _lock:
        _events[(name, outcome)] += value


def _escape(value: str) -> str:
    # 标签值里的引号与换行会破坏文本格式，输出前必须转义
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def render() -> str:
    # 锁内只做浅拷贝，拼装文本放到锁外，避免抓取时长时间阻塞请求线程
    from app.core.config import settings

    from app.core.process_stats import current_process_stats
    process = current_process_stats()
    rss = process['rssBytes']

    lines: list[str] = []
    with _lock:
        requests = dict(_requests)
        duration_sum = dict(_duration_sum)
        duration_count = dict(_duration_count)
        buckets = dict(_buckets)
        errors = dict(_errors)
        events = dict(_events)

    lines.append("# HELP app_info 应用基本信息")
    lines.append("# TYPE app_info gauge")
    lines.append(
        f'app_info{{environment="{_escape(settings.environment)}",app="{_escape(settings.app_name)}"}} 1'
    )

    lines.append("# HELP process_uptime_seconds 进程已运行秒数")
    lines.append("# TYPE process_uptime_seconds gauge")
    lines.append(f"process_uptime_seconds {time.time() - _started_at:.1f}")
    lines.append('# TYPE process_cpu_seconds_total counter')
    lines.append(f"process_cpu_seconds_total {process['cpuSeconds']:.6f}")

    # 取不到内存信息就不输出该指标，避免对外报出误导性的 0
    if rss:
        lines.append("# HELP process_resident_memory_bytes 常驻内存")
        lines.append("# TYPE process_resident_memory_bytes gauge")
        lines.append(f"process_resident_memory_bytes {rss}")

    lines.append("# HELP http_requests_total 按方法/路由/状态码统计的请求数")
    lines.append("# TYPE http_requests_total counter")
    # 排序输出：抓取结果稳定，便于 diff 与告警比对
    for (method, route, status), count in sorted(requests.items()):
        lines.append(
            f'http_requests_total{{method="{method}",route="{_escape(route)}",status="{status}"}} {count}'
        )

    lines.append("# HELP http_request_duration_seconds 请求耗时直方图")
    lines.append("# TYPE http_request_duration_seconds histogram")
    # 每个方法/路由输出完整桶序列，+Inf 用总次数封顶
    for method, route in sorted({(m, r) for (m, r, _s) in requests}):
        for bucket in BUCKETS:
            value = buckets.get((method, route, bucket), 0)
            lines.append(
                f'http_request_duration_seconds_bucket{{method="{method}",route="{_escape(route)}",le="{bucket}"}} {value}'
            )
        lines.append(
            f'http_request_duration_seconds_bucket{{method="{method}",route="{_escape(route)}",le="+Inf"}} '
            f"{duration_count.get((method, route), 0)}"
        )
        lines.append(
            f'http_request_duration_seconds_sum{{method="{method}",route="{_escape(route)}"}} '
            f"{duration_sum.get((method, route), 0.0):.6f}"
        )
        lines.append(
            f'http_request_duration_seconds_count{{method="{method}",route="{_escape(route)}"}} '
            f"{duration_count.get((method, route), 0)}"
        )

    lines.append("# HELP http_errors_total 5xx 次数")
    lines.append("# TYPE http_errors_total counter")
    for route, count in sorted(errors.items()):
        lines.append(f'http_errors_total{{route="{_escape(route)}"}} {count}')

    lines.append("# HELP app_events_total 业务事件（评分降级、任务失败等）")
    lines.append("# TYPE app_events_total counter")
    for (name, outcome), count in sorted(events.items()):
        lines.append(f'app_events_total{{event="{_escape(name)}",outcome="{_escape(outcome)}"}} {count}')

    return "\n".join(lines) + "\n"
