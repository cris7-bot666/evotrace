"""matplotlib 可视化：把 evotrace.db 中的演化统计渲染为论文用 PNG 图。

配色遵循经过色觉障碍（CVD）可分辨性校验的 8 色分类调色板（固定顺序，
不循环使用），状态色仅用于「通过 / 违规」。图表为静态印刷图，所有图的
底层数据均随结果目录以 CSV 表格形式一并提供。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from . import metrics  # noqa: E402

# 已通过 validate_palette.js 校验的分类调色板（light 模式，白色画布）
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXT = "#191919"
TEXT2 = "#666666"
GRID = "#e3e3e3"
STATUS_GOOD = "#0aac23"
STATUS_CRITICAL = "#dc3c3d"
STATUS_NEUTRAL = "#9a9a9a"

# 固定「实体 -> 颜色」映射（在所有图中保持一致）
TYPE_ORDER = ["bugfix", "feature", "refactor", "docs", "tests", "chore", "other", "release"]
TYPE_ZH = {
    "bugfix": "缺陷修复", "feature": "新功能", "refactor": "重构/清理", "docs": "文档",
    "tests": "测试", "chore": "工程杂项", "other": "其他", "release": "版本发布",
}
TYPE_COLOR = {t: PALETTE[i] for i, t in enumerate(TYPE_ORDER)}

BREAKING_ORDER = [
    "removed", "moved", "renamed", "param_removed", "param_renamed",
    "required_param_added", "default_removed", "param_kind_changed",
]
BREAKING_ZH = {
    "removed": "公开函数被移除", "moved": "公开函数被搬移", "renamed": "公开函数被改名",
    "param_removed": "删除参数", "param_renamed": "参数改名",
    "required_param_added": "新增必填参数", "default_removed": "移除参数默认值",
    "param_kind_changed": "参数种类变化",
}
BREAKING_COLOR = {k: PALETTE[i] for i, k in enumerate(BREAKING_ORDER)}


def setup_style() -> None:
    plt.rcParams.update({
        "font.sans-serif": ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"],
        "axes.unicode_minus": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "axes.edgecolor": "#bdbdbd",
        "axes.labelcolor": TEXT,
        "axes.titlecolor": TEXT,
        "xtick.color": TEXT2,
        "ytick.color": TEXT2,
        "text.color": TEXT,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.axisbelow": True,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "font.size": 10,
        "axes.titlesize": 11.5,
        "axes.labelsize": 10,
        "legend.frameon": False,
        "savefig.bbox": "tight",
    })


def _save(fig, out_dir: Path, name: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    fig.savefig(path, dpi=200, facecolor="white")
    plt.close(fig)
    return path


def _clean(ax, grid_axis: str = "y") -> None:
    ax.grid(axis=grid_axis)
    ax.grid(axis="x" if grid_axis == "y" else "y", visible=False)


# --------------------------------------------------------------------------- #
# 图 1 年度提交活动与贡献者规模
# --------------------------------------------------------------------------- #
def fig_commit_activity(db, out_dir: Path) -> Path:
    rows = metrics.yearly_stats(db)
    years = [str(r["year"]) for r in rows]
    nm = [r["non_merge_commits"] for r in rows]
    mg = [r["merge_commits"] for r in rows]
    authors = [r["authors"] for r in rows]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9.2, 5.6), sharex=True, layout="constrained")
    x = np.arange(len(years))
    ax1.bar(x, nm, color=PALETTE[0], width=0.72, label="非合并提交", edgecolor="white", linewidth=1.0)
    ax1.bar(x, mg, bottom=nm, color=PALETTE[1], width=0.72, label="合并提交", edgecolor="white", linewidth=1.0)
    ax1.set_ylabel("提交数")
    ax1.set_title("各年度提交量构成")
    ax1.legend(loc="upper right", ncol=2)
    _clean(ax1)
    for xi, tot in zip(x, [a + b for a, b in zip(nm, mg)]):
        ax1.text(xi, tot + 8, str(tot), ha="center", va="bottom", fontsize=7.5, color=TEXT2)
    ax1.set_ylim(0, max(a + b for a, b in zip(nm, mg)) * 1.18)

    ax2.plot(x, authors, color=PALETTE[2], linewidth=2.0, marker="o", markersize=5)
    ax2.fill_between(x, authors, color=PALETTE[2], alpha=0.10)
    ax2.set_ylabel("活跃贡献者数")
    ax2.set_title("各年度活跃贡献者数（按提交邮箱去重）")
    ax2.set_xticks(x, years, rotation=0)
    ax2.set_ylim(0, max(authors) * 1.25)
    for xi, a in zip(x, authors):
        ax2.text(xi, a + max(authors) * 0.03, str(a), ha="center", va="bottom", fontsize=7.5, color=TEXT2)
    _clean(ax2)
    ax2.set_xlabel("年份")
    return _save(fig, out_dir, "fig01_commit_activity.png")


# --------------------------------------------------------------------------- #
# 图 2 提交类型构成演化
# --------------------------------------------------------------------------- #
def fig_commit_types(db, out_dir: Path) -> Path:
    rows = metrics.yearly_stats(db)
    years = [str(r["year"]) for r in rows]
    x = np.arange(len(years))
    fig, ax = plt.subplots(figsize=(9.6, 4.8), layout="constrained")
    bottom = np.zeros(len(years))
    for t in TYPE_ORDER:
        vals = np.array([r[t] for r in rows], dtype=float)
        ax.bar(x, vals, bottom=bottom, color=TYPE_COLOR[t], width=0.74, label=TYPE_ZH[t],
               edgecolor="white", linewidth=0.8)
        bottom += vals
    ax.set_xticks(x, years)
    ax.set_xlabel("年份")
    ax.set_ylabel("提交数")
    ax.set_title("各年度提交类型构成（关键词 + 改动路径规则分类）")
    ax.legend(loc="upper right", ncol=4, fontsize=8.5)
    _clean(ax)
    ax.set_ylim(0, bottom.max() * 1.22)
    return _save(fig, out_dir, "fig02_commit_types.png")


# --------------------------------------------------------------------------- #
# 图 3 缺陷修复趋势
# --------------------------------------------------------------------------- #
def fig_bugfix_trend(db, out_dir: Path) -> Path:
    rows = metrics.yearly_stats(db)
    years = [str(r["year"]) for r in rows]
    x = np.arange(len(years))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.4, 4.0), layout="constrained")
    bugs = [r["bugfix"] for r in rows]
    ax1.bar(x, bugs, color=TYPE_COLOR["bugfix"], width=0.7, edgecolor="white", linewidth=1.0)
    for xi, v in zip(x, bugs):
        ax1.text(xi, v + 2, str(v), ha="center", va="bottom", fontsize=7.5, color=TEXT2)
    ax1.set_xticks(x, years, rotation=45, ha="right", fontsize=8)
    ax1.set_title("年度缺陷修复提交数")
    ax1.set_ylabel("提交数")
    ax1.set_ylim(0, max(bugs) * 1.2)
    _clean(ax1)

    ratio = [r["bugfix_of_non_merge"] * 100 for r in rows]
    ax2.plot(x, ratio, color=TYPE_COLOR["bugfix"], linewidth=2.0, marker="o", markersize=5)
    avg = float(np.mean(ratio)) if ratio else 0.0
    ax2.axhline(avg, color=TEXT2, linewidth=1.0, linestyle="--")
    ax2.text(len(years) - 1, avg + 0.4, f"均值 {avg:.1f}%", ha="right", va="bottom", fontsize=8.5, color=TEXT2)
    ax2.set_xticks(x, years, rotation=45, ha="right", fontsize=8)
    ax2.set_title("缺陷修复提交占非合并提交的比例")
    ax2.set_ylabel("比例（%）")
    ax2.set_ylim(0, max(ratio) * 1.25 if ratio else 1)
    _clean(ax2)
    return _save(fig, out_dir, "fig03_bugfix_trend.png")


# --------------------------------------------------------------------------- #
# 图 4 作者集中度
# --------------------------------------------------------------------------- #
def fig_author_concentration(db, out_dir: Path, top_n: int = 12) -> Path:
    authors = metrics.author_stats(db)
    conc = metrics.concentration_stats(db)
    top = authors[:top_n][::-1]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.6), layout="constrained",
                                   gridspec_kw={"width_ratios": [1.25, 1.0]})
    names = [a["author_name"] for a in top]
    vals = [a["commits"] for a in top]
    ypos = np.arange(len(top))
    ax1.barh(ypos, vals, color=PALETTE[0], height=0.68)
    ax1.set_yticks(ypos, names)
    for yi, v in zip(ypos, vals):
        ax1.text(v + max(vals) * 0.01, yi, str(v), va="center", fontsize=8, color=TEXT2)
    ax1.set_title(f"提交量前 {top_n} 的作者")
    ax1.set_xlabel("提交数")
    ax1.set_xlim(0, max(vals) * 1.15)
    _clean(ax1, "x")

    counts = sorted((a["commits"] for a in authors), reverse=True)
    cum = np.cumsum(counts) / sum(counts) * 100
    ranks = np.arange(1, len(counts) + 1)
    ax2.plot(ranks, cum, color=PALETTE[1], linewidth=2.0)
    ax2.fill_between(ranks, cum, color=PALETTE[1], alpha=0.08)
    for pct in (50, 80):
        ax2.axhline(pct, color=TEXT2, linewidth=0.9, linestyle=":")
        ax2.text(len(counts), pct + 1.5, f"{pct}%", ha="right", fontsize=8, color=TEXT2)
    k50 = conc.get("authors_for_50pct")
    k80 = conc.get("authors_for_80pct")
    if k50:
        ax2.scatter([k50], [50], color=TEXT, s=22, zorder=5)
        ax2.annotate(f"{k50} 人达 50%", (k50, 50), xytext=(k50 + len(counts) * 0.08, 42), fontsize=8, color=TEXT)
    if k80:
        ax2.scatter([k80], [80], color=TEXT, s=22, zorder=5)
        ax2.annotate(f"{k80} 人达 80%", (k80, 80), xytext=(k80 + len(counts) * 0.08, 72), fontsize=8, color=TEXT)
    ax2.set_ylim(0, 105)
    if len(counts) > 1:
        ax2.set_xlim(1, len(counts))
    ax2.set_title(f"提交量累计占比（Gini = {conc.get('gini', 0):.3f}）")
    ax2.set_xlabel("作者排名")
    ax2.set_ylabel("累计提交占比（%）")
    _clean(ax2)
    return _save(fig, out_dir, "fig04_author_concentration.png")


# --------------------------------------------------------------------------- #
# 图 5 发布视角的代码规模演化
# --------------------------------------------------------------------------- #
def _release_labels(rels: list[dict[str, Any]]) -> tuple[list[int], list[str]]:
    """稀疏标注：首个、末个，以及主版本号变化 / 间隔足够大的发布。"""
    ticks: list[int] = []
    labels: list[str] = []
    last_major = None
    for i, r in enumerate(rels):
        major = r["version"].split(".")[0]
        if i == 0 or i == len(rels) - 1 or (major != last_major and i % 2 == 0):
            ticks.append(i)
            labels.append(r["tag"])
        last_major = major
    # 避免过密
    out_t, out_l = [], []
    for t, l in zip(ticks, labels):
        if not out_t or t - out_t[-1] >= max(1, len(rels) // 14):
            out_t.append(t)
            out_l.append(l)
    return out_t, out_l


def fig_release_size(db, out_dir: Path) -> Path:
    rels = db.query(
        """SELECT r.tag, r.version, m.sloc, m.loc, m.n_functions, m.n_public_functions
           FROM releases r JOIN release_metrics m ON m.release_id = r.id ORDER BY r.date, r.id"""
    )
    rels = [dict(r) for r in rels]
    x = np.arange(len(rels))
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9.6, 6.2), sharex=True, layout="constrained")
    ax1.plot(x, [r["loc"] for r in rels], color=PALETTE[0], linewidth=2.0, label="总行数 LOC")
    ax1.plot(x, [r["sloc"] for r in rels], color=PALETTE[1], linewidth=2.0, label="有效代码行 SLOC")
    ax1.set_ylabel("行数")
    ax1.set_title("发布时点包内 Python 代码规模")
    ax1.legend(loc="upper left")
    _clean(ax1)

    ax2.plot(x, [r["n_functions"] for r in rels], color=PALETTE[2], linewidth=2.0, label="全部函数/方法")
    ax2.plot(x, [r["n_public_functions"] for r in rels], color=PALETTE[3], linewidth=2.0, label="公开函数/方法")
    ax2.set_ylabel("数量")
    ax2.set_title("发布时点函数与方法数量")
    ax2.legend(loc="upper left")
    _clean(ax2)
    ticks, labels = _release_labels(rels)
    ax2.set_xticks(ticks, labels, rotation=45, ha="right", fontsize=8)
    ax2.set_xlabel("发布版本")
    return _save(fig, out_dir, "fig05_release_size.png")


# --------------------------------------------------------------------------- #
# 图 6 复杂度演化
# --------------------------------------------------------------------------- #
def fig_complexity(db, out_dir: Path) -> Path:
    rels = db.query(
        """SELECT r.tag, r.version, m.avg_complexity, m.median_complexity, m.max_complexity
           FROM releases r JOIN release_metrics m ON m.release_id = r.id ORDER BY r.date, r.id"""
    )
    rels = [dict(r) for r in rels]
    x = np.arange(len(rels))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.2), layout="constrained")
    ax1.plot(x, [r["avg_complexity"] for r in rels], color=PALETTE[0], linewidth=2.0, marker="o",
             markersize=3.5, label="平均值")
    ax1.plot(x, [r["median_complexity"] for r in rels], color=PALETTE[1], linewidth=2.0, marker="s",
             markersize=3.5, label="中位数")
    ax1.set_title("函数圈复杂度：平均与中位数")
    ax1.set_ylabel("圈复杂度 CC")
    ax1.legend(loc="upper left")
    _clean(ax1)
    ticks, labels = _release_labels(rels)
    step = max(1, len(rels) // 8)
    ax1.set_xticks(x[::step], [rels[i]["tag"] for i in range(0, len(rels), step)], rotation=45, ha="right", fontsize=7.5)

    ax2.plot(x, [r["max_complexity"] for r in rels], color=PALETTE[2], linewidth=2.0)
    peak = int(np.argmax([r["max_complexity"] for r in rels])) if rels else 0
    if rels:
        ax2.annotate(f"{rels[peak]['tag']}：{rels[peak]['max_complexity']}",
                     (peak, rels[peak]["max_complexity"]), xytext=(peak + 1, rels[peak]["max_complexity"]),
                     fontsize=8, color=TEXT, va="center")
    ax2.set_title("单函数最高圈复杂度")
    ax2.set_ylabel("圈复杂度 CC")
    ax2.set_ylim(0, max(r["max_complexity"] for r in rels) * 1.2 if rels else 1)
    _clean(ax2)
    ax2.set_xticks(x[::step], [rels[i]["tag"] for i in range(0, len(rels), step)], rotation=45, ha="right", fontsize=7.5)
    return _save(fig, out_dir, "fig06_complexity.png")


# --------------------------------------------------------------------------- #
# 图 7 函数生命周期
# --------------------------------------------------------------------------- #
def fig_function_lifetime(db, out_dir: Path) -> Path:
    life = metrics.lifetime_stats(db)
    recs = life["_records"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.2), layout="constrained")
    surv = [s for s in life["survival"] if s["survival_rate"] is not None]
    xs = [s["days"] for s in surv]
    ys = [s["survival_rate"] * 100 for s in surv]
    ax1.step(xs, ys, where="post", color=PALETTE[0], linewidth=2.2)
    ax1.scatter(xs, ys, color=PALETTE[0], s=28, zorder=5)
    for xx, yy, s in zip(xs, ys, surv):
        ax1.text(xx, yy + 2.5, f"{yy:.0f}%", ha="center", fontsize=8, color=TEXT2)
    ax1.set_xscale("log")
    ax1.set_xticks(xs, [f"{x}天" if x < 365 else f"{x // 365}年" for x in xs], fontsize=8)
    ax1.set_ylim(0, 108)
    ax1.set_title("函数存活率（出生后至少存活 T 天）")
    ax1.set_xlabel("存活时长 T（对数刻度）")
    ax1.set_ylabel("存活率（%）")
    _clean(ax1)

    died = [r["lifetime_days"] for r in recs if not r["alive"]]
    alive = [r["lifetime_days"] for r in recs if r["alive"]]
    bins = np.linspace(0, max(died + alive + [1]), 26)
    ax2.hist([d / 365 for d in died], bins=bins / 365, color=PALETTE[1], edgecolor="white", linewidth=0.8)
    ax2.set_title(f"已消亡函数寿命分布（n={len(died)}）")
    ax2.set_xlabel("寿命（年）")
    ax2.set_ylabel("函数数")
    _clean(ax2)
    return _save(fig, out_dir, "fig07_function_lifetime.png")


# --------------------------------------------------------------------------- #
# 图 8 变更热点函数
# --------------------------------------------------------------------------- #
def fig_hotspots(db, out_dir: Path, top_n: int = 15) -> Path:
    rows = metrics.hotspot_stats(db, top=top_n)[::-1]
    labels = []
    for r in rows:
        tag = r["qualname"]
        if r["path"].startswith("flask/"):
            tag = f"{tag}  [{r['path'][6:]}]"
        labels.append(tag if len(tag) <= 42 else tag[:39] + "…")
    vals = [r["changes"] for r in rows]
    fig, ax = plt.subplots(figsize=(9.4, 5.6), layout="constrained")
    colors = [PALETTE[0] if r["is_public"] else PALETTE[2] for r in rows]
    ypos = np.arange(len(rows))
    ax.barh(ypos, vals, color=colors, height=0.66)
    ax.set_yticks(ypos, labels)
    for yi, v in zip(ypos, vals):
        ax.text(v + max(vals) * 0.008, yi, str(v), va="center", fontsize=8, color=TEXT2)
    ax.set_xlim(0, max(vals) * 1.12)
    ax.set_xlabel("被记录的函数版本变更次数（含新增/修改/搬移/删除）")
    ax.set_title(f"变更最频繁的 {top_n} 个函数/方法")
    _clean(ax, "x")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=PALETTE[0], label="公开 API"), Patch(color=PALETTE[2], label="私有/内部")],
              loc="lower right")
    return _save(fig, out_dir, "fig08_hotspots.png")


# --------------------------------------------------------------------------- #
# 图 9 各发布的公开破坏性变更构成
# --------------------------------------------------------------------------- #
def fig_breaking_by_release(db, out_dir: Path) -> Path:
    rows = db.query(
        """SELECT release_tag AS tag, kind, COUNT(*) AS n FROM breaking_changes
           WHERE is_public = 1 AND release_tag IS NOT NULL GROUP BY release_tag, kind"""
    )
    tags = [r["tag"] for r in db.query(
        """SELECT DISTINCT b.release_tag AS tag FROM breaking_changes b
           WHERE b.is_public = 1 AND b.release_tag IS NOT NULL"""
    )]
    if not tags:
        fig, ax = plt.subplots(figsize=(9.0, 3.6), layout="constrained")
        ax.text(0.5, 0.5, "数据中没有归属到发布版本的公开破坏性变更", ha="center", va="center",
                transform=ax.transAxes, color=TEXT2)
        ax.set_axis_off()
        return _save(fig, out_dir, "fig09_breaking_by_release.png")
    rel_order = [r["tag"] for r in db.query("SELECT tag FROM releases ORDER BY date, id")]
    tags = sorted(tags, key=lambda t: rel_order.index(t))
    counts: dict[tuple[str, str], int] = {(r["tag"], r["kind"]): r["n"] for r in rows}
    x = np.arange(len(tags))
    fig, ax = plt.subplots(figsize=(9.6, 4.8), layout="constrained")
    bottom = np.zeros(len(tags))
    for k in BREAKING_ORDER:
        vals = np.array([counts.get((t, k), 0) for t in tags], dtype=float)
        if vals.sum() == 0:
            continue
        ax.bar(x, vals, bottom=bottom, color=BREAKING_COLOR[k], width=0.72, label=BREAKING_ZH[k],
               edgecolor="white", linewidth=0.8)
        bottom += vals
    for xi, tot in zip(x, bottom):
        if tot > 0:
            ax.text(xi, tot + max(bottom) * 0.015, str(int(tot)), ha="center", va="bottom", fontsize=8, color=TEXT2)
    ax.set_xticks(x, tags, rotation=45, ha="right", fontsize=8.5)
    ax.set_ylabel("公开破坏性变更数")
    ax.set_title("各发布版本归属的公开 API 破坏性变更")
    ax.legend(loc="upper right", ncol=3, fontsize=8)
    ax.set_ylim(0, max(bottom) * 1.25 if max(bottom) > 0 else 1)
    _clean(ax)
    return _save(fig, out_dir, "fig09_breaking_by_release.png")


# --------------------------------------------------------------------------- #
# 图 10 z3 SemVer 校验时间线
# --------------------------------------------------------------------------- #
def fig_z3_semver(db, out_dir: Path) -> Path:
    rows = db.query(
        """SELECT r.tag, r.version, r.date, r.bump, f.z3_status, f.breaking_count
           FROM releases r JOIN release_facts f ON f.release_id = r.id ORDER BY r.date, r.id"""
    )
    rows = [dict(r) for r in rows]
    ymap = {"patch": 0, "minor": 1, "major": 2}
    fig, ax = plt.subplots(figsize=(9.8, 3.9), layout="constrained")
    style = {
        "consistent": dict(color=STATUS_GOOD, marker="o", s=46, label="consistent（通过）", zorder=4),
        "violation": dict(color=STATUS_CRITICAL, marker="X", s=95, label="violation（违规）", zorder=6),
        "skipped": dict(color=STATUS_NEUTRAL, marker="o", s=26, label="skipped（预发布/首个版本）", zorder=3),
    }
    for status, kw in style.items():
        xs = [i for i, r in enumerate(rows) if r["z3_status"] == status]
        if status == "skipped":
            ys = [-0.4] * len(xs)
        else:
            ys = [ymap.get(rows[i]["bump"], 0) for i in xs]
        if xs:
            ax.scatter(xs, ys, **kw)
    violations = [(i, r) for i, r in enumerate(rows) if r["z3_status"] == "violation"]
    for n, (i, r) in enumerate(sorted(violations, key=lambda p: -p[1]["breaking_count"])[:8]):
        ax.annotate(r["tag"], (i, ymap.get(r["bump"], 0)), xytext=(0, 10 if n % 2 == 0 else -17),
                    textcoords="offset points", ha="center", fontsize=7.5, color=STATUS_CRITICAL)
    ax.set_yticks([-0.4, 0, 1, 2], ["不校验（首版/预发布）", "patch 增量", "minor 增量", "major 增量"])
    ax.set_ylim(-0.75, 2.6)
    ax.set_xlim(-1, len(rows))
    step = 4
    ax.set_xticks(range(0, len(rows), step), [rows[i]["tag"] for i in range(0, len(rows), step)],
                  rotation=45, ha="right", fontsize=7.5)
    ax.set_title("各发布跃迁的增量级别与 z3 SemVer 约束校验结果")
    ax.legend(loc="upper left", fontsize=8.5)
    _clean(ax)
    return _save(fig, out_dir, "fig10_z3_semver.png")


# --------------------------------------------------------------------------- #
# 图 11 弃用纪律校验
# --------------------------------------------------------------------------- #
def fig_deprecation(db, out_dir: Path) -> Path:
    rows = db.query("SELECT * FROM removals")
    if not rows:
        fig, ax = plt.subplots(figsize=(9.0, 3.2), layout="constrained")
        ax.text(0.5, 0.5, "数据中没有公开 API 移除事件", ha="center", va="center",
                transform=ax.transAxes, color=TEXT2)
        ax.set_axis_off()
        return _save(fig, out_dir, "fig11_deprecation.png")
    ok = [r for r in rows if r["z3_status"] == "consistent"]
    bad = [r for r in rows if r["z3_status"] == "violation"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.4, 3.9), layout="constrained",
                                   gridspec_kw={"width_ratios": [1, 1.4]})
    labels = ["移除前已弃用\n（consistent）", "未经弃用即移除\n（violation）"]
    vals = [len(ok), len(bad)]
    bars = ax1.bar(labels, vals, color=[STATUS_GOOD, STATUS_CRITICAL], width=0.55)
    for b, v in zip(bars, vals):
        ax1.text(b.get_x() + b.get_width() / 2, v + max(vals) * 0.02, str(v), ha="center", va="bottom",
                 fontsize=9, color=TEXT)
    ax1.set_ylabel("公开 API 移除事件数")
    ax1.set_title("公开 API 移除的弃用纪律校验")
    ax1.set_ylim(0, max(vals) * 1.2 if max(vals) else 1)
    _clean(ax1)

    tag_rows = db.query(
        """SELECT r.tag AS tag, COUNT(*) AS n FROM removals rm JOIN releases r ON r.id = rm.release_id
           GROUP BY r.tag ORDER BY MIN(r.date)"""
    )
    tags = [r["tag"] for r in tag_rows]
    x = np.arange(len(tags))
    ok_map = {}
    bad_map = {}
    for r in rows:
        tag = db.scalar("SELECT tag FROM releases WHERE id = ?", (r["release_id"],))
        if r["z3_status"] == "consistent":
            ok_map[tag] = ok_map.get(tag, 0) + 1
        else:
            bad_map[tag] = bad_map.get(tag, 0) + 1
    okv = [ok_map.get(t, 0) for t in tags]
    badv = [bad_map.get(t, 0) for t in tags]
    ax2.bar(x, okv, color=STATUS_GOOD, width=0.68, label="已先弃用", edgecolor="white", linewidth=0.8)
    ax2.bar(x, badv, bottom=okv, color=STATUS_CRITICAL, width=0.68, label="未先弃用", edgecolor="white", linewidth=0.8)
    ax2.set_xticks(x, tags, rotation=45, ha="right", fontsize=8.5)
    ax2.set_ylabel("公开 API 移除数")
    ax2.set_title("各发布版本移除的公开 API 数量")
    ax2.legend(loc="upper left", fontsize=8.5)
    _clean(ax2)
    return _save(fig, out_dir, "fig11_deprecation.png")


# --------------------------------------------------------------------------- #
# 图 12 发布后时间窗内的缺陷修复密度
# --------------------------------------------------------------------------- #
def fig_bugfix_phase(db, out_dir: Path) -> Path:
    rows = metrics.bugfix_release_phase(db)
    fig, ax = plt.subplots(figsize=(8.4, 4.0), layout="constrained")
    labels = [r["window"] for r in rows]
    vals = [r["bugfix_ratio"] * 100 for r in rows]
    xs = np.arange(len(rows))
    ax.bar(xs, vals, color=PALETTE[0], width=0.62)
    for xi, v, r in zip(xs, vals, rows):
        ax.text(xi, v + 0.4, f"{v:.1f}%\n(n={r['commits']})", ha="center", va="bottom", fontsize=8, color=TEXT2)
    ax.set_xticks(xs, labels)
    ax.set_ylabel("缺陷修复占非合并提交比例（%）")
    ax.set_xlabel("距最近一次发布的天数窗口")
    ax.set_title("发布周期各时间窗内的缺陷修复密度")
    ax.set_ylim(0, max(vals) * 1.3 if vals else 1)
    _clean(ax)
    return _save(fig, out_dir, "fig12_bugfix_phase.png")


def generate_all(db, figures_dir: str | Path) -> list[Path]:
    setup_style()
    out = Path(figures_dir)
    out.mkdir(parents=True, exist_ok=True)
    funcs = [
        fig_commit_activity, fig_commit_types, fig_bugfix_trend, fig_author_concentration,
        fig_release_size, fig_complexity, fig_function_lifetime, fig_hotspots,
        fig_breaking_by_release, fig_z3_semver, fig_deprecation, fig_bugfix_phase,
    ]
    paths = []
    for fn in funcs:
        paths.append(fn(db, out))
    return paths
