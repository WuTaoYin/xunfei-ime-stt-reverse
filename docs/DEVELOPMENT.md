# 讯飞输入法 STT 逆向二次开发索引

## 1. 逆向源码入口

开发云端识别时，从 `XunfeiCloudASR` 和 `XunfeiStreamingSession` 入手。设备 UID 注册和语言参数由两种识别方式共用，流式会话负责 Opus 分帧、WebSocket 收发和增量结果处理。接口字段和凭据来源见 [协议笔记](PROTOCOL.md)。

| 要改什么 | 源码入口 | 一起核对 |
| --- | --- | --- |
| 设备 UID、语言参数和整段识别 | [xunfei_asr.py](../xunfei_asr.py) 的 `LANGUAGES`、`XunfeiCloudASR` | 首次注册、UID 复用和整段识别 |
| Opus 分帧和云端流式识别 | [xunfei_stream.py](../xunfei_stream.py) 的 `OpusPCMStream`、`XunfeiStreamingSession` | 尾帧、正常收尾、中间结果和最终结果 |
| F6 本地识别接口 | [EdgeEsr 本地引擎研究摘要](EDGEESR.md) | 接口映射、依赖文件和未验证事项 |

## 2. 下载并启动联调

在 GitHub 仓库页面点击 `Code` → `Download ZIP`，解压后进入包含 `server.py` 的目录。已有 Git 环境也可以克隆或 Fork 仓库。以下命令使用 Windows PowerShell 和 Python 3.10 或更新版本。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

网页测试器使用云端识别，支持 Edge、Chrome 等具备 `getUserMedia` 和 `AudioWorklet` 的浏览器，无需安装讯飞输入法。Windows 上还需准备与 Python 位数一致的 `opus.dll`，放在项目的 `.state/vendor/`，或将 DLL 所在目录加入 `PATH`。`opuslib` 是 Python 绑定，下面这条命令可以验证原生库是否能实际编码。

```powershell
.\.venv\Scripts\python.exe -B -c "import server; from xunfei_stream import OpusPCMStream; assert len(OpusPCMStream().feed(bytes(640))) == 1; print('Opus OK')"
```

只做前端和单元测试时可以跳过讯飞配置。联调真实识别时，以 `.env.example` 为模板创建 `.env`，填写你获授权在输入法端点使用的 `XUNFEI_API_KEY`、`XUNFEI_API_SECRET` 和 `XUNFEI_APP_ID`。也可在启动进程前设置同名环境变量，优先级高于 `.env`。普通开放平台控制台新建应用的凭据能否用于该输入法端点，尚未实测。

```powershell
.\.venv\Scripts\python.exe server.py
```

访问本地测试页，识别已就绪时点击开始并授权麦克风。页面和 HTTP API 默认使用 `8789`，本地流式 WebSocket 默认使用 `8790`。换端口时可在启动前设置 `STT_HTTP_PORT`，当前浏览器和联调脚本按 HTTP 端口加 1 使用 WebSocket。 [本地测试页](http://127.0.0.1:8789)

首次真实识别会用运行者配置的应用注册设备 UID，之后复用 `.state/uid.txt`。应用凭据由运行者配置。源码提供 `.env.example`，Git 会忽略运行者的 `.env`、`.state/`、录音和日志。提交或打包前检查文件清单，避免附带这些本地文件。

## 3. 网页联调接口

| 要改什么 | 源码入口 | 一起核对 |
| --- | --- | --- |
| 页面结构、交互和样式 | [web/index.html](../web/index.html)、[web/app.js](../web/app.js)、[web/styles.css](../web/styles.css) | 开始、停止、断线和错误提示 |
| 麦克风采集和音量条 | [web/audio-capture.js](../web/audio-capture.js) 的 `PCM16CaptureProcessor` | 16 kHz、单声道、16 位 PCM 与 20 ms 分帧 |
| 本机 HTTP 和 WebSocket | [server.py](../server.py) 的 `RequestHandler`、`handle_stream_connection()` | `/api/status`、`/api/recognize` 和 `/live` |
| 延迟统计和 CSV | [web/app.js](../web/app.js) 的 `handleStreamMessage()`、`renderHistory()`、`exportCSV()` | 两种来源的计时基准、空值与 `source` 列 |

麦克风沿着 `AudioWorklet → /live → OpusPCMStream → XunfeiStreamingSession` 逐帧发送音频。后端收到识别结果后经同一个本地 WebSocket 推给浏览器。页面的文件入口先解码音频，通过 `POST /api/recognize` 一次上传 PCM，适合用同一段素材做整段识别对比。

| 接口 | 客户端发送 | 服务端返回 |
| --- | --- | --- |
| `GET /api/status` | 无请求体 | 配置是否齐全、缺失依赖、流式服务状态和语言列表。状态页检查的是配置和 Python 包，真实编码与上游鉴权需分别验证 |
| `WS /live` | JSON `{"type":"start","language":"mandarin"}`，收到 `ready` 后发 PCM 二进制，最后发 `{"type":"stop"}` 或 `{"type":"cancel"}` | `ready`（语言和注册、建连耗时）、`partial`（中间文本）、`final`（最终文本与耗时）或 `error` |
| `POST /api/recognize` | 16 kHz 单声道 PCM，`Content-Type: application/octet-stream`、`X-Sample-Rate: 16000`，可用 `X-Recognition-Language` 指定语言 ID | 整段识别文本、语言、音频时长和耗时 |

上游提供中间文本时才会收到 `partial`。

## 4. 延迟字段

| 字段 | 计时范围 |
| --- | --- |
| 实时 `first_result_ms` | 后端收到首个 PCM 到收到首条带文本的讯飞响应。首条可能是最终结果 |
| 实时 `stop_to_final_ms` | 后端开始处理停止请求到收到最终结果，包含末尾音频和结束帧的发送 |
| 实时 CSV `total_ms` | 用户点击停止到浏览器收到最终结果 |
| `registration_ms`、`connect_ms` | UID 注册和上游 WebSocket 建连的独立耗时。后端用 `uid_reused` 标记当前 UID 是否复用 |

CSV 中实时记录的 `provider_ms` 和 `request_ms` 当前都取 `stop_to_final_ms`。整段音频记录的 `provider_ms` 对应上游请求耗时，`request_ms` 对应本地服务处理耗时。比较数据时先按 `source` 区分实时麦克风和音频文件。

## 5. 修改后的验证

离线单测使用模拟上游检查帧发送、尾帧处理和最终结果。安装 Python 依赖后可以直接执行，测试过程无需讯飞凭据。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py" -v
```

改网页后，启动本地服务并打开页面，检查配置缺失提示、语言列表和按钮状态。用已授权的配置联调时，再检查实时录音、点击停止后的结果、音频文件对比和 CSV。首次设备注册与后续复用分别记录。

可以用固定 WAV 重复测量流式延迟。联调脚本会通过本机服务把音频发往讯飞。输入须是 16 kHz、单声道、16 位 PCM WAV。

```powershell
.\.venv\Scripts\python.exe tests\stream_smoke.py "sample.wav" --url ws://127.0.0.1:8790/live --language mandarin
```
