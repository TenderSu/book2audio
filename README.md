# book2audio

book2audio 是一个本地运行的网页工具，用来把扫描版或电子版 PDF 图书转换成可阅读、可试听、可下载的电子书包。

核心输出：

- EPUB 电子书：适合导入微信读书、Apple Books、Calibre 等阅读器
- 原始 DOCX：AI 文档转换后的结果，便于追溯
- 清洗后 DOCX / TXT：去除页码、页眉页脚、断行后的正文
- 章节 MP3：按章节生成的语音文件
- 问题报告：PDF 质检、页码异常、重复页、失败原因等集中展示

## 功能特性

- 本地 Web UI：创建书籍项目、上传 PDF、查看进度、试听和下载
- PDF 质检：检测空白页、模糊页、旋转页、尺寸异常、疑似重复页
- 页码检查：检查页码缺失、乱序、重复等风险
- AI 文档转换：通过阿里云 Document Mind 将 PDF 转为 DOCX
- 文本清洗：移除页码、重复页眉页脚、多余空白，合并断裂段落
- 章节切分：识别“第一章 / 序 / 前言 / 后记”等标题；无标题时自动按长度切分
- EPUB 生成：生成带目录的 EPUB
- 语音合成：使用 Edge TTS 生成章节 MP3
- 问题报告：所有错误、警告和人工复核建议集中在前端“问题报告”页

## 项目结构

```text
book2audio/
  app.py                    # Web 服务入口
  book2audio.py             # CLI 入口
  config.yaml               # 非敏感配置
  requirements.txt          # Python 依赖
  .env.example              # 环境变量模板，不含真实密钥
  backend/                  # FastAPI、处理流水线、PDF/OCR/TTS/EPUB 服务
  frontend/                 # 原生 HTML/CSS/JS 前端
  input/                    # 本地输入 PDF，Git 只保留 .gitkeep
  output/                   # 处理产物，Git 只保留 .gitkeep
  workdir/                  # 临时工作目录，Git 只保留 .gitkeep
  logs/                     # 本地日志，Git 只保留 .gitkeep
```

## 环境要求

- Python 3.10+
- macOS / Linux / Windows 均可运行，当前主要按本地个人使用场景设计
- 阿里云 Document Mind AccessKey，用于 PDF 转 Word
- DashScope 或兼容 OpenAI Vision 接口的 API Key，用于扫描件页码识别（可关闭）
- 网络可访问 Edge TTS 服务

## 安装

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Windows PowerShell：

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 配置

有两种配置方式：

方式一：在前端配置

1. 启动 Web 页面后，打开顶部“环境配置”。
2. 填写阿里云 Document Mind 的 AccessKey ID / Secret。
3. 按需填写 DashScope API Key、Base URL、模型名。
4. 点击“保存并立即生效”。系统会写入本地 `.env` 并热更新当前服务进程。

方式二：手动编辑 `.env`

复制环境变量模板：

```bash
cp .env.example .env
```

然后编辑 `.env`：

```env
ALIYUN_ACCESS_KEY_ID=your_access_key_id
ALIYUN_ACCESS_KEY_SECRET=your_access_key_secret
DASHSCOPE_API_KEY=your_dashscope_api_key
```

注意：

- `.env` 已被 `.gitignore` 忽略，不要提交到 GitHub
- `.env.example` 只能放占位符，不能放真实密钥
- 如果不想启用扫描件页码视觉识别，可设置：

```env
LLM_PAGE_NUMBER_ENABLED=false
```

其他非敏感参数在 `config.yaml` 中修改，例如端口、目录、PDF 质检阈值、TTS 音色等。

### 如何获取 API Key

阿里云 Document Mind AccessKey：

1. 登录阿里云控制台，进入 RAM 访问控制。
2. 建议创建 RAM 子用户，不要使用主账号 AccessKey。
3. 给子用户授予文档智能 / Document Mind 相关调用权限。
4. 在“AccessKey 管理”中创建 AccessKey。
5. 将 AccessKey ID 和 AccessKey Secret 填到前端“环境配置”或 `.env`。

DashScope API Key：

1. 打开阿里云百炼 / DashScope 控制台。
2. 进入 API Key 管理页面并创建新的 API Key。
3. Base URL 通常使用 `https://dashscope.aliyuncs.com/compatible-mode/v1`。
4. 模型名建议 `qwen3.6-plus`；如只做 OCR，可尝试 `qwen-vl-ocr`。

## 启动 Web 页面

```bash
source venv/bin/activate
python app.py
```

浏览器访问：

```text
http://127.0.0.1:8000
```

前端包含两个主页面：

- 工作台：创建书籍、上传 PDF、处理、试听、下载、查看问题报告
- 环境配置：在前端填写阿里云 / DashScope / TTS 相关配置，保存到本地 `.env` 并立即生效
- 使用说明与原理：面向用户介绍使用流程和每个处理环节的原理

## Web 使用流程

1. 左侧“新建书籍”填写书名、作者、朗读音色
2. 在书籍详情中点击大号上传区域选择 PDF
3. 点击“上传 PDF”
4. 点击“开始处理”
5. 等待流程完成：PDF 质检 -> AI 转换 -> 文本提取 -> 文本清洗 -> 章节切分 -> EPUB -> 音频
6. 到“问题报告”查看风险和失败原因
7. 到“下载与试听”下载 EPUB / DOCX 或试听章节音频

## CLI 使用

处理单本 PDF：

```bash
python book2audio.py run --file ./input/书名.pdf
```

处理 input 目录下所有 PDF：

```bash
python book2audio.py run --input ./input
```

只执行 PDF 转 Word：

```bash
python book2audio.py convert --file ./input/书名.pdf
```

只清洗已有 DOCX：

```bash
python book2audio.py clean --docx ./output/<book_id>/aliyun/raw.docx
```

只生成 EPUB：

```bash
python book2audio.py epub --text ./output/<book_id>/text/cleaned.txt --title 书名 --author 作者
```

只生成音频：

```bash
python book2audio.py tts --text ./output/<book_id>/text/cleaned.txt
```

断点续跑：

```bash
python book2audio.py resume --book <book_id>
```

## 输出目录

每本书的产物位于：

```text
output/<book_id>/
  source/original.pdf
  aliyun/raw.docx
  text/raw_extracted.txt
  text/cleaned.txt
  text/cleaned.docx
  text/chapters/*.txt
  ebook/book.epub
  audio/*.mp3
  audio/audio_by_chapter.zip
  reports/pdf_quality_report.md
  reports/cleaning_report.md
  reports/run_report.md
  reports/final_report.md
  metadata.json
```

`output/` 默认不提交到 GitHub，只保留 `.gitkeep`。

## 处理原理简述

### PDF 质检

系统会渲染每页缩略图，检查空白页、模糊页、旋转页、尺寸异常和疑似重复页。重复页判断结合文本指纹和细粒度视觉指纹，避免只因书页版式相似就误报。

### 页码顺序检测

对有文本层的 PDF，优先从页眉页脚提取页码并检查递增关系。对扫描件，会在转换后从 OCR 文本中再做页码检查。检测结果只提示风险，不会自动删页。

### AI 文档转换

通过阿里云 Document Mind 把 PDF 转成 DOCX。目标是拿到尽量完整、顺序正确的正文，而不是追求出版级排版还原。

### 文本清洗

从 DOCX 抽取段落，去除页码、重复页眉页脚、多余空白，合并被 OCR 打断的自然段，并做基础标点和空格规范化。

### 章节切分

优先识别“第一章”“第二节”“序”“前言”“后记”等标题。未识别到明显章节时，按固定字数自动切分，保证 EPUB 和音频仍可生成。

### EPUB 与音频

清洗后的章节文本会生成 EPUB；每个章节会按长度拆分后调用 Edge TTS 生成 MP3，再合并成章节音频。

## GitHub 提交注意事项

提交前建议检查：

```bash
git status --short
git check-ignore .env venv output logs workdir
```

不要提交：

- `.env`
- `venv/`
- `output/` 中的 PDF、DOCX、EPUB、MP3 和报告
- `logs/` 日志
- `workdir/` 临时文件
- `__pycache__/`
- `.DS_Store`

## 基本验证

```bash
./venv/bin/python -m compileall backend
node --check frontend/app.js
```

如果本地没有 Node.js，可以跳过第二条；它只用于检查前端 JS 语法。

## 当前限制

- OCR / PDF 转 Word 依赖外部服务，耗时与稳定性受网络和服务状态影响
- 扫描件 OCR 不能保证 100% 准确，建议根据问题报告人工抽检
- 当前是本地单用户工具，未设计登录、权限和云端多用户隔离
- 音频生成依赖 Edge TTS，可用性受网络环境影响
