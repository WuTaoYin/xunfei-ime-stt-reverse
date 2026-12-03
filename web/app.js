const historyLimit = 20;
const maximumRecordingSeconds = 180;
const ui = {
  providerStatus: document.getElementById("provider-status"),
  recordButton: document.getElementById("record-button"),
  recordButtonLabel: document.getElementById("record-button-label"),
  recordCaption: document.getElementById("record-caption"),
  recordTimer: document.getElementById("record-timer"),
  recordSource: document.getElementById("record-source"),
  levelBar: document.getElementById("level-bar"),
  audioFile: document.getElementById("audio-file"),
  fileName: document.getElementById("file-name"),
  language: document.getElementById("language-select"),
  alert: document.getElementById("alert-box"),
  runState: document.getElementById("run-state"),
  total: document.getElementById("metric-total"),
  first: document.getElementById("metric-first"),
  provider: document.getElementById("metric-provider"),
  audio: document.getElementById("metric-audio"),
  transcript: document.getElementById("transcript"),
  transcriptLanguage: document.getElementById("transcript-language"),
  historyBody: document.getElementById("history-body"),
  historySummary: document.getElementById("history-summary"),
  median: document.getElementById("metric-median"),
  average: document.getElementById("metric-average"),
  fastest: document.getElementById("metric-fastest"),
  exportButton: document.getElementById("export-button"),
  clearButton: document.getElementById("clear-button"),
};

const state = {
  ready: false,
  recording: false,
  uploading: false,
  startedAt: 0,
  animationFrame: 0,
  audioContext: null,
  mediaStream: null,
  captureNode: null,
  silentGain: null,
  streamSocket: null,
  streamReady: false,
  streamTimings: {},
  streamWaiters: {},
  stopClickedAt: 0,
  chunks: [],
  runs: [],
};

document.getElementById("server-label").textContent =
  "本地服务 " + window.location.host;

ui.recordButton.addEventListener("click", () => {
  if (state.recording) {
    stopRecording();
  } else {
    startRecording();
  }
});

ui.audioFile.addEventListener("change", () => {
  const file = ui.audioFile.files && ui.audioFile.files[0];
  if (file) {
    ui.fileName.textContent = file.name;
    recognizeFile(file);
  }
});

ui.exportButton.addEventListener("click", exportCSV);
ui.clearButton.addEventListener("click", clearHistory);

function showAlert(message, tone) {
  ui.alert.hidden = !message;
  ui.alert.textContent = message || "";
  ui.alert.dataset.tone = tone || "info";
}

function setReadyStatus(ready, message) {
  state.ready = ready;
  ui.providerStatus.textContent = message;
  ui.providerStatus.dataset.ready = ready ? "true" : "false";
  ui.recordButton.disabled = !ready || state.uploading;
  ui.audioFile.disabled = !ready || state.uploading;
  ui.recordCaption.textContent = ready ? "点击开始录音" : "等待服务配置";
}

async function loadStatus() {
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    const status = await response.json();
    populateLanguages(status.languages || []);
    const missing = [];
    if (status.missing_credentials.length) {
      missing.push("服务端缺少讯飞 API 配置");
    }
    if (status.missing_dependencies.length) {
      missing.push("未安装 " + status.missing_dependencies.join("、"));
    }
    if (!status.stream_ready) {
      missing.push("本机流式 WebSocket 服务未启动");
    }
    if (!navigator.mediaDevices || !window.AudioContext) {
      missing.push("浏览器不支持录音");
    }
    if (!window.AudioWorkletNode) {
      missing.push("浏览器不支持音频采集组件");
    }
    if (missing.length) {
      setReadyStatus(false, missing.join(" · "));
      showAlert(
        "配置 .env 并安装依赖后重启服务。尚未配置的项目：" + missing.join("、"),
        "warning"
      );
      return;
    }
    setReadyStatus(true, "服务已就绪");
    showAlert("", "info");
  } catch (error) {
    setReadyStatus(false, "本地服务未连接");
    showAlert("无法连接本地识别服务，请重启 python server.py。", "error");
  }
}

function populateLanguages(languages) {
  const selected = ui.language.value;
  ui.language.replaceChildren();
  for (const language of languages) {
    const option = document.createElement("option");
    option.value = language.id;
    option.textContent = language.label;
    ui.language.append(option);
  }
  if (languages.some((language) => language.id === selected)) {
    ui.language.value = selected;
  }
}

function formatTime(milliseconds) {
  if (!Number.isFinite(milliseconds)) {
    return "--";
  }
  return Math.round(milliseconds) + " ms";
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds)) {
    return "--";
  }
  return seconds.toFixed(2) + " s";
}

function formatClock(seconds) {
  const wholeSeconds = Math.floor(seconds);
  const minutes = Math.floor(wholeSeconds / 60);
  const remainder = wholeSeconds % 60;
  return String(minutes).padStart(2, "0") + ":" +
    String(remainder).padStart(2, "0");
}

function updateRecordingClock() {
  if (!state.recording) {
    return;
  }
  const elapsed = (performance.now() - state.startedAt) / 1000;
  ui.recordTimer.textContent = formatClock(elapsed);
  if (elapsed >= maximumRecordingSeconds) {
    stopRecording();
    return;
  }
  state.animationFrame = requestAnimationFrame(updateRecordingClock);
}

async function startRecording() {
  if (!state.ready || state.recording || state.uploading) {
    return;
  }
  showAlert("", "info");
  ui.recordButton.disabled = true;
  try {
    state.mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    state.audioContext = new AudioContext();
    await state.audioContext.audioWorklet.addModule("/audio-capture.js");
    await state.audioContext.resume();
    state.captureNode = new AudioWorkletNode(
      state.audioContext,
      "pcm16-capture",
      { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1] }
    );
    state.silentGain = state.audioContext.createGain();
    state.silentGain.gain.value = 0;
    state.captureNode.port.onmessage = handleCaptureMessage;
    ui.recordCaption.textContent = "正在连接讯飞流";
    await openStreamingSession();
    state.audioContext.createMediaStreamSource(state.mediaStream)
      .connect(state.captureNode);
    state.captureNode.connect(state.silentGain);
    state.silentGain.connect(state.audioContext.destination);
    state.chunks = [];
    state.streamReady = true;
    state.recording = true;
    state.startedAt = performance.now();
    ui.recordButton.classList.add("recording");
    ui.recordButtonLabel.textContent = "停止";
    ui.recordCaption.textContent = "正在实时识别";
    ui.recordTimer.textContent = "00:00";
    ui.recordSource.textContent = "麦克风";
    ui.levelBar.style.width = "0%";
    state.animationFrame = requestAnimationFrame(updateRecordingClock);
  } catch (error) {
    stopTracks();
    closeStreamingSession();
    showAlert(
      error.name === "NotAllowedError"
        ? "麦克风权限未开启。"
        : "无法启动麦克风采集，请检查浏览器权限与音频设备。",
      "error"
    );
    await closeAudioContext();
  } finally {
    ui.recordButton.disabled = !state.ready;
  }
}

function handleCaptureMessage(event) {
  const message = event.data || {};
  if (message.type === "frame") {
    const level = Math.min(100, Math.round(message.rms * 420));
    ui.levelBar.style.width = level + "%";
    if (
      state.streamReady &&
      state.streamSocket &&
      state.streamSocket.readyState === WebSocket.OPEN
    ) {
      state.streamSocket.send(message.pcm.buffer);
    }
  }
  if (message.type === "flushed" && state.flushResolve) {
    state.flushResolve();
    state.flushResolve = null;
  }
}

async function stopRecording() {
  if (!state.recording) {
    return;
  }
  const stopClickedAt = performance.now();
  state.stopClickedAt = stopClickedAt;
  state.recording = false;
  cancelAnimationFrame(state.animationFrame);
  ui.recordButton.disabled = true;
  ui.recordButton.classList.remove("recording");
  ui.recordButtonLabel.textContent = "开始";
  ui.recordCaption.textContent = "正在等待最终结果";
  stopTracks();
  try {
    if (state.captureNode) {
      const flushed = new Promise((resolve) => {
        state.flushResolve = resolve;
        state.captureNode.port.postMessage({ type: "flush" });
        setTimeout(resolve, 250);
      });
      await flushed;
    }
    await closeAudioContext();
    if (!state.streamSocket || state.streamSocket.readyState !== WebSocket.OPEN) {
      throw new Error("讯飞识别流已断开。");
    }
    const finalResult = new Promise((resolve, reject) => {
      state.streamWaiters.final = { resolve, reject };
    });
    state.streamSocket.send(JSON.stringify({ type: "stop" }));
    await finalResult;
  } catch (error) {
    showAlert(error.message || "录音处理失败。", "error");
    ui.recordCaption.textContent = "点击开始录音";
  } finally {
    closeStreamingSession();
    ui.recordButton.disabled = !state.ready;
    ui.levelBar.style.width = "0%";
  }
}

function openStreamingSession() {
  return new Promise((resolve, reject) => {
    const streamPort = Number(window.location.port) + 1;
    const socket = new WebSocket(
      "ws://" + window.location.hostname + ":" + streamPort + "/live"
    );
    state.streamSocket = socket;
    state.streamWaiters.ready = { resolve, reject };
    socket.binaryType = "arraybuffer";
    socket.addEventListener("open", () => {
      socket.send(JSON.stringify({
        type: "start",
        language: ui.language.value,
      }));
    });
    socket.addEventListener("message", handleStreamMessage);
    socket.addEventListener("error", () => {
      reject(new Error("无法连接本机流式服务。"));
    });
    socket.addEventListener("close", () => {
      if (state.streamWaiters.ready) {
        state.streamWaiters.ready.reject(
          new Error("流式识别服务提前断开。")
        );
        state.streamWaiters.ready = null;
      }
      if (state.recording) {
        failStreamingSession("流式识别连接已断开。");
      }
    });
  });
}

function handleStreamMessage(event) {
  let message;
  try {
    message = JSON.parse(event.data);
  } catch (error) {
    failStreamingSession("流式识别返回了无法解析的消息。");
    return;
  }

  if (message.type === "ready") {
    state.streamTimings = message.timings || {};
    state.streamWaiters.ready.resolve(message);
    state.streamWaiters.ready = null;
    return;
  }

  if (message.type === "partial") {
    ui.transcript.textContent = message.transcript || message.text || "";
    ui.transcriptLanguage.textContent = ui.language.selectedOptions[0].textContent;
    if (message.first_result_ms !== undefined) {
      ui.first.textContent = formatTime(message.first_result_ms);
    }
    ui.runState.textContent = "实时识别中";
    ui.runState.dataset.state = "busy";
    return;
  }

  if (message.type === "final") {
    const timings = message.timings || {};
    const run = {
      time: new Date(),
      language: ui.language.selectedOptions[0].textContent,
      audioSeconds: timings.audio_seconds || 0,
      totalMs: performance.now() - state.stopClickedAt,
      firstMs: timings.first_result_ms,
      providerMs: timings.stop_to_final_ms,
      requestMs: timings.stop_to_final_ms,
      encodeMs: null,
      connectMs: state.streamTimings.connect_ms,
      sendMs: null,
      registrationMs: state.streamTimings.registration_ms,
      source: "实时麦克风",
      text: message.text || "",
    };
    renderRun(run);
    addRun(run);
    ui.recordCaption.textContent = "点击开始录音";
    ui.runState.textContent = "已完成";
    ui.runState.dataset.state = "complete";
    showAlert("", "info");
    if (state.streamWaiters.final) {
      state.streamWaiters.final.resolve(run);
      state.streamWaiters.final = null;
    }
    return;
  }

  if (message.type === "error") {
    failStreamingSession(message.error || "讯飞识别失败。");
  }
}

function failStreamingSession(message) {
  if (state.streamWaiters.ready) {
    state.streamWaiters.ready.reject(new Error(message));
    state.streamWaiters.ready = null;
  }
  if (state.streamWaiters.final) {
    state.streamWaiters.final.reject(new Error(message));
    state.streamWaiters.final = null;
  }
  state.recording = false;
  cancelAnimationFrame(state.animationFrame);
  stopTracks();
  closeStreamingSession();
  closeAudioContext();
  ui.recordButton.disabled = !state.ready;
  ui.audioFile.disabled = !state.ready;
  ui.runState.textContent = "识别失败";
  ui.runState.dataset.state = "error";
  ui.recordCaption.textContent = "点击开始录音";
  showAlert(message, "error");
}

function closeStreamingSession() {
  state.streamReady = false;
  const socket = state.streamSocket;
  state.streamSocket = null;
  if (
    socket &&
    (socket.readyState === WebSocket.OPEN ||
      socket.readyState === WebSocket.CONNECTING)
  ) {
    socket.close();
  }
}

function stopTracks() {
  if (state.mediaStream) {
    for (const track of state.mediaStream.getTracks()) {
      track.stop();
    }
    state.mediaStream = null;
  }
}

async function closeAudioContext() {
  const context = state.audioContext;
  state.audioContext = null;
  state.captureNode = null;
  state.silentGain = null;
  if (context && context.state !== "closed") {
    await context.close();
  }
}

function floatChunksToPCM(chunks, sampleRate) {
  const sampleCount = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const samples = new Float32Array(sampleCount);
  let offset = 0;
  for (const chunk of chunks) {
    samples.set(chunk, offset);
    offset += chunk.length;
  }
  const resampled = resampleTo16k(samples, sampleRate);
  const pcm = new Int16Array(resampled.length);
  for (let index = 0; index < resampled.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, resampled[index]));
    pcm[index] = sample < 0 ? sample * 32768 : sample * 32767;
  }
  return new Uint8Array(pcm.buffer);
}

function resampleTo16k(samples, inputRate) {
  if (inputRate === 16000) {
    return samples;
  }
  const outputLength = Math.floor(samples.length * 16000 / inputRate);
  const output = new Float32Array(outputLength);
  for (let index = 0; index < outputLength; index += 1) {
    const position = index * inputRate / 16000;
    const lower = Math.floor(position);
    const upper = Math.min(lower + 1, samples.length - 1);
    const fraction = position - lower;
    output[index] = samples[lower] * (1 - fraction) +
      samples[upper] * fraction;
  }
  return output;
}

async function recognizeFile(file) {
  if (!state.ready || state.uploading) {
    return;
  }
  ui.audioFile.disabled = true;
  showAlert("", "info");
  let audioContext;
  try {
    audioContext = new AudioContext();
    const decoded = await audioContext.decodeAudioData(
      await file.arrayBuffer()
    );
    const mono = new Float32Array(decoded.length);
    for (let channel = 0; channel < decoded.numberOfChannels; channel += 1) {
      const samples = decoded.getChannelData(channel);
      for (let index = 0; index < samples.length; index += 1) {
        mono[index] += samples[index] / decoded.numberOfChannels;
      }
    }
    const pcm = floatChunksToPCM([mono], decoded.sampleRate);
    const duration = decoded.duration;
    await audioContext.close();
    if (duration > maximumRecordingSeconds) {
      throw new Error("音频最长支持 180 秒。");
    }
    if (pcm.byteLength < 640) {
      throw new Error("音频太短，请选择更长的文件。");
    }
    ui.recordTimer.textContent = formatClock(duration);
    ui.recordSource.textContent = "音频文件";
    await recognize(pcm, duration, "音频文件", performance.now());
  } catch (error) {
    showAlert(
      error.message || "无法解码这个音频文件，请选择其他格式。",
      "error"
    );
    ui.recordCaption.textContent = "点击开始录音";
  } finally {
    if (audioContext && audioContext.state !== "closed") {
      await audioContext.close();
    }
    ui.audioFile.value = "";
    ui.audioFile.disabled = !state.ready;
  }
}

function recognize(pcm, sourceDuration, sourceLabel, measuredFrom) {
  return new Promise((resolve, reject) => {
    state.uploading = true;
    ui.recordButton.disabled = true;
    ui.audioFile.disabled = true;
    ui.recordCaption.textContent = "正在识别";
    ui.runState.textContent = "识别中";
    ui.runState.dataset.state = "busy";
    ui.transcript.textContent = "等待识别结果";
    ui.total.textContent = "--";
    ui.first.textContent = "--";
    ui.provider.textContent = "--";
    ui.audio.textContent = formatDuration(sourceDuration);
    const request = new XMLHttpRequest();
    request.open("POST", "/api/recognize");
    request.responseType = "json";
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.setRequestHeader("X-Sample-Rate", "16000");
    request.setRequestHeader(
      "X-Recognition-Language",
      ui.language.value
    );
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable) {
        ui.recordCaption.textContent =
          "正在上传 " + Math.round(event.loaded / event.total * 100) + "%";
      }
    });
    request.addEventListener("load", () => {
      state.uploading = false;
      if (request.status < 200 || request.status >= 300) {
        const message = request.response && request.response.error;
        ui.runState.textContent = "测试失败";
        ui.runState.dataset.state = "error";
        ui.recordCaption.textContent = "点击开始录音";
        showAlert(message || "识别请求失败。", "error");
        reject(new Error(message || "识别请求失败。"));
        return;
      }

      const endToEndMs = performance.now() - measuredFrom;
      const payload = request.response;
      const timings = payload.timings || {};
      const run = {
        time: new Date(),
        language: payload.language,
        audioSeconds: payload.audio_seconds,
        totalMs: endToEndMs,
        firstMs: timings.first_result_ms,
        providerMs: timings.provider_ms,
        requestMs: timings.request_ms,
        encodeMs: timings.encode_ms,
        connectMs: timings.connect_ms,
        sendMs: timings.send_ms,
        registrationMs: timings.registration_ms,
        source: sourceLabel,
        text: payload.text || "",
      };
      renderRun(run);
      addRun(run);
      ui.recordCaption.textContent = "点击开始录音";
      ui.runState.textContent = "已完成";
      ui.runState.dataset.state = "complete";
      showAlert("", "info");
      resolve(run);
    });
    request.addEventListener("error", () => {
      state.uploading = false;
      ui.runState.textContent = "连接失败";
      ui.runState.dataset.state = "error";
      ui.recordCaption.textContent = "点击开始录音";
      showAlert("无法连接本地识别服务。", "error");
      reject(new Error("无法连接本地识别服务。"));
    });
    request.addEventListener("timeout", () => {
      state.uploading = false;
      ui.runState.textContent = "请求超时";
      ui.runState.dataset.state = "error";
      ui.recordCaption.textContent = "点击开始录音";
      showAlert("识别请求超时。", "error");
      reject(new Error("识别请求超时。"));
    });
    request.timeout = 90000;
    request.send(pcm);
  }).finally(() => {
    state.uploading = false;
    ui.recordButton.disabled = !state.ready;
    ui.audioFile.disabled = !state.ready;
  });
}

function renderRun(run) {
  ui.total.textContent = formatTime(run.totalMs);
  ui.first.textContent = formatTime(run.firstMs);
  ui.provider.textContent = formatTime(run.providerMs);
  ui.audio.textContent = formatDuration(run.audioSeconds);
  ui.transcript.textContent = run.text || "没有识别到文字";
  ui.transcriptLanguage.textContent = run.language;
}

function addRun(run) {
  state.runs.unshift(run);
  state.runs = state.runs.slice(0, historyLimit);
  renderHistory();
}

function renderHistory() {
  ui.historyBody.replaceChildren();
  if (!state.runs.length) {
    const row = document.createElement("tr");
    row.className = "empty-row";
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = "暂无测试记录";
    row.append(cell);
    ui.historyBody.append(row);
    ui.historySummary.textContent = "0 次测试";
    ui.median.textContent = "--";
    ui.average.textContent = "--";
    ui.fastest.textContent = "--";
    ui.exportButton.disabled = true;
    ui.clearButton.disabled = true;
    return;
  }

  for (const run of state.runs) {
    const row = document.createElement("tr");
    const values = [
      run.time.toLocaleTimeString("zh-CN", { hour12: false }),
      run.language,
      formatDuration(run.audioSeconds),
      formatTime(run.totalMs),
      formatTime(run.providerMs),
    ];
    for (const value of values) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    ui.historyBody.append(row);
  }

  const delays = state.runs.map((run) => run.totalMs).sort((a, b) => a - b);
  const middle = Math.floor(delays.length / 2);
  const median = delays.length % 2
    ? delays[middle]
    : (delays[middle - 1] + delays[middle]) / 2;
  const average = delays.reduce((sum, value) => sum + value, 0) / delays.length;
  ui.historySummary.textContent = state.runs.length + " 次测试";
  ui.median.textContent = formatTime(median);
  ui.average.textContent = formatTime(average);
  ui.fastest.textContent = formatTime(delays[0]);
  ui.exportButton.disabled = false;
  ui.clearButton.disabled = false;
}

function clearHistory() {
  state.runs = [];
  renderHistory();
}

function exportCSV() {
  const rows = [
    ["time", "language", "source", "audio_seconds", "total_ms",
      "first_result_ms", "provider_ms", "request_ms", "encode_ms",
      "connect_ms", "send_ms", "registration_ms"],
    ...state.runs.map((run) => [
      run.time.toISOString(),
      run.language,
      run.source,
      run.audioSeconds,
      run.totalMs,
      run.firstMs,
      run.providerMs,
      run.requestMs,
      run.encodeMs,
      run.connectMs,
      run.sendMs,
      run.registrationMs,
    ]),
  ];
  const csv = rows
    .map((row) => row.map(csvCell).join(","))
    .join("\r\n");
  const url = URL.createObjectURL(
    new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" })
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "stt-latency-" +
    new Date().toISOString().replace(/[:.]/g, "-") + ".csv";
  link.click();
  URL.revokeObjectURL(url);
}

function csvCell(value) {
  if (value === undefined || value === null) {
    return "";
  }
  return '"' + String(value).replace(/"/g, '""') + '"';
}

loadStatus();
