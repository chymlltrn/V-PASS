# V-PASS 协作指南

## 第一次参与

接受仓库邀请后，使用自己的 GitHub 账号克隆仓库。以下命令在 Windows PowerShell 中执行。推荐使用 Python 3.12。

```powershell
git clone https://github.com/chymlltrn/V-PASS.git
Set-Location V-PASS
python -B tools/verify_package.py
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\start_batch.cmd
```

仅查看合成示例时，在本机打开 `index.html`、`dashboard.html` 或 `batch.html` 即可。GitHub 的文件页面展示源代码。新计算要启动本机服务。仓库中不含教材原文、私有索引、研究数据或项目登录凭据。

## 共同维护资料

参与网站协作请阅读[团队指南](TEAM.md)。资料发布、修订和回看历史版本在开发者网站完成，只有不含私有信息的[目录卡](catalog/)需要提交到 GitHub。将网站导出的 JSON 保存为对应的编号文件，运行以下检查后，使用单独分支提交目录修改。

```powershell
.\.venv\Scripts\python.exe -B -m team --check-catalog
git add -- catalog/KB-0001.json
git diff --cached
```

示例编号需替换为实际编号。网页直接上传也须先在本机检查。目录卡不包含原始文件、标题、文件指纹和路径。目录卡随版本更新，由目录检查器独立验证。

## 从哪里开始修改

| 目标 | 对应源文件 |
| --- | --- |
| 引导、交叉分析页、矩阵和森林图 | [主界面](vpass/server/static/index.html) |
| 通用方法工作台 | [方法界面](vpass/server/static/lab.html) |
| 团队网站、资料版本与账号 | [团队模块](team/) |
| API 与鉴权 | [服务入口](vpass/server/app.py) |
| 批次生成、审核与多重检验 | [批次调度](vpass/workflow/batches.py) |
| 审计、单项复算与签发 | [工作流](vpass/workflow/service.py) |
| 统计引擎 | [分析程序](vpass/stats/reproducible_engine.py) |
| 综合报告 | [报告生成](vpass/reporting/briefs.py) |
| 用例与自动测试 | [测试目录](tests/) |

根目录和 `docs/` 中的演示页面由 `tools/build_demo.py` 生成。日常开发请修改源文件，在本机服务查看效果。重建演示会改变编号、时间和校验值，建议单独提交。发布前用经审核的合成示例重新生成，并核对公开清单。`SHA256SUMS.txt` 对应交付快照，修改已登记文件会触发差异提示。

## 提交一项修改

```powershell
git switch main
git pull --ff-only
git switch -c feature/matrix-labels
```

完成修改后，使用合成数据运行测试。下面以修改主界面为例，提交时列出实际修改的文件。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B tools/check_local.py
git add -- vpass/server/static/index.html
git diff --cached --stat
git diff --cached
git commit -m "Improve labels in the vaccine outcome matrix"
git push -u origin HEAD
```

到 [Pull requests](https://github.com/chymlltrn/V-PASS/pulls) 新建合并请求，选择 `main` 为目标分支。描述问题、改动及验证方式。界面改动附合成示例截图。统计改动注明估计目标、适用人群、时间窗、模型假设和验证依据。

## 研究资料边界

只提交可共享的代码、文档、合成示例和经审核的目录卡。请勿将真实研究文件、患者信息、内部研究报告、含身份信息的截图、角色凭据、教材 PDF 或全文索引放入 Git、Issue、Pull Request 或 Actions 日志。使用独立的本地项目目录进行开发。协作者使用各自的账号和凭据。
