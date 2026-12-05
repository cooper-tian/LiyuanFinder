"""统计失物/拾物数据，生成 Matplotlib 图表、JSON 与 Markdown 报告。"""
from __future__ import annotations

import os
import tempfile
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

try:
    from .common import (
        BASE_DIR, REPORTS_DIR, BusinessError, data_path, ensure_list,
        load_json, now_iso, parse_datetime, project_path, run_cli, save_json,
    )
except ImportError:
    from common import (
        BASE_DIR, REPORTS_DIR, BusinessError, data_path, ensure_list,
        load_json, now_iso, parse_datetime, project_path, run_cli, save_json,
    )

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

PALETTE = ["#3B82F6", "#14B8A6", "#F59E0B", "#8B5CF6", "#EC4899", "#64748B"]
TIME_PERIODS = (
    ("凌晨（00-06）", 0, 6),
    ("上午（06-12）", 6, 12),
    ("下午（12-18）", 12, 18),
    ("晚间（18-24）", 18, 24),
)
HIGH_SCORE_THRESHOLD = 85
CAMPUS_ORDER = ("粤海校区", "丽湖校区")


def _percent(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator * 100, 2) if denominator else None


def _md_cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip() or "-"


def _fmt_pct(value: float | None) -> str:
    return "无法计算（无有效样本）" if value is None else f"{value:.2f}%"


def _fmt_hours(hours: float | None) -> str:
    if hours is None:
        return "无法计算（缺少有效归还时间）"
    return f"{hours:.2f} 小时（约 {hours / 24:.2f} 天）"


def _short_md_path(path: Path) -> str:
    return path.relative_to(BASE_DIR).as_posix()


def _atomic_save_figure(figure, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(suffix=".png", dir=path.parent)
    os.close(descriptor)
    try:
        figure.savefig(temporary_name, dpi=150, bbox_inches="tight", facecolor="white")
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(suffix=".md", dir=path.parent)
    os.close(descriptor)
    try:
        Path(temporary_name).write_text(content, encoding="utf-8")
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _empty_axis(axis, message: str = "暂无数据") -> None:
    axis.text(0.5, 0.5, message, ha="center", va="center", fontsize=13, color="#64748B")
    axis.set_xticks([])
    axis.set_yticks([])


def _style_axis(axis) -> None:
    axis.spines[["top", "right"]].set_visible(False)
    axis.grid(axis="y", alpha=0.2)


def _integer_ticks(axis, name: str = "y") -> None:
    getattr(axis, f"{name}axis").set_major_locator(MaxNLocator(integer=True))


def _build_charts(stem: str, stats: dict) -> dict:
    paths = {
        "categories": REPORTS_DIR / f"{stem}_categories.png",
        "locations": REPORTS_DIR / f"{stem}_locations.png",
        "daily": REPORTS_DIR / f"{stem}_daily.png",
        "returns": REPORTS_DIR / f"{stem}_returns.png",
        "campuses": REPORTS_DIR / f"{stem}_campuses.png",
    }

    figure, axis = plt.subplots(figsize=(9, 5.5))
    items = list(stats["lost_category_counts"].items())
    if items:
        labels = [item[0] for item in items]
        values = [item[1] for item in items]
        bars = axis.bar(labels, values, color=PALETTE[0])
        axis.bar_label(bars, padding=2)
        axis.set_ylabel("失物记录数")
        axis.tick_params(axis="x", rotation=25)
        for label in axis.get_xticklabels():
            label.set_ha("right")
        _integer_ticks(axis, "y")
        axis.margins(y=0.12)
    else:
        _empty_axis(axis, "暂无失物类别数据")
    axis.set_title("物品类别分布（失物）", fontsize=15, fontweight="bold")
    _style_axis(axis)
    figure.tight_layout()
    _atomic_save_figure(figure, paths["categories"])
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(9, 6))
    items = list(stats["lost_location_counts"].items())[:8]
    if items:
        labels = [item[0] for item in items][::-1]
        values = [item[1] for item in items][::-1]
        bars = axis.barh(labels, values, color=PALETTE[1])
        axis.bar_label(bars, padding=2)
        axis.set_xlabel("失物记录数")
        _integer_ticks(axis, "x")
        axis.margins(x=0.12)
    else:
        _empty_axis(axis, "暂无失物地点数据")
    axis.set_title("校园失物高发地点（前 8 位）", fontsize=15, fontweight="bold")
    _style_axis(axis)
    axis.grid(axis="x", alpha=0.2)
    axis.grid(axis="y", visible=False)
    figure.tight_layout()
    _atomic_save_figure(figure, paths["locations"])
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(10, 5.5))
    daily = sorted(stats["daily_lost_counts"].items())
    if daily:
        dates = [item[0] for item in daily]
        values = [item[1] for item in daily]
        axis.plot(dates, values, color=PALETTE[2], marker="o", linewidth=2)
        axis.fill_between(dates, values, color=PALETTE[2], alpha=0.12)
        axis.set_ylabel("失物记录数")
        axis.set_ylim(0, max(values) + 1)
        _integer_ticks(axis, "y")
        if len(dates) > 10:
            axis.tick_params(axis="x", rotation=45)
            for label in axis.get_xticklabels():
                label.set_ha("right")
    else:
        _empty_axis(axis, "暂无失物日期数据")
    axis.set_title("每日失物数量", fontsize=15, fontweight="bold")
    _style_axis(axis)
    figure.tight_layout()
    _atomic_save_figure(figure, paths["daily"])
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(7, 6))
    returned = stats["return_stats"]["returned_found_count"]
    total = stats["return_stats"]["found_total"]
    if total:
        labels = ["已归还", "未归还"]
        values = [returned, total - returned]
        colors = [PALETTE[1], "#CBD5E1"]
        axis.pie(
            values, labels=labels, autopct="%1.1f%%", colors=colors,
            startangle=90, counterclock=False,
            wedgeprops={"edgecolor": "white", "linewidth": 2},
        )
    else:
        _empty_axis(axis, "暂无拾物记录，无法计算归还率")
    axis.set_title("物品归还情况（拾物）", fontsize=15, fontweight="bold")
    figure.tight_layout()
    _atomic_save_figure(figure, paths["returns"])
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(8, 5.5))
    campus_counts = stats["lost_campus_counts"]
    labels = list(CAMPUS_ORDER) + [key for key in campus_counts if key not in CAMPUS_ORDER]
    values = [campus_counts.get(label, 0) for label in labels]
    if any(values):
        bars = axis.bar(labels, values, color=[PALETTE[3], PALETTE[4], PALETTE[5]][:len(labels)])
        axis.bar_label(bars, padding=2)
        axis.set_ylabel("失物记录数")
        _integer_ticks(axis, "y")
        axis.margins(y=0.12)
    else:
        _empty_axis(axis, "暂无校区失物数据")
    axis.set_title("校区失物数量对比", fontsize=15, fontweight="bold")
    _style_axis(axis)
    figure.tight_layout()
    _atomic_save_figure(figure, paths["campuses"])
    plt.close(figure)

    return paths


def _build_overview(stem: str, stats: dict) -> Path:
    path = REPORTS_DIR / f"{stem}.png"
    figure, axes = plt.subplots(2, 3, figsize=(17, 11))
    figure.suptitle("荔园寻物通：校园失物招领统计分析", fontsize=20, fontweight="bold", y=0.985)
    figure.text(
        0.5, 0.935,
        f"数据：{stats['data_mode_label']}｜失物 {stats['totals']['lost']} 条，拾物 {stats['totals']['found']} 条"
        f"｜生成于 {stats['generated_at']}",
        ha="center", fontsize=10,
    )

    category_items = list(stats["lost_category_counts"].items())
    if category_items:
        axes[0, 0].bar([item[0] for item in category_items], [item[1] for item in category_items], color=PALETTE[0])
        axes[0, 0].tick_params(axis="x", rotation=25)
        for label in axes[0, 0].get_xticklabels():
            label.set_ha("right")
        _integer_ticks(axes[0, 0], "y")
        axes[0, 0].margins(y=0.12)
    else:
        _empty_axis(axes[0, 0])
    axes[0, 0].set_title("物品类别分布（失物）")
    axes[0, 0].set_ylabel("记录数")
    _style_axis(axes[0, 0])

    location_items = list(stats["lost_location_counts"].items())[:8]
    if location_items:
        axes[0, 1].barh(
            [item[0] for item in location_items][::-1],
            [item[1] for item in location_items][::-1],
            color=PALETTE[1],
        )
        axes[0, 1].set_xlabel("记录数")
        _integer_ticks(axes[0, 1], "x")
        axes[0, 1].margins(x=0.12)
    else:
        _empty_axis(axes[0, 1])
    axes[0, 1].set_title("高发地点（前 8 位）")
    _style_axis(axes[0, 1])

    daily = sorted(stats["daily_lost_counts"].items())
    if daily:
        axes[0, 2].plot([item[0] for item in daily], [item[1] for item in daily],
                        color=PALETTE[2], marker="o", linewidth=2)
        axes[0, 2].set_ylim(0, max(item[1] for item in daily) + 1)
        _integer_ticks(axes[0, 2], "y")
        if len(daily) > 8:
            axes[0, 2].tick_params(axis="x", rotation=45)
    else:
        _empty_axis(axes[0, 2])
    axes[0, 2].set_title("每日失物数量")
    axes[0, 2].set_ylabel("记录数")
    _style_axis(axes[0, 2])

    returned = stats["return_stats"]["returned_found_count"]
    total = stats["return_stats"]["found_total"]
    if total:
        axes[1, 0].pie(
            [returned, total - returned], labels=["已归还", "未归还"],
            autopct="%1.1f%%", colors=[PALETTE[1], "#CBD5E1"], startangle=90,
            wedgeprops={"edgecolor": "white", "linewidth": 2},
        )
    else:
        _empty_axis(axes[1, 0])
    axes[1, 0].set_title("物品归还情况（拾物）")

    campus_counts = stats["lost_campus_counts"]
    labels = list(CAMPUS_ORDER) + [key for key in campus_counts if key not in CAMPUS_ORDER]
    values = [campus_counts.get(label, 0) for label in labels]
    if any(values):
        axes[1, 1].bar(labels, values, color=PALETTE[3])
        _integer_ticks(axes[1, 1], "y")
        axes[1, 1].margins(y=0.12)
    else:
        _empty_axis(axes[1, 1])
    axes[1, 1].set_title("校区失物数量对比")
    axes[1, 1].set_ylabel("记录数")
    _style_axis(axes[1, 1])

    axes[1, 2].axis("off")
    summary_lines = [
        ("失物记录", f"{stats['totals']['lost']} 条"),
        ("拾物记录", f"{stats['totals']['found']} 条"),
        ("归还率", _fmt_pct(stats["return_stats"]["return_rate_percent"])),
        ("平均找回时间", _fmt_hours(stats["return_stats"]["average_recovery_hours"])),
        ("候选匹配通知", f"{stats['match_stats']['notification_count']} 条"),
        ("数据性质", stats["data_mode_label"]),
    ]
    axes[1, 2].text(0.02, 0.95, "核心指标", fontsize=15, fontweight="bold", va="top")
    for index, (label, value) in enumerate(summary_lines):
        axes[1, 2].text(0.02, 0.84 - index * 0.13, f"{label}：{value}", fontsize=11, va="top")

    figure.tight_layout(rect=[0, 0.02, 1, 0.92])
    _atomic_save_figure(figure, path)
    plt.close(figure)
    return path


def _suggestions(stats: dict) -> list[str]:
    suggestions: list[str] = []
    lost_total = stats["totals"]["lost"]
    if not lost_total:
        return ["当前没有失物记录，暂无法提出有针对性的管理建议；建议先完成登记并持续积累数据。"]

    categories = list(stats["lost_category_counts"].items())
    if categories:
        name, count = categories[0]
        share = _percent(count, lost_total)
        if count >= 2 and share is not None and share >= 20:
            suggestions.append(
                f"失物相对集中在「{name}」类（{count} 条，占失物记录 {share:.1f}%），"
                "建议在该类物品常见使用区域设置保管提示和登记二维码。"
            )
        else:
            suggestions.append("失物类别分布较分散且样本量小，暂不判断主要失物类别，建议继续积累登记数据。")
    locations = list(stats["lost_location_counts"].items())
    if locations:
        name, count = locations[0]
        location_share = _percent(count, lost_total)
        if count >= 2 and location_share is not None and location_share >= 20:
            suggestions.append(
                f"「{name}」是失物相对集中地点（{count} 条），建议增设醒目招领入口、加强巡查或安排固定值班点。"
            )
        else:
            suggestions.append("失物地点分布较分散且样本量小，暂不判断高发地点，建议继续积累登记数据。")
    periods = sorted(stats["lost_period_counts"].items(), key=lambda item: item[1], reverse=True)
    if periods and periods[0][1] >= 2:
        name, count = periods[0]
        suggestions.append(
            f"失物相对高发时段为「{name}」（{count} 条），可在该时段通过广播、公众号或现场提示加强宣传。"
        )
    else:
        suggestions.append("各时段失物数量接近且样本量小，暂不判断高发时段。")

    return_stats = stats["return_stats"]
    rate = return_stats["return_rate_percent"]
    if rate is not None:
        if rate < 30:
            suggestions.append(
                f"当前拾物归还率为 {rate:.2f}%，处于较低水平，建议缩短匹配通知的核查周期并明确认领指引。"
            )
        elif rate >= 70:
            suggestions.append(
                f"当前拾物归还率为 {rate:.2f}%，整体较高，建议保持现有登记、匹配和交接流程。"
            )
        else:
            suggestions.append(
                f"当前拾物归还率为 {rate:.2f}%，仍有提升空间，建议对高分候选及时安排人工核查。"
            )

    average_hours = return_stats["average_recovery_hours"]
    if average_hours is None:
        suggestions.append(
            "归还时间数据不足：建议工作人员在确认交接时补充 `returned_at` 或更新的 `updated_at`，"
            "以便后续计算平均找回时间。"
        )
    elif average_hours > 72:
        suggestions.append(
            f"平均找回时间约 {average_hours:.1f} 小时，建议对超过 72 小时仍未交接的高分候选进行回访。"
        )

    high_score = stats["match_stats"]["high_score_count"]
    if high_score:
        suggestions.append(
            f"已有 {high_score} 条高分候选匹配（≥{HIGH_SCORE_THRESHOLD} 分）等待人工核查，"
            "建议优先处理，但不得仅凭分数确认归属。"
        )
    return suggestions


def _limitations(stats: dict) -> list[str]:
    limitations = []
    if stats["data_mode"] == "test":
        limitations.append("本报告使用明确标注的模拟数据，仅用于功能验证，不代表深圳大学真实失物情况。")
    else:
        limitations.append("本报告仅基于当前系统已登记的记录，不代表深圳大学全校真实情况。")
    if stats["totals"]["lost"] < 10:
        limitations.append(f"失物样本仅 {stats['totals']['lost']} 条，类别、地点和时段分布可能不稳定。")
    if stats["totals"]["lost"] == 0:
        limitations.append("没有失物记录，类别、校区、地点和时段统计均不可用。")
    if stats["totals"]["found"] == 0:
        limitations.append("没有拾物记录，归还率无法计算。")
    if stats["return_stats"]["returned_found_count"] == 0 and stats["totals"]["found"]:
        limitations.append("尚无已归还拾物记录，归还率为 0%，但不代表真实归还能力。")
    if stats["return_stats"]["missing_recovery_time_count"]:
        limitations.append(
            f"{stats['return_stats']['missing_recovery_time_count']} 条已归还记录缺少有效归还时间，"
            "未计入平均找回时间。"
        )
    if stats["data_quality"]["missing_event_time"]:
        limitations.append(
            f"{stats['data_quality']['missing_event_time']} 条记录缺少事件时间，未参与时段和每日统计。"
        )
    if stats["match_stats"]["notification_count"] == 0:
        limitations.append("当前没有候选匹配通知，匹配成功情况不足以评估。")
    limitations.append("匹配通知和辅助验证分数只用于候选排序，均不代表物品归属已确认。")
    return limitations


def _build_markdown(stats: dict, chart_paths: dict) -> str:
    mode = stats["data_mode"]
    lines = [
        "# 荔园寻物通：校园失物招领数据分析报告",
        "",
        f"- 生成时间：{stats['generated_at']}",
        f"- 数据模式：`{mode}`（{stats['data_mode_label']}）",
        f"- 数据规模：失物 {stats['totals']['lost']} 条，拾物 {stats['totals']['found']} 条",
        "",
    ]
    if mode == "test":
        lines += [
            "> **模拟数据声明**：本报告基于 `tests/data/` 中明确标注的模拟数据生成，"
            "仅用于功能验证，**不代表深圳大学真实失物情况，不得引用为真实统计结果**。",
            "",
        ]
    else:
        lines += [
            "> **数据范围说明**：本报告仅基于当前系统已登记的正式记录，"
            "不代表深圳大学全校真实情况。",
            "",
        ]

    lines += [
        "## 一、核心指标",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 失物记录 | {stats['totals']['lost']} 条 |",
        f"| 拾物记录 | {stats['totals']['found']} 条 |",
        f"| 拾物归还率 | {_fmt_pct(stats['return_stats']['return_rate_percent'])} |",
        f"| 失物找回率（辅助口径） | {_fmt_pct(stats['return_stats']['lost_recovery_rate_percent'])} |",
        f"| 平均找回时间 | {_fmt_hours(stats['return_stats']['average_recovery_hours'])} |",
        f"| 有效归还时间样本 | {stats['return_stats']['valid_recovery_samples']} 条 |",
        f"| 候选匹配通知 | {stats['match_stats']['notification_count']} 条 |",
        f"| 高分候选（≥{HIGH_SCORE_THRESHOLD} 分） | {stats['match_stats']['high_score_count']} 条 |",
        "",
        "归还率口径：已归还拾物数 ÷ 拾物记录总数；失物找回率为已标记归还的失物数 ÷ 失物记录总数，仅作辅助参考。",
        "",
        "## 二、失物类别分布",
        "",
        f"![物品类别分布]({chart_paths['categories'].name})",
        "",
        "| 类别 | 失物数量 | 占失物比例 |",
        "|---|---:|---:|",
    ]
    lost_total = stats["totals"]["lost"]
    if stats["lost_category_counts"]:
        for name, count in stats["lost_category_counts"].items():
            lines.append(f"| {_md_cell(name)} | {count} | {_fmt_pct(_percent(count, lost_total))} |")
    else:
        lines.append("| 暂无数据 | 0 | - |")

    lines += [
        "",
        "## 三、校区失物数量",
        "",
        f"![校区失物数量对比]({chart_paths['campuses'].name})",
        "",
        "| 校区 | 失物数量 | 占失物比例 |",
        "|---|---:|---:|",
    ]
    if stats["lost_campus_counts"]:
        for name, count in stats["lost_campus_counts"].items():
            lines.append(f"| {_md_cell(name)} | {count} | {_fmt_pct(_percent(count, lost_total))} |")
    else:
        lines.append("| 暂无数据 | 0 | - |")

    lines += [
        "",
        "## 四、失物高发地点",
        "",
        f"![校园失物高发地点]({chart_paths['locations'].name})",
        "",
        "| 排名 | 地点 | 失物数量 |",
        "|---:|---|---:|",
    ]
    if stats["lost_location_counts"]:
        for index, (name, count) in enumerate(list(stats["lost_location_counts"].items())[:8], start=1):
            lines.append(f"| {index} | {_md_cell(name)} | {count} |")
    else:
        lines.append("| - | 暂无数据 | 0 |")

    lines += [
        "",
        "## 五、失物时段与每日趋势",
        "",
        f"![每日失物数量]({chart_paths['daily'].name})",
        "",
        "| 时段 | 失物数量 |",
        "|---|---:|",
    ]
    for name, _start, _end in TIME_PERIODS:
        lines.append(f"| {name} | {stats['lost_period_counts'].get(name, 0)} |")

    lines += [
        "",
        "## 六、物品归还情况",
        "",
        f"![物品归还情况]({chart_paths['returns'].name})",
        "",
        "| 状态 | 拾物数量 |",
        "|---|---:|",
        f"| 已归还 | {stats['return_stats']['returned_found_count']} |",
        f"| 未归还（含开放、已撤销等） | {stats['return_stats']['found_total'] - stats['return_stats']['returned_found_count']} |",
        f"| 合计 | {stats['return_stats']['found_total']} |",
        "",
        f"- 归还率：{_fmt_pct(stats['return_stats']['return_rate_percent'])}",
        f"- 平均找回时间：{_fmt_hours(stats['return_stats']['average_recovery_hours'])}",
        f"- 缺少有效归还时间的已归还记录：{stats['return_stats']['missing_recovery_time_count']} 条",
        "",
        "## 七、匹配成功情况（系统候选）",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
        f"| 候选匹配通知总数 | {stats['match_stats']['notification_count']} |",
        f"| 高分候选（≥{HIGH_SCORE_THRESHOLD} 分） | {stats['match_stats']['high_score_count']} |",
        f"| 待人工核查通知 | {stats['match_stats']['pending_review_count']} |",
        f"| 涉及失物编号数 | {stats['match_stats']['unique_lost_count']} |",
        f"| 涉及拾物编号数 | {stats['match_stats']['unique_found_count']} |",
        "",
        "说明：匹配通知仅表示系统找到候选记录，**不代表物品归属已确认**；最终归属须由人工核验。",
        "",
        "## 八、管理建议",
        "",
    ]
    for index, suggestion in enumerate(stats["suggestions"], start=1):
        lines.append(f"{index}. {suggestion}")

    lines += ["", "## 九、数据局限", ""]
    for limitation in stats["limitations"]:
        lines.append(f"- {limitation}")

    lines += [
        "",
        "## 十、隐私与口径说明",
        "",
        "- 报告仅展示聚合统计，不包含联系人、联系方式或隐藏验证信息。",
        "- 事件时间缺失的记录不参与时段和每日统计；归还时间缺失的记录不参与平均找回时间。",
        "- 所有比例均基于当前本地记录计算，样本变化后结果会随之变化。",
        "",
    ]
    return "\n".join(lines)


def analyze_items(payload: dict) -> dict:
    data_mode = payload.get("data_mode", "formal")
    lost = ensure_list(load_json(data_path("lost_items.json", data_mode), []), "lost_items.json")
    found = ensure_list(load_json(data_path("found_items.json", data_mode), []), "found_items.json")
    notifications = ensure_list(load_json(data_path("notifications.json", data_mode), []), "notifications.json")
    records = lost + found

    output_name = str(payload.get("output_name", f"item_analysis_{data_mode}.png"))
    if Path(output_name).name != output_name or not output_name.lower().endswith(".png"):
        raise BusinessError("invalid_output_name", "output_name 必须是不含路径的 PNG 文件名")
    overview_path = project_path(REPORTS_DIR / output_name)
    try:
        overview_path.relative_to(REPORTS_DIR)
    except ValueError as exc:
        raise BusinessError("invalid_output_path", "报告只能写入 reports/ 目录") from exc
    stem = overview_path.stem
    json_path = overview_path.with_suffix(".json")
    markdown_path = overview_path.with_suffix(".md")

    lost_categories = Counter(record.get("category") or "未分类" for record in lost)
    lost_campuses = Counter(record.get("location", {}).get("campus") or "未知校区" for record in lost)
    lost_locations = Counter(
        f"{record.get('location', {}).get('campus', '未知校区')}·{record.get('location', {}).get('place', '未知地点')}"
        for record in lost
    )
    lost_periods = Counter({name: 0 for name, _start, _end in TIME_PERIODS})
    daily_lost = Counter()
    hour_counts = Counter()
    missing_event_time = 0
    for record in records:
        event_time = parse_datetime(record.get("event_time")) if record.get("event_time") else None
        if not event_time:
            missing_event_time += 1
            continue
        hour_counts[event_time.hour] += 1
    for record in lost:
        event_time = parse_datetime(record.get("event_time")) if record.get("event_time") else None
        if not event_time:
            continue
        daily_lost[event_time.date().isoformat()] += 1
        for name, start, end in TIME_PERIODS:
            if start <= event_time.hour < end:
                lost_periods[name] += 1
                break

    found_status = Counter(record.get("status") or "未知" for record in found)
    returned_found = [record for record in found if record.get("status") == "returned"]
    returned_lost = [record for record in lost if record.get("status") == "returned"]
    recovery_hours: list[float] = []
    missing_recovery_time = 0
    for record in returned_found:
        start = parse_datetime(record.get("event_time")) or parse_datetime(record.get("created_at"))
        end = parse_datetime(record.get("returned_at")) if record.get("returned_at") else None
        if end is None:
            created = parse_datetime(record.get("created_at")) if record.get("created_at") else None
            updated = parse_datetime(record.get("updated_at")) if record.get("updated_at") else None
            if updated and created and updated > created:
                end = updated
        if start and end and end >= start:
            recovery_hours.append((end - start).total_seconds() / 3600)
        else:
            missing_recovery_time += 1
    average_recovery_hours = round(sum(recovery_hours) / len(recovery_hours), 2) if recovery_hours else None

    high_score = []
    pending_review = 0
    for notification in notifications:
        try:
            score = float(notification.get("match_score", 0))
        except (TypeError, ValueError):
            score = 0.0
        if score >= HIGH_SCORE_THRESHOLD:
            high_score.append(notification)
        if notification.get("status") == "pending_human_review":
            pending_review += 1

    stats = {
        "totals": {"lost": len(lost), "found": len(found), "all": len(records)},
        "lost_category_counts": dict(lost_categories.most_common()),
        "lost_campus_counts": dict(lost_campuses.most_common()),
        "lost_location_counts": dict(lost_locations.most_common()),
        "lost_period_counts": dict(lost_periods),
        "daily_lost_counts": dict(sorted(daily_lost.items())),
        "found_status_counts": dict(found_status.most_common()),
        "return_stats": {
            "found_total": len(found),
            "returned_found_count": len(returned_found),
            "return_rate_percent": _percent(len(returned_found), len(found)),
            "lost_total": len(lost),
            "lost_recovered_count": len(returned_lost),
            "lost_recovery_rate_percent": _percent(len(returned_lost), len(lost)),
            "average_recovery_hours": average_recovery_hours,
            "average_recovery_days": round(average_recovery_hours / 24, 2) if average_recovery_hours is not None else None,
            "valid_recovery_samples": len(recovery_hours),
            "missing_recovery_time_count": missing_recovery_time,
            "basis": "归还率 = 已归还拾物数 ÷ 拾物记录总数",
        },
        "match_stats": {
            "notification_count": len(notifications),
            "high_score_threshold": HIGH_SCORE_THRESHOLD,
            "high_score_count": len(high_score),
            "pending_review_count": pending_review,
            "unique_lost_count": len({n.get("lost_item_id") for n in notifications if n.get("lost_item_id")}),
            "unique_found_count": len({n.get("found_item_id") for n in notifications if n.get("found_item_id")}),
            "note": "候选匹配通知与分数不代表物品归属已确认，最终须人工核验。",
        },
        "data_quality": {
            "missing_event_time": missing_event_time,
            "missing_recovery_time": missing_recovery_time,
        },
    }
    stats["data_mode"] = data_mode
    stats["data_mode_label"] = "模拟数据（仅用于功能验证）" if data_mode == "test" else "正式登记数据"
    stats["generated_at"] = now_iso()
    stats["suggestions"] = _suggestions(stats)
    stats["limitations"] = _limitations(stats)

    chart_paths = _build_charts(stem, stats)
    overview_path = _build_overview(stem, stats)
    markdown = _build_markdown(stats, chart_paths)
    _atomic_write_text(markdown_path, markdown)

    report = {
        "success": True,
        "status": "completed",
        "data_mode": data_mode,
        "data_mode_label": stats["data_mode_label"],
        "generated_at": stats["generated_at"],
        "totals": stats["totals"],
        "category_counts": dict(Counter(record.get("category") or "未分类" for record in records).most_common()),
        "location_counts": dict(Counter(
            f"{record.get('location', {}).get('campus', '未知校区')}·{record.get('location', {}).get('place', '未知地点')}"
            for record in records
        ).most_common()),
        "campus_counts": dict(Counter(
            record.get("location", {}).get("campus") or "未知校区" for record in records
        ).most_common()),
        "hour_counts": {str(hour): hour_counts.get(hour, 0) for hour in range(24)},
        "lost_category_counts": stats["lost_category_counts"],
        "lost_campus_counts": stats["lost_campus_counts"],
        "lost_location_counts": stats["lost_location_counts"],
        "lost_period_counts": stats["lost_period_counts"],
        "daily_lost_counts": stats["daily_lost_counts"],
        "found_status_counts": stats["found_status_counts"],
        "return_stats": stats["return_stats"],
        "match_stats": stats["match_stats"],
        "data_quality": stats["data_quality"],
        "suggestions": stats["suggestions"],
        "limitations": stats["limitations"],
        "chart_path": _short_md_path(overview_path),
        "chart_paths": {key: _short_md_path(value) for key, value in chart_paths.items()},
        "markdown_path": _short_md_path(markdown_path),
        "note": "统计基于当前本地数据；测试模式仅包含明确标注的模拟数据，不代表深圳大学真实情况。",
    }
    save_json(json_path, report)
    return {
        **report,
        "report_path": _short_md_path(json_path),
        "message": "统计 JSON、Markdown 报告和 6 张 PNG（5 张分图 + 1 张总览）已生成。",
    }


if __name__ == "__main__":
    run_cli(analyze_items)
