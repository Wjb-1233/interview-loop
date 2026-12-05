"""Validate role-specific assessment against this attempt's rubric and quotes."""
import copy
import re


def _verified_evidence(draft: dict, by_round: dict, matched: set) -> list[dict]:
    """只保留逐字出现在对应回答里的引用。"""
    # 先取出草稿里的引用列表，非列表一律当空处理，避免脏结构抛错。
    raw_evidence = draft.get("evidence") if isinstance(draft.get("evidence"), list) else []
    # 只收集通过逐字校验的引用。
    evidence = []
    # 最多看前 4 条引用，防止证据过多挤占测评快照。
    for item in raw_evidence[:4]:
        # 非字典项直接跳过。
        if not isinstance(item, dict):
            continue
        # 取引用声明的轮次与引用文本，下面做三重校验。
        turn = by_round.get(item.get("roundNo"))
        quote = item.get("quote")
        # 轮次确实被考察过、引用够长、且逐字出现在该轮回答里，三者同时满足才算有效证据。
        if turn and turn.round_no in matched and isinstance(quote, str) and len(quote.strip()) >= 4 and quote in turn.answer.content:
            # 带上回答消息 id，前端可据此定位原文。
            evidence.append({"roundNo": turn.round_no, "quote": quote[:500], "answerMessageId": turn.answer.id})
    return evidence


def _competency_status(draft: dict, matched: set, evidence: list, missing: list, technical_checks: list) -> str:
    # 条件锁：有证据但专业核查把相关轮次标为错误或不确定时，一律降级为 UNCERTAIN。
    if evidence and any(isinstance(check, dict) and check.get("verdict") in {"ERROR", "UNCERTAIN"}
                        and check.get("roundNo") in matched for check in technical_checks):
        return "UNCERTAIN"
    # 证据存在但模型自评不确定，同样保持 UNCERTAIN。
    if evidence and draft.get("status") == "UNCERTAIN":
        return "UNCERTAIN"
    # 证据齐全、无缺失要点且模型判定已展示，才认可 DEMONSTRATED。
    if evidence and not missing and draft.get("status") == "DEMONSTRATED":
        return "DEMONSTRATED"
    # 其余情况：从未考察过为 NOT_COVERED，考察过但依据不足为 LIMITED。
    return "NOT_COVERED" if not matched else "LIMITED"


def _matrix_entry(criterion: dict, context: dict, trace: list, turns: list, by_round: dict, payload) -> dict:
    # 按能力项的题目正则匹配出相关轮次，构成该项的可引用范围。
    matched = {turn.round_no for turn in turns if re.search(criterion.get("match", "^$"), turn.question.content)}
    # 把证据链里已标注的轮次并入范围，避免漏掉人工确认过的证据。
    matched.update(item["roundNo"] for item in trace if item.get("criterionId") == criterion["id"])
    # 取模型对本项的原稿，缺省空字典，后续只信任经过校验的部分。
    draft = next((item for item in payload.professional_matrix if isinstance(item, dict) and item.get("competencyId") == criterion["id"]), {})
    # 过滤出逐字可核对的引用，其余一律不采信。
    evidence = _verified_evidence(draft, by_round, matched)
    # 评分要点来自 rubric，不由模型自定。
    points = criterion["points"]
    # 模型自报的达成要点，非列表按空处理。
    raw_points = draft.get("metPoints") if isinstance(draft.get("metPoints"), list) else []
    # 没有有效证据时要点一律不认，防止模型空口宣称达成。
    met = [point for point in points if point in raw_points] if evidence else []
    # 差集即未覆盖要点，供前端展示缺口。
    missing = [point for point in points if point not in met]
    # 依据证据、核查结果与考察范围推导最终状态。
    status = _competency_status(draft, matched, evidence, missing, payload.technical_checks)
    # 没有证据就不采用模型理由，避免无据解释。
    reason = draft.get("reason") if evidence else None
    # 输出结构化结论；无证据时给出“尚未考察/仍需补充依据”的通用说明。
    return {"competencyId": criterion["id"], "name": criterion["name"], "status": status,
            "expectedPoints": points, "metPoints": met, "missingPoints": missing,
            "evidence": evidence, "reason": str(reason)[:600] if reason else ("本场尚未考察这一项。" if not matched else "已有相关回答，仍需补充可核对的专业要点依据。"),
            "rubricVersion": criterion.get("version", context.get("version", "v1")),
            "reviewed": bool(criterion.get("reviewed", False)), "referenceUrl": criterion.get("referenceUrl")}


def _transfer_result(transfer: dict, matrix: list, turns: list, conflicts: list) -> str:
    # 取出结论要考察的能力项在矩阵中的结果。
    target = [item for item in matrix if item["competencyId"] in transfer.get("competencies", [])]
    # 样本不足两轮时任何迁移结论都不可靠，直接判样本不足。
    if len(turns) < 2:
        return "INSUFFICIENT_SAMPLE"
    # 存在评分矛盾时挂起结论，等人工复核，不给判定。
    if conflicts:
        return "AWAITING_REVIEW"
    # 所有目标能力项都达到 DEMONSTRATED 才算独立应用。
    if target and all(item["status"] == "DEMONSTRATED" for item in target):
        return "INDEPENDENT_APPLICATION"
    # 其余情况判为需要练习。
    return "NEEDS_PRACTICE"


def assessment_snapshot(payload, training, turns, conflicts, model: str) -> dict:
    # 延迟导入，避免与 standards 模块形成循环依赖。
    from app.features.evaluations.standards import standard_metadata
    # 取本次测评上下文（rubric、证据链等），为空时退化为空字典。
    context = training.assessment_context or {}
    # 证据链随快照原样带出，供前端回到原文核对。
    trace = context.get("evidenceTrace", [])
    # 轮次索引，供引用逐字校验快速定位回答原文。
    by_round = {turn.round_no: turn for turn in turns}
    # 逐条能力项生成评分矩阵。
    matrix = [_matrix_entry(criterion, context, trace, turns, by_round, payload) for criterion in context.get("criteria", [])]
    # 深拷贝迁移配置，避免写结论时改动调用方持有的上下文对象。
    transfer = copy.deepcopy(context.get("transfer"))
    # 仅当上下文声明了迁移目标时才补结论。
    if transfer:
        # 结论由矩阵状态与冲突情况推导，不沿用历史分数。
        transfer["result"] = _transfer_result(transfer, matrix, turns, conflicts)
        # 记录实际答题轮数，前端据此判断样本是否足够。
        transfer["answeredRounds"] = len(turns)
        # 明确迁移结论只针对本次新题，不与原题分数连线。
        transfer["note"] = "仅针对本次新题与参考要点的模型判断，不与原题分数直接连线。"
    return {"version": context.get("version", "interview-2026-11-v1"), "model": model,
            "scoringStandard": standard_metadata(context),
            "rubricVersion": context.get("rubricVersion", "legacy"), "purpose": context.get("purpose", "PRACTICE"),
            "hintUses": int(context.get("hintUses", 0)), "professionalMatrix": matrix,
            "evidenceTrace": copy.deepcopy(trace), "consistencyConflicts": conflicts,
            "transfer": transfer}
