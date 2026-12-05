import json
import logging
import sys
from datetime import datetime, timezone


# 单行 JSON 日志：便于采集器按字段检索，堆栈并入 exception 字段而不打散成多行
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # 中间件通过 extra 注入的字段只在存在时输出，普通业务日志不会被塞空键
        for name in ("request_id", "method", "path", "status_code", "duration_ms"):
            if hasattr(record, name):
                payload[name] = getattr(record, name)
        # 堆栈单独放一个字段，保持「一行一条日志」的格式
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    # 启动时重设 root handler：避免与 uvicorn 默认格式重复输出
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    # 先清空再挂载，保证重复调用不会叠加出重复日志行
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
