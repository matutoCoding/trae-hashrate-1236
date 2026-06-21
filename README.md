# netdisk-dedup - 网盘哈希查重命令行工具

服务学生社团资料管理员和课程资料共享者。使用本地文件的 SHA256 + MD5 双哈希指纹与网盘侧已有记录比对，识别重复、冲突和需要上传的文件，并生成可操作方案。

## 特性

- **三命令工作流**: `scan` 检测 → `plan` 生成方案 → `report` 导出报告
- **四类判定结果**: 可秒传、疑似重复、需要上传、命名冲突
- **交互式确认**: 每一步都要求用户输入确认，绝不自动删除文件，避免误伤
- **多种导出格式**: TXT / JSON / CSV / Shell 脚本 / Windows BAT 脚本
- **智能分类**: 按课程名、年份自动归类整理
- **进度条与预估**: 扫描前显示文件数量、总大小、预计耗时

## 安装

```bash
pip install -r requirements.txt
```

或直接运行（无需安装）：

```bash
python -m netdisk_dedup --help
```

## 三个命令

### 1. `scan` - 扫描检测

扫描本地目录，生成哈希指纹并与网盘索引比对，结果以表格输出。

```bash
netdisk-dedup scan --local ./待整理资料 --cloud-index ./cloud_index.json
```

- `--local / -l`: 本地待扫描目录（必填）
- `--cloud-index / -c`: 网盘文件索引，支持 JSON 或 CSV（必填）
- `--speed`: 预估哈希计算速度 (MB/s)，用于计算预计耗时，默认 150
- `--no-progress`: 关闭进度条
- `-y / --yes`: 跳过所有交互确认

**输出**:
- 扫描摘要：文件数、总大小、预计耗时、各状态文件数量
- 详细表格：每个文件的状态、大小、匹配的网盘路径
- 扫描缓存保存为 `.dedup_scan_<目录名>.json`，供后续 `plan` / `report` 使用

### 2. `plan` - 生成操作方案

基于扫描结果生成可执行操作方案，支持三类方案：

```bash
netdisk-dedup plan --local ./待整理资料 --type upload --format sh
```

- `--type / -t`: 方案类型
  - `upload`（默认）: 上传清单，标注哪些文件需要上传、哪些可跳过
  - `delete`: 重复文件删除建议（仅建议，不执行删除）
  - `reorganize`: 按课程名、年份重新归类建议
  - `all`: 生成全部三类方案
- `--output / -o`: 输出文件路径
- `--format / -f`: 输出格式 `txt` / `json` / `sh` / `bat`
- `-y / --yes`: 跳过交互确认

### 3. `report` - 导出报告

导出结构化报告（CSV 或 JSON）：

```bash
netdisk-dedup report --local ./待整理资料 --type all --format csv
```

- `--type / -t`: 报告类型
  - `upload`: 仅待上传文件清单
  - `duplicate`: 重复文件（可秒传 + 疑似重复）清单
  - `reorganize`: 按课程/年份归类的完整清单
  - `full`（默认）: 完整报告，含摘要和所有文件详情
  - `all`: 导出全部四类报告
- `--output-dir / -o`: 输出目录，默认为当前目录
- `--format / -f`: `csv` 或 `json`
- `-y / --yes`: 跳过交互确认

## 网盘索引文件格式

工具通过网盘索引文件（JSON 或 CSV）了解网盘已有文件。每条记录需要以下字段：

| 字段 | 说明 |
|------|------|
| `path` | 网盘完整路径 |
| `name` | 文件名 |
| `size` | 文件大小（字节） |
| `hash_sha256` | SHA256 哈希 |
| `hash_md5` | MD5 哈希（可选） |

示例见 `examples/cloud_index.json` 和 `examples/cloud_index.csv`。

## 文件状态说明

| 状态 | 含义 |
|------|------|
| **可秒传** | 本地与网盘文件哈希完全一致且大小相同，网盘已存在相同文件，可秒传/无需重复上传 |
| **疑似重复** | 哈希相同但大小不同或其他不一致，需人工进一步确认 |
| **需要上传** | 网盘无匹配哈希、无同名文件，为全新内容 |
| **命名冲突** | 文件名与网盘某文件相同但哈希不同，需决定是覆盖、重命名还是跳过 |

## 典型工作流

```bash
# 1) 先扫描，确认结果
netdisk-dedup scan -l ./新资料 -c ./cloud_index.json

# 2) 生成上传方案（Shell 脚本格式）
netdisk-dedup plan -l ./新资料 -t upload -f sh -o ./upload_plan.sh

# 3) 查看删除建议（不自动删除！）
netdisk-dedup plan -l ./新资料 -t delete

# 4) 导出 CSV 报告供 Excel 打开审查
netdisk-dedup report -l ./新资料 -t full -f csv
```

## 安全说明

- **绝不自动删除文件**：所有"删除建议"仅输出为注释的脚本，需要用户手动去掉注释或单独执行。
- **每步交互确认**：默认所有关键动作都需要输入 `y` 确认，可使用 `-y` 跳过。
- **仅读取本地文件**：工具不会修改或上传任何文件，仅生成哈希和报告。

## 开发

```bash
python -m netdisk_dedup --help
```
