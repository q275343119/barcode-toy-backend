# 儿童条码识别玩具后端

ESP32 通过条码查询本地商品，接收商品名称和人民币售价的 PCM 播报。需求与接口细节见 [docs](docs/)，协作约定见 [AGENTS.md](AGENTS.md)。

## 本地运行

安装 Python 3.11+ 和 uv，从项目根目录执行。PowerShell 使用 `Copy-Item .env.example .env` 复制配置。

```sh
cp .env.example .env
uv sync --locked
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --no-access-log
```

打开 [Swagger UI](http://127.0.0.1:8000/docs)，使用 `local-admin-key` 授权后，通过 `POST /api/v1/admin/products` 录入示例商品。

```json
{"barcode":"01234567","name":"可口可乐","price_minor":350}
```

切换到设备密钥 `local-device-key` 后可调用 `GET /api/v1/products/01234567` 查看“可口可乐，三元五角”。开始播放联调时可直接保存 PCM，Windows 使用 `curl.exe`。

```sh
curl -fsS -N -D - -H "Authorization: Bearer local-device-key" http://127.0.0.1:8000/api/v1/products/01234567/speech -o sample.pcm
ffplay -f s16le -ar 16000 -ac 1 sample.pcm
```

默认 Fake TTS 输出合成测试音。配置 `TTS_PROVIDER=azure`、`AZURE_SPEECH_REGION` 和 `AZURE_SPEECH_KEY` 即可启用中文合成，默认音色为 `zh-CN-XiaoxiaoNeural`。适配器请求 Azure Speech 的原始 16 kHz 单声道 PCM，并逐块读取 HTTP 响应。商品最终播报文本会发送给 Azure。可通过 `DEFAULT_VOICE`、`DEFAULT_SPEECH_RATE` 和商品的 `voice` 调整声音。 [Azure Speech REST API](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech)

## 接口约定

| 方法 | 路径 | 凭证 |
| --- | --- | --- |
| GET | `/api/v1/products/{barcode}` | 设备 |
| GET | `/api/v1/products/{barcode}/speech` | 设备 |
| POST | `/api/v1/admin/products` | 管理 |
| GET / PATCH | `/api/v1/admin/products/{barcode}` | 管理 |
| GET | `/healthz`、`/readyz` | 无 |

条码按 URL 段编码并保留前导零。管理端使用 `status=inactive` 停用商品，显式 `null` 可清除自定义文案和音色。设备据 `X-Result` 区分正常播报、未知商品、停用和服务故障。可播放提示返回 200。仓库内置三段 Windows 中文语音生成的离线提示，即使 TTS 不可用也可播放。PCM 无文件头，HTTP/1.1 客户端应支持 chunked 及边接收边写入 I²S。流在首块发送后中断时，设备可按超时或不完整响应重试一次。

`/readyz` 检查已迁移的商品表和缓存目录，并报告当前 TTS 适配器。服务日志按请求输出 JSON，包含首字节、TTS 耗时、缓存状态和流中断，可据此计算延迟分位数与命中率。

## 部署

```sh
docker build -t barcode-toy-backend .
docker run --rm --env-file production.env -v barcode-data:/app/data barcode-toy-backend alembic upgrade head
docker run --rm --env-file production.env -v barcode-data:/app/data -p 127.0.0.1:8000:8000 barcode-toy-backend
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

集成测试使用临时 SQLite 和 Fake TTS。上线前还要在所选 Azure 区域验证首包及长句时延，并用实际 ESP32、扫码模组和 I²S 扬声器验证 TLS、chunked、代理和弱网表现。
