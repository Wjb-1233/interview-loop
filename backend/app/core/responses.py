from datetime import datetime, timezone
from typing import Any


def ok(data: Any) -> dict[str, Any]:
    # 统一成功响应：业务数据放 data，meta 只带服务端时间戳供前端排序
    return {"data": data, "meta": {"timestamp": datetime.now(timezone.utc).isoformat()}}

