# 贡献指南

先根据改动定位云端识别客户端、浏览器测试页或协议文档。 [二次开发索引](docs/DEVELOPMENT.md)

提交 PR 时，请说明修改目的、复现步骤和验证结果。变更本地 HTTP 或 WebSocket 消息时，同步更新二次开发索引中的对应接口说明。GitHub Actions 会在 Windows 和 Linux 上运行离线单测和 JavaScript 语法检查。

```powershell
python -B -m unittest discover -s tests -p "test_*.py" -v
node --check web/app.js
node --check web/audio-capture.js
```

向 Issues 提交日志前，请移除 `.env` 中的值、设备 UID、带签名的 URL 和私人音频。真实讯飞请求由贡献者在本机使用自己的授权配置进行验证。
