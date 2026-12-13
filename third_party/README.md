# 报告模板来源与离线重建

V-PASS 3.0 把文章结构、排版样式和统计内容分开维护。GitHub 星数来自本次获取时的仓库元数据，仅表示项目关注度。选择模板时另外考虑了独立 HTML 输出、中文表格、A4 打印、许可文件和无网络运行。

| 来源 | 获取时星数 | 工程内用途 |
|---|---:|---|
| [jgm/pandoc](https://github.com/jgm/pandoc) | 47,339 | 使用 3.1.11.1 的 [default.html5](https://github.com/jgm/pandoc/blob/714ed52213fd6649350ccebe741caefc11cc5a04/data/templates/default.html5) 生成标题、副标题、作者、摘要和正文结构。保留[原始模板](Pandoc/default.html5)与[仓库许可](Pandoc/COPYING.md)。 |
| [vincentdoerig/latex-css](https://github.com/vincentdoerig/latex-css) | 3,483 | 基于 [style.css](https://github.com/vincentdoerig/latex-css/blob/1fbe1d74f8ca33595a1d50c677810033da40aa52/style.css) 保留学术文章、图表、标题及正文的样式。附[原始 CSS](LaTeX.css/style.css)与 [MIT 许可](LaTeX.css/LICENSE)。 |

原始文件分别按所附上游许可保留。仓库根目录的 LICENSE 不替代第三方许可。提交号、获取路径和文件 SHA-256 见[版本记录](../validation/templates.json)。LaTeX.css 的示例首页只用作排版核对。

## 如何验证使用了上游模板

在工程根目录并使用本次相同的 Pandoc 版本，运行 `python -B tools/check_template.py`。脚本校验两个上游文件的校验值，用 Pandoc 将模板渲染为静态框架，写入中文摘要标题、页眉和正文位置，替换默认样式与加载策略。脚本从原始 CSS 去除字体文件引用，加上完整 MIT 许可。最后分别与运行时的 [article.html](../vpass/reporting/assets/article.html) 和 [academic.css](../vpass/reporting/assets/academic.css) 逐字比较，忽略文件首尾空白。本次比对通过。

## 报告生成

[briefs.py](../vpass/reporting/briefs.py) 负责披露条件、读者分流、结果图及复核信息。[trace.py](../vpass/reporting/trace.py) 从同一份统计结果生成计算表，转义文本并填入模板。[report.css](../vpass/reporting/assets/report.css) 为中文、窄屏和打印增加样式。演练报告有合成标记，研究报告需要通过审核和重算。报告运行时不调用 Pandoc，不从远程获取字体、脚本或样式。

在安装 Edge、Node.js 和 Playwright 的本地测试机上，可先创建一个空的输出目录，再运行 `node tools/check_layout.cjs 输出目录` 复查交互、390 像素宽度和 A4 打印。打印测试仅处理本工程的三个疫苗合成示例。运行记录见 [layout.json](../validation/layout.json)。
