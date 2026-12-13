# 在 GitHub 上参与 V-PASS

用自己的 GitHub 账号就能参与。编辑代码、上传资料和提交修改都可以在浏览器里完成，无需注册 V-PASS 账号、部署服务器或连接共享盘。

[打开完整源码编辑器](https://github.dev/chymlltrn/V-PASS) · [Fork 项目](https://github.com/chymlltrn/V-PASS/fork) · [参考材料](references/) · [查看合并请求](https://github.com/chymlltrn/V-PASS/pulls)

## 选择提交方式

| 你的权限 | 如何提交 |
| --- | --- |
| 公开贡献者 | 点击 [Fork](https://github.com/chymlltrn/V-PASS/fork)，在自己的副本里编辑或上传文件。提交后点击 **Contribute → Open pull request**，目标选 `chymlltrn/V-PASS` 的 `main`，维护者合并后生效。 |
| 受邀协作者 | 接受 GitHub 邀请后，在原仓库编辑或上传。点击 **Commit changes** 即可直接提交到允许写入的分支。多人同时修改时，建议选择新分支并提交 Pull Request。 |
| 仓库所有者 | 在 [Settings → Collaborators](https://github.com/chymlltrn/V-PASS/settings/access) 点击 **Add people**，输入对方的 GitHub 用户名。公开仓库中，只有需要直接写入的人才需要邀请。 |

## 在网页上修改源码

1. 点击下面的文件链接，再点击右上角的铅笔。若 GitHub 提示创建分支或 Fork，按提示继续。多文件修改可在仓库首页按 `.` 打开 [github.dev](https://github.dev/chymlltrn/V-PASS)。
2. 编辑并核对差异。在普通网页点 **Commit changes**。在 github.dev 打开“源代码管理”，选择要提交的文件，填写说明并提交到分支。
3. 需要合并时，在 [Pull requests](https://github.com/chymlltrn/V-PASS/pulls) 发起请求。说明改变了什么、如何验证。界面改动可附合成示例截图，统计改动请写明适用条件、估计目标和复算影响。可在 [Actions](https://github.com/chymlltrn/V-PASS/actions) 查看测试结果。

| 想修改的部分 | 源文件 |
| --- | --- |
| 初次引导、多疫苗交叉分析、总控台 | [主界面](vpass/server/static/index.html) |
| 通用统计界面和知识检索 | [方法工作台](vpass/server/static/lab.html) |
| 变量检索、方法匹配 | [检索](vpass/library/search.py) · [分析方案](vpass/agent/plan.py) |
| 统计分析与报告 | [统计引擎](vpass/stats/reproducible_engine.py) · [报告生成](vpass/reporting/briefs.py) |
| 批次、审核和复算 | [批次调度](vpass/workflow/batches.py) · [研究工作流](vpass/workflow/service.py) |
| API 与权限 | [服务入口](vpass/server/app.py) |
| 项目技能 | [技能目录](vpass/skills_library/) |
| 测试 | [测试目录](tests/) |

根目录和 `docs/` 中的演示页是生成的快照。修改交互请从 `vpass/server/static/` 的源码开始。重建静态演示、校验清单和既有结果的复算属于单独的发布步骤。

## 上传参考材料

在有写入权限的仓库打开 [references/](references/)，点击 **Add file → Upload files**，拖入文件，再点 **Commit changes**。受邀成员可以直接[上传到原仓库](https://github.com/chymlltrn/V-PASS/upload/main/references)。其他成员先在自己的 Fork 中上传，再提交合并请求。文献链接可以直接编辑[资料链接表](references/LINKS.md)。

请仅放入允许公开再分发的参考材料。不能公开全文时，提交 DOI 或正式来源网址。不要上传真实研究数据、身份信息、完整私有索引、内部报告、密码、密钥和本地备份。提交前也请核对文档属性、批注、隐藏表格和截图。

## 可选的本地测试

只有需要运行工作台或本地测试时才需要安装环境。以下示例适用于 Windows PowerShell 与 Python 3.12。使用 Fork 时将克隆地址换为自己的仓库。

```powershell
git clone https://github.com/chymlltrn/V-PASS.git
Set-Location V-PASS
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-team.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\start_batch.cmd
```

使用独立开发目录和合成数据。`SHA256SUMS.txt` 对应交付快照，修改其中的文件后运行 `tools/verify_package.py` 会显示差异。请保留旧版校验依据，避免为日常提交重写历史演示或旧分析记录。

详见 GitHub 官方指南中的[仓库权限](https://docs.github.com/en/account-and-profile/reference/permission-levels-for-a-personal-account-repository)、[网页编辑](https://docs.github.com/en/repositories/working-with-files/managing-files/editing-files)和[上传文件](https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository)。
