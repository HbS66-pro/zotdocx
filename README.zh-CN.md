# zotdocx

[![tests](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml/badge.svg)](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml)

[English](README.md) | **中文**

用 Zotero 写 Word 论文时，常见三类烦心事：AI 写好或改写的论文里，正文引用 `[1]`、`[2,3]`、`[4-6]` 全是纯文本，得一个个手动插回 Zotero；正文删改引用后，表格、图题、表注里的 `[12]` 还停留在旧号；文档改多了，引注域容易跨段落裂开，或者因为文献库删过条目而断链。

`zotdocx` 直接检查和修复 `.docx` 里的 Zotero 引用域。它只改传入的文档本身，不改动文献库，也不会动你原有的排版和正文文字。

## 安装和试跑

需要 Python 3.9 及以上，唯一依赖是 `lxml`：

```bash
pip install zotdocx
```

不想直接拿真论文试的话，先跑 `demo` 看效果：

```bash
zotdocx demo
```

它会在当前目录生成一个带几处常见毛病的合成文档 `demo.docx`，做一遍 `status` 体检并打印一次 `renumber` 预演：

```text
demo.docx
  部件 7 个；document.xml 0.00 MB
  样式 未记录

域      3 = 引注 2 + 书目 1 + 其他 0
        跨段落：引注 0 · 书目 0
        位置：正文 2
条目    2 个
编号   显示 1–2；同条目多编号 0；单条目编号不符 2；多条目编号不符 0
上标   数字制引注 2 个：整条上标 2 · 整条非上标 0 · 域内混排 0
纯文本 正文 1 · 表格 1 · 表注图注 1 · 图题表题 1
```

需要接脚本时可以加 `--json`。`status` 的退出码含义：`0` 表示正常，`1` 表示查出问题，`2` 表示参数或文件错误。

## 遇到什么问题，跑哪条命令

所有修改类命令**默认只预演，不改文件**。确认无误后加上 `--apply` 才会落盘，原文件会自动备份为 `*.bak_<时间戳>`；也可以用 `--out 新文件.docx` 另存。

| 遇到的情况 | 对应命令 |
|---|---|
| 先给论文做个全面体检 | `zotdocx status 论文.docx` |
| 引注域跨段落裂开，或域内编号和页面显示不一致 | `zotdocx heal 论文.docx --apply` |
| 编号没按首次引用排序，或表格、图题、表注里的 `[12]` 还是旧号 | `zotdocx renumber 论文.docx --apply` |
| AI 写的纯文本论文或手敲正文里有 `[1]`、`[2,3]`、`[4-6]`，想自动批量上宏（无需 Word 里插过） | `zotdocx lift 论文.docx --apply` |
| 文献库删改重导过，文档里出现断链引用 | `zotdocx repair 论文.docx --apply` |
| Zotero 刷新时反复报「无法删除范围」 | `zotdocx patch --zotero-dir "C:\Program Files\Zotero" --auto --apply` |

拿到一篇编号乱掉的数字制论文，通常按这个顺序走一遍就够了：

```bash
zotdocx status 论文.docx
zotdocx heal 论文.docx --apply
zotdocx renumber 论文.docx --apply
```

## 命令一览

| 命令 | 作用 |
|---|---|
| `demo` | 生成合成示例 `demo.docx`，跑一遍检查和重排预演 |
| `status` | 报告域结构、条目数、编号一致性、上标状态、纯文本引用分布和断链情况 |
| `heal` | 把跨段引注域收回正确段落，对齐域内编号与页面显示编号 |
| `renumber` | 按首次引用顺序重排编号，同步更新表格、图题、表注里的纯文本数字 |
| `lift` | 把正文纯文本引用（`[1]`、`[2,3]`、`[4-6]`）批量转为 Zotero 活域（默认上标）：优先复用本文已有域，本文没出现过的自动对照文末参考文献表查 `zotero.sqlite` 从零造域 |
| `repair` | 对照 `zotero.sqlite`，按 item key 或完整题名重新接上断链 |
| `patch` | 检查或应用「无法删除范围」的 Zotero 客户端补丁 |

## 文献库查找顺序

`lift`（从零查库上宏）、`repair` 以及 `status` 的断链检查需要读取 `zotero.sqlite`（查询前会复制到临时文件，只读打开，用完自动清理），按以下顺序查找：

1. 命令行参数 `--zotero-db <路径>`
2. 环境变量 `ZOTERO_DB`
3. 默认路径 `~/Zotero/zotero.sqlite`

如果都没找到，文档内部的检查照常执行，只跳过断链那一项。

## 处理原则与样式支持

- 修改文档时只替换 zip 包内的 `word/document.xml`，其余部件逐字节原样保留。
- 表格、图题、表注里的引用保持纯文本，`renumber` 只同步里面的数字，不会把它们硬转成域。
- 扫描图题、表注和参考文献区时，同时识别中英文常见写法（图 / 表 / 注 / 参考文献，Figure / Table / Note / References）。
- `status`、`heal`、`repair` 适用于任意 Zotero CSL 样式；`renumber` 和 `lift` 针对数字制样式（GB/T 7714、IEEE、Nature、Vancouver 等），遇到 APA、Harvard 这类著者-出版年样式会自动跳过。

## 解决「无法删除范围」：Zotero 集成补丁

如果 Zotero 刷新时一直报 **无法删除范围（Cannot delete range）**，问题出在 Zotero 自身的 Word 集成脚本，单修 `.docx` 还会复发。可以给 Zotero 打上补丁：

```powershell
zotdocx patch --zotero-dir "C:\Program Files\Zotero" --auto --apply
```

执行时会先备份 `omni.ja`，用本项目自写的 MIT 片段改写里面的 `integration.js`，重建并校验通过后再替换原文件。注意这个改动落在 Zotero 安装目录里，Zotero 更新后会覆盖掉，升级完再跑一次即可。细节和手工方案见 [docs/integration-patch.zh-CN.md](docs/integration-patch.zh-CN.md)。

补丁的副作用是：走纯文本写入路径会丢掉 `\super`，导致正文引用号变成平排。配套的 Word 宏在 [docs/word-superscript.zh-CN.md](docs/word-superscript.zh-CN.md)，装好后可以自动把上标补回来。当前文档有多少条没上标，跑 `zotdocx status` 就能看到：

```text
上标   数字制引注 32 个：整条上标 32 · 整条非上标 0 · 域内混排 0
```

## 已知限制

- 目前只在 Windows + Microsoft Word 环境下验证过。
- `lift` 从零造域时，以文末纯文本参考文献表为线索，按 DOI / 归一化题名（+年份/作者消歧）严格匹配 `zotero.sqlite`（不猜不编）；未入库、题名被改写或库里重名多义的条目会跳过并在输出里报出（加 `--show-text` 可看完整题名与原文线索），且不会自动删掉文末原有纯文本参考文献。
- 全新纯文本稿件跑完 `lift --apply` 后，回 Word 点一次 Zotero **Refresh** 即可接管所有新域（首次使用会弹出样式选择）；需要活参考文献表时再点 **Add/Edit Bibliography** 后手动删去旧文本即可。
- `repair` 只按 item key 或完整题名精确匹配，匹配不上的直接报错，不做模糊猜测。
- `patch` 需要 Zotero 安装目录的写权限；如果目标版本里的 `setText` 写法不符预期，会直接退出，不改动原文件。

## 本地开发与测试

从源码安装用 `pip install .`，测试命令：

```bash
python tests/run_all.py
```

测试使用运行期动态生成的合成中英文文档，仓库里不含任何真实论文或文献库数据。GitHub Actions 上同步跑了 Python 3.9、3.11、3.13 的测试。

## 许可

MIT 协议，见 [LICENSE](LICENSE)。
