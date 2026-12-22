# 儿童条码识别玩具后端服务开发文档

文档状态：可用于搭建 MVP 代码骨架

版本：0.1

更新日期：2026-12-21

## 1. 技术目标

实现一个边界清晰、可替换 TTS 实现、便于 ESP32 调用的 FastAPI 服务。第一版优先保证从“条码字符串”到“可持续播放的 PCM 音频流”的闭环，不为尚未验证的外部商品库或大规模部署提前增加复杂度。

## 2. 推荐技术栈

| 层级 | MVP 选择 | 说明 |
| --- | --- | --- |
| Web 框架 | FastAPI | 异步接口、OpenAPI 和依赖注入便利 |
| 数据模型 | Pydantic v2 | API 输入输出和配置校验 |
| ORM | SQLAlchemy 2.x | 便于后续从 SQLite 迁移 PostgreSQL |
| 数据迁移 | Alembic | 不使用运行时自动建表代替迁移 |
| 数据库 | SQLite | 家庭 MVP 单实例；启用 WAL |
| HTTP 客户端 | HTTPX | 调用 TTS 和可选外部商品服务 |
| 音频处理 | 标准库加必要的轻量工具 | 对外统一为 PCM S16LE |
| 测试 | pytest、pytest-asyncio、HTTPX ASGITransport | 单元和接口测试 |
| 代码质量 | Ruff、mypy 或 pyright | 格式、静态检查和类型检查 |
| 部署 | Docker、Uvicorn | MVP 单 worker 更符合 SQLite 和本地锁假设 |

具体依赖版本在创建项目时锁定，并通过自动化更新工具维护。本文不固化容易过期的版本号。

## 3. 系统结构

```mermaid
flowchart TD
    E[ESP32] -->|HTTPS GET| A[FastAPI]
    A --> P[商品服务]
    P --> D[(SQLite)]
    A --> S[播报服务]
    S --> C[音频缓存]
    S --> T[TTS 适配器]
    T --> X[云端或本地 TTS]
    C -->|PCM chunks| A
    T -->|PCM chunks| A
    A -->|流式 PCM| E
```

### 3.1 分层职责

- `api`：HTTP 参数、认证、响应头、错误映射。
- `application`：查询商品、生成播报、选择缓存或 TTS 的用例编排。
- `domain`：商品、价格、状态、播报文本和错误码。
- `infrastructure`：数据库仓储、TTS 适配器、文件缓存和第三方商品 API。
- `core`：配置、日志、请求 ID、生命周期和安全依赖。

业务层不能依赖 FastAPI 的 `Request`、`Response` 或数据库 ORM 实体，便于单元测试和替换基础设施。

## 4. 建议目录

```text
barcode-backend/
├── app/
│   ├── api/
│   │   ├── dependencies.py
│   │   └── v1/
│   │       ├── admin_products.py
│   │       └── products.py
│   ├── application/
│   │   ├── product_service.py
│   │   └── speech_service.py
│   ├── core/
│   │   ├── config.py
│   │   ├── errors.py
│   │   ├── logging.py
│   │   └── security.py
│   ├── domain/
│   │   ├── product.py
│   │   └── speech.py
│   ├── infrastructure/
│   │   ├── cache/
│   │   │   └── file_audio_cache.py
│   │   ├── database/
│   │   │   ├── models.py
│   │   │   ├── repositories.py
│   │   │   └── session.py
│   │   └── tts/
│   │       ├── base.py
│   │       ├── fake.py
│   │       └── provider.py
│   ├── main.py
│   └── schemas.py
├── alembic/
├── static_audio/
├── tests/
│   ├── integration/
│   └── unit/
├── .env.example
├── alembic.ini
├── Dockerfile
├── pyproject.toml
└── README.md
```

## 5. 数据模型

### 5.1 products

| 字段 | 类型 | 约束与说明 |
| --- | --- | --- |
| `id` | UUID 或整数 | 内部主键，不暴露业务含义 |
| `barcode` | varchar(64) | 唯一、非空，保留前导零 |
| `barcode_type` | varchar(20), nullable | `ean8`、`upca`、`ean13`、`custom` 等 |
| `name` | varchar(100) | 非空，去除首尾空白 |
| `price_minor` | integer | 非负，人民币“分” |
| `currency` | char(3) | MVP 默认 `CNY` |
| `custom_speech_text` | varchar(200), nullable | 存在时覆盖默认模板 |
| `voice` | varchar(50), nullable | 空值使用系统默认音色 |
| `status` | varchar(20) | `active` 或 `inactive` |
| `source` | varchar(30) | `manual`、`external` 等 |
| `created_at` | datetime | UTC |
| `updated_at` | datetime | UTC |

不在商品表保存 `audio_url`。音频由播报文本和音频配置确定，属于可再生成缓存，不是商品的核心事实。

### 5.2 pending_barcodes

Alembic 迁移 `0002` 新增 `pending_barcodes` 表。已有实例升级时运行 `uv run alembic upgrade head`。

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `barcode` | varchar(64) | 主键，保留前导零 |
| `last_scanned_at` | datetime | UTC |
| `ignored` | boolean | 非空，首次记录时为 `false` |

设备请求商品播报且未找到商品时聚合记录。重复扫描更新最近扫描时间。商品录入和移除对应待办在同一事务内完成。逐次扫描明细通过结构化请求日志查询。

## 6. 配置模型

建议用 `pydantic-settings` 从环境变量读取配置：

```text
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./data/app.db
AUDIO_CACHE_DIR=./data/audio-cache
DEFAULT_VOICE=...
DEFAULT_SPEECH_RATE=...
TTS_PROVIDER=sherpa
TTS_MODEL_DIR=./data/tts/vits-melo-tts-zh_en
TTS_NUM_THREADS=2
DEVICE_API_KEYS=...
ADMIN_API_KEY=...
TTS_TIMEOUT_SECONDS=10
MAX_SPEECH_SECONDS=15
LOG_LEVEL=INFO
```

- `.env` 不提交版本库，只提交 `.env.example`。
- 生产密钥通过部署平台的 Secret 注入。
- 启动时校验缓存目录是否可写、音频参数是否受所选 TTS 适配器支持。

## 7. API 详细设计

统一前缀：`/api/v1`。条码作为 URL 路径参数时必须经过 URL 编码；设备通常传数字条码，不受影响。

### 7.1 查询商品

```http
GET /api/v1/products/6901234567892
Authorization: Bearer <device-key>
```

成功响应：

```json
{
  "barcode": "6901234567892",
  "barcode_type": "ean13",
  "name": "可口可乐",
  "price_minor": 350,
  "currency": "CNY",
  "status": "active",
  "speech_text": "可口可乐，三元五角"
}
```

未命中响应：

```json
{
  "error": {
    "code": "product_not_found",
    "message": "Product was not found",
    "request_id": "..."
  }
}
```

HTTP 状态码为 404。

### 7.2 请求商品播报

```http
GET /api/v1/products/6901234567892/speech
Authorization: Bearer <device-key>
Accept: audio/pcm
X-Device-ID: living-room-scanner
```

成功响应头示例：

```http
HTTP/1.1 200 OK
Content-Type: audio/pcm; rate=16000; channels=1; format=s16le
Transfer-Encoding: chunked
Cache-Control: no-store
X-Audio-Encoding: pcm_s16le
X-Audio-Sample-Rate: 16000
X-Audio-Channels: 1
X-Result: product_found
X-Cache: hit
X-Request-ID: 01...
```

响应体是连续 PCM 字节。不得在 PCM 前后混入 JSON、日志或自定义二进制头。

未知商品仍返回合法音频：

```http
HTTP/1.1 200 OK
Content-Type: audio/pcm; rate=16000; channels=1; format=s16le
X-Result: product_not_found
```

设备正常情况下只需检查 HTTP 200，然后按固定格式播放；`X-Result` 用于调试和以后扩展指示灯反馈。

### 7.3 新增商品

```http
POST /api/v1/admin/products
Authorization: Bearer <admin-key>
Content-Type: application/json

{
  "barcode": "6901234567892",
  "name": "可口可乐",
  "price_minor": 350,
  "currency": "CNY"
}
```

- 创建成功：201。
- 条码已存在：409，错误码 `barcode_conflict`。
- 输入无效：422，保留 FastAPI 可预测的校验结构，必要时统一包装。

### 7.4 修改商品

```http
PATCH /api/v1/admin/products/6901234567892
Authorization: Bearer <admin-key>
Content-Type: application/json

{
  "price_minor": 400
}
```

PATCH 使用“未提供”和显式 `null` 可区分的 Pydantic 模型。更新后返回完整商品对象。无需主动删除所有旧缓存；新内容会生成不同缓存键，旧缓存由清理任务回收。

### 7.5 健康检查

- `GET /healthz`：进程可响应即返回 200，不检查外部服务。
- `GET /readyz`：检查数据库连接和缓存目录；TTS 是否纳入就绪判断由部署策略决定，建议只报告状态而不让短暂的云 TTS 故障导致进程不断重启。

### 7.6 设备文本播报

`POST /api/v1/tts` 接收 JSON 对象 `{"text":"欢迎光临"}`。使用与条码查询相同的设备 Bearer 密钥及设备级限流。去除首尾空白后，文本长度为 1 至 100 个 Unicode 字符。播报使用默认音色和语速。

成功时返回与商品播报相同的分块 PCM 格式，并设置 `X-Result: speech_generated`。两个播报接口共享静态故障提示。文本播报每次合成，跳过缓存读写并返回 `X-Cache: bypass`。请求文本不写入结构化请求日志。

### 7.7 商品列表和待录入条码

打开 `/admin`，输入现有 `ADMIN_API_KEY`。密钥保留在当前页面内存中，刷新后重新输入。以下 JSON 接口使用管理 Bearer 密钥。

| 方法和路径 | 请求 | 返回 |
| --- | --- | --- |
| `GET /api/v1/admin/products` | 可选查询参数 `q`，按名称或条码做子串搜索 | 商品数组，下架商品排在末尾。每组按更新时间倒序排列 |
| `GET /api/v1/admin/pending-barcodes` | 无 | 待录入数组，包含 `barcode`、`last_scanned_at` 和 `ignored`。已忽略条码排在末尾，每组按最近扫描时间倒序排列 |
| `PATCH /api/v1/admin/pending-barcodes/{barcode}` | `{"ignored": true}` 或 `{"ignored": false}` | 更新后的条码记录。记录不存在时返回 404 和 `pending_barcode_not_found` |

商品管理接口返回 `price_yuan` 十进制字符串供页面精确显示，提交价格仍使用整数分 `price_minor`。待办写入失败时，请求日志的 `error_code` 记录 `pending_barcode_write_failed`，设备继续收到未知商品提示音。

## 8. 错误模型

JSON 接口统一使用：

```json
{
  "error": {
    "code": "stable_machine_code",
    "message": "Human-readable English message",
    "request_id": "...",
    "details": null
  }
}
```

推荐错误码：

| 错误码 | HTTP | 说明 |
| --- | ---: | --- |
| `invalid_barcode` | 422 | 条码为空、过长或包含控制字符 |
| `product_not_found` | 404 | JSON 查询未命中 |
| `product_inactive` | 404 | 对设备隐藏停用商品 |
| `barcode_conflict` | 409 | 创建重复条码 |
| `unauthorized_device` | 401 | 设备凭证无效 |
| `rate_limited` | 429 | 请求频率过高 |
| `tts_timeout` | 503 | TTS 超时且无回退音频 |
| `audio_generation_failed` | 503 | 音频生成失败且无回退音频 |
| `dependency_unavailable` | 503 | 数据库或关键依赖不可用 |

播报接口尽可能将可预期业务错误转换为 200 音频提示。认证失败、限流和无法产生任何合法音频的系统错误仍使用真实 HTTP 错误码。

## 9. 播报文本与价格格式化

价格使用整数分：

| `price_minor` | 推荐播报 |
| ---: | --- |
| 0 | 零元 |
| 300 | 三元 |
| 350 | 三元五角 |
| 305 | 三元零五分 |
| 315 | 三元一角五分 |
| 1234 | 十二元三角四分 |

价格格式化函数应是无 I/O 的纯函数，并为零、整元、只有分、跨十元和较大金额编写参数化测试。若采用第三方数字转中文库，也要在业务层固定期望输出，避免升级后播报变化。

默认构造：

```python
speech_text = product.custom_speech_text or (
    f"{product.name}，{format_cny(product.price_minor)}"
)
```

## 10. TTS 适配器

业务层只依赖协议，不直接调用具体 SDK：

```python
from collections.abc import AsyncIterator
from typing import Protocol


class TTSAdapter(Protocol):
    async def stream_pcm(
        self,
        *,
        text: str,
        voice: str,
        sample_rate: int,
    ) -> AsyncIterator[bytes]: ...
```

适配器必须保证：

- 输出 PCM S16LE、16 bit、单声道；供应商格式不同则在适配器内转换。
- 每个 chunk 长度为偶数。
- 超时和供应商错误转换为领域错误，不把 SDK 异常泄露到 API。
- 在响应已经开始后发生错误时，记录流中断；HTTP 状态码此时通常无法更改。

`FakeTTSAdapter` 用于接口和设备联调。默认 `SherpaTTSAdapter` 在启动时加载本地 MeloTTS 模型，整句合成后转换为 16 kHz 单声道 S16LE，按偶数字节分块发送。首次响应延迟包含整句推理和重采样。

## 11. 流式响应实现

FastAPI 侧使用异步生成器和 `StreamingResponse`：

```python
from fastapi.responses import StreamingResponse


return StreamingResponse(
    speech_service.stream(barcode=barcode),
    media_type="audio/pcm; rate=16000; channels=1; format=s16le",
    headers={
        "X-Audio-Encoding": "pcm_s16le",
        "X-Audio-Sample-Rate": "16000",
        "X-Audio-Channels": "1",
        "X-Result": result.value,
        "X-Request-ID": request_id,
    },
)
```

重要实现约束：

1. 在发送响应头前完成认证、商品查询和必要的 TTS 建连，尽量提前暴露错误。
2. 不要在生成器中创建脱离请求生命周期的数据库会话。
3. 客户端断开时取消 TTS 请求并关闭文件句柄。
4. 不把完整音频积累到内存后再 yield，否则只是“分块发送”，没有降低首包延迟。
5. 若 TTS 只能一次性返回完整音频，接口仍可分块播放，但文档和指标必须承认合成阶段不是流式的。
6. 反向代理要关闭该路径的响应缓冲，例如 Nginx `proxy_buffering off`。

## 12. 音频缓存实现

### 12.1 缓存键

对规范化 JSON 计算 SHA-256：

```json
{
  "text": "可口可乐，三元五角",
  "voice": "default",
  "rate": "default",
  "encoding": "pcm_s16le",
  "sample_rate": 16000,
  "channels": 1,
  "tts_provider": "provider-name",
  "tts_version": "v1"
}
```

文本不能做会改变读音的激进规范化；最多统一应用自身生成模板中的空白规则。

### 12.2 文件布局

```text
data/audio-cache/ab/cd/abcdef...pcm
data/audio-cache/ab/cd/abcdef...json
```

元数据 JSON 可保存字节数、时长、创建时间和最后访问时间。目录分片避免单目录文件过多。

### 12.3 原子写入

1. 在目标目录创建唯一临时文件。
2. 每收到一个 TTS chunk，同时写临时文件并向客户端 yield。
3. 合成完成后 flush，必要时 fsync。
4. 通过原子 rename 发布为正式缓存。
5. 异常或客户端取消时删除临时文件。

不要使用尚未完成的文件服务第二个请求。单进程 MVP 可用按缓存键的 `asyncio.Lock`；多进程或多实例部署需要文件锁、Redis 锁或将合成任务独立化。

## 13. 数据库与事务

- SQLite 启用 foreign keys、busy timeout 和 WAL。
- API 层每个写请求使用一个短事务。
- 不在数据库事务中等待 TTS 或第三方商品 API。
- 商品修改提交后再进行可选的缓存预热。
- Alembic 迁移纳入部署流程，应用进程不擅自修改结构。
- 金额不使用 `float`。

## 14. 安全设计

- 使用 HTTPS，生产环境拒绝明文公网流量。
- 设备 Key 与管理 Key 分开，并支持轮换。
- 数据库中若保存设备密钥，只保存带盐哈希；环境变量中的初期共享密钥也不得写日志。
- 比较密钥时使用恒定时间比较函数。
- 管理接口设置更严格的限流。
- 限制请求头和路径长度，拒绝控制字符。
- OpenAPI 文档在公网部署时应关闭、限制访问或单独认证。
- 容器以非 root 用户运行，缓存和数据库目录只授予所需权限。

家庭 MVP 可以先采用静态 Bearer Key，但代码结构应允许以后替换为设备表和独立密钥。

## 15. 日志与指标

使用 JSON 结构化日志，字段建议：

```text
timestamp, level, request_id, route, method, status_code,
device_id_hash, barcode, product_result, cache_status,
tts_provider, tts_connect_ms, first_audio_byte_ms,
response_bytes, duration_ms, error_code
```

- `device_id_hash` 用服务端盐哈希，不记录原始长期标识也可以满足聚合排障。
- 条码不是密钥，可记录；若未来允许条码编码私密内容，需要重新评估。
- 指标至少包括请求数、错误数、缓存命中率、TTS 延迟和流中断数。

## 16. 测试策略

### 16.1 单元测试

- 条码清理和校验，特别是前导零。
- 人民币价格转中文。
- 默认和自定义播报文本。
- 缓存键稳定性和配置变化后的失效。
- TTS chunk 偶数字节校验。
- 商品状态规则和错误映射。

### 16.2 集成测试

- SQLite 仓储的创建、重复冲突、更新和停用。
- 商品 JSON 接口的 200、401、404、409 和 422。
- 播报接口返回正确 Content-Type、自定义响应头和可拼接 PCM。
- 未知条码返回 200 提示音及 `X-Result: product_not_found`。
- 首次请求调用 Fake TTS 并写缓存，第二次请求不再调用 TTS。
- TTS 中途异常不发布残缺缓存。
- 客户端断开后资源能够释放。

### 16.3 端到端测试

- 用实际 ESP32 读取 chunked PCM 并连续写入 I²S。
- 分别测试缓存命中、首次合成、未知条码和 TTS 故障。
- 通过网络限速或丢包模拟家庭 Wi-Fi 抖动，调整 ESP32 环形缓冲区。
- 验证反向代理和 HTTPS 环境不会把流完整缓冲后才发送。

### 16.4 音频验证

测试不应只检查 HTTP 200。至少验证：

- 总字节数为偶数。
- 采样率和声道配置一致。
- PCM 不是全静音。
- 测试音频的预期时长在容差范围内：`duration = bytes / 32000`。
- 对固定 Fake TTS 夹具可计算哈希，防止意外改变。

## 17. 本地开发

使用 uv 安装 `pyproject.toml` 中的依赖。Windows 和 Linux 可以各自在终端设置 `UV_DEFAULT_INDEX`，使用当前环境可访问的包源。生成的 `uv.lock` 仅在本地使用。配置示例见 [README 的本地运行说明](../README.md#本地运行)。

```bash
# 安装依赖
uv sync

# 执行迁移
uv run alembic upgrade head

# 启动开发服务
uv run uvicorn app.main:app --reload

# 运行测试和检查
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app
```

首次联调先使用 Fake TTS 和预置商品，使 ESP32 开发不依赖云 TTS 账号。

## 18. 部署设计

### 18.1 MVP

- 一个应用容器。
- Docker 在 Linux 镜像内解析并安装 Python 依赖。需要使用部署环境的包源时，为 `docker build` 设置 `--build-arg UV_DEFAULT_INDEX=<源地址>`。
- 一个 Uvicorn worker。
- SQLite 数据库和音频缓存挂载到持久化卷。
- 反向代理或托管平台负责 TLS。
- `/speech` 路径关闭响应缓冲并配置足够长的读取超时。
- 数据库文件和商品导出定期备份；音频缓存无需备份，可重新生成。

### 18.2 扩展条件

满足以下任一条件时再迁移：

- 需要多个应用副本或多个 worker 写数据库：SQLite 迁移 PostgreSQL。
- 缓存需要跨实例共享：使用对象存储、共享卷或专用缓存服务。
- 同一语音出现大量并发首次请求：增加分布式单飞锁或异步合成队列。
- 设备数量显著增加：设备注册、独立 Key、配额和设备状态进入数据库。

## 19. 推荐开发顺序

### 阶段 1：可播放的纵向切片

1. 初始化 FastAPI、配置、日志和测试。
2. 实现 Fake TTS，固定返回合法 PCM 测试音频。
3. 实现 `/speech` 流式端点，不接数据库。
4. 与 ESP32、MAX98357A 联调，证明 chunked PCM 能连续播放。

退出条件：设备能够可靠播放服务端返回的固定音频。

### 阶段 2：商品业务

1. 建立商品模型、迁移和仓储。
2. 实现商品管理 API 和 JSON 查询 API。
3. 实现价格格式化与播报文本。
4. 将真实商品查询接入 `/speech`。

退出条件：录入五件家中商品后，可扫码播报正确名称和价格。

### 阶段 3：真实 TTS 与缓存

1. 选择并实现真实 TTS 适配器。
2. 实现音频格式统一和错误回退。
3. 实现流式写缓存、原子发布和单飞锁。
4. 测量首次和重复请求的首字节延迟。

退出条件：重复扫码不调用 TTS，首次扫码延迟达到验收目标。

### 阶段 4：上线加固

1. 增加设备和管理认证、限流。
2. 配置 HTTPS、持久化卷、备份和代理流设置。
3. 完成故障、断连和弱网测试。
4. 补充运维说明和 ESP32 接口约定。

退出条件：服务重启、短时 TTS 故障和常见网络波动下仍有可理解的设备反馈。

## 20. 开发前需要做的技术验证

优先做以下小型 spike，不要在结果明确前构建完整系统：

1. **ESP32 流播放**：确认所选 HTTP 客户端支持 HTTPS、chunked body，并能稳定喂给 I²S 环形缓冲区。
2. **TTS 真流式能力**：确认候选引擎是边合成边输出，还是仅在完整合成后一次性返回。
3. **音频格式**：确认候选 TTS 能直接输出 PCM S16LE 16 kHz，或确定可靠的服务端转码方式。
4. **部署代理**：验证云平台或 Nginx 不缓冲 StreamingResponse。
5. **扫码数据**：记录 Z4P-530 实际 UART 输出，包括结束符、重复扫码行为和前导零。

这五项验证结果会决定真实 TTS 适配器、ESP32 缓冲参数和部署配置，但不会推翻当前 API 边界。

## 21. Definition of Done

一个功能只有同时满足以下条件才算完成：

- 需求对应的 API 行为已经实现并写入 OpenAPI。
- 核心业务有单元测试，HTTP 行为有集成测试。
- 错误路径和资源释放经过测试。
- 未在日志、代码或镜像中泄露密钥。
- 数据库结构通过 Alembic 迁移管理。
- 静态检查、类型检查和测试全部通过。
- 对音频流功能，已经在真实 ESP32 和扬声器上验证，而不只是通过浏览器或 curl。
- 相关配置和运行命令已经更新到 README。
