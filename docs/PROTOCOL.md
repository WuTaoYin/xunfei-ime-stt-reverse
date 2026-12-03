# 讯飞语音输入识别协议笔记

以下内容整理自本地备份中已经验证过的讯飞输入法语音转文字客户端流程，并由 xunfei_asr.py 实现。接口属于未公开服务，字段或可用性可能发生变化。

## 设备注册

- 请求 POST https://ups.xfyun.cn/v2/users/unique_user
- 请求体包含 app_id、outmode=auth 和 18 位数字 unique_id
- Digest 是紧凑 JSON 请求体的 SHA-256，再进行 Base64 编码
- Authorization 的签名消息由 host、GMT date 和 HTTP request line 组成
- HMAC-SHA256 使用 api_secret，摘要进行 Base64 编码后放入原始 hmac api_key Authorization 字段
- 本地复用注册时生成的设备标识，避免每次测试重复注册

## 识别连接

- 普通话、方言和部分语种使用 wss://100ime-iat-api.xfyun.cn/v2/iat
- 外语 language 参数使用 wss://iat-niche-api.xfyun.cn/v2/iat
- WebSocket URL 查询参数包含 GMT date、host 和 authorization
- authorization 查询参数是 hmac username 文本的 Base64 编码
- 签名使用 HMAC-SHA256，签名消息同样包含 host、GMT date 和 GET /v2/iat HTTP/1.1

## 音频帧

- 输入为单声道、16 kHz、有符号 16 位 PCM little-endian
- 每帧包含 320 个样本，对应 20 ms
- 每个 Opus 帧前加一个无符号 16 位 big-endian 编码长度
- 讯飞音频字段使用 encoding=opus-wb 和 format=audio/L16;rate=16000
- 首帧带有 business、common 和 data，后续帧只发送 data
- 音频帧的 status=1，结束空帧的 status=2
- 实时客户端在采集过程中逐帧发送 status=1，停止时发送空 status=2
- 备份中的旧客户端先发送完整句子的全部帧，再读取结果；它是整段 WebSocket 调用，不是实时流式采集

## 响应解析

- 识别文本位于 data.result.ws[].cw[].w
- 按响应到达顺序拼接各候选片段的 w 字段得到识别文本
- 讯飞响应的 data.status=2 表示识别结束
- data.status 非 2 且包含文本时作为 partial 推给浏览器
- 非零 code 被视为错误

源码在首次运行时向设备注册服务创建新的本地标识。该请求要求凭据对应的账号和服务授权可用。

## 设备标识

- 首次运行时生成 13 位毫秒时间戳加 5 位随机数形式的 unique_id
- 当前 Python 客户端注册成功后将自己生成的 UID 存入本机状态目录，后续识别复用
- 识别响应返回非零 code 时清除本机 UID，下次请求重新注册
- 识别会话中的 device_id、device.imei 和 device.imsi 每次会话重新生成，与持久 UID 分开

## 凭据来源

`20_其他小项目合集` 归档中的 `2026-08-03-23-34-02/xunfei-reverse-report.md` 第 54 至 56 行记录了 `getAuthInfo` 这条新设备鉴权线索。报告将获取鉴权材料列为待验证步骤。`04_VRChat讯飞识别` 中后续的 Hook 脚本仍关注该调用，现有归档缺少对应的成功响应，无法确认各字段是在本机生成、由服务端下发，还是从缓存读取。

`03_VR字幕翻译器` 与 `04_VRChat讯飞识别` 中的 Python 云版使用同一组预置鉴权配置。当前测试器把这些配置项外置，自动注册流程只持久化 UID。同机复用测试验证了 UID 缓存行为，官方输入法在全新安装时如何取得凭据仍待验证。
