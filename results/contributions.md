# 组员贡献度统计（由 scripts/contribution_report.py 依据 Git 提交记录自动生成）

- 生成时间：2026-12-24 17:25
- 提交总数：14；代码行（仅统计 src/、tests/、scripts/）新增 5243 行、删除 3 行，合计 5246 行

## 1. 总体贡献

| 组员 | 邮箱 | 提交数 | 提交占比 | 代码提交 | 文档/数据提交 | 代码新增行 | 代码删除行 | 代码行占比 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 凯赛尔·托合尼牙孜 | 341415985+cris7-bot666@users.noreply.github.com | 8 | 57.1% | 6 | 2 | 2274 | 3 | 43.4% |
| 李铭浩 | minghao@mail.dlut.edu.cn | 6 | 42.9% | 6 | 0 | 2969 | 0 | 56.6% |

## 2. 负责模块（按提交 scope 统计）

| 组员 | 负责模块（提交数） | 主要改动目录（文件次数） |
|---|---|---|
| 凯赛尔·托合尼牙孜 | docs×3; chore×1; db×1; figures×1; parser×1; tracker×1 | results×30; src/evotrace×9; README.md×3; docs×3; data×2; pyproject.toml×2 |
| 李铭浩 | cli×1; metrics×1; miner×1; scripts×1; test×1; z3×1 | tests×9; src/evotrace×6; scripts×3 |

## 3. 提交明细

| # | 提交 | 日期 | 作者 | 提交信息 | 改动文件数 | 代码增删行 |
|---:|---|---|---|---|---:|---:|
| 1 | 2c0469a | 2026-12-21 | 凯赛尔·托合尼牙孜 | chore: initialize evotrace project skeleton | 5 | +12 / -0 |
| 2 | 07a3899 | 2026-12-21 | 凯赛尔·托合尼牙孜 | feat(db): add data models and evotrace.db SQLite schema | 2 | +520 / -0 |
| 3 | 9f7e751 | 2026-12-21 | 凯赛尔·托合尼牙孜 | feat(parser): add ast complexity metrics and libcst parser with Python 2 shim | 2 | +600 / -0 |
| 4 | ee3d327 | 2026-12-21 | 李铭浩 | feat(miner): mine git history, releases lineage and classify commits | 2 | +641 / -0 |
| 5 | f46f6e3 | 2026-12-21 | 凯赛尔·托合尼牙孜 | feat(tracker): track function-level evolution and breaking API changes | 1 | +598 / -0 |
| 6 | 3396b13 | 2026-12-21 | 李铭浩 | feat(z3): verify SemVer and deprecation policies with z3-solver | 1 | +204 / -0 |
| 7 | 6d635bb | 2026-12-21 | 李铭浩 | feat(metrics): add release metrics, CSV/JSON export and Markdown report | 2 | +589 / -0 |
| 8 | 81693cb | 2026-12-21 | 凯赛尔·托合尼牙孜 | feat(figures): add 12 matplotlib visualizations | 1 | +542 / -0 |
| 9 | d2d8a5c | 2026-12-21 | 李铭浩 | feat(cli): add click CLI and reproduction scripts | 3 | +207 / -0 |
| 10 | 527ad49 | 2026-12-21 | 李铭浩 | test: add pytest suite with synthetic repository fixture and coverage | 9 | +1165 / -0 |
| 11 | 432597c | 2026-12-21 | 凯赛尔·托合尼牙孜 | docs: add README, course report and Flask empirical results in evotrace.db | 30 | +0 / -0 |
| 12 | f63575b | 2026-12-22 | 李铭浩 | feat(scripts): add contribution report generator for group members | 1 | +163 / -0 |
| 13 | dcb4919 | 2026-12-22 | 凯赛尔·托合尼牙孜 | docs: update group member info, division of labor and contribution records | 4 | +0 / -0 |
| 14 | HEAD | 2026-12-22 | 凯赛尔·托合尼牙孜 | docs: fill in student ID of group member Li Minghao and refresh contribution records | 6 | +2 / -3 |
