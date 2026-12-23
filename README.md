# OCS AI 智能题库

为 OCS 网课助手提供本地题库服务。收到题目后，服务先查 SQLite，未命中时再调用模型。选择题返回选项原文，即使选项换了顺序，OCS 也能按内容匹配。

[快速开始](#快速开始) · [接入 OCS](#接入-ocs) · [切换模型](#切换模型) · [缓存与用量](#缓存与用量) · [接口速查](#接口速查) · [常见问题](#常见问题) · [部署与开发](#部署与开发)

## 选择启动方式

| | Flash 专用版 | 通用版 |
|---|---|---|
| 适合 | 在 Windows 上直接使用 DeepSeek Flash、查看逐题用量 | 自选兼容 OpenAI 接口的模型或单独配置识图模型 |
| 启动入口 | [一键启动.cmd](./一键启动.cmd) 或 `flash_trial.py serve` | `python -m uvicorn app.main:app` |
| 模型密钥 | `DEEPSEEK_SEARCH_API_KEY` | `AI_API_KEY` |
| 数据库 | `data/flash-trial.db` | 默认 `data/questions.db` |
| 监听地址 | 仅本机，默认 `127.0.0.1:5000` | 由 Uvicorn 启动参数指定 |

两种方式共用同一份 OCS 配置。只需启动一种。切换时先停止原服务，避免端口冲突。两个数据库默认独立，切换后可能需要重新答题。

## 快速开始

以下命令在 Windows PowerShell 中执行。准备好 Python 3.11 或更高版本。使用 Pi 检索工具时还需 Node.js 22 和 npm。

### 1. 下载并安装

```powershell
git clone https://github.com/ArrowMC/ocs-ai-answer.git
cd ocs-ai-answer
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci --ignore-scripts
```

已下载源码可跳过前两行，直接在项目根目录打开 PowerShell。没有 Node.js 时可以跳过 npm 命令，检索会回退到 Python 实现。

### 2. 配置密钥

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

使用 Flash 专用版时，在 `.env` 中找到并修改以下两项。使用其他模型请跳到[通用版配置](#通用版配置)。

```dotenv
DEEPSEEK_SEARCH_API_KEY=替换为你的DeepSeek密钥
AUTH_TOKEN=替换为你自己设置的访问口令
```

> [!IMPORTANT]
> `DEEPSEEK_SEARCH_API_KEY` 只留在服务端。Flash 专用版用它调用模型，即使关闭联网搜索也需要填写。OCS 只填写 `AUTH_TOKEN`。请勿公开分享 `.env`、含口令的 OCS 配置或 `data/` 中的答题记录。

### 3. 启动并检查

双击 **一键启动.cmd**，保持窗口打开。打开 [本机健康检查](http://127.0.0.1:5000/health)，看到 `{"status":"ok"}` 表示服务已启动。首次成功查询才能确认模型密钥可用。

修改 `.env` 后，按 `Ctrl+C` 停止服务，再重新启动。

## 接入 OCS

在 OCS 5.x 的 **设置 → 外部题库配置** 中粘贴下方 JSON。把 `token` 换成 `.env` 中的 `AUTH_TOKEN`，其余 `${...}` 占位符原样保留。若已有其他题库，把下面数组里的对象追加到原数组中。

```json
[
  {
    "v": 2,
    "name": "OCS AI 本地题库",
    "homepage": "http://127.0.0.1:5000/",
    "url": "http://127.0.0.1:5000/query",
    "method": "post",
    "type": "GM_xmlhttpRequest",
    "contentType": "json",
    "responseType": "json",
    "data": {
      "token": "替换为你自己设置的访问口令",
      "title": "${title}",
      "options": "${options}",
      "type": "${type}",
      "images": { "handler": "return (env) => env.images" },
      "suggestion_title": "${suggestion_title}",
      "suggestion_options": "${suggestion_options}"
    },
    "handler": "return (res) => res.code === 0 ? [res.data.question, res.data.answer] : [res.msg || '查询失败', undefined]"
  }
]
```

保存后，用同一道文字题连续查询两次。首次没有缓存时会调用模型，第二次应命中本地题库。可打开 [本地统计](http://127.0.0.1:5000/stats) 查看 `hit_count` 是否增加。

## 切换模型

### Flash 思考强度

双击启动默认使用 `medium`。如需切换，先停止服务，再在项目根目录运行以下命令之一。

```powershell
.\一键启动.cmd auto
.\一键启动.cmd low
.\一键启动.cmd high
```

| 参数 | 行为 |
|---|---|
| `medium` | 默认值，向模型请求中等思考强度 |
| `auto` | 简短单选和判断题优先用 `low`。图片、多选、含数字或计算标记的题，以及重试使用 `medium` |
| `off` | 关闭思考模式 |
| `low`、`high`、`max` | 将指定强度传给模型，实际推理量取决于服务商 |

也可以用 `python flash_trial.py serve --effort medium --port 5000` 启动。切换强度不会清空缓存，若要用新强度重答某题，请调用 `/reload`。

### 通用版配置

在 `.env` 中填写模型服务地址、密钥和模型名。保留前面设置的 `AUTH_TOKEN`。下面以兼容 OpenAI 的本地服务为例，请将模型名换成已安装的名称。

```dotenv
AI_BASE_URL=http://127.0.0.1:11434/v1
AI_API_KEY=ollama
AI_MODEL=替换为本地模型名
WEB_SEARCH=false
```

服务会在 `AI_BASE_URL` 后追加 `/chat/completions`。使用云端服务时，按服务商要求替换前三项。首次启动前创建数据库目录。

```powershell
New-Item -ItemType Directory -Force data | Out-Null
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 5000
```

<details>
<summary>识图、联网搜索、超时与代理设置</summary>

完整变量见 [.env.example](./.env.example)。以下是常用设置。

| 变量 | 默认值 | 作用 |
|---|---|---|
| `VISION_MODEL`、`VISION_BASE_URL`、`VISION_API_KEY` | 空 | 通用版可单独指定识图模型，未填的字段沿用主模型配置 |
| `VISION_MAX_IMAGES` | `8` | 单次发送的图片上限 |
| `WEB_SEARCH` | `true` | 允许按需检索。关闭后仍可调用模型 |
| `DEEPSEEK_SEARCH_API_KEY` | 空 | 通用版的搜索密钥，主服务为 DeepSeek 时可复用 `AI_API_KEY` |
| `DEEPSEEK_SEARCH_COUNT` | `5` | 请求的候选搜索结果数 |
| `DEEPSEEK_SEARCH_TIMEOUT` | `15` | 搜索超时秒数 |
| `AI_TIMEOUT` | `60` | 模型请求超时秒数 |
| `AI_MAX_TOKENS_DEEP` | `8192` | 模型请求的初始输出上限 |
| `PROXY_URL` | 空 | 模型请求使用的代理 |
| `DEBUG` | `false` | 通用版详细日志，可能包含题目和模型响应 |

打开搜索后，填空、简答及部分时效性题目会先检索，其他题目可由模型请求检索。每题最多检索一次，最多附带两条去重摘要，每条不超过 220 个字符。检索后的再次作答和异常重试共用每题三次模型请求的上限。

</details>

## 缓存与用量

| 指标 | 在哪里看 | 如何理解 |
|---|---|---|
| 本地题库命中 | `GET /stats` | 直接返回已存答案，跳过模型和检索。`total` 是库内题数，`hit_count` 和 `miss_count` 从进程启动时开始累计 |
| Flash 输入命中 | `GET /flash-stats` | 已发给模型的输入中，服务商复用的前缀占比。按 `hit_tokens / (hit_tokens + miss_tokens)` 计算 |
| Flash 输出量 | `output_tokens` | 模型返回的输出用量，单独统计 |
| 历史用量与正确率 | `flash_trial.py report` | 从 Flash 专用版数据库读取，重启后仍保留 |

`responses` 是 Flash 响应总数，`measured` 是其中含有效缓存明细的响应数。若分母为零，命中率暂无数据。更多信息见 [DeepSeek 上下文缓存说明](https://api-docs.deepseek.com/guides/kv_cache/)。

**哪些题能复用？** 文字题按规范化后的题干、题型和选项内容匹配，选项换序仍可命中。图片题还会核对图片内容、顺序和占位信息。发现旧答案有误时，用相同的题目参数请求 `/reload`，成功后会更新缓存。

### 查看报告与核对答案

在另一个 PowerShell 窗口中运行以下命令，查看最近 10 条记录及累计用量。

```powershell
.\.venv\Scripts\python.exe flash_trial.py report --last 10
```

报告每行开头是记录 ID。OCS 查询接口不回传平台判分，正确率只统计已核对的记录。假设平台确认 ID 12、13 答对，ID 14 答错，可执行以下命令。请换成自己的记录 ID。

```powershell
.\.venv\Scripts\python.exe flash_trial.py report --right 12 13 --wrong 14
```

评分只更新报告。若要纠正缓存中的答案，还需重新查询 `/reload`。

## 接口速查

服务启动后，可在 [本机交互式 API 文档](http://127.0.0.1:5000/docs) 查看参数。设置 `AUTH_TOKEN` 后，`/query`、`/reload` 和 `/flash-stats` 需要鉴权，可使用 `X-Token` 请求头或 `Authorization: Bearer <口令>`。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/health` | 检查服务是否在线 |
| GET / POST | `/query` | 优先返回缓存，图片题用 POST JSON |
| GET / POST | `/reload` | 跳过缓存并重新作答，可能产生费用 |
| GET | `/stats` | 查看本地题库统计 |
| GET | `/flash-stats` | 查看本进程的 Flash 用量 |

### 查询示例

向 `POST /query` 发送以下 JSON。`title` 也可写作 `question`，`options` 支持数组或用换行分隔的字符串。

```json
{
  "title": "1 + 2 等于多少？",
  "type": "single",
  "options": ["A. 1", "B. 2", "C. 3"]
}
```

成功时，`data.answer` 是选项原文 `3`。命中缓存时，`msg` 变为 `success (cached)`。

```json
{
  "code": 0,
  "data": {"question": "1 + 2 等于多少？", "answer": "3", "type": "single"},
  "msg": "success (ai)"
}
```

| 题型 | `type` | 答案示例 |
|---|---|---|
| 单选 | `single` 或 `1` | `3` |
| 多选 | `multiple` 或 `2` | `北京#上海` |
| 判断 | `judgement` 或 `3` | `正确` 或 `错误` |
| 填空 | `completion` 或 `4` | `春#夏#秋#冬` |
| 简答 | `short_answer` | 完整答案文本 |

## 常见问题

| 现象 | 先检查什么 |
|---|---|
| 双击后提示缺少模块 | 在项目目录重新执行安装依赖的命令，确认 `.venv` 已创建 |
| `Missing DEEPSEEK_SEARCH_API_KEY` | Flash 专用版从这个变量读取模型密钥，只填 `AI_API_KEY` 无法启动 |
| 健康检查打不开 | 确认启动窗口仍开着，检查端口是否被占用。修改端口后要同步更新 OCS 的 `homepage` 和 `url` |
| `code: 1` | OCS 的 `token` 必须和 `AUTH_TOKEN` 一致 |
| `code: 2` | 检查模型密钥、服务地址、网络和超时设置。上游返回 401 时先核对模型密钥 |
| `code: 3` | 模型输出无法解析或无法匹配选项，先核对题型、选项与图片是否完整 |
| `code: 4` | 请求缺少题干，检查 `title` 或 `question` |
| 图片题无法识别 | 检查 OCS 的图片题优化设置、`images` 和图片占位符，并确认模型支持识图 |
| 本地命中率高，Flash 命中率低 | 两者的分母不同。先看未命中输入量和输出量，再判断主要开销 |

## 部署与开发

<details>
<summary>Linux、局域网与 Docker 部署</summary>

Linux 下在项目根目录创建虚拟环境，并按上文配置 `.env`。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci --ignore-scripts
mkdir -p data
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 5000
```

使用 systemd 时，将 `WorkingDirectory` 指向项目根目录，`ExecStart` 使用虚拟环境中 Python 的绝对路径，确保运行用户可写入 `data/`。

局域网共享请使用通用版，把 `--host` 改成服务器的局域网地址，OCS 也使用该地址。设置访问口令，限制来源。跨公网使用时请通过 HTTPS 反向代理接入，同时保护无需口令的统计和文档路径。

下面的示例 Dockerfile 运行通用版，使用 Python 检索回退。密钥在运行时通过 `--env-file` 注入，数据库挂载到宿主机。

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "5000"]
```

```bash
mkdir -p data
docker build -t ocs-ai-answer .
docker run --rm -p 127.0.0.1:5000:5000 --env-file .env -v "$PWD/data:/app/data" ocs-ai-answer
```

</details>

<details>
<summary>代码入口与回归测试</summary>

| 文件 | 职责 |
|---|---|
| [app/router.py](./app/router.py) | 请求处理、缓存查询和并发去重 |
| [app/utils.py](./app/utils.py) | 题型、选项、图片与缓存指纹 |
| [app/prompt_builder.py](./app/prompt_builder.py) | 提示词、答案解析和选项匹配 |
| [app/ai_client.py](./app/ai_client.py) | 模型调用、重试和图片回退 |
| [app/pi_agent.py](./app/pi_agent.py) / [app/pi-tool.mjs](./app/pi-tool.mjs) | Pi 工具调用与摘要筛选 |
| [app/flash.py](./app/flash.py) / [flash_trial.py](./flash_trial.py) | 思考强度、用量统计、专用版启动和报告 |

安装 Python 和 npm 依赖后，在项目根目录运行测试。测试使用模拟模型和搜索结果，其中一项会实际启动本地 Pi 工具。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
```

</details>

[MIT 许可证](./LICENSE)
