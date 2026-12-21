"""发布快照度量、发布事实提取、z3 校验与 CSV/JSON 结果导出。"""
from __future__ import annotations

import bisect
import csv
import json
import statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Optional

from .cst_parser import parse_module
from .models import ReleaseFacts
from .z3_verify import (
    RemovalEvent,
    check_deprecation_removal,
    check_semver_transition,
    counterfactual_semver,
)


# --------------------------------------------------------------------------- #
# 1. 各发布的代码规模与复杂度快照
# --------------------------------------------------------------------------- #
def compute_release_metrics(db, miner, package: str = "flask") -> list[dict[str, Any]]:
    releases = db.query("SELECT * FROM releases ORDER BY date, id")
    cache: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    for rel in releases:
        tree = miner.package_tree_at(rel["commit_sha"], package)
        total = Counter()
        ccs: list[int] = []
        lines: list[int] = []
        parse_errors = 0
        for path, sha in sorted(tree.items()):
            mi = cache.get(sha)
            if mi is None:
                mi = parse_module(miner.read_blob(sha), path)
                cache[sha] = mi
            if mi.parse_error:
                parse_errors += 1
                continue
            total["n_files"] += 1
            total["loc"] += mi.loc
            total["sloc"] += mi.sloc
            total["n_functions"] += len(mi.functions)
            total["n_public_functions"] += mi.public_function_count()
            total["n_classes"] += len(mi.classes)
            total["n_public_classes"] += mi.public_class_count()
            for f in mi.functions:
                ccs.append(f.cyclomatic)
                lines.append(f.n_lines)
        row = {
            "release_id": rel["id"],
            "n_files": total["n_files"],
            "loc": total["loc"],
            "sloc": total["sloc"],
            "n_functions": total["n_functions"],
            "n_public_functions": total["n_public_functions"],
            "n_classes": total["n_classes"],
            "n_public_classes": total["n_public_classes"],
            "total_complexity": sum(ccs),
            "avg_complexity": round(sum(ccs) / len(ccs), 3) if ccs else 0.0,
            "median_complexity": float(statistics.median(ccs)) if ccs else 0.0,
            "max_complexity": max(ccs) if ccs else 0,
            "avg_n_lines": round(sum(lines) / len(lines), 2) if lines else 0.0,
            "parse_errors": parse_errors,
        }
        rows.append(row)
        db.conn.execute(
            """INSERT OR REPLACE INTO release_metrics (release_id, n_files, loc, sloc, n_functions,
                   n_public_functions, n_classes, n_public_classes, total_complexity, avg_complexity,
                   median_complexity, max_complexity, avg_n_lines, parse_errors)
               VALUES (:release_id, :n_files, :loc, :sloc, :n_functions, :n_public_functions, :n_classes,
                   :n_public_classes, :total_complexity, :avg_complexity, :median_complexity,
                   :max_complexity, :avg_n_lines, :parse_errors)""",
            row,
        )
    db.conn.commit()
    return rows


# --------------------------------------------------------------------------- #
# 2. 发布事实 + z3 校验
# --------------------------------------------------------------------------- #
def compute_release_facts(db, miner, package: str = "flask") -> dict[str, Any]:
    # 幂等：重新计算前清空上次的归属结果，避免重复执行 analyze 时出现重复行
    db.conn.execute("DELETE FROM removals")
    db.conn.execute("UPDATE breaking_changes SET release_tag = NULL")
    db.conn.commit()
    releases = db.query("SELECT * FROM releases ORDER BY date, id")
    by_tag = {r["tag"]: r for r in releases}
    ancestors: dict[int, set[str]] = {r["id"]: miner.ancestor_set(r["commit_sha"]) for r in releases}
    sha_to_cid = {row["sha"]: row["id"] for row in db.query("SELECT id, sha FROM commits")}

    # 预取事件
    breaking = db.query("SELECT * FROM breaking_changes ORDER BY id")
    public_added = db.query(
        "SELECT id, first_commit_id AS cid, path, qualname, born_date FROM functions WHERE is_public = 1"
    )
    # 函数各版本的 commit（含是否弃用）用于弃用纪律判定
    dep_versions = db.query(
        """SELECT fv.function_id, fv.commit_id, fv.is_deprecated, c.sha AS commit_sha
           FROM function_versions fv JOIN commits c ON c.id = fv.commit_id"""
    )
    dep_commits_by_func: dict[int, set[str]] = defaultdict(set)
    for row in dep_versions:
        if row["is_deprecated"]:
            dep_commits_by_func[row["function_id"]].add(row["commit_sha"])

    semver_results: list[dict[str, Any]] = []
    removal_results: list[dict[str, Any]] = []

    for rel in releases:
        prev = by_tag.get(rel["prev_tag"]) if rel["prev_tag"] else None
        cur_anc = ancestors[rel["id"]]
        prev_anc = ancestors[prev["id"]] if prev is not None else set()
        new_shas = cur_anc - prev_anc if prev is not None else cur_anc
        new_cids = {sha_to_cid[s] for s in new_shas if s in sha_to_cid}

        rel_breaking = [b for b in breaking if b["commit_id"] in new_cids and b["is_public"]]
        rel_added = [a for a in public_added if a["cid"] in new_cids]
        rel_removed = [b for b in rel_breaking if b["kind"] == "removed"]

        # 弃用纪律：公开 API 被移除前是否在更早的已发布版本中标记过 deprecated
        deprecated_removed = 0
        for b in rel_removed:
            dep_tags: list[str] = []
            for dep_sha in dep_commits_by_func.get(b["function_id"], set()):
                for r2 in releases:
                    if r2["date"] > rel["date"]:
                        continue
                    if prev is not None and r2["commit_sha"] not in (ancestors[prev["id"]] | {prev["commit_sha"]}):
                        continue
                    if dep_sha in ancestors[r2["id"]]:
                        dep_tags.append(r2["tag"])
            dep_tags = sorted(set(dep_tags), key=lambda t: by_tag[t]["date"])
            event = RemovalEvent(
                function_id=b["function_id"], path=b["path"], qualname=b["qualname"],
                tag=rel["tag"], version=rel["version"], kind=b["kind"], detail=b["detail"],
                deprecated_before=bool(dep_tags), deprecated_tags=dep_tags,
            )
            chk = check_deprecation_removal(event)
            if chk.status == "consistent":
                deprecated_removed += 1
            removal_results.append({
                "release_id": rel["id"], "function_id": event.function_id, "path": event.path,
                "qualname": event.qualname, "commit_sha": b["commit_sha"], "commit_date": b["commit_date"],
                "kind": event.kind, "detail": event.detail, "deprecated_before": int(event.deprecated_before),
                "deprecated_releases": len(dep_tags), "deprecated_tags": ",".join(dep_tags),
                "z3_status": chk.status, "z3_unsat_core": ",".join(chk.unsat_core),
            })

        # 破坏性事件的发布归属
        rel_ids = [b["id"] for b in rel_breaking]
        if rel_ids:
            marks = ",".join("?" for _ in rel_ids)
            db.conn.execute(f"UPDATE breaking_changes SET release_tag = ? WHERE id IN ({marks})", [rel["tag"], *rel_ids])

        facts = ReleaseFacts(
            tag=rel["tag"], version=rel["version"],
            prev_tag=rel["prev_tag"], prev_version=rel["prev_version"],
            major=rel["major"], minor=rel["minor"], patch=rel["patch"], bump=rel["bump"],
            breaking_count=len(rel_breaking), public_added_count=len(rel_added),
            public_removed_count=len(rel_removed), is_prerelease=bool(rel["is_prerelease"]),
        )
        chk = check_semver_transition(facts)
        explanation = chk.explanation
        if chk.status == "violation":
            cf = counterfactual_semver(facts)
            relaxed = [r for r, st in cf.items() if st == "consistent"]
            if relaxed:
                explanation += f"（反事实查询：仅禁用 {', '.join(relaxed)} 后约束系统可满足）"
            else:
                explanation += "（反事实查询：禁用任一单条规则仍不可满足）"
        db.conn.execute(
            """INSERT OR REPLACE INTO release_facts (release_id, prev_release_id, breaking_count,
                   public_added_count, public_removed_count, deprecated_removed_count,
                   z3_status, z3_rules, z3_unsat_core, z3_explanation)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                rel["id"], prev["id"] if prev is not None else None, facts.breaking_count,
                facts.public_added_count, facts.public_removed_count, deprecated_removed,
                chk.status, ",".join(chk.rules), ",".join(chk.unsat_core), explanation,
            ),
        )
        semver_results.append({
            "release_id": rel["id"], "tag": rel["tag"], "version": rel["version"],
            "prev_version": rel["prev_version"], "bump": rel["bump"],
            "breaking_count": facts.breaking_count, "public_added_count": facts.public_added_count,
            "public_removed_count": facts.public_removed_count, "status": chk.status,
            "rules": ",".join(chk.rules), "unsat_core": ",".join(chk.unsat_core),
            "explanation": explanation,
        })

    db.conn.executemany(
        """INSERT INTO removals (release_id, function_id, path, qualname, commit_sha, commit_date, kind,
               detail, deprecated_before, deprecated_releases, deprecated_tags, z3_status, z3_unsat_core)
           VALUES (:release_id, :function_id, :path, :qualname, :commit_sha, :commit_date, :kind,
               :detail, :deprecated_before, :deprecated_releases, :deprecated_tags, :z3_status, :z3_unsat_core)""",
        removal_results,
    )
    db.conn.commit()
    return {"semver": semver_results, "removals": removal_results}


# --------------------------------------------------------------------------- #
# 3. 年度 / 作者 / 热点 / 生命周期统计
# --------------------------------------------------------------------------- #
NON_MERGE_TYPES = ("release", "docs", "tests", "chore", "bugfix", "feature", "refactor", "other")


def yearly_stats(db) -> list[dict[str, Any]]:
    rows = db.query("SELECT * FROM commits ORDER BY authored_at")
    years = sorted({r["year"] for r in rows})
    out: list[dict[str, Any]] = []
    for y in years:
        rs = [r for r in rows if r["year"] == y]
        non_merge = [r for r in rs if not r["is_merge"]]
        counts = Counter(r["commit_type"] for r in rs)
        nm_counts = Counter(r["commit_type"] for r in non_merge)
        authors = {r["author_email"].lower() for r in rs}
        merges = sum(1 for r in rs if r["is_merge"])
        out.append({
            "year": y, "commits": len(rs), "merge_commits": merges, "non_merge_commits": len(non_merge),
            "bugfix": counts["bugfix"], "bugfix_of_non_merge": round(counts["bugfix"] / len(non_merge), 4) if non_merge else 0.0,
            "feature": counts["feature"], "docs": counts["docs"], "tests": counts["tests"],
            "refactor": counts["refactor"], "chore": counts["chore"], "other": counts["other"],
            "release": counts["release"], "authors": len(authors),
            "insertions": sum(r["lines_added"] for r in non_merge),
            "deletions": sum(r["lines_deleted"] for r in non_merge),
            "avg_files_per_commit": round(sum(r["files_changed"] for r in non_merge) / len(non_merge), 2) if non_merge else 0.0,
            "merge_ratio": round(merges / len(rs), 4) if rs else 0.0,
        })
    return out


def author_stats(db) -> list[dict[str, Any]]:
    rows = db.query("SELECT * FROM commits ORDER BY authored_at")
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r["author_email"].lower()
        a = agg.setdefault(key, {
            "author_name": r["author_name"], "author_email": key, "commits": 0, "bugfix_commits": 0,
            "merge_commits": 0, "first_date": r["authored_at"][:10], "last_date": r["authored_at"][:10],
            "insertions": 0, "deletions": 0,
        })
        a["commits"] += 1
        a["bugfix_commits"] += int(bool(r["is_bugfix"]))
        a["merge_commits"] += int(bool(r["is_merge"]))
        a["insertions"] += r["lines_added"]
        a["deletions"] += r["lines_deleted"]
        d = r["authored_at"][:10]
        if d < a["first_date"]:
            a["first_date"] = d
        if d > a["last_date"]:
            a["last_date"] = d
    total = len(rows) or 1
    out = sorted(agg.values(), key=lambda a: (-a["commits"], a["author_name"]))
    for a in out:
        a["share"] = round(a["commits"] / total, 4)
        a["bugfix_ratio"] = round(a["bugfix_commits"] / a["commits"], 4) if a["commits"] else 0.0
    return out


def concentration_stats(db) -> dict[str, Any]:
    """作者集中度：Top-k 提交占比、Gini 系数、达到 50% / 80% 提交所需作者数。"""
    authors = author_stats(db)
    total = sum(a["commits"] for a in authors)
    if not total:
        return {}
    shares = sorted((a["commits"] for a in authors), reverse=True)
    cum: list[float] = []
    s = 0
    for c in shares:
        s += c
        cum.append(s / total)
    n = len(shares)
    gini = sum(abs(x - y) for x in shares for y in shares) / (2 * n * n * (total / n))
    def authors_to(p: float) -> int:
        for i, c in enumerate(cum, start=1):
            if c >= p:
                return i
        return n
    return {
        "n_authors": n, "total_commits": total,
        "top1_share": round(cum[0], 4), "top5_share": round(cum[min(4, n - 1)], 4),
        "top10_share": round(cum[min(9, n - 1)], 4),
        "authors_for_50pct": authors_to(0.5), "authors_for_80pct": authors_to(0.8),
        "gini": round(gini, 4),
    }


def hotspot_stats(db, top: int = 20) -> list[dict[str, Any]]:
    rows = db.query(
        """SELECT f.id AS function_id, f.path, f.qualname, f.is_public, f.kind, f.born_date, f.died_date,
                  f.n_versions, f.max_complexity, f.last_complexity,
                  COUNT(c.id) AS changes,
                  SUM(CASE WHEN c.body_changed = 1 OR c.change_type IN ('added','removed','moved','renamed') THEN 1 ELSE 0 END) AS body_changes,
                  SUM(c.sig_changed) AS sig_changes,
                  SUM(CASE WHEN c.change_type = 'body_changed' OR c.change_type = 'body_and_signature' THEN 1 ELSE 0 END) AS pure_body_changes,
                  SUM(CASE WHEN c.is_breaking = 1 THEN 1 ELSE 0 END) AS breaking_changes
           FROM functions f JOIN function_changes c ON c.function_id = f.id
           GROUP BY f.id
           ORDER BY changes DESC, f.n_versions DESC, f.qualname
           LIMIT ?""",
        (top,),
    )
    return [dict(r) for r in rows]


def lifetime_stats(db) -> dict[str, Any]:
    functions = db.query("SELECT * FROM functions")
    ref_row = db.query_one("SELECT MAX(authored_at) AS d FROM commits")
    ref_date = date.fromisoformat(ref_row["d"][:10]) if ref_row and ref_row["d"] else date.today()
    records = []
    for f in functions:
        born = date.fromisoformat(f["born_date"]) if f["born_date"] else None
        died = date.fromisoformat(f["died_date"]) if f["died_date"] else None
        alive = f["died_date"] is None
        if born is None:
            continue
        end = died or ref_date
        lifetime = max(0, (end - born).days)
        records.append({"function_id": f["id"], "path": f["path"], "qualname": f["qualname"],
                        "born_date": f["born_date"], "died_date": f["died_date"], "alive": alive,
                        "lifetime_days": lifetime, "n_versions": f["n_versions"], "is_public": f["is_public"]})
    died_records = [r for r in records if not r["alive"]]
    alive_records = [r for r in records if r["alive"]]
    thresholds = [30, 90, 180, 365, 730, 1095, 1825, 3650]
    survival = []
    for t in thresholds:
        # 只有出生足够久的函数才纳入分母（避免删失偏差）
        eligible = [r for r in records if (ref_date - date.fromisoformat(r["born_date"])).days >= t]
        surv = [r for r in eligible if r["lifetime_days"] >= t]
        survival.append({
            "days": t, "eligible": len(eligible), "survived": len(surv),
            "survival_rate": round(len(surv) / len(eligible), 4) if eligible else None,
        })
    lived = [r["lifetime_days"] for r in died_records]
    return {
        "reference_date": ref_date.isoformat(),
        "n_functions": len(records), "n_alive": len(alive_records), "n_died": len(died_records),
        "died_ratio": round(len(died_records) / len(records), 4) if records else 0.0,
        "median_lifetime_died_days": float(statistics.median(lived)) if lived else None,
        "mean_lifetime_died_days": round(statistics.mean(lived), 1) if lived else None,
        "median_age_alive_days": float(statistics.median([r["lifetime_days"] for r in alive_records])) if alive_records else None,
        "survival": survival,
        "_records": records,
    }


def bugfix_release_phase(db) -> list[dict[str, Any]]:
    """发布后时间窗内的缺陷修复密度：按距最近一次发布的天数分桶。"""
    rel_dates = [r["date"] for r in db.query("SELECT date FROM releases ORDER BY date")]
    commits = db.query("SELECT * FROM commits WHERE is_merge = 0 ORDER BY authored_at")
    buckets = [("0-7天", 0, 7), ("8-30天", 8, 30), ("31-90天", 31, 90), ("90天以上", 91, 10**6)]
    agg = {b[0]: {"window": b[0], "commits": 0, "bugfix": 0} for b in buckets}
    agg["尚无发布"] = {"window": "尚无发布", "commits": 0, "bugfix": 0}
    for c in commits:
        d = c["authored_at"][:10]
        idx = bisect.bisect_right(rel_dates, d) - 1
        if idx < 0:
            key = "尚无发布"
        else:
            days = (date.fromisoformat(d) - date.fromisoformat(rel_dates[idx])).days
            key = next((name for name, lo, hi in buckets if lo <= days <= hi), "90天以上")
        agg[key]["commits"] += 1
        agg[key]["bugfix"] += int(bool(c["is_bugfix"]))
    out = []
    for key in ["0-7天", "8-30天", "31-90天", "90天以上", "尚无发布"]:
        a = agg[key]
        a["bugfix_ratio"] = round(a["bugfix"] / a["commits"], 4) if a["commits"] else 0.0
        out.append(a)
    return out


def overall_summary(db) -> dict[str, Any]:
    commits = db.query("SELECT * FROM commits")
    non_merge = [c for c in commits if not c["is_merge"]]
    types = Counter(c["commit_type"] for c in commits)
    types_nm = Counter(c["commit_type"] for c in non_merge)
    first = min((c["authored_at"][:10] for c in commits), default=None)
    last = max((c["authored_at"][:10] for c in commits), default=None)
    rels = db.query("SELECT * FROM releases ORDER BY date")
    metrics = {r["release_id"]: r for r in db.query("SELECT * FROM release_metrics")}
    first_m = metrics.get(rels[0]["id"]) if rels else None
    last_m = metrics.get(rels[-1]["id"]) if rels else None
    return {
        "first_commit_date": first, "last_commit_date": last,
        "total_commits": len(commits), "non_merge_commits": len(non_merge),
        "merge_commits": len(commits) - len(non_merge),
        "merge_ratio": round((len(commits) - len(non_merge)) / len(commits), 4) if commits else 0.0,
        "type_counts": dict(types), "type_counts_non_merge": dict(types_nm),
        "non_merge_bugfix_ratio": round(types_nm["bugfix"] / len(non_merge), 4) if non_merge else 0.0,
        "has_issue_ref": sum(c["has_issue_ref"] for c in commits),
        "has_issue_ref_ratio": round(sum(c["has_issue_ref"] for c in commits) / len(commits), 4) if commits else 0.0,
        "n_releases": len(rels), "first_release": rels[0]["version"] if rels else None,
        "last_release": rels[-1]["version"] if rels else None,
        "years": len({c["year"] for c in commits}),
        "insertions_non_merge": sum(c["lines_added"] for c in non_merge),
        "deletions_non_merge": sum(c["lines_deleted"] for c in non_merge),
        "release_loc_first": first_m["loc"] if first_m else None,
        "release_loc_last": last_m["loc"] if last_m else None,
        "release_funcs_first": first_m["n_functions"] if first_m else None,
        "release_funcs_last": last_m["n_functions"] if last_m else None,
    }


def export_csv(out_dir: str | Path, name: str, rows: list[dict[str, Any]], fieldnames: Optional[list[str]] = None) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return path
    fields = fieldnames or list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
    return path


def export_results(db, out_dir: str | Path) -> dict[str, Path]:
    """把全部分析结果导出为 CSV / JSON。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    yearly = yearly_stats(db)
    written["yearly_stats"] = export_csv(out, "yearly_stats.csv", yearly)
    authors = author_stats(db)
    written["authors"] = export_csv(out, "authors.csv", authors)
    written["hotspots"] = export_csv(out, "hotspots.csv", hotspot_stats(db, top=30))
    life = lifetime_stats(db)
    records = life.pop("_records")
    written["lifetimes"] = export_csv(out, "function_lifetimes.csv", records)
    written["survival"] = export_csv(out, "survival.csv", life["survival"])
    written["bugfix_phase"] = export_csv(out, "bugfix_phase.csv", bugfix_release_phase(db))

    releases = db.query(
        """SELECT r.tag, r.version, r.date, r.prev_tag, r.prev_version, r.bump, r.is_prerelease,
                  m.loc, m.sloc, m.n_files, m.n_functions, m.n_public_functions, m.n_classes, m.n_public_classes,
                  m.avg_complexity, m.median_complexity, m.max_complexity, m.avg_n_lines,
                  fprev.breaking_count, fprev.public_added_count, fprev.public_removed_count,
                  fprev.deprecated_removed_count, fprev.z3_status, fprev.z3_rules, fprev.z3_unsat_core,
                  fprev.z3_explanation
           FROM releases r
           LEFT JOIN release_metrics m ON m.release_id = r.id
           LEFT JOIN release_facts fprev ON fprev.release_id = r.id
           ORDER BY r.date, r.id"""
    )
    rel_rows = [dict(r) for r in releases]
    written["releases"] = export_csv(out, "releases.csv", rel_rows)
    written["z3_semver"] = export_csv(
        out, "z3_semver.csv",
        [r for r in rel_rows if r["z3_status"] == "violation" or r["z3_status"] == "consistent"],
        fieldnames=["tag", "prev_tag", "prev_version", "version", "bump", "breaking_count",
                    "public_added_count", "public_removed_count", "z3_status", "z3_rules",
                    "z3_unsat_core", "z3_explanation"],
    )
    removals = db.query(
        """SELECT r.tag, r.date, rm.path, rm.qualname, rm.commit_date, rm.kind, rm.detail,
                  rm.deprecated_before, rm.deprecated_releases, rm.deprecated_tags, rm.z3_status, rm.z3_unsat_core
           FROM removals rm JOIN releases r ON r.id = rm.release_id ORDER BY r.date, rm.path, rm.qualname"""
    )
    written["z3_deprecation"] = export_csv(out, "z3_deprecation.csv", [dict(r) for r in removals])
    breaking = db.query(
        """SELECT b.release_tag, b.commit_date, b.path, b.qualname, b.kind, b.detail, c.sha
           FROM breaking_changes b LEFT JOIN commits c ON c.id = b.commit_id
           WHERE b.is_public = 1 ORDER BY b.commit_date, b.id"""
    )
    written["breaking_changes"] = export_csv(out, "breaking_changes.csv", [dict(r) for r in breaking])
    type_rows = []
    total = db.scalar("SELECT COUNT(*) FROM commits") or 1
    for t, cnt in Counter(r["commit_type"] for r in db.query("SELECT commit_type FROM commits")).most_common():
        type_rows.append({"commit_type": t, "commits": cnt, "share_of_all": round(cnt / total, 4)})
    written["commit_types"] = export_csv(out, "commit_types.csv", type_rows)

    summary = {
        "overall": overall_summary(db),
        "concentration": concentration_stats(db),
        "lifetime": life,
        "table_counts": db.table_counts(),
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return written
