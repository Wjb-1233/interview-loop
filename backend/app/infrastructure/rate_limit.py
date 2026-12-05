import asyncio
import ipaddress
import time
from dataclasses import dataclass

from fastapi import Request
from redis.asyncio import Redis

from app.core.config import settings
from app.core.errors import AppError


@dataclass(slots=True)
class MemoryCounter:
    count: int
    expires_at: float


# Redis 优先、内存兜底的限流器：Redis 一旦失败就整体降级，不逐次重试拖慢请求
class RateLimiter:
    def __init__(self) -> None:
        redis_password = (
            settings.redis_password.get_secret_value() if settings.redis_password else None
        )
        self._redis = Redis.from_url(
            settings.redis_url,
            password=redis_password,
            decode_responses=True,
        )
        # 初始视为不可用：只有 initialize 探活成功后才走 Redis
        self._remote_available = False
        self._memory: dict[str, MemoryCounter] = {}
        # 内存兜底路径需要锁：并发下读改写字典会丢计数
        self._lock = asyncio.Lock()

    # 启动探活：失败只降级为内存限流，绝不阻断进程启动
    async def initialize(self) -> None:
        if not settings.redis_enabled:
            return
        try:
            await self._redis.ping()
            self._remote_available = True
        # Redis 不可用（没起、密码错、网络不通）统一静默降级
        except Exception:
            self._remote_available = False

    # 超限抛 429 并带 Retry-After，前端据此退避而不是立刻重试
    async def check(self, key: str, limit: int, window_seconds: int) -> None:
        count, retry_after = await self._increment(key, window_seconds)
        if count > limit:
            raise AppError(
                429,
                "RATE_LIMITED",
                "请求过于频繁，请稍后再试",
                headers={"Retry-After": str(max(1, retry_after))},
            )

    async def _increment(self, key: str, window_seconds: int) -> tuple[int, int]:
        namespaced = f"rate:{key}"
        if self._remote_available:
            try:
                # Lua 里把 INCR 与首次 EXPIRE 合成原子操作，避免固定窗口的边界竞态
                result = await self._redis.eval(
                    """
                    local count = redis.call('INCR', KEYS[1])
                    if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
                    return {count, redis.call('TTL', KEYS[1])}
                    """,
                    1,
                    namespaced,
                    window_seconds,
                )
                return int(result[0]), int(result[1])
            # 运行期 Redis 出错：永久降级为内存计数，避免每个请求都等一次超时
            except Exception:
                self._remote_available = False

        # 内存路径用单调时钟，不受系统时间调整影响
        now = time.monotonic()
        async with self._lock:
            current = self._memory.get(namespaced)
            # 窗口过期即重置计数，语义等价于固定窗口限流
            if current is None or current.expires_at <= now:
                current = MemoryCounter(count=0, expires_at=now + window_seconds)
                self._memory[namespaced] = current
            current.count += 1
            retry_after = int(max(1, current.expires_at - now))
            # 兜底清理：超阈值才做一次全扫，清掉过期键防止内存无限增长
            if len(self._memory) > 10_000:
                self._memory = {
                    name: item for name, item in self._memory.items() if item.expires_at > now
                }
            return current.count, retry_after

    # 关闭时释放 Redis 连接，由 lifespan 退出流程调用
    async def close(self) -> None:
        await self._redis.aclose()

    # 当前生效模式，健康检查里用于展示降级情况
    @property
    def mode(self) -> str:
        return "redis" if self._remote_available else "memory"


def resolve_client_ip(
    xff_value: str | None,
    peer_host: str | None,
    trusted_proxy_count: int,
) -> str:
    """XFF 形如「客户端, 代理1, 代理2」，只有确认了可信跳数才能从右侧数着取。

    trusted_proxy_count 为 0（默认）时不信任任何代理头，直接回落到 TCP 对端地址；
    否则取右侧第 trusted_proxy_count 跳——左侧条目完全由客户端控制，取它等于让攻击者自选限流键。
    跳数不够、条目为空或不是合法 IP 时同样回落到对端地址。
    """
    # 对端地址缺失时用 unknown 占位：不能让所有请求共用一个空键
    peer = (peer_host or "").strip() or "unknown"
    if trusted_proxy_count <= 0:
        return peer
    hops = [item.strip() for item in (xff_value or "").split(",")]
    # 跳数不足说明不是预期的代理链，回落对端地址
    if len(hops) < trusted_proxy_count:
        return peer
    # 从右侧数第 N 跳才是可信代理写入的客户端地址；左侧条目完全由客户端控制
    candidate = hops[-trusted_proxy_count]
    try:
        ipaddress.ip_address(candidate)
    # 非法 IP（攻击者塞入任意字符串）同样回落，不给伪造限流键的机会
    except ValueError:
        return peer
    return candidate


def client_identifier(request: Request) -> str:
    # 限流键来源：XFF 是否采信、采信几跳都由配置决定
    return resolve_client_ip(
        request.headers.get("X-Forwarded-For"),
        request.client.host if request.client else None,
        settings.trusted_proxy_count,
    )


# 进程级单例：内存兜底计数必须全局共享，否则限流形同虚设
rate_limiter = RateLimiter()


async def limit_login(request: Request) -> None:
    # 登录按 IP 限 10 次/分钟，压住撞库与暴力破解
    await rate_limiter.check(f"login:{client_identifier(request)}", 10, 60)


LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def is_local_client(request: Request) -> bool:
    # 回环地址与测试客户端视为本地来源
    identified = client_identifier(request)
    return identified in LOCAL_HOSTS


async def limit_register(request: Request) -> None:
    # 本地开发与自测不限制注册频率，避免同一个人反复试注册被锁一小时
    if settings.environment != "production" and is_local_client(request):
        return
    await rate_limiter.check(f"register:{client_identifier(request)}", 5, 3600)


async def limit_model_user(user_id: str) -> None:
    """模型调用限流 + 每日配额 + 用量计数，一道口子管住成本。"""
    from app.core import metrics

    # 第一道：短窗口限流，挡住脚本刷模型
    await rate_limiter.check(f"model:{user_id}", 30, 60)

    # 第二道：每日配额，超出直接 429 并记指标，便于看板观察
    if await _daily_calls(user_id) >= settings.model_daily_quota:
        metrics.incr_event("model_quota", "rejected")
        raise AppError(
            429,
            "MODEL_QUOTA_EXCEEDED",
            f"今天的模型调用额度（{settings.model_daily_quota} 次）已用完，明天再来或联系管理员",
        )

    # 放行前先记账：宁可多记也不能漏记，配额才算得住
    await _record_usage(user_id)
    metrics.incr_event("model_quota", "allowed")


def _today() -> str:
    # 统一按 UTC 日期取当天键，跨时区部署时口径一致
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).date().isoformat()


async def _daily_calls(user_id: str) -> int:
    # 只读查询当天用量，没有行就按 0 处理，不建空行
    from sqlalchemy import select

    from app.db.base import session_factory
    from app.db.models import ModelUsageDaily

    async with session_factory() as session:
        row = await session.get(ModelUsageDaily, {"user_id": user_id, "day": _today()})
        return int(row.calls) if row else 0


async def _record_usage(user_id: str) -> None:
    # 先读再写；并发插入撞唯一键时退化为原子 UPDATE，保证不丢计数
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    from app.db.base import session_factory
    from app.db.models import ModelUsageDaily, now

    day = _today()
    async with session_factory() as session:
        row = await session.get(ModelUsageDaily, {"user_id": user_id, "day": day})
        # 当天首次调用才建行，之后都走累加分支
        if row is None:
            session.add(ModelUsageDaily(user_id=user_id, day=day, calls=1))
        else:
            row.calls = int(row.calls) + 1
        try:
            await session.commit()
        except IntegrityError:
            # 同一用户并发请求会同时插入，退化为原子 UPDATE
            await session.rollback()
            await session.execute(
                update(ModelUsageDaily)
                .where(ModelUsageDaily.user_id == user_id, ModelUsageDaily.day == day)
                .values(calls=ModelUsageDaily.calls + 1, updated_at=now())
            )
            await session.commit()


async def limit_client_error(request: Request) -> None:
    # 前端错误上报：单 IP 每分钟 20 条，防止被当成写入接口刷
    await rate_limiter.check(f"client-error:{client_identifier(request)}", 20, 60)
