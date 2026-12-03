# F6 本地 EdgeEsr 研究摘要

研究对象为讯飞输入法 Windows 版 3.0.1750。归档中的研究记录把本地识别链路关联到 `iFlySpeechLogic.dll`、32 位 `EdgeEsr.dll` 和 `EdgeMlp.dll`。本地引擎还依赖安装目录中的模型资源。

| 阶段 | 记录的接口 |
| --- | --- |
| 引擎生命周期 | 初始化 `wEsrInitialize`、释放 `wEsrUninitialize` |
| 实例和资源 | `CreateInst`、资源管理接口、参数设置 |
| 识别会话 | `Start`、`Write`、`GetResult`、`Stop` |

已有记录覆盖接口定位、实例创建和识别调用探测。`Start` 需要正确加载资源集，归档尚未验证本地音频到文本的完整流程。仓库的网页测试台走云端 IAT，Windows 输入法安装文件、专有 DLL 和模型由原软件提供。 [云端协议笔记](PROTOCOL.md)
