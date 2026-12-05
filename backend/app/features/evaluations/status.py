"""Report quality is distinct from model availability and training lifecycle."""
from enum import Enum


# 报告质量状态机：VERIFIED（模型评分通过证据校验）、PENDING_RESCORE（评分口径或规则升级后待重评）、
# RULE_BASED（模型不可用时降级为规则打分）、LIMITED_SAMPLE（有效轮次不足）、
# INSUFFICIENT_EVIDENCE（关键证据缺失）、REVIEW_REQUIRED（专业核查与四维矛盾，需人工复核）。
# 这些状态只描述报告可信度，与模型可用性、训练生命周期互不代替。
class ReportQualityStatus(str, Enum):
    # 状态值同时作为对外字符串，改名等同破坏接口契约。
    VERIFIED = "VERIFIED"
    PENDING_RESCORE = "PENDING_RESCORE"
    RULE_BASED = "RULE_BASED"
    LIMITED_SAMPLE = "LIMITED_SAMPLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
