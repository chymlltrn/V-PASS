# V-PASS V3.3 · 疫苗人群研究工作台

**本地研究原型　｜　3.3.0　｜　2026 年 12 月 14 日**

[3.3 使用与验证](V33.md)　·　[R 与 Python 交叉复算](validation/r_crosscheck.json)　·　[本地模型实测与失败记录](validation/model_33.json)　·　[方法复核与失败案例](CASEBOOK.md)

在本地服务“研究与复核”左侧展开“纵向研究 · 序贯试验与 SCCS”。演练模式有两份独立合成日表。提交方案、审核计算并签发后可从总控台回看和下载。普通行表不会自动转换成纵向记录。

真实本地小模型在 320 道外部证据方向题上答对 92 道。当前模型接口只允许建议复核重点。科研流程仍需人工审核。

[后端复盘与配置](BACKEND_REVIEW.md)　·　[50 项合成场景评分](validation/agent_benchmark.json)　·　[15 万人规模验证](validation/scale.json)

本地服务的“识别研究条件”会生成待确认草案。可输入“流感疫苗与心脑血管事件”，再输入“改为女性，65至80岁，优先疾控报告”点“追加条件”。同一浏览器标签页可在 24 小时内恢复最近的草案。清除草案不删除已提交的研究。静态网页只展示合成案例。

升级会改变统计代码和技能指纹。复核升级前签发的项目，请保留原始工作区与匹配的旧版代码（[3.2.1](https://github.com/chymlltrn/V-PASS/tree/28719c445accbe0ce42216954660aacabefbc285) 或 [3.2.0](https://github.com/chymlltrn/V-PASS/tree/f80de83404243921adb5a82f58c9a78c3ca8c2a0)）和依赖。

## 直接在 GitHub 上协作

[打开网页源码编辑器](https://github.dev/chymlltrn/V-PASS)　·　[编辑工作台](https://github.com/chymlltrn/V-PASS/edit/main/vpass/server/static/index.html)　·　[参考材料](references/)　·　[提交合并请求](https://github.com/chymlltrn/V-PASS/compare)　·　[协作指南](CONTRIBUTING.md)

| 想做什么 | 在浏览器里操作 |
| --- | --- |
| 修改项目源码 | 打开 [源码目录](vpass/)，选中文件点铅笔，或在仓库首页按 `.` 编辑多个文件。 |
| 上传讲义、PDF、字典等参考材料 | 受邀协作者可[直接上传文件](https://github.com/chymlltrn/V-PASS/upload/main/references)。其他贡献者先 [Fork](https://github.com/chymlltrn/V-PASS/fork)，在自己的 `references/` 中上传。也可[补充资料链接](references/LINKS.md)。 |
| 提交修改 | 有写入权限的协作者可直接提交到原仓库。其他人从 Fork 提交 [Pull Request](https://github.com/chymlltrn/V-PASS/pulls)，由维护者合并。 |

使用 GitHub 账号即可参与，无需部署服务或申请工作台账号。请仅提交可以公开的文件。真实研究数据、私有索引和本地备份不得上传。

## 工作台概览

V3.2 将研究问题、数据源、统计方案、两次人工审核和报告关联到同一次运行。默认使用合成数据。适合验证数据流程与方法，尚未经过院内安全验收、真实病例确认和独立科研验证。

[交叉分析回放](batch.html)　·　[打开结果总控台](dashboard.html)　·　[打开离线示例](index.html)　·　[修复与验收说明](V3_使用与验收.md)　·　[综合报告示例](examples/VAX_FLU_OUT_MACE_all.html)　·　[规模复测](validation/scale.json)　·　[测试记录](validation/tests.txt)

在“主要结果”右侧点击“查看计算过程”，再按步骤切换。队列分析展示人时、权重、平衡、模型和敏感性分析。固定窗口分析展示病例分母、事件窗、精确区间及方法前提。下载综合报告后，在“统计技术报告”中可打印完整过程和依据。

[查看疫苗模拟记录](validation/rounds/)　·　[本地参考资料定位](validation/books.json)　·　[报告模板来源](third_party/README.md)　·　[自身对照报告](examples/VAX_ROTA_OUT_INTUSS_all.html)

![V-PASS 疫苗与疾病矩阵的合成演示](validation/matrix.png)

## 交叉分析

1. 点击 [离线回放](batch.html) 选择组合。若要做新的计算，请在解压后双击 [start_batch.cmd](start_batch.cmd)，使用与主工作台同一套 Python 依赖。若该服务已在运行，可直接访问本机的 `http://127.0.0.1:8773/batch`。在离线页点击“带入本机演示服务”只会预选已登记的演示变量，无需传输病例数据。
2. 选择数据源，点“自动编排全部可用组合”。也可多选，或输入 `流感疫苗、轮状病毒疫苗 × 肠套叠、惊厥`。清单用顿号分隔，支持预设别名与“全部疾病”“全部疫苗”。请将复杂的入组条件和时间范围填在专门控件中。未收录或缺少记录的名称需要核实。
3. 核对矩阵和人群条件。系统以同一数据快照生成每一对协议，按结局预设规则分配设计。交叉配对只用于探索候选问题，临床合理性、时间窗、对照人群、混杂因素和优先级须人工核实。若不同疾病需要不同调整集，请分批提交并预先规划总体多重性控制。
4. 分析员提交后，协议审核员点击“审核整批并开始计算”。服务器逐项计算，切换页面或关闭浏览器后进程可继续。若服务中断，使用同一项目重启，审核员可在批次档案继续未完成的任务。演示区用右上角切换身份。
5. 签发员查看各项计算和诊断，可逐项签发，或确认所有待签项后批量复算签发。批量签发逐项生效，中途若失败，已完成项保留。暂不可估的组合不签发。点“查看本批签发结果”可限定当前批次，点“清除筛选”可恢复全部结果。

初次进入工作台、矩阵或批量页时按当前界面引导。完成后可随时点“操作向导”重看。离线示例按批次固定结果演示，重新选择子集不会改变校正范围。

## 用总控台比较结果

1. 打开 [dashboard.html](dashboard.html)。选择“流感疫苗”可看到 3 个结局下的 7 个方案。每行对应一次已签发分析。按效应量与单位分面，各区间独立定标。没有展示的组合可能尚未签发、数据不足或未计算。
2. 选择“心肌梗死或脑梗死编码”，或点右侧“比较同一结局的 5 个方案”。图下的表按编号列示研究条件。选择“女性”可定位女性子组。筛选“生理性别”只保留把性别作为调整项的方案。模型调整与亚组限定含义不同。
3. 点击图中一行，右侧可查看其变量、观察期和主估计，点击“查看完整计算”进入对应分析的计算步骤。单击“返回总控台”保留筛选。点击“下载综合报告”直接保存文件，页面维持当前状态。
4. 启动本机服务后，进入“结果总控台”或访问本机的 `/dashboard`。每次打开、重新切回以及前台每 15 秒检查签发结果，可手动刷新。在同一项目中，三个角色都能查看签发汇总。真实项目需凭据。演示区的“查看多结局演示”指向独立合成快照，使用时无需先创建研究。

离线页面供所有拿到合成示例的人查看，筛选只改变图表，不触发重算。静态托管也只包含合成结果。真实项目仍绑定本机，未接入公网或机构单点登录。新版默认目录为 `.vpass-v3.2`，旧版在原目录保留，历史签名仍由原版本复核。

## V3.2 方法工作台

[查看九种统计案例](lab.html)　·　[本地研究技能](skills/vpass-research/SKILL.md)　·　[教材与十库索引核验](validation/library.json)

双击 start_v3.cmd，点击“方法工作台”。在统计分析页选择合成案例与文件格式，核对列映射，提交后依次使用协议审核员和结果签发员。进入“教材全文”或“十库字段”即可检索本机私有索引。通用表分析的研究模式需独立初始化，支持六种格式。原疫苗工作台继续使用专门的三格式导入流程。

完整知识库在工程同级 V-PASS_本地知识库 目录。请勿将该目录加入代码仓库、压缩包或 GitHub Pages。迁移时将本机私有目录及有权使用的原书另行安置，详见 [配置与边界](V3_使用与验收.md)。

## 疫苗工作台演练

1. **只看示例**可直接打开 `index.html`。初次打开显示五步聚焦引导，按左右方向键切换，按 Esc 跳过。通过“操作向导”可再次展开。每项研究有一个综合报告下载按钮，保存后打开 HTML 可直接跳到决策简报、疾控报告和统计技术报告。此页使用本次合成快照，无法接入文件、签发新结论或发起计算。
2. **运行工作台**请先解压整个目录，在 Windows 上双击 `start_v3.cmd`。保留命令行窗口，待首次合成建库完成后浏览器将打开 `http://127.0.0.1:8773/`。结束时在命令行按 Ctrl+C。演示库和历史放在用户主目录下的 `.vpass-v3.2/demo`。
3. 用“分析员”选择区域基准库，输入“流感疫苗与心脑血管事件”，点击“识别研究条件”。核对编码、年龄、日期与调整变量，点击“冻结快照并提交协议”。
4. 右上切换到“协议审核员”，检查研究协议，点击“协议通过并计算”。检查主要结果、置信区间、平衡和局限。协议不合适可驳回后重新提交。
5. 切换至“结果签发员”，核对结果后选择“重算一致后签发”。可以再次重算或下载报告。演示区的角色可由一人切换，只用于演练。在另一个数据源中，界面只展示该来源的研究档案。

其他演练包括区域基准库的“轮状病毒疫苗与肠套叠”和 HPV 专库的“HPV 疫苗与蜂窝织炎”。研究问题仅支持预设的 4 类疫苗、8 类诊断编码及部分年龄、性别条件。系统会提示识别范围。**提交前应逐项核对结构化协议**，复杂否定、多重条件、剂次、观察窗和医学表型需要额外定义。

## 环境与启动

本机测试使用 Python 3.12.7。启动脚本优先使用工程内的 `.venv`，其次使用本机 Anaconda，最后使用 PATH 中的 Python。`vendor` 含此次实测的 FastAPI、Starlette、Uvicorn 和对应许可证，仍需要 Python 与科学计算依赖。安装过合适环境时，以下命令可以直接启动，也可修改端口。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Resolve-Path .\vendor).Path
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
python -B -m vpass.cli serve --mode demo --port 8773 --open
```

在新环境中，用经批准的软件源或本地包仓准备依赖。`requirements.lock` 固定本次观测的包版本。以下命令会安装软件包，默认安装需要联网。建议在独立构建环境执行，数据处理环境可用审核后的离线包。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\start_v3.cmd
```

Linux 环境可查看 `install.sh` 和 `start_agent_os.sh`。`Dockerfile` 默认执行演示环境自检。发布工作流只允许手动触发，校验示例摘要后仅复制审核后的静态合成示例及结果。这里只提供构建配置，未触发外部发布。

## 研究模式

**先用合成数据在独立工作区演练。** 真实材料进入前需要机构批准、受控主机、网络出口管控、磁盘与备份加密、最小文件权限、独立身份管理及临床与统计复核。程序内的角色检查无法隔离同一操作系统账户下直接读写文件的人员。

完成上面的环境设置后，在项目根目录执行下列命令。只需初始化一次，默认项目目录为 `.vpass-v3.2/research`，如需使用受控目录，给所有命令指定同一个 `--data-dir`。不同研究与演示请各用一个独立目录。

```powershell
python -B -m vpass.cli init-project --mode research
python -B -m vpass.cli serve --mode research --port 8774 --open
```

初始化只显示一次三个随机凭据。由项目管理员分别交付 `analyst`、`reviewer` 和 `signer`，避免留在共享终端、截图和日志。页面只在内存中保留当前凭据，退出并换角色后重新登录。角色记录保留摘要，本机持有完整性密钥。没有院内单点登录或人员实名签章。请勿将本地服务代理到公网。研究模式没有内置队列，分析员导入后其他角色可点“刷新”。

### 疫苗工作台的通用表格输入

- 支持 UTF-8 CSV、XLSX 首表、Parquet，Web 单文件上限 96 MiB。CSV 与工作表中的编码用文本存放，避免表格软件先把前导零或长编号改掉。先移除与研究无关的身份信息、备注、病历文本与敏感扩展列。
- 推荐主列为 `pid,sex,birth_date,obs_start,obs_end,vaccine_code,exposure_date,dose,IF_EFFEC,icd10_code,condition_date`。人员键应使用授权的假名键。按人重复的行要求基线一致，并先去重接种与诊断事件，防止多对多连接重复计数。对照者无目标接种记录时留空。不得填造接种日期。
- 性别使用 1 或 2。日期示例为 `2025-01-01`、`20250101` 或 `20250101120000`。出生日期泛化到出生年，精细年龄特别是婴幼儿月份不能据此判定。疫苗有效性字段 1 为有效，2 为无效，0 或未确认值待核查。整列缺失时标注记录接种，无法确认均为有效接种。
- 质检状态 `BLOCKED` 阻断分析，`WARN` 需要人工复核。结果因缺少合格参照、事件过少、未能调整或披露受限而被隐藏时，禁止签发。源库或字段映射更改后应重新立项。
- 保留了简化的 OMOP 参照分析表。公卫与住院明细入库前需独立定义人员关联、诊断粒度、入院病情、死亡、失访、剂次与暴露策略。外部 DSN、原始 SQLite 上传、任意 SQL 均未开放。研究模式禁用内置公网模型适配器。模型默认关闭，合成演练的可选连接见[后端配置](BACKEND_REVIEW.md)。

### 从十几万候选字段选列

本地目录 CSV 使用表头 `field_id,label,aliases,source,unit,timing,role`，每个字段 ID 唯一。只填写元数据。可用记录示例为 `f149999,收缩压,SBP,体检,mmHg,基线,covariate`。研究模式 CLI 通过当前进程环境变量 `VPASS_TOKEN` 取凭据。可从凭据管理器注入，避免写入命令历史或源码。

```powershell
python -B -m vpass.cli index --mode research --input fields.csv
python -B -m vpass.cli search --mode research -q "体检 SBP"
python -B -m vpass.cli project --input raw.parquet --columns pid,sex,birth_date,obs_start,obs_end,vaccine_code,exposure_date,icd10_code,condition_date --output selected.parquet
```

`project` 是本地文件选列工具，每批 16,384 行，单次可选 1 至 256 列。输出仍可能含敏感数据。工作台中的“项目字段目录”也可检索，检索结果不会自动写入模型。

稀疏长表可使用 `baseline`。人员表为单人单行 Parquet，含 `pid,obs_start,obs_end,exposure_date` 和所需其他研究列。未接种日期使用空值。事件表为 Parquet，含 `pid,field_id,event_date,source,unit,value`，字段 ID 用字符串，两表键类型一致。基线工具支持共同基线日和数值测量。以文件 `plan.json` 明确授权字段、来源、单位和回溯期。

```json
{"anchor":"2025-01-01","lookback_days":365,"fields":[{"field_id":"f149999","source":"体检","unit":"mmHg","as":"sbp"}]}
```

```powershell
python -B -m vpass.cli baseline --mode research --input people.parquet --events events.parquet --plan plan.json --output baseline.parquet
```

工具要求人员观察期覆盖回溯窗口，所有记录接种在基线日或之后，观察至少至基线日后 7 天。选择窗口内、严格早于共同基线日的最近值。来源、单位或同日数值冲突则停止。缺失值保留为空。请一并保存输出和旁边的摘要清单，再把结果导入工作台，核对 `sbp` 并显式选为调整变量。对个人不同时间零点、单位换算、多种汇总策略需另行开发与验收。

## 验证与维护

以下从工程目录运行，沿用上方环境变量。测试仅使用临时合成库。最后四项额外需要本地 Node.js、Playwright 和 Edge。

```powershell
python -B -m unittest discover -s tests -v
python -B tools/score_agent.py
python -B tools/check_overview.py
python -B tools/check_restart.py
python -B tools/benchmark.py
python -B tools/check_local.py --browser
python -B tools/check_local.py --browser --lab
python -B tools/check_local.py --browser --batch
node tools/check_tour.cjs
```

`python -B tools/check_local.py` 可单独测试 API。`python -B tools/build_demo.py` 从临时合成库重建静态工作台、总控台、方法案例、20 份综合报告和公开清单。此操作将更新已有示例及其编号与时间。不要用实际研究结果代替静态示例。

`python -B -m vpass.cli verify --mode research --id 运行编号` 在项目中从冻结快照复算。统计档案保存于项目目录内，包含内部统计、SQL 与审计信息，**不可整体发布**。保留对应代码、依赖和受控数据备份，代码、模板或环境变化会使旧项目复核停止。旧版自动审批、云凭据和固定矩阵等测试约定归档于 `migration`，当前测试集独立计数。旧运行库和旧审批不迁移。

参考 [修复与验收说明](V3_使用与验收.md) 了解已验证边界和继续开发建议。

## 可选的机构内部工具

[内部资料管理工具](TEAM.md)适用于单独部署的受控环境。参与上方 GitHub 协作无需安装该工具。
