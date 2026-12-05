"""认领辅助验证：隐藏特征只经受限库比对，结果一律待人工审核。

安全要点：
1. 不直接读取 data/private/verification.json，全部经 verification_vault 受限库。
2. 对外只返回聚合结果，不返回逐题正确性，也不回显答案。
3. 已归还或已有审核通过申请的物品直接拒绝。
4. 超过尝试上限时记录异常尝试；任何分数都不改变物品状态。
"""
from __future__ import annotations

import os
import re
from datetime import timedelta

try:
    from .common import (
        BusinessError, DATA_LABEL, data_path, ensure_list, get_record,
        next_id, normalize_item_id, now_iso, parse_datetime, require_confirmation,
        run_cli, update_json,
    )
    from .security_policy import append_audit, claim_rules
    from .verification_vault import (
        attempt_stats, evaluate, final_claim, questions_for,
    )
except ImportError:
    from common import (
        BusinessError, DATA_LABEL, data_path, ensure_list, get_record,
        next_id, normalize_item_id, now_iso, parse_datetime, require_confirmation,
        run_cli, update_json,
    )
    from security_policy import append_audit, claim_rules
    from verification_vault import (
        attempt_stats, evaluate, final_claim, questions_for,
    )


def _recent_attempt_count(records: list, found_id: str, moment) -> int:
    """统计同一拾物在窗口期内的验证提交次数；异常时间保守计入。"""
    window = int(claim_rules().get("attempt_window_hours", 24))
    count = 0
    for record in records:
        if str(record.get("found_item_id", "")) != found_id:
            continue
        created = parse_datetime(record.get("created_at")) if record.get("created_at") else None
        if created and moment - created > timedelta(hours=window):
            continue
        count += 1
    return count


def _anomaly_reasons(stats: dict, band: str) -> list[str]:
    rules = claim_rules().get("anomaly_rules", {})
    reasons = []
    if band == "weak":
        reasons.append("weak_band")
    if stats.get("distinct_aliases", 0) >= int(rules.get("alias_threshold", 3)):
        reasons.append("multiple_aliases")
    last = parse_datetime(stats.get("last_attempt_at")) if stats.get("last_attempt_at") else None
    if last is not None:
        gap = (parse_datetime(now_iso()) - last).total_seconds()
        if gap <= float(rules.get("rapid_retry_seconds", 30)):
            reasons.append("rapid_retry")
    return reasons


def verify_claim(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    # 编号在入口统一规范（F001 → F000001）：私有特征查找与尝试次数统计都依赖同一编号，
    # 否则改写编号会绕过同一拾物的 24 小时验证次数限制。
    found_id = normalize_item_id(payload.get("found_item_id", ""))
    lost_id = normalize_item_id(payload.get("lost_item_id", ""))
    if not found_id:
        raise BusinessError("missing_found_item", "认领验证必须提供 found_item_id")
    found_record = get_record("found", found_id, data_mode)
    if found_record.get("status") != "open":
        status_label = {"returned": "已归还", "revoked": "已撤销", "merged": "已合并"}.get(
            str(found_record.get("status")), str(found_record.get("status"))
        )
        raise BusinessError(
            "item_not_claimable",
            f"物品 {found_id} 当前状态为{status_label}，无法发起认领验证；如有疑问请联系校园失物招领工作人员",
        )
    approved = final_claim(found_id, data_mode)
    if approved:
        raise BusinessError(
            "item_not_claimable",
            f"物品 {found_id} 已有审核通过或已完成交接的认领申请（{approved.get('id')}），不得重复提交认领",
        )
    if lost_id:
        get_record("lost", lost_id, data_mode)
    handover_location = os.environ.get(
        "CLAIM_HANDOVER_LOCATION",
        "校园失物招领服务台（具体地点和时间由工作人员确认）",
    ).strip()
    manual_only = False
    try:
        questions = questions_for(found_id, data_mode)
    except BusinessError as exc:
        if exc.code != "verification_not_available":
            raise
        manual_only = True
        questions = {"questions": []}
    supplied = payload.get("answers")
    stats = attempt_stats(found_id, data_mode)
    if manual_only and payload.get("manual_review_requested") is not True:
        return {
            "success": True,
            "status": "manual_verification_required",
            "questions": [],
            "can_submit_manual_review": True,
            "handover_location": handover_location,
            "attempt_limit": stats["attempt_limit"],
            "attempts_used": stats["attempts_used"],
            "remaining_attempts": stats["remaining_attempts"],
            "message": "该拾物未设置私有验证特征，可提交人工核验申请；物品归属与线下交接由工作人员确认。",
            "ownership_determination": "not_determined",
            "detail_visibility": "staff_only",
        }
    if supplied is None and not manual_only:
        return {
            "success": True,
            "status": "verification_required",
            "questions": questions["questions"],
            "attempt_limit": stats["attempt_limit"],
            "attempts_used": stats["attempts_used"],
            "remaining_attempts": stats["remaining_attempts"],
            "message": "请按问题顺序提交 answers；答案只用于内部比对，不写入认领记录，也不会回显。",
            "ownership_determination": "not_determined",
            "detail_visibility": "staff_only",
        }
    if manual_only:
        if supplied not in (None, [], {}):
            raise BusinessError("invalid_answers", "该物品没有线上验证问题，请使用人工核验申请")
        answers = []
    elif isinstance(supplied, dict):
        answers = [str(supplied.get(question, "")) for question in questions["questions"]]
    elif isinstance(supplied, list) and len(supplied) == len(questions["questions"]):
        answers = [str(answer) for answer in supplied]
    else:
        raise BusinessError("invalid_answers", "answers 必须是与问题数量相同的数组，或以问题为键的对象")
    if any(not answer.strip() for answer in answers):
        raise BusinessError("invalid_answers", "所有验证问题均需作答")
    require_confirmation(payload)
    alias = str(payload.get("claimant_alias", "模拟认领人" if data_mode == "test" else "线下认领人")).strip()
    if re.search(r"\d{7,}", alias):
        raise BusinessError("sensitive_data_rejected", "claimant_alias 不能包含疑似电话或证件号码")
    if stats["remaining_attempts"] <= 0:
        append_audit(data_mode, "claim_attempt_blocked", found_item_id=found_id,
                     reason="attempt_limit", claimant_alias=alias,
                     attempts_used=stats["attempts_used"], attempt_limit=stats["attempt_limit"])
        raise BusinessError(
            "verification_attempt_limit_reached",
            f"同一物品在 {stats['attempt_window_hours']} 小时内最多验证 {stats['attempt_limit']} 次，"
            "请稍后再试或联系校园失物招领工作人员",
        )

    detail = (
        {
            "score": None,
            "band": "manual_only",
            "checks": [],
        }
        if manual_only else evaluate(found_id, answers, data_mode)
    )
    timestamp = now_iso()

    def mutate(current):
        records = ensure_list(current, "claims.json")
        used = _recent_attempt_count(records, found_id, parse_datetime(timestamp))
        if used >= stats["attempt_limit"]:
            raise BusinessError(
                "verification_attempt_limit_reached",
                f"同一物品在 {stats['attempt_window_hours']} 小时内最多验证 {stats['attempt_limit']} 次，"
                "请稍后再试或联系校园失物招领工作人员",
            )
        claim_id = next_id(records, "C")
        claim = {
            "id": claim_id,
            "found_item_id": found_id,
            "lost_item_id": lost_id or None,
            "claimant_alias": alias,
            "verification_score": detail["score"],
            "verification_band": detail["band"],
            "checks": detail["checks"],
            "detail_visibility": "staff_only",
            "status": "pending_human_review",
            "ownership_determination": "not_determined",
            "requires_human_confirmation": True,
            "attempt_number": used + 1,
            "manual_handover_required": True,
            "handover_status": "not_completed",
            "created_at": timestamp,
            "data_label": DATA_LABEL if data_mode == "test" else "正式登记数据",
        }
        records.append(claim)
        return records, claim

    claim = update_json(data_path("claims.json", data_mode), [], mutate)
    anomalies = _anomaly_reasons(stats, detail["band"])
    if anomalies:
        append_audit(data_mode, "claim_attempt_flagged", found_item_id=found_id, claim_id=claim["id"],
                     claimant_alias=alias, attempt_number=claim["attempt_number"],
                     anomalies=anomalies, band=detail["band"])
    public_claim = {key: value for key, value in claim.items() if key != "checks"}
    return {
        "success": True,
        "status": "pending_human_review",
        "claim": public_claim,
        "attempts_used": claim["attempt_number"],
        "remaining_attempts": max(0, stats["attempt_limit"] - claim["attempt_number"]),
        "detail_visibility": "staff_only",
        "review_required": True,
        "manual_review_only": manual_only,
        "handover_location": handover_location,
        "message": (
            "该申请没有线上私有特征评分，已转人工核验；物品归属和实际交接由工作人员确认。"
            if manual_only else
            "验证结果仅供工作人员参考；无论分数高低，系统均未认定归属，也不会自动更新归还状态，"
            "实际交接必须由拾取者或校园管理人员确认。"
        ),
    }


if __name__ == "__main__":
    run_cli(verify_claim)
