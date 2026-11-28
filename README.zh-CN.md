# zotdocx

[![tests](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml/badge.svg)](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml)

[English](README.md) | **中文**

`zotdocx` 是一个直接检查和修复 Word（`.docx`）中 Zotero 引用域的命令行工具。它只修改传入的 `.docx` 文件，不写入 Zotero 数据库，也不改动文档原有排版。

所有写操作默认处于干跑（dry-run）模式，只输出变更预演；显式传入 `--apply` 才会落盘，并自动备份原文件。

## 解决什么问题

- **AI 写作或改写后，正文引用退化为纯文本**  
  使用 AI 起草、润色或扩写论文时，生成的正文引用（如 `[1]`、`[2,3]`、`[4-6]`）都是纯文本，粘贴进 Word 后无法被 Zotero 识别，传统做法只能逐条删掉重插。只要对应文献已在本地 Zotero 库中、且文末带有参考文献表，`zotdocx lift` 会以文末参考文献为线索查询本地库，从零构造标准 Zotero 引注域并默认设为上标；即便文档从未插入过任何 Zotero 域也可直接使用。
- **正文删改引用后，表格、图题、表注里的编号滞后**  
  在数字制论文（如 GB/T 7714、IEEE、Nature、Vancouver）中，正文调整引用顺序后，Zotero 不会更新表格单元格、图题和表注里的纯文本 `[12]`。`zotdocx renumber` 按首次出现顺序统一正文编号，并同步更新这些区域的纯文本数字，同时保持它们为纯文本，不强行转为域。
- **引注域跨段落裂开或域内编号失配**  
  反复编辑正文容易把 Zotero 引注域的结束标记带入下一段，或导致域内 JSON 编号与页面显示不一致，进而引发 Zotero 刷新异常。`zotdocx heal` 将跨段域尾收回原段落，并以页面显示为准对齐域内编号。
- **文献库删改重导导致引用断链**  
  清理或重导 Zotero 条目后，文档里指向旧 ID 的引用会失效。`zotdocx repair` 对照本地 `zotero.sqlite`，按 item key 或精确题名重新关联到有效条目。
- **Zotero 刷新时反复报「无法删除范围」**  
  部分 Windows + Word 环境下，Zotero 写入 RTF 引文块时会触发「无法删除范围（Cannot delete range）」。`zotdocx patch` 可为本地 Zotero 的 `omni.ja` 应用纯文本写入补丁，并配套提供 Word 端自动补上标宏。

## 安装与常用流程

需要 Python 3.9 及以上，唯一第三方依赖是 `lxml`：

```bash
pip install zotdocx
```

### 场景一：把 AI 生成的纯文本论文引用批量转为 Zotero 活域

```bash
# 1. 先预演并核对每条参考文献命中了 Zotero 库中的哪篇文献（不修改文件）
zotdocx lift 论文.docx --show-text

# 2. 确认无误后写入（自动生成 .bak 备份；未入库或重名多义的条目会跳过并报出）
zotdocx lift 论文.docx --apply
```

写入后在 Word 中点一次 Zotero **Refresh** 即可接管所有新域（全新文档会先弹出引用样式选择框）。如需生成活参考文献表，在文末点 **Add/Edit Bibliography** 后手动删除原有纯文本参考文献即可。

### 场景二：整理已有 Zotero 引用的数字制论文

```bash
zotdocx status 论文.docx            # 只读体检：域结构、编号一致性、上标状态、断链
zotdocx heal 论文.docx --apply      # 修复跨段域与域内编号不一致
zotdocx renumber 论文.docx --apply  # 按首次引用重排，并同步表格、图题、表注中的纯文本编号
```

如果不方便直接拿真实稿件尝试，可以先运行 `zotdocx demo`，在当前目录生成一份合成文档 `demo.docx` 并运行一次体检与重排预演。

## 命令一览

所有修改类命令均支持 `--apply`（原地写入并自动备份为 `*.bak_<时间戳>`）和 `--out <新路径>`（另存）。

| 命令 | 作用 | 是否读取 `zotero.sqlite` |
|---|---|---|
| `demo` | 生成不含真实文献的合成文档 `demo.docx`，演示 `status` 与 `renumber` 预演 | 否 |
| `status` | 体检域结构、跨段情况、编号一致性、上标覆盖、纯文本分布及断链（支持 `--json`、`--show-text`） | 可选（用于查断链） |
| `heal` | 将跨段引注域收回正确段落，同步域内编号与页面显示 | 否 |
| `renumber` | 按首次引用顺序重排数字制编号，并同步表格、图题、表注里的纯文本数字（`--skip-note` 可跳过表注） | 否 |
| `lift` | 将正文纯文本引用转为上标 Zotero 活域：优先复用本文已有单条目域，其余查库从零造域（支持 `--no-lib`、`--show-text`） | 可选（从零造域时需要） |
| `repair` | 按 item key 或完整题名重连断链引用 | 是 |
| `patch` | 检查或应用 Zotero `omni.ja` 的「无法删除范围」修复补丁（`--auto` 自动改写） | 否 |

## 工作机制与边界

### 文件与数据安全

- **最小改动**：修改 `.docx` 时仅替换 zip 包内的 `word/document.xml`，其余所有部件逐字节原样保留；写入前先执行 XML 解析校验与压缩包自检。
- **只读查库**：`lift`、`repair` 与 `status` 查询 `zotero.sqlite` 时，会先复制到临时文件再只读打开，查询结束后自动清理临时副本，不写入文献库。查找顺序：`--zotero-db <路径>` → 环境变量 `ZOTERO_DB` → `~/Zotero/zotero.sqlite`。
- **隐私保护**：默认终端输出只包含编号、ID、计数与状态，不打印论文正文或文献题名；需要核对明细时再显式传入 `--show-text`。
- **脚本集成**：`status --json` 仅输出结构化 JSON；退出码约定为 `0`（正常）、`1`（检出问题）、`2`（参数或文件错误）。

### 匹配规则与已知限制

- **严格匹配，不做模糊猜测**：
  - `lift` 从零造域时自动排除 Zotero 中的附件、笔记、批注和回收站条目，按 **DOI 精确 → 归一化题名包含 → 年份与第一作者消歧** 匹配。库中不存在、题名被改写或存在重名多义的条目一律跳过并明确报出。
  - `lift` 支持整句单 run 内嵌引用拆分、相邻纯文本 run 碎片（如 `[`+`1`+`]`）以及连号区间（如 `[1-3]`、`[1–3]`）；访问日期（如 `[2026-05-17]`）、表格、图题、表注及文末原参考文献表均不会被改写或删除。
  - `repair` 仅按 item key 或完整题名精确匹配，无法唯一确认的条目交由人工处理。
- **样式范围**：`status`、`heal`、`repair` 适用于任意 CSL 样式；`renumber` 与 `lift` 面向数字制样式，识别中英文常见标注（图 / 表 / 注 / 参考文献，Figure / Table / Note / References）。
- **平台说明**：当前仅在 Windows + Microsoft Word 环境下完成实测验证。

## 解决「无法删除范围」：Zotero 集成补丁

若 Zotero 在 Word 中刷新时反复报 **无法删除范围（Cannot delete range）**，可先退出 Zotero 与 Word，在有写权限的终端中执行：

```powershell
zotdocx patch --zotero-dir "C:\Program Files\Zotero" --auto --apply
```

执行前会备份原 `omni.ja`，注入本项目自写的 MIT 片段（`zotdocx/data/plaintext-fix.js`），校验通过后替换原文件。Zotero 升级会覆盖 `omni.ja`，升级后重新运行即可。细节与手工方式见 [docs/integration-patch.zh-CN.md](docs/integration-patch.zh-CN.md)。

该补丁通过纯文本路径避开 RTF 段落标记删除问题，副作用是正文引用号会变为平排。可通过配套 Word 宏自动补回上标，安装与使用方式见 [docs/word-superscript.zh-CN.md](docs/word-superscript.zh-CN.md)。

## 开发与测试

```bash
pip install .
python tests/run_all.py
```

测试套件全部基于运行期生成的合成中英文文档与合成数据库，仓库中不含任何真实论文或文献库数据。GitHub Actions 在 Python 3.9、3.11、3.13 上持续运行回归测试。

## 许可

MIT 协议，见 [LICENSE](LICENSE)。
