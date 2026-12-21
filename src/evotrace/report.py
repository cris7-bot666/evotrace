"""生成 Markdown 格式的分析摘要（results/report.md），便于在 GitHub 上直接阅读。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import metrics
from .bugfix import TYPE_LABELS_ZH


def _md_table(header: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
    return "\n".join(lines)


def generate_markdown(db, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    s = metrics.overall_summary(db)
    conc = metrics.concentration_stats(db)
    life = metrics.lifetime_stats(db)
    life.pop("_records")
    yearly = metrics.yearly_stats(db)
    authors = metrics.author_stats(db)
    hotspots = metrics.hotspot_stats(db, top=10)
    rels = [dict(r) for r in db.query(
        """SELECT r.tag, r.version, r.date, r.prev_version, r.bump, m.loc, m.n_functions, m.n_public_functions,
                  m.avg_complexity, f.breaking_count, f.public_added_count, f.z3_status
           FROM releases r LEFT JOIN release_metrics m ON m.release_id = r.id
           LEFT JOIN release_facts f ON f.release_id = r.id ORDER BY r.date, r.id"""
    )]
    violations = db.query(
        """SELECT r.tag, r.prev_version, r.version, f.breaking_count, f.z3_unsat_core, f.z3_explanation
           FROM release_facts f JOIN releases r ON r.id = f.release_id WHERE f.z3_status = 'violation'
           ORDER BY r.date"""
    )
    removals = db.query("SELECT * FROM removals ORDER BY release_id")

    lines: list[str] = []
    lines.append("# evotrace 分析报告摘要\n")
    lines.append(f"- 仓库：`{db.get_meta('repo_path', '')}`")
    lines.append(f"- 时间范围：{s['first_commit_date']} ~ {s['last_commit_date']}（{s['years']} 个自然年）")
    lines.append(f"- 提交总数：{s['total_commits']}（非合并 {s['non_merge_commits']}，合并 {s['merge_commits']}，合并率 {s['merge_ratio']:.1%}）")
    lines.append(f"- 发布版本数：{s['n_releases']}（{s['first_release']} → {s['last_release']}）")
    lines.append(f"- 贡献者：{conc.get('n_authors')} 人；Top1 占比 {conc.get('top1_share', 0):.1%}，Top10 占比 {conc.get('top10_share', 0):.1%}，Gini={conc.get('gini', 0):.3f}")
    lines.append(f"- 非合并提交中缺陷修复占比：{s['non_merge_bugfix_ratio']:.1%}；提交信息带 issue/PR 引用的比例：{s['has_issue_ref_ratio']:.1%}")
    lines.append("")
    lines.append("## 1. 提交类型分布（全部提交）\n")
    total = s["total_commits"] or 1
    lines.append(_md_table(
        ["类型", "提交数", "占比"],
        [[TYPE_LABELS_ZH.get(k, k), v, f"{v / total:.1%}"] for k, v in sorted(s["type_counts"].items(), key=lambda kv: -kv[1])],
    ))
    lines.append("\n## 2. 年度统计\n")
    lines.append(_md_table(
        ["年份", "提交数", "合并", "非合并", "缺陷修复", "修复占比", "新功能", "文档", "测试", "重构", "活跃作者", "插入行", "删除行"],
        [[r["year"], r["commits"], r["merge_commits"], r["non_merge_commits"], r["bugfix"],
          f"{r['bugfix_of_non_merge']:.1%}", r["feature"], r["docs"], r["tests"], r["refactor"],
          r["authors"], r["insertions"], r["deletions"]] for r in yearly],
    ))
    lines.append("\n## 3. 贡献者 Top 10\n")
    lines.append(_md_table(
        ["作者", "提交数", "占比", "缺陷修复数", "首次提交", "最近提交"],
        [[a["author_name"], a["commits"], f"{a['share']:.1%}", a["bugfix_commits"], a["first_date"], a["last_date"]] for a in authors[:10]],
    ))
    lines.append("\n## 4. 函数演化概况\n")
    lines.append(f"- 追踪到的函数/方法实体：{life['n_functions']} 个（其中已消亡 {life['n_died']} 个，占比 {life['died_ratio']:.1%}）")
    lines.append(f"- 已消亡函数寿命中位数：{life['median_lifetime_died_days']} 天；存活函数年龄中位数：{life['median_age_alive_days']} 天（参考日期 {life['reference_date']}）")
    lines.append("- 存活率：" + "；".join(f"{x['days']}天 {x['survival_rate']:.1%}" for x in life["survival"] if x["survival_rate"] is not None))
    lines.append("\n### 变更最频繁的函数 Top 10\n")
    lines.append(_md_table(
        ["函数", "路径", "公开", "变更次数", "版本数", "最高复杂度", "出生日期", "消亡日期"],
        [[h["qualname"], h["path"], "是" if h["is_public"] else "否", h["changes"], h["n_versions"],
          h["max_complexity"], h["born_date"], h["died_date"] or "—"] for h in hotspots],
    ))
    lines.append("\n## 5. 发布演化与 z3 校验\n")
    lines.append(_md_table(
        ["版本", "日期", "LOC", "函数数", "公开函数", "平均CC", "破坏性变更", "新增公开API", "z3 结果"],
        [[r["tag"], r["date"], r["loc"], r["n_functions"], r["n_public_functions"],
          f"{r['avg_complexity']:.2f}" if r["avg_complexity"] is not None else "—",
          r["breaking_count"] if r["breaking_count"] is not None else "—",
          r["public_added_count"] if r["public_added_count"] is not None else "—",
          r["z3_status"] or "—"] for r in rels],
    ))
    lines.append("\n### SemVer 规则违规明细\n")
    if violations:
        lines.append(_md_table(["版本", "跃迁", "破坏性变更数", "unsat core", "说明"],
                               [[v["tag"], f"{v['prev_version']}→{v['version']}", v["breaking_count"],
                                 v["z3_unsat_core"], v["z3_explanation"]] for v in violations]))
    else:
        lines.append("无。")
    ok = sum(1 for r in removals if r["z3_status"] == "consistent")
    bad = sum(1 for r in removals if r["z3_status"] == "violation")
    lines.append(f"\n### 弃用纪律（P1）\n\n公开 API 移除事件 {len(removals)} 起：移除前已弃用 {ok} 起，未经弃用即移除 {bad} 起。")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out / "report.md"
