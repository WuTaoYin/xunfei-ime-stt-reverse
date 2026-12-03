# 免费 STT（讯飞输入法逆向）

讯飞输入法（iFlytek Input Method / Xunfei IME）语音转文字的逆向实现。项目提供 Python 实时流式语音识别（STT / ASR）客户端，通过 WebSocket 发送 Opus 音频，支持普通话及多种方言，并附带网页延迟测试台和 Windows F6 本地引擎研究笔记。

当你的授权凭据适用讯飞免费额度时，可在额度内免费调用。当前输入法端点的额度适用性和计费尚未实测。

**English overview.** A reverse-engineered Python client for iFlytek Input Method speech-to-text. It streams Opus audio over WebSocket for real-time automatic speech recognition and includes a browser-based microphone latency benchmark. The repository also documents the Windows F6 EdgeEsr engine.

## 逆向实现

- **云端 IAT**。`xunfei_asr.py` 实现设备 UID 注册与复用、语言参数和整段识别。`xunfei_stream.py` 实现 Opus 分帧、WebSocket 流式收发和识别结果解析。使用获授权的本地配置即可联调，无需安装讯飞输入法。 [云端协议笔记](docs/PROTOCOL.md)
- **F6 本地 EdgeEsr**。研究笔记记录了 32 位引擎的实例、资源、PCM 输入和结果读取接口。资源加载和端到端识别尚未验证。 [本地引擎研究摘要](docs/EDGEESR.md)

从 GitHub 下载后，可以按源码入口、音频流和测试命令继续开发。提交改动前可查看贡献指南。 [二次开发索引](docs/DEVELOPMENT.md) · [贡献指南](CONTRIBUTING.md)

## 网页联调

- 麦克风实时流式测试与音频文件整段对比
- 支持备份前端列出的 43 种语言与方言参数
- 展示实时部分结果、首字返回、停止后的最终返回延迟和设备注册耗时
- 最近 20 次运行的中位数、平均值、最快值与 CSV 导出
- 仅在本机保存设备 UID，不保存录音或识别文本

录音时，AudioWorklet 持续重采样，每 20 ms 将一帧 16 kHz PCM 送到本机后端。后端逐帧编码 Opus 并收取讯飞响应。页面即时显示上游返回的中间文本，停止后等待最终结果。音频文件入口保留整段识别，便于比较两种输入方式。

## 环境

- Python 3.10 或更新版本
- 可由 opuslib 加载的 libopus 动态库
- 通过 `.env` 或环境变量提供、且获授权用于讯飞输入法端点的 API 配置
- 支持 getUserMedia 与 AudioWorklet 的现代浏览器

## 启动

在项目目录创建虚拟环境并安装 Python 依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Windows 上还需要准备与 Python 位数一致的 `opus.dll`，放在项目的 `.state/vendor/` 目录，或将 DLL 所在目录加入 `PATH`。可以在本机检测编码器是否可用。

```powershell
.\.venv\Scripts\python.exe -c "import server; from xunfei_stream import OpusPCMStream; assert len(OpusPCMStream().feed(bytes(640))) == 1; print('Opus OK')"
```

以 `.env.example` 为模板创建 `.env`，填写 `XUNFEI_API_KEY`、`XUNFEI_API_SECRET` 和 `XUNFEI_APP_ID`。普通讯飞开放平台语音听写使用公开 WebAPI，当前客户端连接输入法端点。开放平台控制台签发的凭据能否用于该端点，尚未验证。

首次发起识别时，客户端会注册本机 UID 并保存到 `.state/uid.txt` 供后续请求复用。原版输入法首次安装时如何取得应用凭据仍待验证。 [凭据来源](docs/PROTOCOL.md#凭据来源)

```powershell
.\.venv\Scripts\python.exe server.py
```

打开测试页面，点击开始并允许浏览器访问麦克风。配置缺失时页面可以打开，识别入口会提示缺少配置。首次识别会用所配置的凭据注册本机 UID。 [本地测试页](http://127.0.0.1:8789)

## 延迟字段

- 停止到出字由浏览器计时，从停止录音到收到最终识别响应
- 首字返回从本机后端收到首个 PCM 音频帧开始，计至第一个包含文本的识别响应
- 停止后返回从后端开始处理停止请求到收到最终结果，包含末尾音频和结束帧的发送
- 首次注册与讯飞 WebSocket 建连分别计时

冷启动和复用 UID 的结果应分开比较。网络、音频长度、语言、服务负载和设备状态都会影响单次结果。

本机用合成普通话音频完成了实时分帧验证。该次讯飞连接返回 1 条 final、没有 partial，结束帧到最终结果约 169 ms。讯飞服务可能只在结束后返回文本，页面仍按实时方式发送音频并在服务提供 partial 时显示中间文本。

## 常见问题

**讯飞输入法语音识别怎么接入 Python？** 实时识别从 `XunfeiStreamingSession` 入手，音频文件识别从 `XunfeiCloudASR` 入手。二次开发索引列出了 PCM 格式、流式消息和离线验证命令。 [二次开发索引](docs/DEVELOPMENT.md)

**运行讯飞输入法 STT 需要安装输入法吗？** 云端客户端和网页测试台只需要 Python、Opus 和获授权的 API 配置。复现 Windows F6 本地引擎研究需要匹配版本的 DLL 和模型。 [本地引擎研究摘要](docs/EDGEESR.md)

## 安全与发布

- .env、.state/uid.txt、音频和日志已加入忽略列表，不要提交凭据或用户录音。
- 项目调用的是未公开的讯飞输入法云端接口。接口、鉴权或服务可用性可能变化，请遵守适用的服务条款和授权范围。
- 识别音频会实时发送给讯飞服务。页面不会在本地保存录音。
- LICENSE 对本项目新增源码采用 MIT 许可，不涵盖讯飞服务或其任何专有组件。
