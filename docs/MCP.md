# 让 AI 查询图纸、整理需求和复核成品

桌面「AI 对话」内置本机 MCP 客户端，直接提供自主绘制、审查和补全。无需手工配置服务，详见[设计对话与知识库](STUDIO.md)。已有其他 AI 客户端时，可按下面的方法接入本机 stdio。桌面对话、专业工具的模型设置和外部客户端权限各自独立。

## 用桌面版连接 MCP

1. 建立一个专用的本机项目文件夹。只放允许该 AI 客户端接触的本次资料。文件名本身也可能包含客户信息。
2. 进入「更多工具 → 全屋出图 → 更多 → AI 对话与 MCP 接入」。选目录，按需要勾选权限，点「准备目录并复制配置」。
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

全部授权时有 34 个工具。请以当前连接的工具列表为准。请求 JSON 不超过 2 MiB，单次回应不超过 256 KiB。结果过长时降低 `limit`。分页从 `offset=0` 开始，使用返回值中的总数、`more` 和截断标志检查覆盖范围。

### 用一张参考图和一份用料表开始

新项目可先练习一次。源码环境在项目根目录运行以下 PowerShell 命令。生成的练习资料、校样和复核记录都在新建的「玄关练习」目录，默认不联网。

```powershell
New-Item -ItemType Directory -Path .\outputs -Force
.\.venv\Scripts\python.exe -B -m drawing.assistant --workspace .\outputs --demo --allow-output
```

用练习项目中的「玄关立面.dxf」和「玄关用料.csv」，输入“做2扇门，每格3层板，首扇铰链左”。若再加“，宽1200”，图中的 1180 mm 和原话矛盾，程序会提问。改好资料或原话，重新预览。

**出图依据**　参考图为毫米制 DXF 或已授权转换的 DWG。以模型空间的 XY 表示立面，面向墙面左下角为原点，向右为 X，向上为 Z。墙框可以平移，构件相对所属墙框定位。给闭合无弧的四角矩形命名图层，例如「墙面 W01」「柜体 C01」「护墙板 H01」「毛洞 T01」「避让区 K01」。也可用类别图层和框内唯一同类编号。构件必须归属唯一墙面。以 TEXT 或 MTEXT 提供下面这样的补充说明。

```text
项目名称 玄关设计练习，需求版次 A01，尺寸依据 方案
墙面 W01，房间 玄关，墙面位置 右墙，前方净空 2900
柜体 C01，深 580，竖隔板数 1，门缝 2
```

CSV 或 XLSX 每个可见工作表的首行写字段名。构件编号和材质必填，其他按需填写。不同构件靠编号关联。厚度、原板长宽用毫米，不能填公式。原板长宽是采购规格。下料明细不能代替这份构件用料表。

```csv
构件编号,材质,板厚(mm),背板厚,原板长,原板宽
C01,浅橡木,18,9,2800,1220
```

1. `preview_reference_image` 读取图片或 PDF 的选定页，返回去掉原图元数据的 JPEG 缩略图、页数和主色。仅将图片用于分格与外观参考。用单页资料试画时，请在原话中写明墙面及构件尺寸、编号、定位和尺寸依据。没有标尺的像素不能决定生产尺寸。复杂 CAD 中未识别的图元需另外核对。
2. `search_design_knowledge` 按类别、房间和材质查询本项目已采用的规范、偏好、案例及修正。带 scope 的条目仅用于匹配范围。现场尺寸、用料厚度、净空和复尺不能由案例补齐。规范冲突时暂停，明确要求优先于偏好，范围更具体的已审核偏好优先于普通案例。同级冲突须确认。
3. `preview_design_sources` 传 `reference`、`materials`、`text` 和可选的 `use_knowledge`。项目中已采用的规范始终参与核对。外部客户端默认关闭偏好、案例和修正，内置对话默认启用。依次检查 `draft`、`evidence`、`applied`、`ignored_entities` 及 `check.next_questions`。证据翻页用 `offset`，问题翻页用 `issue_offset`，后续请求带上 `design_id`。保留全部原话，不得忽略未识别的要求。
4. 仅在 `check.ready_for_sample` 为真时用 `draw_design_sample`。沿用原参数和版本，多个构件要指定 `owner`。先检查几何与标注，只有其余几何一致且缺失标注可以从既有方案完整重建时，才允许在未发布的试画中补回。补后复测，原文件不变。
5. 用相同参数和 `sample` 作业编号调用 `recheck_design_sample`，核对两路实测和原始资料版本。局部试画不含全部板件。由本人查看校样并主动确认，才能用下文的 `approve_and_draw` 出整套图。撤回已采用的知识、改变资料或校样后须重新试画。校样码只在人工确认时使用，禁止交给模型读取。

### 审查、补全与非标草图

- `review_drawing` 只读，按图元句柄列出同层重合、缺标、非法几何和标注覆盖。可查工作区图纸和程序作业。AX 图层的 DXF 还会核对公式和逐件轮廓。查看 `unchecked_types`、`issues` 和 `parts`。二维审查不能替代三维检查。
- `preview_drawing` 返回 base64 PNG 预览，`box` 为左、下、右、上。预览中省略的对象会列在 `skipped`。文字横排，填充仅显示轮廓。请用 CAD 复核实际排布。
- `complete_drawing` 接收 `source` 和 `source_sha256`，仅按可确定的轴对齐矩形补宽高标注。有冲突、源文件改变或缺少单位时停止。AX 专业图纸请回到需求书修改，DWG 需先另存 DXF。
- `sketch_actions` 返回每个操作的必填项、可选项和示例。用 `draw_sketch` 批量建立和编辑线、矩形、折线、圆、圆弧、填充、文字与水平或竖直标注。编辑只作用在新副本中。支持移动、复制、镜像复制、删除、直线偏移及线段裁剪。坐标为 XY 毫米，一批最多 256 项，不能传路径或脚本。对已有图先审查并携带指纹。
- `previous_drawing` 用作业号和指纹返回上一版，后续从上一版继续。旧版和新版本均保留。草图是设计候选，不能代替正式的木作需求和校样。

### 在本机连接 DeepSeek

内置对话调用本地 MCP 服务。无需另开端口。默认离线，启用外部模型时请核对目标地址和将要发送的资料。DeepSeek V4.1 Flash 当前接口标识为 `deepseek-flash`，官方兼容地址为 `https://api.deepseek.com/chat/completions`。依据见[模型列表](https://api-docs.deepseek.com/quick_start/pricing/)、[工具调用](https://api-docs.deepseek.com/zh-cn/guides/tool_calls/)及[图片输入](https://api-docs.deepseek.com/zh-cn/guides/vision)。服务商可能调整别名和计费。

源码环境可配置 `DEEPSEEK_API_KEY`，需要改官方模型名时使用 `DEEPSEEK_MODEL`。兼容服务使用独立的 `CAD_EXPORT_AI_BASE_URL`、`CAD_EXPORT_AI_MODEL`、`CAD_EXPORT_AI_KEY`。指定兼容服务时不复用 DeepSeek 专属密钥。内置命令行 `drawing.assistant` 允许本机查看所选文件详情，与单独启动的 `drawing.mcp` 分开授权。命令行需同时传 `--use-model --consent` 才连接模型，另加 `--send-preview` 才发送缩略图。每轮上限 6 次请求，每次最多 4096 个输出 token，超时后不自动重发。返回 `model` 中只记录模型名、请求次数和接口提供的用量。未返回用量时不能据此推算费用。

开发时可运行 `python -B -m tests.verify_designer`，它会创建三个独立的虚构项目，对比开启偏好前后的缺项，并用其中一个试画。加 `--live --consent` 会调用官方端点并可能计费，另加 `--vision` 才会上传虚构图面。脚本只读取本次临时生成的资料，不接受外部图纸，不自动确认校样。没有密钥时在发送前停止。

模型可整理本次原话、选择有限的本机操作、提出疑问及独立复核。原始 CAD、材料工作簿、校样 PDF、确认码和密钥不作为对话资料上传。原话、所选构件参数、材料、审查问题和局部实测可能包含业务信息。模型意见与确定性检查分开，断线后请先查看已有作业，避免重复付费。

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
