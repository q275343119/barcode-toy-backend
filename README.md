# 儿童条码识别玩具后端

ESP32 通过条码查询本地商品，接收商品名称和人民币售价的 PCM 播报。需求与接口细节见 [docs](docs/)，协作约定见 [AGENTS.md](AGENTS.md)。

## 本地运行

安装 Python 3.11+、uv 和 FFmpeg，确认 `ffmpeg -version` 可运行。默认使用 sherpa-onnx 在 CPU 上离线合成。首次需要把 [MeloTTS 中英模型包](https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-melo-tts-zh_en.tar.bz2) 解压到 `data/tts/`，使模型文件位于 `data/tts/vits-melo-tts-zh_en/model.onnx`。模型目录不纳入 Git。

已有 `.env` 时，设置 `TTS_PROVIDER=sherpa`，将 `DEFAULT_VOICE` 设为 `0`，并保留现有设备密钥、管理密钥与数据库路径。已有模型放在其他位置时设置 `TTS_MODEL_DIR`。在 Windows 上，优先使用相对于项目根目录的 ASCII 模型路径，避免模型加载器无法打开含中文字符的绝对路径。

uv 根据 `pyproject.toml` 安装依赖，生成的 `uv.lock` 仅在当前环境使用。默认使用 PyPI。需要换源时，在执行安装和启动命令的终端设置 `UV_DEFAULT_INDEX`，将示例地址替换成当前机器可访问的 PyPI 兼容源。

- Windows PowerShell 使用 `$env:UV_DEFAULT_INDEX = "https://mirror.example.com/simple/"`。
- Linux shell 使用 `export UV_DEFAULT_INDEX=https://mirror.example.com/simple/`。

新环境从项目根目录执行以下命令，PowerShell 使用 `Copy-Item .env.example .env` 复制配置。

```sh
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --no-access-log
```

打开 [商品管理页](http://127.0.0.1:8000/admin)，输入 `ADMIN_API_KEY`（本地示例为 `local-admin-key`）。在「商品」页可搜索、查看、新增、编辑、下架和恢复上架。设备扫到未录入的条码后，可在「待录入条码」页刷新清单并直接补录或忽略。

也可以打开 [Swagger UI](http://127.0.0.1:8000/docs)，使用同一个管理密钥调用 `POST /api/v1/admin/products` 录入示例商品。

```json
{"barcode":"01234567","name":"可口可乐","price_minor":350}
```

切换到设备密钥 `local-device-key` 后可调用 `GET /api/v1/products/01234567` 查看“可口可乐，三元五角”。开始播放联调时可直接保存 PCM，Windows 使用 `curl.exe`。

```sh
curl -fsS -N -D - -H "Authorization: Bearer local-device-key" http://127.0.0.1:8000/api/v1/products/01234567/speech -o sample.pcm
ffmpeg -f s16le -ar 16000 -ac 1 -i sample.pcm sample.wav
```

sherpa-onnx 在启动时加载模型，合成整句后转成 16 kHz 单声道 S16LE PCM，再分块发送。缓存命中时直接读取已有 PCM，模型文件变化会产生新的缓存键。默认使用一个合成任务、两个 CPU 推理线程，可通过 `TTS_NUM_THREADS` 调整推理线程数。当前模型只有一个说话人，`DEFAULT_VOICE=0`。英文品牌发音取决于模型词典，可以用商品的 `custom_speech_text` 设置中文读法。需要测试音时显式设置 `TTS_PROVIDER=fake`。 [模型说明](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html#vits-melo-tts-zh-en-chinese-english-1-speaker)

## 接口约定

| 方法 | 路径 | 凭证 |
| --- | --- | --- |
| GET | `/api/v1/products/{barcode}` | 设备 |
| GET | `/api/v1/products/{barcode}/speech` | 设备 |
| POST | `/api/v1/tts` | 设备 |
| GET / POST | `/api/v1/admin/products` | 管理 |
| GET / PATCH | `/api/v1/admin/products/{barcode}` | 管理 |
| GET | `/api/v1/admin/pending-barcodes` | 管理 |
| PATCH | `/api/v1/admin/pending-barcodes/{barcode}` | 管理 |
| GET | `/healthz`、`/readyz` | 无 |

条码按 URL 段编码并保留前导零。管理端使用 `status=inactive` 停用商品，显式 `null` 可清除自定义文案和音色。设备据 `X-Result` 区分正常播报、未知商品、停用和服务故障。可播放提示返回 200。仓库内置三段通过 `POST /api/v1/tts` 使用默认音色和语速预先生成的离线提示，即使 TTS 不可用也可播放。PCM 无文件头，HTTP/1.1 客户端应支持 chunked 及边接收边写入 I²S。流在首块发送后中断时，设备可按超时或不完整响应重试一次。

`POST /api/v1/tts` 可直接播报文本。发送 `Content-Type: application/json` 和请求体 `{"text":"欢迎光临"}`，使用同一个设备 Bearer 密钥。文本去掉首尾空白后须有 1 至 100 个 Unicode 字符。响应为与商品播报一致的分块 PCM，成功时 `X-Result: speech_generated`。两个接口共享设备限流和故障提示。文本播报每次合成，跳过磁盘缓存并返回 `X-Cache: bypass`。商品播报继续使用音频缓存。

`/readyz` 检查已迁移的商品表、待录入条码表和缓存目录，并报告当前 TTS 适配器。服务日志按请求输出 JSON，包含首字节、TTS 耗时、缓存状态和流中断，可据此计算延迟分位数与命中率。

## 部署

Docker 构建在 Linux 镜像内安装依赖，默认使用 PyPI。部署网络需要换源时，在下面的 `docker build` 命令中加上 `--build-arg UV_DEFAULT_INDEX=https://mirror.example.com/simple/`，并替换为构建环境可访问的源地址。

```sh
docker build -t barcode-toy-backend .
docker run --rm --env-file production.env -v barcode-data:/app/data barcode-toy-backend alembic upgrade head
docker run --rm --env-file production.env -v barcode-data:/app/data --mount "type=bind,source=/absolute/path/vits-melo-tts-zh_en,target=/models/melo,readonly" -e TTS_MODEL_DIR=/models/melo -p 127.0.0.1:8000:8000 barcode-toy-backend
```

生产配置设置 `APP_ENV=production`，以不同随机密钥替换示例值。每台设备在 `DEVICE_API_KEYS` 的 JSON 对象中拥有独立条目。`production.env` 应通过受控的环境文件或 Secret 提供。绑定宿主目录时，给容器用户 UID 10001 授予数据目录写权限。

保持单实例、单 worker。在反向代理终止 TLS 并限制外部访问应用端口。代理需保留原始 URI 中的编码字符，关闭播报响应缓冲并设置足够的读取超时。Nginx 示例配置为 `proxy_pass http://127.0.0.1:8000`、`proxy_http_version 1.1`、`proxy_buffering off` 和 `proxy_read_timeout 30s`，放在对应的 `location` 内。备份 SQLite 时使用 SQLite 在线备份机制，或停机后备份数据卷。

## 验证

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app
```

集成测试使用临时 SQLite 和 Fake TTS。上线前还要在目标机器验证模型加载、首包及并发延迟，并用实际 ESP32、扫码模组和 I²S 扬声器验证 TLS、chunked、代理和弱网表现。
