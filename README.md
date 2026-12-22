# evotrace —— 开源 Python 项目演化规律分析工具

> 2026 年《开源软件基础》课程大作业 · 2 人小组
>
> - 组长：凯赛尔·托合尼牙孜（20242081593，GitHub：cris7-bot666）——总体架构、数据库设计、解析与追踪核心、可视化、报告与实证分析
> - 组员：李铭浩（GitHub：kopry1，minghao@mail.dlut.edu.cn）——Git 挖掘与提交分类、z3 校验、指标与导出、CLI/脚本、pytest 测试、贡献度统计

**evotrace** 是一个基于 **Git 历史挖掘 + libcst / ast 静态分析 + z3-solver 约束求解** 的
开源软件仓库演化分析工具，并以流行开源 Web 框架 **Flask（pallets/flask）** 为实证对象，
回答四类问题：

1. **提交活动规律**：提交量、合并提交比例、活跃贡献者规模与作者集中度如何随年份演化？
2. **缺陷修复规律**：缺陷修复提交占比、发布周期内各时间窗的修复密度、哪些文件/函数是变更热点？
3. **函数级演化**：函数/方法如何诞生、修改、搬移、改名与消亡？复杂度与生命周期如何分布？
4. **API 稳定性**：哪些发布包含破坏性变更？它们是否遵守语义化版本（SemVer）与「先弃用再移除」纪律？

> 命名说明：按照课程要求「将项目中的某个实体/类/数据库名称设置为 evotrace」，
> 本项目将 **SQLite 数据库命名为 `evotrace`**（文件 `evotrace.db`），Python 包名、命令行入口
> 也统一命名为 `evotrace`。

---

## 1. 安装

要求 Python ≥ 3.10（开发环境 Python 3.11）。

```bash
python -m pip install -e ".[dev]"
```

或手动安装依赖：`pip install click GitPython libcst matplotlib z3-solver rich pytest pytest-cov`

## 2. 快速开始（以 Flask 为例）

```bash
# 1) 克隆被分析的开源仓库（需要完整历史）
git clone https://github.com/pallets/flask.git work/flask

# 2) 一键执行：采集 → 分析 → 出图/摘要
evotrace run-all --repo work/flask --package flask --workdir work/flask-evotrace --force
```

执行完成后：

- `work/flask-evotrace/evotrace.db`：SQLite 数据库（数据库名 evotrace）
- `work/flask-evotrace/results/*.csv|json|md`：统计表格与 Markdown 摘要
- `work/flask-evotrace/results/figures/*.png`：12 张论文用图

也可以分阶段运行：

```bash
evotrace collect --repo work/flask --package flask --db evotrace.db --force   # 阶段 1：Git + 函数追踪
evotrace analyze --repo work/flask --package flask --db evotrace.db --out results  # 阶段 2：发布度量 + z3 校验 + 导出
evotrace report  --db evotrace.db --out results                               # 阶段 3：图表 + Markdown
evotrace info    --db evotrace.db                                             # 查看各表记录数
```

> 不安装也可以直接以模块方式运行：`$env:PYTHONPATH="src"; python -m evotrace ...`（PowerShell）
> 或 `PYTHONPATH=src python -m evotrace ...`（bash）。

## 3. 命令一览

| 命令 | 说明 |
|---|---|
| `evotrace collect` | 遍历 Git 提交历史（`git log --numstat`）、解析语义化版本标签、沿主线（first-parent 链）用 libcst 解析发生变化的包内 Python 文件，追踪函数级演化并写入 `evotrace.db` |
| `evotrace analyze` | 解析每个发布标签的完整包快照（代码规模、函数数、复杂度），计算发布事实并调用 z3 校验 SemVer 与弃用纪律，导出 CSV/JSON |
| `evotrace report` | 用 matplotlib 生成 12 张图，生成 `report.md` 摘要 |
| `evotrace run-all` | 依次执行 collect → analyze → report |
| `evotrace reclassify` | 用当前分类规则重新标注已有数据库的提交类型（无需重新挖掘 Git 历史） |
| `evotrace info` | 打印数据库各表记录数与总体摘要 |

## 4. 分析口径（可复现、可核查）

- **提交范围**：`git log HEAD` 可达的全部提交（Flask：5566 个）。
- **代码演化范围**：包内 Python 源码（Flask：`flask/`、`src/flask/`、`flask.py`，排除 0.9/0.10 的
  `flask/testsuite/` 测试代码）；沿主线 first-parent 链逐提交与第一父提交比较（Flask：938 个改动包代码的主线提交）。
- **路径归一化**：去掉 `src/` 布局前缀，使 2019 年 `flask/ → src/flask/` 的目录迁移不会误判为 API 变更。
- **静态解析**：libcst 抽取函数/方法/类、参数、注解、默认值、装饰器、文档串；标准库 ast 计算圈复杂度
  （公式见 `src/evotrace/complexity.py` 文档串）、返回/抛出/调用计数；`raise a, b`、`print x`、`except E, e:`
  等 Python 2 旧语法在解析失败时通过最小语法垫片自动改写（`ModuleInfo.py2_shim` 标记）。
- **函数实体追踪**：同名同限定名（qualname）逐一比对签名、函数体 AST 指纹（忽略格式、注释与文档串）、
  文档串和装饰器；消失与新增的函数按函数体 AST 指纹匹配识别「改名 / 搬移」；若方法被搬到旧类的
  **基类**且子类通过继承仍可访问，记为 `inherited move`，不算破坏性变更。
- **破坏性变更（公开 API）**：公开函数被移除、被搬移/改名（继承迁移除外）；公开函数删除参数、参数改名、
  新增必填参数、参数种类变化（如变为 keyword-only）、移除默认值。新增可选参数、`*args/**kwargs`、
  返回注解变化不算破坏性变更。公开 API 定义为：模块名不以「单下划线」开头（`__init__` 除外）且
  函数/方法名不以「单下划线」开头（双下划线方法如 `__init__` 视为公开）。
- **提交分类**：`merge / release / docs / tests / chore / bugfix / feature / refactor / other`，
  规则见 `src/evotrace/bugfix.py`，按优先级判定；第 5 章报告给出人工抽样复核的准确率。
- **z3 校验规则**：
  - 新版本主版本号 ≥ 1：`R1` 有破坏性变更 ⇒ 必须升主版本；`R2` 无破坏性变更且有新增公开 API ⇒ 至少升次版本；
  - 新版本为 0.x：`R1_0x` 有破坏性变更 ⇒ 至少升次版本（0.x 阶段次版本号等价于主版本号）；
  - 弃用纪律 `P1`：公开 API 被移除前，至少应有一个更早的已发布版本将其标记为 deprecated。
  违规时用 z3 的 `unsat_core()` 给出冲突的事实/规则集合，并做反事实查询（禁用某条规则后是否可满足）。

## 5. 数据库 `evotrace.db` 表结构

| 表 | 作用 |
|---|---|
| `meta` / `repos` / `analysis_runs` | 元数据、仓库信息、运行记录 |
| `commits` / `commit_files` | 提交（作者、时间、增删行、类型、是否合并/发布/引用 issue）与文件改动 |
| `releases` | 语义化版本标签、日期、前驱发布、版本增量（major/minor/patch） |
| `functions` | 函数/方法实体：出生/消亡提交与日期、版本数、复杂度极值、公开性、是否曾弃用 |
| `function_versions` | 函数每次实质变化后的版本快照（签名、行数、复杂度、文档串、弃用标记、指纹） |
| `function_changes` | 变更事件（added / body_changed / signature_changed / body_and_signature / doc_changed / decorator_changed / moved / moved_to_base / renamed / removed）及破坏性标记 |
| `breaking_changes` | 公开破坏性变更事件及归属的发布版本 |
| `release_metrics` | 每个发布时点的代码规模、函数/类数量、复杂度统计 |
| `release_facts` | 每个发布跃迁的观测事实、z3 状态、unsat core、解释 |
| `removals` | 公开 API 移除事件及弃用纪律校验结果 |

## 6. 项目结构

```
evotrace/
├── src/evotrace/
│   ├── models.py       # 数据类模型
│   ├── db.py           # SQLite 访问层（数据库 evotrace.db）
│   ├── git_miner.py    # Git 历史 / 标签 / 主线代码差异挖掘（GitPython + git CLI）
│   ├── complexity.py   # ast 圈复杂度与代码度量
│   ├── cst_parser.py   # libcst 结构化解析（签名/参数/装饰器/弃用标记/函数体指纹）
│   ├── tracker.py      # 函数级演化追踪与破坏性变更判定
│   ├── bugfix.py       # 提交类型与缺陷修复分类器
│   ├── z3_verify.py    # z3-solver SemVer 约束校验与弃用纪律校验
│   ├── metrics.py      # 发布快照、统计指标、CSV/JSON 导出
│   ├── figures.py      # matplotlib 可视化（12 张图）
│   ├── report.py       # Markdown 摘要
│   └── cli.py          # click 命令行入口
├── tests/              # pytest 测试（60 个用例，含微型合成仓库端到端测试，语句覆盖率 94%）
├── scripts/            # 一键复现脚本（bash / PowerShell）与贡献度统计脚本 contribution_report.py
├── data/evotrace.db      # Flask 实证分析数据库（数据库名 evotrace）
├── results/            # Flask 实证分析结果（CSV/JSON/图/Markdown）
├── docs/               # 课程报告（docx / pdf）与设计图
└── pyproject.toml
```

## 7. 组员贡献度统计

组员贡献度由 Git 提交记录自动核算，不手工估算：

```bash
python scripts/contribution_report.py --repo . --out results
```

脚本以提交作者邮箱区分成员，统计每人提交数、提交占比、代码新增行（仅统计 `src/`、`tests/`、`scripts/`，不含报告与结果数据）以及负责模块，输出 `results/contributions.csv` 与 `results/contributions.md`。当前仓库 13 次提交的作者分别为：组长 7 次（占 53.8%）、组员 6 次（占 46.2%）；代码行贡献约为 43% 与 57%，详见 `results/contributions.md`。推送到 GitHub 后，仓库的 Contributors 页面与 `git shortlog -sne` 可进一步核对。

## 8. 测试

```bash
pytest --cov=evotrace --cov-report=term-missing
```

测试在临时目录构造一个包含 11 次提交、9 个语义化版本标签的微型 Git 仓库（共 60 个用例），覆盖：
初始导入、缺陷修复、文档提交、新功能、破坏性参数删除、弃用、移除、跨文件搬移、改名、
方法迁移到基类（继承可达，非破坏性）、新增可选参数与新增公开函数等情节；
并端到端验证 CLI、数据库内容、z3 校验结论、12 张图与全部导出文件。

## 9. 许可证

MIT License（见 `LICENSE`）。
