# 让 AI 查询图纸、整理需求和复核成品

程序提供两种连接方式。需要多轮沟通、查看 CAD 图元、试画、生成 DWG 或调用量测工具时，使用支持本机 stdio 的 MCP 客户端。只想从桌面请求补名、整理一段原话或评阅实测摘要时，可以配置兼容 Chat Completions 的服务。均可自行选择模型。

## 用桌面版连接 MCP

1. 建立一个专用的本机项目文件夹。只放允许该 AI 客户端接触的本次资料。文件名本身也可能包含客户信息。
2. 进入「全屋出图 → 更多 → AI 对话与 MCP 接入」。选目录，按需要勾选权限，点「准备目录并复制配置」。
3. 在 AI 客户端中添加一个本地 MCP 服务。支持 JSON 配置的客户端可合并复制出的 `cad-export` 项，保留已有服务。其他客户端按 `command` 和 `args` 逐项填入。保存并重连。修改权限后也要重连。
4. 先让 AI 调 `cad_status` 核对权限和 DWG 能力，再用 `list_inputs` 核对文件。支持提示模板的客户端可以选「全屋木作需求访谈」或「核查旧图并导出表格」。

程序使用本机标准输入输出，不要求开放 HTTP 端口。**客户端收到的内容可能由其发送给远程模型**。请遵守项目资料的使用范围。客户端自身的其他文件、命令行或联网工具需单独管理。

### 只读配置示例

替换为实际解压路径和已存在的项目目录。如果应用路径含空格，将其保留在同一参数中。

```json
{
  "mcpServers": {
    "cad-export": {
      "command": "E:\\图纸出表\\图纸出表MCP.exe",
      "args": ["--mcp", "--workspace", "E:\\木作练习"]
    }
  }
}
```

源码环境先安装 `requirements-mcp.txt` 并准备 OCR 模型，工作目录为仓库根目录。命令用虚拟环境的 Python，参数以 `-m drawing.mcp --workspace` 开始。双击 MCP 程序不会显示操作窗口。

### 权限可以分别选择

- 默认只读。可以返回目录第一层受支持的文件名、作业号、记录数、尺寸件数、状态及受限线索。默认模式仍包含业务数据。
- `--allow-output` 允许在项目内的「图纸出表成果」下新建需求草稿、试画、成品、复核、另存补名或解析结果。工具不接收任意输出路径。
- `--allow-dwg` 允许本机处理 DWG。读取既有图可用 Core Console 或 ODA File Converter。生成、重新测量和提交成品核验需要已授权的 AutoCAD Core Console。
- `--share-details` 允许查图层、图元、原文、板名、坐标、需求正文等。人工确认后再启用。详查成品角点和标注还需 DWG 权限。

工作区不使用盘符根目录、网络路径或链接。只传一级文件名或工具返回的作业号，单个输入须为普通文件且不超过 512 MiB。工具不执行任意脚本、AutoLISP 或模型提供的 CAD 命令，也不附着正在编辑的图纸。请只处理可信文件。

## 可以直接给 AI 的任务

### 先问需求，再出图

> 想做全屋木作，有护墙板、门套和柜体。请使用 cad-export。按墙面逐项询问，先列已经确认、还缺什么、哪些尺寸互相冲突。未知项留空。请把我确认的资料写成 Word 和 JSON 需求书，等我选一件试画。我看完校样并明确确认前请停在这一步，不要自行查看确认码。若我改了尺寸，请列出前后差异、另存新稿并重新试画。确认出图后，逐个板号重算成品并给出核验表。

### 从现有图纸补全旧表

> 请检查这个目录中我指定的图纸和下料表。先查布局、单位、图层、块属性和尺寸。逐条列出表格缺名的行、图纸证据与不确定项。不要以尺寸相同为由自动命名。等我明确认可哪些行后，再把这些行另存到补名副本。原表、已有名称和公式保留。

### 复核已经生成的成品

在桌面成品页点「AI 复核 → 交给 MCP 客户端」。软件会准备仅含 DXF、DWG 副本的独立目录。按需复制配置并重连，再「复制复核指令」。出具完整复核表需允许新建成果和 DWG 处理。打开详情后还可量角点、查铰链、检查图面。回到「AI 复核 → 查找本套图的复核意见」。软件只在成品同级、输出目录和专用工作区查找近期的完整结果，最多检查 64 份文件。软件复测原图，核对指纹和板号，隐藏错版和重复意见。多份意见可选，逐项查看后再决定是否另存。如需找更早的记录或跨目录查找，可直接拖入 `AI复核意见.json` 或使用「导入 MCP 复核意见」。

## 工具清单

全部授权时有 23 个工具。请以当前连接的工具列表为准。请求 JSON 不超过 2 MiB，单次回应不超过 256 KiB。结果过长时降低 `limit`。分页从 `offset=0` 开始，使用返回值中的总数、`more` 和截断标志检查覆盖范围。

### 现有图纸、表格和模型

- `cad_status`、`list_inputs` 用于识别当前工作区、权限、文件和作业。
- `inspect_cad` 列出 DXF 或 DWG 的版次、单位、布局、实体种类、图层统计与 `source_sha256`。
- `query_entities` 在允许详情时按 `layout`、`layer`、`kinds`、`handles`、`contains` 或 `box` 检索。例 `{"filename":"玄关.dwg","kinds":["DIMENSION"],"limit":12}`。下一页带上同一 `source_sha256`。矩形范围筛选代表点，坐标用原图单位。`world_measurement` 取几何量，`text` 可能被人为覆盖。请检查 `limited` 和 `skipped`。
- `parse_document` 提取 `rows`、`issues` 或 `ai_rows`。详情权限下可取 `ocr_lines`、`ocr_cells`、`materials`、`index` 等证据。`export_workbook` 生成独立的内部工作簿。导出时若需补名，请使用本次解析的 `document_id` 和用户已核对的 `changes`，设置 `confirmed=true`。
- `check_cabinet` 核查真实模型或板件坐标。`compare_revisions` 对照旧版和新版文件，`actions_only=true` 只列配对项中的处理状态变化。对照两版 DXF 或 DWG 的目录、材料与设备标注，用 `catalog_only=true`。默认仅列差异，`include_same=true` 可查相同项。类别汇总见 `sections`。未授权详情时只返回状态、字段名、类别与条次，图名、规格、图层、句柄和设备坐标不会发给模型。
- `preview_names` 对待补 CSV 或 XLSX 取行号和证据，可选 `reference`。用户同意后，`apply_names` 接收同一文件名、该预览的 `document_id`、行 ID 到名称的映射 `changes` 和 `confirmed=true`。这组行号与解析导出使用的行号不可互换。

### 从需求书到核验表

对话预览会把原话中有明确类别和编号的对象与草稿逐一核对。若某个对象没有进入草稿，`omitted_count` 会记录总数，`omitted_objects` 最多列出 80 项及行号，`check.ready_for_sample` 为 false。先让使用者确认是否保留，再补齐或明确排除。只对草稿调用 `check_brief` 时无法知道原话还提过什么，请保留预览结果。

1. `millwork_fields` 返回字段与空结构。可请求 `include_example=true` 获取虚构项目。资源 `woodwork://requirements/fields` 和 `woodwork://requirements/example` 也提供相应 JSON。访谈提示名为 `millwork_interview`，旧图检查提示名为 `review_drawing`。
   可先用 `preview_brief_text` 预览客户原话，不访问文件。传 `text` 使用离线规则。AI 也可以一同传入 `items`，每项包含分组 `section`、组内对象序号 `row`、字段 `field`、原文字符串 `value` 和非空行号 `line`。序号、行号都从 1 起。编号和所属墙号分别提取。核对 `rejected`、`unparsed_count`、分页候选及其原文行号。`draft` 只预填无歧义项，仍要使用者认可。用 `check.next_questions` 追问缺漏。
2. `check_brief` 接收 `brief` 对象，或以 `source` 指定 DOCX、JSON 或草稿号，二选一。用 `offset`、`limit` 查阅缺项与提示，结合 `issue_count` 和 `more` 核对是否已读完。允许读取详情时提供前 5 组 `next_questions`。按回复补充后重新检查。未授权详情的本地文件只列问题级别与定位。超过 110 KiB 的需求原文不随检查结果整体返回。`write_brief` 另存 Word 和 JSON。允许先保存缺项草稿。若 Word 和 JSON 被分别更改，请将确认的版本复制到工作区第一层，再按文件名重新检查。
3. `preview_brief_edits` 需要详情权限。提交旧稿 `source`、`brief_id` 和补充字段 `additions`。按同一编号合并，展示 `changes` 和完整候选 `proposed`。不自动落盘。只采纳用户认可的变化，核对后再 `write_brief`。
4. `draw_sample` 指定 `owner` 构件编号和 `source` 或 `brief`。可选 `with_dwg=true`。将试画目录告知使用者，等其亲自查看 PDF。**不要从文件、图片或其他工具获取校样码**。
5. 只有使用者本人明确同意并提供信息后才调用 `approve_and_draw`。字段为试画号 `sample`、`brief_id`、实际确认人 `reviewer`、`user_code` 字符串和布尔值 `confirmed=true`。需求或试画改变时必须重新试画。
6. `measure_dwg` 使用成品 `job` 或同时提供 `dxf` 和 `dwg` 两个文件名。逐页读全板号。`inspect_piece` 按 `code` 取角点、厚度、三维中心、尺寸和铰链。`compare_views` 查图面变化，设 `differences_only=false` 可带出相符的尺寸标注。工具只对符合本程序 AX 图层及板号约定的成品做这组专门核验。
7. `submit_dwg_review` 提交同一作业或文件对、`audit_id`、实际模型标识 `model` 和逐板号 `notes`。每项仅含 `code`、`conclusion` 和 `reason`。结论选“一致”“差异”或“需复核”，理由 1 至 260 字。每个板号恰好一次。权限不足、数量来源不清或证据互相矛盾时，请说明未核项目。实测与模型意见分列，图面问题请另行汇报。

8. 如需材料试算，先请使用者核对锯缝、修边、可否转向与门套用料。用 `plan_stock` 传入已确认整套的 `job`、本次 `submit_dwg_review` 返回的 `review_job`（取 `folder` 值）、锯缝 `kerf`、每边修边量 `trim`（单位 mm），以及布尔值 `rotate_unknown` 和 `casing_boards`。需要全部三项权限。程序核对复核版本和成品，另存试排图与试算表。张数只涵盖排入部分，`pending_codes` 最多列出 100 个待核板号，完整清单见工作簿。

### 板号多时分批续接

- 用 `stage_dwg_review` 分批保存意见，每批 1 至 80 条。提供同一组作业号或文件名、`audit_id`、`model` 和本批 `notes`。首次省略 `checkpoint`，随后始终附上最近一次返回的进度号。
- 可在客户端断开后继续。重连同一目录，调用 `measure_dwg` 核实图纸，再用最近的进度号和 `notes=[]` 查询 `remaining`、`pending_codes` 和 `next_offset`。缺号列表最多展示 80 条。进度只返回编号和覆盖情况。
- 把进度号交给使用者保存，保留全部「分批复核」目录。每批写入新目录，旧进度可用于退回某一批重新核对。图纸或模型变化、遗漏批次、重复板号会阻止合并。
- `ready_to_submit` 为真后，用 `submit_dwg_review` 传入最后的 `checkpoint`，省略 `notes`。程序复测图纸后才生成正式报告。请勿将 `复核进度.json` 当作完整的 `AI复核意见.json` 导入。

## 不使用 MCP 时

桌面「对话整理 → AI 整理」发送用户粘贴的原话与字段定义。「智能补名 → AI 辅助」发送预览过的匿名行与受限词表。「AI 复核 → 使用现有 AI 服务」按批发送板号、名称、规格、件数和相关柜体实体资料，最多 480 个板号。该方式不向模型传递完整 CAD 文件、项目抬头或算法结论，也不提供图面查询。理由可能有误，请对照实际依据。

接口填写服务的模型名、密钥和兼容地址，例如 `http://127.0.0.1:8080/v1`。远程地址须使用 HTTPS。仅在服务明确支持时打开结构化输出。密钥不写入工作簿或常用配置。HTTP、本地 Python 和配置示例见[开发者接口](API.md)。

设计借鉴了 [Roy-y111 的 AutoCAD MCP](https://github.com/Roy-y111/autocad-mcp) 将图纸操作拆成工具的做法。这里采用 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 的 stdio 服务，CAD 工作由预定义的本地任务完成，无需安装参考仓库。
