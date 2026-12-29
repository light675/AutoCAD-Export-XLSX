# 图纸出表开发者接口

桌面、Python 和本机 HTTP 共用解析、校验及报价逻辑。HTTP 是无状态的文件接口。需要带上下文的自动出图、DWG 逐件实测、全套校样确认和 AI 复核时，请使用下文的 Python 入口或 [MCP](MCP.md)。

## 资料驱动的设计与审查

以下调用使用真实的本机 MCP 客户端和服务，需安装 `requirements-mcp.txt`。程序默认离线。目录由调用者选择，需要一个已存在的本机专用项目文件夹。文件权限由 `Workspace` 固定。输入取第一层，所有成果另存。参数和练习文件见 [MCP 使用说明](MCP.md)。

```python
from pathlib import Path
from drawing import api
from drawing.mcp.workspace import Workspace

workspace = Workspace(Path(r"E:\我的练习"), allow_output=True, share_details=True)
request = api.DesignRequest(
    text="做2扇门，每格3层板，首扇铰链左",
    source="玄关立面.dxf",
    materials="玄关用料.csv",
    mode="draw",
    use_knowledge=True,
)
result = api.run_design(workspace, request)
print(result["phase"], result["message"])
for prompt in result.get("questions", []):
    print(prompt)
```

`mode` 取 `review`、`complete` 或 `draw`。审查只读。补全可以对已有 DXF 另存标注副本。自主绘制可生成非标草案，或依据参考图和构件用料表试画。多构件可用 `owner` 指定。一次执行允许的操作由模式、附件和本机权限共同决定。发生并发修改、缺项或冲突后必须重新检查。模型调用仅在传入 `config` 及 `consent=True` 后启用。传图还要在请求中指定 `send_preview=True`。不得把 API 密钥或确认码放在原话中。

需要自行编排时，`api.preview_design_sources`、`api.draw_design_sample`、`api.recheck_design_sample` 共享资料及版本校验。`api.Knowledge` 保存版本化记录。`api.learn_brief` 从一份已校验需求书或前后两版中提取候选，`api.learn_layers` 从历史 DXF 提取可复用的图层索引色。新增和修改只产生待审核版本。仅本地人工管理可以调用 `decide` 采用或撤回，`save_knowledge` 必须带上原有 `revision`。MCP 只查询已采用条目。

项目范围内调用资料预览、试画、复查时，请给这三步传入同一版本的 `knowledge=api.load_knowledge(output).for_design(use_preferences=True)`，其中 `output` 是项目的「图纸出表成果」目录。只核对已采用规范时传 `use_preferences=False`。忽略规范、资料已变、规范更新或界面曾采用的偏好失效，都会中止后续写出。若出现保存锁提示，先关闭使用同一目录的其他窗口，确认没有进程正在保存，再备份知识文件、检查该目录是否留有异常退出产生的 `.knowledge.lock`。

补全模式仅允许另存可实测的矩形标注，不接受用料清单。对已有图使用自主绘制时，仅按本轮请求新增图元。新建草图若需要补标，结果同时返回补标前的 `initial_job` 和复查后的 `job`。当前轮次的图纸或待复核副本均可通过相应的 `folder` 找到。

`api.sketch_actions`、`api.review_drawing`、`api.preview_drawing` 和 `api.draw_sketch` 提供同源的草图能力。Python 层的路径由宿主提供，外部模型请走 MCP 的文件名及权限检查。已有图要携带上次读取的 SHA-256。批次内任意操作失败均不发布该批次。

试画经本人核对后，由本机界面单独调用 `api.approve_design`。仅当本机另行允许 DWG、输出和详情时才能使用。它需要本人填写的实际确认人、校样码和明确确认，独立生成并复测整套图。此入口不在内置对话模型的工具列表中。核查 `audit` 的版本、错误和差异，后续 AI 意见仍与实测记录分列。

## 启动本机服务

桌面版打开「导出设置」，在底部点「启动接口」。默认端口 8765，也可填 0 自动分配。使用界面显示的地址和本次 Bearer 令牌。停止后，该服务就不再接受请求。用完请关闭。

从仓库源码启动时，先准备 Python 3.13 的完整环境。在仓库根目录执行下面的 PowerShell 命令。令牌保存在本次终端环境中，请通过安全渠道交给调用程序。避免将真实密钥写进源码、命令历史和日志。

```powershell
$python = ".\.venv\Scripts\python.exe"
$env:CAD_EXPORT_API_TOKEN = & $python -c "import secrets; print(secrets.token_urlsafe(32))"
& $python -m drawing.api --port 8765
```

便携版也可用 `图纸出表.exe --serve --port 8765` 启动，需预先设置同一环境变量。窗口程序不会打印服务信息，手动操作建议使用「导出设置」的启停开关。

- `CAD_EXPORT_API_TOKEN` 需为 24 至 180 个英文字母、数字或 `._~-`。API 令牌和模型服务的密钥相互独立。
- `--allow-dwg` 允许通过本机已有转换器读取可信 DWG。默认禁用。原生依赖及授权不包含在便携版内。
- `--offline-ai` 使用已经准备好的本机补名包，可用 `CAD_EXPORT_LOCAL_AI` 指定目录。`--allow-ai` 则使用已配置的模型服务。两者只选其一，不传时禁用 AI 请求。
- 兼容服务通过 `CAD_EXPORT_AI_BASE_URL`、`CAD_EXPORT_AI_MODEL` 和可选 `CAD_EXPORT_AI_KEY` 配置。服务支持 JSON Schema 时可加 `CAD_EXPORT_AI_STRUCTURED=1`。基址例如 `http://127.0.0.1:8080/v1`。远程仅接受 HTTPS。服务端会补上 `/chat/completions`，拒绝带凭证、查询参数或重定向的地址。
- `--timeout` 控制单份作业处理时限，默认 300 秒，最长 1800 秒。服务仅监听 `127.0.0.1`，不接收网页跨域请求。一次处理一份作业。请勿通过反向代理暴露给外网。

## 可直接试跑的 HTTP 例子

这段 Python 只使用标准库，内置两行虚构 CSV。在可写的新目录中运行。启动桌面版接口后，在脚本提示时输入本次令牌，使用其他端口时先改 `base`。运行后得到一个新的内部工作簿。脚本不会请求模型或覆盖文件。

```python
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

base = "http://127.0.0.1:8765/v1"
token = os.environ.get("CAD_EXPORT_API_TOKEN") or getpass.getpass("本机 API 令牌 ")
client = build_opener(ProxyHandler({}))

def call(route, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(base + route, data=data, headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
    })
    with client.open(req, timeout=320) as response:
        return json.load(response)

raw = "编号,名称,长,宽,厚,数量\nA01,侧板,1800,410,18,2\nA02,层板,740,410,18,3\n"
file = {"filename": "木作练习.csv", "data": base64.b64encode(raw.encode("utf-8-sig")).decode()}
body = {"file": file, "project": {"company": "示例木作", "prices": {"平方": 108}}}
print(call("/health")["version"])
preview = call("/parse", body)
print(preview["counts"])
result = call("/export", body)["file"]
content = base64.b64decode(result["data"], validate=True)
if hashlib.sha256(content).hexdigest() != result["sha256"]:
    raise ValueError("返回文件校验失败")
with Path("木作练习_报价.xlsx").open("xb") as out:
    out.write(content)
```

## HTTP 请求和返回

所有路径均为 `/v1` 下的路径，所有请求都要带 `Authorization: Bearer <令牌>`。POST 使用 UTF-8 编码、固定长度、未压缩的 `application/json` 对象。文件统一为 `{"filename":"明细.csv","data":"完整文件的标准 Base64"}`，不传本机路径。输出文件另含 `sha256`。

- `GET /health` 返回版本、读图能力、可用扩展名、服务端 AI 模式和路由。`ocr_files_present` 只表示模型文件存在。
- `GET /openapi.json` 下载这台服务实际使用的 OpenAPI 描述。字段类型、枚举和必填项以该文件为准。
- `POST /parse` 提交 `file`，可选 `project`、`reference` 和 `include_evidence`。获取 `document_id`、`counts`、`rows`、`issues`、`ai_rows` 及 `trial_candidates`。`id` 是本次解析的稳定行键，`quote_row` 对应工作簿行号，`mm` 保留长宽厚顺序。证据、问题和试拼项有预览上限，请检查各项截断标志。
- `POST /export` 提交 `file` 和可选 `project`，得到内部报价工作簿及核查摘要。若需补名，先核对 `/parse` 的建议，再同时传相同 `document_id` 和非空 `changes`，例如 `{"S1R2":"左侧板"}`。只允许填空名。
- `POST /names/preview` 提交待补 `file` 及可选的参考表或图纸 `reference`。返回待补行、原表位置、关联单元格、本地建议和可交给模型的 `ai_rows`。此处文档 ID 与 `/parse` 的 ID 不能互换。
- `POST /names/suggest` 在服务端启用 AI 且使用者同意后，提交 `{"rows":[...],"consent":true}`。每次取 1 至 24 条预览得到的 `ai_rows`。仅返回建议和未解决的行，不写表。HTTP 只有这个路由会调用模型。
- `POST /names/apply` 使用原始 `file`、从 `/names/preview` 取得的 `document_id` 和人工认可的 `changes`，返回另存的 CSV 或 XLSX、批准的行数及写入的单元格数。应用方应在调用前显示所选变化。
- `POST /cabinets/check` 从 `design`、`assembly`、`file` 中选一项。可试 `{"design":{"width":900,"height":2000,"depth":560,"doors":2},"include_model":true,"include_excel":true}`。使用旧下料表试拼时，传回解析时的 `file`、`project` 和 `trial`，其中 `id` 来自试拼候选，人工核实接法后才能设 `confirmed=true`。输出包含几何提示、接触和开门行程。`inferred` 标识推演模型。
- `POST /compare` 传 `before` 和 `after` 两个文件，可选 `before_project`、`after_project`、`include_excel`、`include_evidence`。默认只列差异。`include_same=true` 包含一致项，`actions_only=true` 只看配对项的处理变化，两项互斥。`action_summary` 记录两次计入数和状态流向。对照号与整份工作簿保持一致。两份 CAD 都没有板件时会自动比较目录，也可用 `catalog_only=true` 指定。此时响应中 `mode` 为 `catalog`，`sections` 按图纸目录、材料表和设备尺寸参考给出两版行数和状态。每条记录的 `entry` 为该类别内的条次，`values` 记录对应字段，`include_evidence=true` 可附加文字句柄和坐标。目录不参加报价，`action_summary` 为空对象，也不接受 `actions_only=true`。返回最多 2,000 行，`truncated` 表示还有未列出的项。
- `POST /offers/preview` 使用内部报价工作簿 `file` 和可选的 `identity`、`logo` 核算客户单，核对计入明细、金额、未计入数和 `offer_id`。
- `POST /offers/export` 保持预览时的输入不变，附上 `offer_id`、`confirmed=true` 和 `format`，取值 `xlsx` 或 `pdf`。客户文件与内部工作簿分别保存。

项目可选 `company`、`customer`、`project`、`contact`、`prices`、`sheet_size`、`unit`、`worksheet`、`frame_layers`、`part_layers`、`layouts` 等。`unit` 可用 mm、cm、m、in。扫描设置写在 `project.scan` 内，示例为 `{"first":1,"last":2,"dpi":220,"rotation":"auto","tile":true,"pdf_text":false}`。

单个输入输出文件最多 32 MiB，标志最多 4 MiB，请求体最多 48 MiB，响应最多 64 MiB。大文件请使用本地 Python、桌面或 MCP。错误格式为 `{"error":{"status":422,"message":"说明"}}`。401 核对令牌，403 核对请求来源和能力开关，413 拆分输入，422 核对文件与参数，429 等前一份完成，502 检查模型响应，504 调整超时或缩小范围。请勿盲目重发可能按量计费的模型请求。

### 用 Python 单独核对已有 DWG 与 DXF 的目录

```python
from pathlib import Path
from drawing.api import compare_documents, export_comparison

result = compare_documents(Path("原件.dwg"), Path("另存.dxf"), catalog_only=True)
print(result.scope["sections"])
for number, change in result.numbered():
    print(number, change.current.section, change.status, change.fields)
export_comparison(result, Path("目录对照.xlsx"))
```

本机读取 DWG 需可用的转换器。路径指向两份独立来源，程序保存前后会重新核对文件指纹。只有板件比较才提供处理状态和单价差异。核对本软件生成的整套木作图时，请使用下文的成品复测接口。

## Python 模块

在仓库根目录安装完整依赖后，可直接导入 `drawing.api`。以下为可运行的离线例子，它构造一份虚构下料表、生成工作簿并检查一组参数化柜体。

```python
from pathlib import Path
from drawing import api

root = Path("木作开发练习")
root.mkdir(exist_ok=False)
source = root / "下料.csv"
source.write_text("编号,名称,长,宽,厚,数量\nC01,层板,760,430,18,2\n", encoding="utf-8-sig")
project = api.Project(company="示例木作", prices={"平方": 108})
info = api.analyze(source, project)
print(info["rows"][0]["mm"])
result = api.export_document(source, root, project)
print(Path(result.folder) / result.workbook)
assembly = api.build(api.Design(width=900, height=2000, depth=560))
review = api.check_assembly(assembly)
print(len(assembly.panels), len(review.findings))
```

- **读取与比较**。`analyze`、`export_document`、`CadReader`、`compare_documents`、`export_comparison`。二维试拼使用 `trial_assembly`，明确归组和接法后再读取候选。
- **处理旧表**。`plan_names(path, reference)` 生成证据，`write_names(plan.source, changes)` 只写批准的空名。`plan_corrections(path)` 和 `save_corrected_copy(plan, approved, folder)` 用于 UTF-8 文本 DXF 副本。图纸校订未开放任意网络写入工具。
- **核验表回看**。用 `book = read_checks(path)` 只读打开本版 03 核验表。使用 `book.sections["逐项核对"].select(pending=True)` 过滤待核项，或用 `compare_solids(book)` 按板号、位置配对表内的装配实体。这是工作簿留存的数值。如需反映后续改动，请重新实测图纸。
- **出图**。`brief_template()` 和 `field_guide()` 返回需求结构。`local_notes(text)` 离线提取，或在使用者同意后用 `request_notes(config, text, consent=True)`。逐项确认后生成 `draft`，`propose_changes` 对比新旧字段。`load_form`、`save_form` 读取或保存需求书。用 `plan = plan_house(payload)` 检查，`brief_questions(plan.brief, payload)` 将缺项整理成可核对的答复清单。`make_sample(payload, folder, owner, with_dwg=False)` 试画。人工审阅后，`deliver` 需要原需求、输出位置、原试画目录和实际的 `code`、`reviewer`、`confirmed`。
- **复核**。`inspect_pair(dxf, dwg)` 读取成品，`request_review` 可调用既有模型服务，`review_pair` 另存结果，`reopen_delivery` 继续复核已有成果。成品及证据变化时旧意见失效。
- **原板试排**。把实际参数传给 `options = api.StockOptions(kerf=3.2, trim=5, rotate_unknown=False, casing_boards=False)`。示例采用 3.2 mm 锯缝、每边 5 mm 修边、未指定纹理锁向和门套另核。使用已确认的整套出图目录调用 `trial = api.preview_stock(folder, options)`，可带 `feedback=(audit, review)`。查看 `trial.layout.overview()`、`trial.layout.held` 和 `trial.pdf`，核对后调用 `trial.save(output)` 在新目录保存 PDF 与 Excel。
- **成品转报价**。`estimate = api.quote_delivery(folder, output, rates={"柜体": ("件", 42), "门套": ("米", 29.25)})` 从出图目录读取本版资料，返回内部工作簿 `estimate.path` 与项目 `estimate.project`。只传本项目含有的类别，未填单价留空。可用 `brief_id` 限定需求版次、`feedback=(audit, review)` 带入通过 `drawing.millwork.evidence.checked_feedback` 校验的意见。
- **客户报价**。`preview_offer`、`export_offer` 要求使用相同的工作簿、抬头和标志。请以当前预览的 `offer_id` 为准。

二次开发时在 `drawing/api` 维护路由与契约，在 `drawing/mcp` 维护工具权限及分页，在 `drawing/millwork` 维护字段、检查和几何，在 `drawing/ui` 维护交互。模型输出只进入候选和复核记录，实际取数、写文件和确认流程由本地程序负责。
