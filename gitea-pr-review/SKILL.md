---
name: gitea-pr-review
description: >-
  审查内网 Gitea（code.qzcloud.com）上的 Pull Request / 合并请求 / MR 并产出中文评审报告。
  只要用户给出一个 `.../pulls/N` 链接并要求做 PR Review / 代码评审 / code review / 审一下这个提交 /
  过一遍代码 / 评价这个 PR / 看看能不能合，或提到"把评审写入文件方便复制到 Git 网站"，就使用本技能——
  即使没明说"用 skill"。内网 Gitea 走不通 WebFetch，本技能改用 curl + Gitea API 抓取，并下载改动文件的
  base/head（以 merge_base 为基准）两版源码做语义级比对（而非仅看 diff 表面），核实每个疑似 bug 的真实
  调用链后按团队 house-style 输出评审 markdown。涉及 PVMultiForecast / EPF / qzcloud 仓库的 PR 审查尤其
  适用。反例（不要触发）：仅"解释某文件/某段 diff 是什么意思""把 PR 合并掉""帮我写 PR 描述""审我的论文"
  这类非 PR 代码评审的请求。
---

# Gitea PR Review（内网 code.qzcloud.com）

把"给一个 PR 链接 → 产出一份能直接贴到 Gitea 的中文评审 markdown"这件事做扎实。
核心理念：**评审质量取决于你是否真的读懂了代码，而不是把 diff 复述一遍。**

## 何时用

- 用户给出 `http://code.qzcloud.com/<owner>/<repo>/pulls/<n>` 并要求 review / 评审 / 评价 / 审一下。
- 用户说"把评价写入 `$YYMMDD-Review-$pull-id.md` 方便我复制到 Git 网站"之类。
- 任何针对该内网 Gitea 仓库（PVMultiForecast_new 等）的代码评审请求。

## 关键约束（先读，能省一轮试错）

1. **WebFetch 对内网 Gitea 不通**（socket 直接被关）。一律用 `curl` + Gitea API，已封装在
   `scripts/fetch_pr.py`。
2. **不要只凭 diff 下结论**。diff 会截断大文件、看不出函数是否真被调用、看不出 `*_old.py`
   是不是快照、看不出跨文件调用链。必须下载改动文件的 base 版与 head 版源码做语义比对。
3. **输出文件名**：默认 `<YYMMDD>-Review-<pull-id>.md`（`YYMMDD` 用**今天**的日期，不是 PR 创建日），
   写到当前工作区的 `pr-review/` 目录。**但若用户在请求里给了具体路径或文件名，以用户为准**——
   别用默认值覆盖用户的明确指定。
4. **中文输出**，沿用团队 house-style（见 `references/review-template.md`）。

## 工作流

### 1. 解析并抓取

从链接解析 `owner/repo/number`，然后跑抓取脚本（用 EPF conda 环境的 python 或系统 python3 都行）：

```bash
python3 ~/.claude/skills/gitea-pr-review/scripts/fetch_pr.py \
  "http://code.qzcloud.com/<owner>/<repo>/pulls/<n>" --out /tmp/pr<n>-material
```

它会落盘并打印一份摘要：

- `metadata.json` — 标题/正文/状态/base·head sha/加减行/changed_files
- `commits.json` — 提交列表（脚本会自动扫描 `未测试/未评审/恶性bug/精度效果未知` 等**成熟度信号**）
- `files.json` — 改动文件清单（status/additions/deletions）
- `pr.diff` — 完整 diff
- `base/<path>`、`head/<path>` — 每个改动**文本**文件的两版源码（二进制/超大文件自动跳过）。
  base 版用 **merge_base**（diff 的真实比较基准，即共同祖先）下载，所以即便 PR 已合并、目标分支
  之后又前进/重构，也能取到正确的"改动前"版本——这是只用 base 分支当前 tip 做不到的。
- `SUMMARY.txt` — 人读摘要 + **可疑文件标记**（`*_old`/`*_backup` 快照、`*.local.*`、非 ASCII 路径等）
  + **缺失清单**（哪些改动文件没取到 base/head 版）。

先读 `SUMMARY.txt`，它已经把规模、提交成熟度、可疑文件、缺失文件帮你点出来了。
**若 SUMMARY 报告某改动文件缺失 base 版**，说明你无法对它做语义比对——不要假装比对过，
在评审里如实标注"该文件未取到 base、结论待人工确认"，或手动用其它 sha 补齐后再下判断。

### 2. 读懂改动（这一步决定评审质量）

- 通读 `pr.diff` 建立全局认识，但**真正的判断来自 base/head 比对**：
  ```bash
  diff -u /tmp/pr<n>-material/base/<f> /tmp/pr<n>-material/head/<f>
  ```
- 区分三类改动，别把它们混为一谈：
  - **真逻辑变更**（要重点审）
  - **纯重排/改名/注释**（低风险，快速过）
  - **快照/副本文件**（如 `Predict_old.py`、`Train_old.py`、`*_backup.py`）——这是该团队反复出现的
    反模式：把旧文件当版本快照提交。Git 历史本身就是快照，应 `git rm`，用 tag 做回滚锚点。
- **顺着调用链查，不要停在单文件**。很多真 bug 跨文件：例如"优化器在 `train()` 顶部按
  `requires_grad` 过滤构建，而冻结状态由 `__init__` 决定、又被 Stage helper 翻转"这种问题，
  只看 `Train.py` 的 diff 是发现不了的，必须把 `__init__ → return_inited_model → train` 串起来读。
- grep 验证"是否真被调用 / 是否死代码 / 初值是否被全局 init 覆盖"等具体疑点（脚本已把源码下到本地，
  可直接 `grep -rn`）。

### 3. 核实再下笔（避免狼来了）

每写一条 bug 前，先在本地源码里把它的真实路径走一遍。宁可降级也不要误报。

> 真实例子：某 PR 新增的 `phy_*` 物理参数没列进 `_init_model_weights` 的 skip 列表，**看似**会被
> 重初始化覆盖。但实际追代码发现：初始化用 `if param.dim()>=2 ... elif 'weight' in name ... elif
> 'bias' in name`，而这些是 0 维、名字不含 weight/bias 的标量参数，会**穿过所有分支不被触碰**——
> 所以功能安全，只是缺显式保护。最终把它从"🚨 bug"降级为"💡建议"。核实这一步省下了一次误报。

### 4. 主动复用团队 house-style 的检查清单

这套仓库反复出现以下问题，审时主动核对（命中就写，没命中略过）：

- 提交进库的 `*_old.py`/`*_backup.py` 快照、副本
- 文件头 BOM（`xxd <file> | head -1` 看是否 `efbbbf` 开头）
- 硬编码常开的调试开关（如 `os.environ['UNET_TIMING']='1'`、`print` 计时）
- 中文 / 特殊字符的文件名或目录名（跨 OS / CI 风险）
- 提交进库的 `*.local.json` 等机器特定配置（含本地绝对路径、`G:\...`）
- 训练/推理输入不一致（train-serve skew）：同一融合层在 train 与 predict 收到的 `quality_ctx`/
  上下文字段不一致
- 默认关闭（`enable_xxx: False`）+ commit 自述"未测试/未评审"= 实际未验证的潜伏代码
- 函数内重复 import、死方法、命名混用（`station_id` vs `station_label`）

### 5. 写评审

严格按 `references/review-template.md` 的结构与分级输出到 `pr-review/<YYMMDD>-Review-<n>.md`：

- **一、概览** — 用 metadata + 你的比对结论，说清"这个 PR 实际改了什么"（区分真逻辑 vs 文档/快照灌水）
- **二、🚨 严重问题** — 阻塞合并的：正确性 bug、快照污染、未验证代码进集成分支
- **三、⚠️ 重要问题** — 建议合并前修：健壮性、train-serve skew、兼容性、静默失效
- **四、💡 小建议** — 可顺手或开 issue
- **五、✅ 值得肯定** — 真诚指出做得好的（向后兼容设计、共享 helper、数值守卫等）
- **六、合并建议** — 明确给出"建议合并 / 不建议合并"+ 最小修复集

要点：
- 引用具体 `file:line`（脚本下了源码，行号要对得上 head 版）。
- 给出可执行的修复方向，而非空泛批评。
- 语气专业、就事论事；分级要诚实（核实过的才进"严重"）。

完成后告诉用户文件路径，并提示可直接复制到 Gitea 评论框。

## 产物示例

本工作区 `pr-review/` 下已有 `260522-Review-23.md`、`260529-Review-24.md` 等历史评审，
体例以它们为准。`references/review-template.md` 是抽象后的骨架。
