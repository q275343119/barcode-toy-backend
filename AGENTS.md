# 开发协作指南

## 需求来源

- [MVP 需求](docs/BARCODE_BACKEND_REQUIREMENTS.md) 定义产品范围和验收场景。
- [后端开发文档](docs/BARCODE_BACKEND_DEVELOPMENT.md) 定义 API、数据库、音频和部署约定。
- [README](README.md) 提供当前运行、联调和部署步骤。修改接口或配置时同步更新使用说明。

## 代码入口

- `app/main.py` 装配服务、处理错误和提供健康检查。`app/api/v1/` 负责 HTTP 接口。
- `app/application/` 编排商品和播报用例，`app/domain/` 存放不依赖 Web 框架和 ORM 的纯业务逻辑。
- `app/infrastructure/database/` 管理 SQLite 和仓储。修改结构时新增 Alembic 迁移，并验证迁移能在已有数据上执行。
- `app/infrastructure/tts/` 实现 TTS 适配器。测试使用 Fake 或注入的模型替身。真实合成验证使用 README 中的离线模型。
- `app/infrastructure/cache/` 管理 PCM 缓存。部署假设为一个 Uvicorn worker。

## 开发约定

- 条码始终是字符串，保留前导零。路径中的自定义条码按 URL 段编码。
- 价格使用整数分。`PATCH` 只修改提交的字段，`voice` 和 `custom_speech_text` 可显式清空，商品下架使用 `status=inactive`。
- PCM 固定为 16 kHz、16 bit、单声道、S16LE。每块必须偶数字节。用例先取得首块再提交响应头，已提交后的异常应终止流。当前 sherpa-onnx 模型整句合成后再分块发送。
- 缓存按最终文本和合成参数寻址。完整流经原子替换发布，取消和异常必须清理临时文件。适配器有影响音频的变更时更新版本标识。
- 设备和管理凭证分开。环境变量注入生产密钥，日志只能记录派生设备标识。使用单 worker 或先调整锁和数据存储设计。
- 真实设备测试应记录固件版本、UART 输入、HTTP 传输和 I²S 播放结果。用真机确认代理和家庭 Wi-Fi 下的端到端行为。

## 提交前验证

各环境使用可访问的包源。需要指定源时，在运行以下命令前设置 `UV_DEFAULT_INDEX`。`uv sync` 生成的 `uv.lock` 仅在本地使用。

```sh
uv sync
uv run alembic upgrade head
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy app
```

覆盖相关的失败、并发和断开路径。使用临时库和缓存目录做自动化测试。不要提交 `.env`、运行数据或设备凭证。
