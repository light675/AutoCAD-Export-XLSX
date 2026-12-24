# AutoCAD 全屋定制拆单与报价自动导出工具

将 AutoCAD（DXF）全屋定制拆单图纸一键提取为工厂下料 CSV，并自动生成带动态公式与汇总看板的 Excel 定制产品报价表（`.xlsx`）。

## 功能流程

1. **`export_factory_csv.py`**（DXF → 5 份 CSV）
   - 自动扫描 `PH-图框内框` 图层与顶部标题栏（下单日期 / 产品名称 / 客户姓名）
   - 自动解析三维拆单下料公式（支持中文量词、去重同日重复框、按日期自动取最新定稿）
   - 输出 5 份 UTF-8-SIG 编码 CSV（Excel 双击不乱码）：
     1. `<图纸名>_1_最新定稿下料表.csv`
     2. `<图纸名>_2_全量下料明细_含历史.csv`
     3. `<图纸名>_3_部件加工明细.csv`
     4. `<图纸名>_4_材料与索引汇总.csv`
     5. `<图纸名>_5_疑点与防错体检.csv`

2. **`csv_to_quote_xlsx.py`**（CSV → 打印级 Excel 报价表）
   - 读取 `*_1_最新定稿下料表.csv`，按部件编号自动分组并合并单元格
   - 内置全表动态公式（面积、金额合计、编号总报价、安装/运输/补项、总金额）
   - 自动标出冲突/待复尺/疑似整柜外廓提醒
   - 自动生成 3 个工作表：`报价表（打印版）`、`汇总与看板`（含柱状图）、`明细台账（可筛选）`

## 环境安装

```bash
pip install -r requirements.txt
```

## 本地个性化配置（可选）

仓库中不包含任何真实厂名、联系方式、银行账号及 Logo。如需在生成的报价表中填入真实信息：

1. 复制 `quote_config.example.json` 为 `quote_config.json`（已被 `.gitignore` 忽略，不会上传到 Git）
2. 按实际填写厂名、电话、地址、收款账号及 `logo_filename`

## 使用方法

```bash
# 第一步：从 DXF 导出拆单 CSV
python export_factory_csv.py 示例图纸.dxf
# 或自动处理当前目录下所有 .dxf
python export_factory_csv.py

# 第二步：将最新定稿下料表 CSV 生成 Excel 报价表
python csv_to_quote_xlsx.py 示例图纸_1_最新定稿下料表.csv
# 或自动查找当前目录下 *_1_最新定稿下料表.csv
python csv_to_quote_xlsx.py
```
