const api = {
  async health() {
    return (await fetch("/api/health")).json();
  },
  async voices() {
    const res = await fetch("/api/voices");
    if (!res.ok) throw new Error("获取音色失败");
    return res.json();
  },
  async listBooks() {
    return (await fetch("/api/books")).json();
  },
  async createBook(payload) {
    const res = await fetch("/api/books", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(await safeError(res));
    return res.json();
  },
  async getBook(id) {
    const res = await fetch(`/api/books/${id}`);
    if (!res.ok) throw new Error("无法获取书籍");
    return res.json();
  },
  async deleteBook(id) {
    const res = await fetch(`/api/books/${id}`, { method: "DELETE" });
    if (!res.ok) throw new Error(await safeError(res));
  },
  async uploadPdf(id, file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/books/${id}/upload`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onProgress) {
          onProgress((e.loaded / e.total) * 100);
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText));
          } catch (err) {
            reject(err);
          }
        } else {
          reject(new Error(xhr.responseText || "上传失败"));
        }
      };
      xhr.onerror = () => reject(new Error("网络错误"));
      const fd = new FormData();
      fd.append("file", file);
      xhr.send(fd);
    });
  },
  async startProcess(id) {
    const res = await fetch(`/api/books/${id}/process`, { method: "POST" });
    if (!res.ok) throw new Error(await safeError(res));
    return res.json();
  },
  async resumeProcess(id) {
    const res = await fetch(`/api/books/${id}/resume`, { method: "POST" });
    if (!res.ok) throw new Error(await safeError(res));
    return res.json();
  },
  async getStatus(id) {
    const res = await fetch(`/api/books/${id}/status`);
    if (!res.ok) throw new Error("获取状态失败");
    return res.json();
  },
  async getChapter(id, index) {
    const res = await fetch(`/api/books/${id}/chapters/${index}`);
    if (!res.ok) throw new Error("章节文本不可用");
    return res.json();
  },
  async getSettings() {
    const res = await fetch("/api/settings");
    if (!res.ok) throw new Error(await safeError(res));
    return res.json();
  },
  async saveSettings(payload) {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(await safeError(res));
    return res.json();
  },
};

async function safeError(res) {
  try {
    const data = await res.json();
    return data.detail || JSON.stringify(data);
  } catch {
    return await res.text();
  }
}

const STATUS_LABELS = {
  created: "已创建",
  uploaded: "已上传",
  queued: "排队中",
  quality_check: "PDF 质检",
  splitting_pdf: "PDF 拆分",
  converting: "AI 转换",
  extracting: "文本提取",
  cleaning: "文本清洗",
  chaptering: "章节切分",
  generating_epub: "生成 EPUB",
  generating_audio: "生成音频",
  packaging: "打包文件",
  done: "已完成",
  failed: "失败",
};

const RUNNING_STATES = new Set([
  "queued",
  "quality_check",
  "splitting_pdf",
  "converting",
  "extracting",
  "cleaning",
  "chaptering",
  "generating_epub",
  "generating_audio",
  "packaging",
]);

/** 流水线步骤（顺序与后端 BookStatus 一致） */
const PIPELINE_STAGES = [
  { key: "quality_check", label: "PDF 质检", longHint: "扫描件会由 AI 逐页识别页码，约 1～3 分钟，请耐心等待" },
  { key: "splitting_pdf", label: "PDF 拆分" },
  { key: "converting", label: "AI 转换", longHint: "AI OCR 转换中，首次轮询显示「处理中」属正常，请勿关闭页面" },
  { key: "extracting", label: "文本提取" },
  { key: "cleaning", label: "文本清洗" },
  { key: "chaptering", label: "章节切分" },
  { key: "generating_epub", label: "生成 EPUB" },
  { key: "generating_audio", label: "生成音频", longHint: "按章节合成语音，页数多时会稍久" },
  { key: "packaging", label: "打包文件" },
];

const STAGE_INDEX = Object.fromEntries(PIPELINE_STAGES.map((s, i) => [s.key, i]));

const els = {
  health: document.getElementById("health"),
  createForm: document.getElementById("create-form"),
  title: document.getElementById("title"),
  author: document.getElementById("author"),
  voice: document.getElementById("voice"),
  refreshBooks: document.getElementById("refresh-books"),
  bookList: document.getElementById("book-list"),
  emptyState: document.getElementById("empty-state"),
  detailCard: document.getElementById("detail-card"),
  detailTitle: document.getElementById("detail-title"),
  detailAuthor: document.getElementById("detail-author"),
  detailId: document.getElementById("detail-id"),
  uploadInput: document.getElementById("pdf-input"),
  uploadDropzone: document.getElementById("pdf-dropzone"),
  selectedFileName: document.getElementById("selected-file-name"),
  uploadBtn: document.getElementById("upload-button"),
  uploadProgress: document.getElementById("upload-progress"),
  uploadInfo: document.getElementById("upload-info"),
  startBtn: document.getElementById("start-button"),
  resumeBtn: document.getElementById("resume-button"),
  deleteBtn: document.getElementById("delete-button"),
  progressBar: document.getElementById("progress-bar"),
  progressPct: document.getElementById("progress-pct"),
  progressWrap: document.querySelector(".progress-wrap"),
  progressText: document.getElementById("progress-text"),
  errorText: document.getElementById("error-text"),
  processingPanel: document.getElementById("processing-panel"),
  processingTitle: document.getElementById("processing-title"),
  processingMessage: document.getElementById("processing-message"),
  processingHint: document.getElementById("processing-hint"),
  processingElapsed: document.getElementById("processing-elapsed"),
  pipelineSteps: document.getElementById("pipeline-steps"),
  downloads: document.getElementById("downloads"),
  chapterList: document.getElementById("chapter-list"),
  chapterTitle: document.getElementById("current-chapter-title"),
  audioPlayer: document.getElementById("audio-player"),
  chapterText: document.getElementById("chapter-text"),
  issuesContent: document.getElementById("issues-content"),
  issueBadge: document.getElementById("issue-badge"),
  tabButtons: document.querySelectorAll(".tab-button"),
  topNavButtons: document.querySelectorAll(".top-nav-button"),
  pageWorkspace: document.getElementById("page-workspace"),
  pageSettings: document.getElementById("page-settings"),
  pageHelp: document.getElementById("page-help"),
  settingsForm: document.getElementById("settings-form"),
  settingsRefresh: document.getElementById("settings-refresh"),
  settingsMessage: document.getElementById("settings-message"),
  settingsSummary: document.getElementById("settings-summary"),
  cfgAliyunId: document.getElementById("cfg-aliyun-id"),
  cfgAliyunIdHint: document.getElementById("cfg-aliyun-id-hint"),
  cfgAliyunSecret: document.getElementById("cfg-aliyun-secret"),
  cfgAliyunSecretHint: document.getElementById("cfg-aliyun-secret-hint"),
  cfgDashKey: document.getElementById("cfg-dash-key"),
  cfgDashKeyHint: document.getElementById("cfg-dash-key-hint"),
  cfgDashBase: document.getElementById("cfg-dash-base"),
  cfgDashModel: document.getElementById("cfg-dash-model"),
  cfgLlmEnabled: document.getElementById("cfg-llm-enabled"),
  cfgTtsRate: document.getElementById("cfg-tts-rate"),
  cfgTtsVolume: document.getElementById("cfg-tts-volume"),
  tabDownloads: document.getElementById("tab-downloads"),
  tabIssues: document.getElementById("tab-issues"),
};

let state = {
  currentBookId: null,
  voices: [],
  books: [],
  statusTimer: null,
  elapsedTimer: null,
  processingStartedAt: null,
  lastBookStatus: null,
};

async function initVoices() {
  try {
    const voices = await api.voices();
    state.voices = voices;
    els.voice.innerHTML = voices
      .map(
        (v) =>
          `<option value="${v.short_name}">${v.friendly_name || v.short_name} (${v.gender})</option>`
      )
      .join("");
    const preferred = "zh-CN-XiaoxiaoNeural";
    if (voices.find((v) => v.short_name === preferred)) {
      els.voice.value = preferred;
    }
  } catch (err) {
    els.voice.innerHTML = '<option value="zh-CN-XiaoxiaoNeural">zh-CN-XiaoxiaoNeural</option>';
  }
}

async function refreshHealth() {
  try {
    const data = await api.health();
    const ak = data.aliyun_configured ? "✅" : "⚠️";
    els.health.textContent = `服务正常 · AI 服务 ${ak}`;
  } catch (err) {
    els.health.textContent = "服务不可用";
  }
}

async function refreshBooks() {
  try {
    const books = await api.listBooks();
    state.books = books;
    renderBookList();
  } catch (err) {
    console.error(err);
  }
}

function renderBookList() {
  els.bookList.innerHTML = "";
  if (!state.books.length) {
    const li = document.createElement("li");
    li.textContent = "暂无书籍";
    li.style.color = "var(--text-muted)";
    li.style.cursor = "default";
    els.bookList.appendChild(li);
    return;
  }
  for (const book of state.books) {
    const li = document.createElement("li");
    if (book.book_id === state.currentBookId) li.classList.add("active");
    const dotClass = book.status === "done"
      ? "done"
      : book.status === "failed"
        ? "failed"
        : RUNNING_STATES.has(book.status)
          ? "running"
          : "";
    li.innerHTML = `
      <strong><span class="status-dot ${dotClass}"></span>${escapeHtml(book.title)}</strong>
      <span class="meta">${STATUS_LABELS[book.status] || book.status} · ${book.book_id}</span>
    `;
    li.addEventListener("click", () => selectBook(book.book_id));
    els.bookList.appendChild(li);
  }
}

function escapeHtml(s) {
  return (s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/** 后端返回的进度/错误/问题文案脱敏：不向用户展示云厂商名、模型 ID 等 */
function sanitizeDisplayText(text) {
  if (text == null || text === "") return "";
  let s = String(text);
  s = s.replace(/阿里云文档智能/g, "AI 文档转换");
  s = s.replace(/阿里云\s*DocMind/gi, "AI 文档转换");
  s = s.replace(/阿里云转换/g, "AI 转换");
  s = s.replace(/阿里云/g, "AI");
  s = s.replace(/aliyun\s*docmind/gi, "AI 文档转换");
  s = s.replace(/aliyuncs\.com/gi, "");
  s = s.replace(/dashscope/gi, "AI");
  s = s.replace(/docmind[-\w]*/gi, "AI");
  s = s.replace(/qwen[\w.-]*/gi, "AI");
  s = s.replace(/[（(]\s*AI\s*[）)]/g, "");
  s = s.replace(/调用大模型识别每页页码/g, "AI 正在识别每页页码");
  s = s.replace(/大模型页码识别/g, "AI 页码识别");
  s = s.replace(/大模型识别/g, "AI 识别");
  s = s.replace(/大模型/g, "AI");
  s = s.replace(/DASHSCOPE_API_KEY/g, "API Key");
  s = s.replace(/DASH_API_BASE_URL/g, "接口地址");
  s = s.replace(/DASH_MODEL_NAME|LLM_VISION_MODEL/g, "模型配置");
  return s.replace(/\s{2,}/g, " ").trim();
}

async function selectBook(id) {
  hideProcessingUI();
  state.lastBookStatus = null;
  state.currentBookId = id;
  els.emptyState.hidden = true;
  els.detailCard.hidden = false;
  await refreshBookDetail();
  renderBookList();
}

function stopPolling() {
  if (state.statusTimer) {
    clearInterval(state.statusTimer);
    state.statusTimer = null;
  }
}

function stopElapsedTimer() {
  if (state.elapsedTimer) {
    clearInterval(state.elapsedTimer);
    state.elapsedTimer = null;
  }
}

function formatElapsed(ms) {
  const sec = Math.floor(ms / 1000);
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  if (m > 0) return `${m} 分 ${s} 秒`;
  return `${s} 秒`;
}

function startElapsedTimer() {
  stopElapsedTimer();
  if (!state.processingStartedAt) {
    state.processingStartedAt = Date.now();
  }
  const tick = () => {
    if (!state.processingStartedAt || !els.processingElapsed) return;
    const ms = Date.now() - state.processingStartedAt;
    els.processingElapsed.textContent = `已用时 ${formatElapsed(ms)}`;
  };
  tick();
  state.elapsedTimer = setInterval(tick, 1000);
}

function resetProcessingClock() {
  state.processingStartedAt = null;
  stopElapsedTimer();
  if (els.processingElapsed) els.processingElapsed.textContent = "";
}

/** 收起「处理中」动画面板与进度条特效（步骤条由 renderPipelineSteps 单独控制） */
function hideProcessingUI() {
  if (els.processingPanel) els.processingPanel.hidden = true;
  if (els.detailCard) els.detailCard.classList.remove("is-processing");
  if (els.progressWrap) els.progressWrap.classList.remove("is-running");
  if (els.processingHint) {
    els.processingHint.hidden = true;
    els.processingHint.textContent = "";
  }
  resetProcessingClock();
}

function startPolling() {
  stopPolling();
  state.statusTimer = setInterval(async () => {
    if (!state.currentBookId) return;
    await refreshBookDetail({ silent: true });
  }, 2000);
}

function isLongRunningStage(book) {
  const msg = book.progress_message || "";
  if (book.status === "quality_check" && /大模型|页码|识别页码/i.test(msg)) return true;
  if (book.status === "converting") return true;
  if (book.status === "generating_audio") return true;
  return false;
}

function stageLongHint(book) {
  const stage = PIPELINE_STAGES.find((s) => s.key === book.status);
  if (stage?.longHint) return stage.longHint;
  if (book.status === "quality_check" && /大模型|页码|识别页码/i.test(book.progress_message || "")) {
    return PIPELINE_STAGES[0].longHint;
  }
  return "";
}

function renderPipelineSteps(currentStatus) {
  if (!els.pipelineSteps) return;
  const idx = STAGE_INDEX[currentStatus] ?? -1;
  const isRunning = RUNNING_STATES.has(currentStatus);
  els.pipelineSteps.innerHTML = PIPELINE_STAGES.map((stage, i) => {
    let cls = "";
    if (isRunning) {
      if (i < idx) cls = "done";
      else if (i === idx) cls = "active";
    } else if (currentStatus === "done" && i <= PIPELINE_STAGES.length - 1) {
      cls = "done";
    } else if (currentStatus === "failed" && i <= idx) {
      cls = i < idx ? "done" : i === idx ? "active" : "";
    }
    return `<li class="${cls}">${escapeHtml(stage.label)}</li>`;
  }).join("");
  els.pipelineSteps.hidden = !isRunning && currentStatus !== "done" && currentStatus !== "failed";
}

function showProcessingOptimistic(message = "正在启动处理流水线…") {
  if (els.processingPanel) els.processingPanel.hidden = false;
  if (els.processingTitle) els.processingTitle.textContent = "正在处理";
  if (els.processingMessage) els.processingMessage.textContent = message;
  if (els.processingHint) {
    els.processingHint.hidden = false;
    els.processingHint.textContent =
      "扫描件会先经 AI 逐页识别页码，再提交 AI 转换，全程请勿关闭页面。";
  }
  if (els.detailCard) els.detailCard.classList.add("is-processing");
  if (els.progressWrap) els.progressWrap.classList.add("is-running");
  if (els.pipelineSteps) {
    els.pipelineSteps.hidden = false;
    els.pipelineSteps.innerHTML = PIPELINE_STAGES.map((s, i) =>
      i === 0 ? `<li class="active">${escapeHtml(s.label)}</li>` : `<li>${escapeHtml(s.label)}</li>`
    ).join("");
  }
  state.processingStartedAt = Date.now();
  startElapsedTimer();
}

function renderProcessingPanel(book) {
  const isRunning = RUNNING_STATES.has(book.status);
  if (els.detailCard) {
    els.detailCard.classList.toggle("is-processing", isRunning);
  }
  if (els.progressWrap) {
    els.progressWrap.classList.toggle("is-running", isRunning);
  }

  if (!els.processingPanel) return;

  if (!isRunning) {
    hideProcessingUI();
    state.lastBookStatus = book.status;
    return;
  }

  if (!state.processingStartedAt) {
    const updated = book.updated_at ? new Date(book.updated_at).getTime() : NaN;
    state.processingStartedAt = Number.isFinite(updated) ? updated : Date.now();
  }
  state.lastBookStatus = book.status;

  els.processingPanel.hidden = false;
  const label = STATUS_LABELS[book.status] || book.status;
  const msg = sanitizeDisplayText(book.progress_message || "请稍候…");

  if (els.processingTitle) {
    els.processingTitle.textContent = `正在处理：${label}`;
  }
  if (els.processingMessage) {
    els.processingMessage.textContent = msg;
  }

  const hint = stageLongHint(book);
  if (els.processingHint) {
    if (hint) {
      els.processingHint.hidden = false;
      els.processingHint.textContent = hint;
    } else if (isLongRunningStage(book)) {
      els.processingHint.hidden = false;
      els.processingHint.textContent = "当前步骤耗时较长，属于正常现象，请勿关闭页面或重复点击开始。";
    } else {
      els.processingHint.hidden = true;
      els.processingHint.textContent = "";
    }
  }

  startElapsedTimer();
}

async function refreshBookDetail(options = {}) {
  if (!state.currentBookId) return;
  try {
    const book = await api.getBook(state.currentBookId);
    renderDetail(book);
    if (RUNNING_STATES.has(book.status)) {
      startPolling();
    } else {
      stopPolling();
      if (!options.silent) await refreshBooks();
    }
  } catch (err) {
    if (!options.silent) alert(sanitizeDisplayText(err.message));
  }
}

function renderDetail(book) {
  const prevStatus = state.lastBookStatus;
  els.detailTitle.textContent = book.title;
  els.detailAuthor.textContent = book.author || "未填写作者";
  els.detailId.textContent = book.book_id;

  els.startBtn.disabled = !book.source_pdf || RUNNING_STATES.has(book.status);
  els.startBtn.textContent = book.status === "uploaded" ? "开始处理" : "重新启动";
  els.resumeBtn.hidden = book.status !== "failed";

  if (book.source_pdf) {
    els.uploadInfo.textContent = `已上传：${book.source_pdf}（${formatSize(book.source_size_bytes)}，MD5 ${book.source_md5?.slice(0, 8) || "?"}…）`;
  } else {
    els.uploadInfo.textContent = "请选择 PDF 文件并上传";
  }

  const pct = Math.min(100, Math.max(0, book.progress || 0));
  const isRunning = RUNNING_STATES.has(book.status);
  els.progressBar.style.width = `${pct}%`;
  if (els.progressPct) {
    els.progressPct.textContent = `${pct.toFixed(0)}%`;
  }
  els.progressText.textContent = isRunning
    ? `${STATUS_LABELS[book.status] || book.status} · ${sanitizeDisplayText(book.progress_message || "处理中")}`
    : book.status === "done"
      ? "处理已完成，可下载下方文件或查看问题报告"
      : book.status === "failed"
        ? "处理失败，请打开「问题报告」查看详情"
        : "尚未开始处理";

  renderProcessingPanel(book);
  renderPipelineSteps(book.status);

  renderDownloads(book);
  renderChapters(book);
  renderIssues(book);
  if (book.status === "failed" && book.error && prevStatus !== "failed") {
    switchTab("issues");
  }
}

function formatSize(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = bytes;
  let i = 0;
  while (size >= 1024 && i < units.length - 1) {
    size /= 1024;
    i++;
  }
  return `${size.toFixed(2)} ${units[i]}`;
}

function renderDownloads(book) {
  // 按用户要求精简为三个核心下载：电子书、原始 DOCX、清洗后 DOCX
  const items = [
    { key: "epub", label: "EPUB 电子书", url: `/api/books/${book.book_id}/download/epub` },
    { key: "raw_docx", label: "原始 DOCX", url: `/api/books/${book.book_id}/download/raw_docx` },
    { key: "cleaned_docx", label: "清洗后 DOCX", url: `/api/books/${book.book_id}/download/docx` },
  ];
  els.downloads.innerHTML = items
    .map((item) => {
      const available = !!book.artifacts?.[item.key];
      const cls = available ? "" : "disabled";
      return `<a class="${cls}" href="${item.url}">${item.label} <span>↓</span></a>`;
    })
    .join("");
}

const ISSUE_LEVEL_LABEL = {
  error: "错误",
  warning: "警告",
  info: "提示",
};
const ISSUE_STAGE_LABEL = {
  quality_check: "PDF 质检",
  converting: "AI 转换",
  extracting: "文本提取",
  cleaning: "文本清洗",
  chaptering: "章节切分",
  audio: "音频生成",
  packaging: "打包",
  pipeline: "处理流程",
};

function switchTab(name) {
  const btn = Array.from(els.tabButtons).find((b) => b.dataset.tab === name);
  if (btn) btn.click();
}

function renderIssues(book) {
  if (els.errorText) {
    if (book.error) {
      els.errorText.hidden = false;
      els.errorText.textContent = sanitizeDisplayText(book.error);
    } else {
      els.errorText.hidden = true;
      els.errorText.textContent = "";
    }
  }

  const issues = Array.isArray(book.issues) ? [...book.issues] : [];
  const hasFatal = !!book.error;
  // 按严重级别排序：error > warning > info
  const order = { error: 0, warning: 1, info: 2 };
  const sorted = [...issues].sort((a, b) => (order[a.level] ?? 9) - (order[b.level] ?? 9));

  // 顶部徽标（含失败时的 error）
  const badgeCount = issues.length + (hasFatal && !issues.some((i) => i.level === "error") ? 1 : 0);
  if (badgeCount > 0) {
    const hasError = hasFatal || issues.some((i) => i.level === "error");
    const hasWarning = issues.some((i) => i.level === "warning");
    els.issueBadge.hidden = false;
    els.issueBadge.textContent = String(badgeCount);
    els.issueBadge.classList.remove("warning", "info");
    if (hasError) {
      // 默认是 danger 红色，无需加类
    } else if (hasWarning) {
      els.issueBadge.classList.add("warning");
    } else {
      els.issueBadge.classList.add("info");
    }
  } else {
    els.issueBadge.hidden = true;
  }

  // 仍在跑：温馨提示「处理中，问题会在结束时汇总」
  const isRunning = RUNNING_STATES.has(book.status);

  if (!issues.length && !hasFatal) {
    if (isRunning) {
      const llmBusy =
        book.status === "quality_check" &&
        /大模型|页码|识别页码/i.test(book.progress_message || "");
      els.issuesContent.innerHTML = `
        <div class="issue-empty processing-wait">
          <div class="processing-spinner small" aria-hidden="true"></div>
          <div class="title">正在处理中</div>
          <div class="hint">${
            llmBusy
              ? "AI 正在逐页识别扫描件页码，这一步可能需 1～3 分钟。完成后，缺页、乱序等问题会显示在这里。"
              : "处理完成后，质检与页码检测中发现的问题会汇总显示在这里。"
          }</div>
        </div>`;
    } else if (book.status === "done") {
      els.issuesContent.innerHTML = `
        <div class="issue-empty">
          <div class="big">🎉</div>
          <div class="title">本次处理一切顺利，未发现问题</div>
          <div class="hint">PDF 质检、AI 转换、文本清洗、章节切分、EPUB 与音频生成全程未触发任何告警。可放心使用上方下载的产物。</div>
        </div>`;
    } else {
      els.issuesContent.innerHTML = `
        <div class="issue-empty">
          <div class="big">📝</div>
          <div class="title">尚未开始处理</div>
          <div class="hint">上传 PDF 并点击「开始处理」后，过程中发现的任何问题都会在这里展示。</div>
        </div>`;
    }
    return;
  }

  if (!issues.length && hasFatal) {
    els.issuesContent.innerHTML = `
      <div class="issue-empty">
        <div class="title">处理失败</div>
        <div class="hint">详细原因见上方红色提示框，或点击「重新处理」后重试。</div>
      </div>`;
    return;
  }

  els.issuesContent.innerHTML =
    `<div class="issue-list">` +
    sorted
      .map((it) => {
        const level = it.level || "warning";
        const stage = ISSUE_STAGE_LABEL[it.stage] || it.stage || "其他";
        const created = it.created_at ? formatDateTime(it.created_at) : "";
        return `
          <div class="issue-item level-${escapeHtml(level)}">
            <div class="issue-head">
              <span>${escapeHtml(ISSUE_LEVEL_LABEL[level] || level)}</span>
              <span class="issue-stage">${escapeHtml(stage)}</span>
              <span style="flex:1"></span>
              ${created ? `<span class="issue-meta">${escapeHtml(created)}</span>` : ""}
            </div>
            <div>${escapeHtml(sanitizeDisplayText(it.message || ""))}</div>
            ${it.detail ? `<div class="issue-detail">${escapeHtml(sanitizeDisplayText(it.detail))}</div>` : ""}
          </div>`;
      })
      .join("") +
    `</div>`;
}

function formatDateTime(iso) {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}

function bindTopNav() {
  els.topNavButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const page = btn.dataset.page;
      els.topNavButtons.forEach((b) => b.classList.toggle("active", b === btn));
      if (els.pageWorkspace) els.pageWorkspace.hidden = page !== "workspace";
      if (els.pageSettings) els.pageSettings.hidden = page !== "settings";
      if (els.pageHelp) els.pageHelp.hidden = page !== "help";
      if (page === "settings") loadSettings();
    });
  });
}

function bindTabs() {
  els.tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      els.tabButtons.forEach((b) => b.classList.toggle("active", b === btn));
      els.tabDownloads.hidden = target !== "downloads";
      els.tabIssues.hidden = target !== "issues";
    });
  });
}

function renderChapters(book) {
  const chapters = book.chapters || [];
  if (!chapters.length) {
    els.chapterList.innerHTML = "<li style='color:var(--text-muted); cursor:default;'>暂无章节</li>";
    return;
  }
  els.chapterList.innerHTML = chapters
    .map((ch) => {
      const status = ch.audio_status || "pending";
      return `<li data-index="${ch.index}">
        <span>${ch.index.toString().padStart(2, "0")}. ${escapeHtml(ch.title)}</span>
        <span class="badge ${status}">${audioStatusLabel(status)}</span>
      </li>`;
    })
    .join("");
  for (const li of els.chapterList.querySelectorAll("li[data-index]")) {
    li.addEventListener("click", () => {
      const idx = parseInt(li.dataset.index, 10);
      playChapter(book.book_id, idx);
      for (const item of els.chapterList.querySelectorAll("li")) item.classList.remove("active");
      li.classList.add("active");
    });
  }
}

function audioStatusLabel(status) {
  return {
    pending: "待生成",
    done: "已生成",
    failed: "失败",
  }[status] || status;
}

async function playChapter(bookId, index) {
  try {
    const data = await api.getChapter(bookId, index);
    els.chapterTitle.textContent = `${data.index.toString().padStart(2, "0")}. ${data.title}`;
    els.chapterText.textContent = data.content;
    if (data.audio_status === "done" && data.audio_file) {
      els.audioPlayer.src = `/api/books/${bookId}/audio/${index}`;
      els.audioPlayer.play().catch(() => {});
    } else {
      els.audioPlayer.removeAttribute("src");
      els.audioPlayer.load();
    }
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
  }
}

function renderSettings(data) {
  if (!data) return;
  els.cfgAliyunId.value = "";
  els.cfgAliyunIdHint.textContent = data.aliyun_configured
    ? "已配置；如需更换请重新粘贴"
    : "未配置；必须填写才能执行 PDF 转 Word";
  els.cfgAliyunSecret.value = "";
  els.cfgAliyunSecretHint.textContent = data.aliyun_access_key_secret_configured
    ? "已配置；如需更换请重新粘贴"
    : "未配置；必须填写才能执行 PDF 转 Word";
  els.cfgDashKey.value = "";
  els.cfgDashKeyHint.textContent = data.dashscope_api_key_configured
    ? "已配置；如需更换请重新粘贴"
    : "未配置；可关闭扫描件页码 AI 识别，或填写识别码获得更好的页码检查";
  els.cfgDashBase.value = "";
  els.cfgDashModel.value = data.dash_model_name || "qwen3.6-plus";
  els.cfgLlmEnabled.checked = !!data.llm_page_number_enabled;
  els.cfgTtsRate.value = data.tts_rate || "+0%";
  els.cfgTtsVolume.value = data.tts_volume || "+0%";

  const aliyun = data.aliyun_configured ? "✅ PDF 转 Word 已配置" : "⚠️ PDF 转 Word 未配置";
  const vision = data.vision_configured ? "✅ AI 页码识别已配置" : "⚠️ AI 页码识别未完整配置";
  els.settingsSummary.innerHTML = `
    <strong>当前状态</strong>
    <span>${aliyun}</span>
    <span>${vision}</span>
    <span>密钥内容已隐藏，保存后会立即用于后续处理。</span>
  `;
}

async function loadSettings() {
  if (!els.settingsForm) return;
  try {
    els.settingsMessage.textContent = "正在读取…";
    const data = await api.getSettings();
    renderSettings(data);
    els.settingsMessage.textContent = "";
  } catch (err) {
    els.settingsMessage.textContent = sanitizeDisplayText(err.message || "读取配置失败");
  }
}

function bindSettingsForm() {
  if (!els.settingsForm) return;
  els.settingsRefresh.addEventListener("click", loadSettings);
  els.settingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      aliyun_access_key_id: els.cfgAliyunId.value.trim() || null,
      aliyun_access_key_secret: els.cfgAliyunSecret.value.trim() || null,
      dashscope_api_key: els.cfgDashKey.value.trim() || null,
      dash_api_base_url: els.cfgDashBase.value.trim() || null,
      dash_model_name: els.cfgDashModel.value.trim() || "qwen3.6-plus",
      llm_page_number_enabled: els.cfgLlmEnabled.checked,
      tts_rate: els.cfgTtsRate.value.trim() || "+0%",
      tts_volume: els.cfgTtsVolume.value.trim() || "+0%",
    };
    try {
      els.settingsMessage.textContent = "正在保存…";
      const data = await api.saveSettings(payload);
      renderSettings(data);
      await refreshHealth();
      els.settingsMessage.textContent = "已保存并生效";
    } catch (err) {
      els.settingsMessage.textContent = sanitizeDisplayText(err.message || "保存配置失败");
    }
  });
}

function updateSelectedFileUI() {
  const file = els.uploadInput.files?.[0];
  if (!els.selectedFileName || !els.uploadDropzone) return;
  if (file) {
    els.selectedFileName.textContent = `${file.name} · ${formatSize(file.size)}`;
    els.uploadDropzone.classList.add("has-file");
  } else {
    els.selectedFileName.textContent = "尚未选择文件";
    els.uploadDropzone.classList.remove("has-file");
  }
}

function bindUploadPicker() {
  els.uploadInput.addEventListener("change", updateSelectedFileUI);
}

els.createForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const book = await api.createBook({
      title: els.title.value.trim(),
      author: els.author.value.trim(),
      voice: els.voice.value,
    });
    els.title.value = "";
    els.author.value = "";
    await refreshBooks();
    await selectBook(book.book_id);
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
  }
});

els.refreshBooks.addEventListener("click", refreshBooks);

els.uploadBtn.addEventListener("click", async () => {
  if (!state.currentBookId) return;
  const file = els.uploadInput.files?.[0];
  if (!file) {
    alert("请先选择 PDF 文件");
    return;
  }
  els.uploadBtn.disabled = true;
  els.uploadProgress.textContent = "上传 0%";
  try {
    await api.uploadPdf(state.currentBookId, file, (pct) => {
      els.uploadProgress.textContent = `上传 ${pct.toFixed(1)}%`;
    });
    els.uploadProgress.textContent = "上传完成";
    await refreshBookDetail();
    await refreshBooks();
    els.uploadInput.value = "";
    updateSelectedFileUI();
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
    els.uploadProgress.textContent = "上传失败";
  } finally {
    els.uploadBtn.disabled = false;
  }
});

els.startBtn.addEventListener("click", async () => {
  if (!state.currentBookId) return;
  els.startBtn.disabled = true;
  state.processingStartedAt = Date.now();
  state.lastBookStatus = null;
  showProcessingOptimistic();
  try {
    await api.startProcess(state.currentBookId);
    await refreshBookDetail();
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
    els.startBtn.disabled = false;
    hideProcessingUI();
    await refreshBookDetail();
  }
});

els.resumeBtn.addEventListener("click", async () => {
  if (!state.currentBookId) return;
  state.processingStartedAt = Date.now();
  state.lastBookStatus = null;
  showProcessingOptimistic("正在重新处理…");
  try {
    await api.resumeProcess(state.currentBookId);
    await refreshBookDetail();
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
    hideProcessingUI();
    await refreshBookDetail();
  }
});

els.deleteBtn.addEventListener("click", async () => {
  if (!state.currentBookId) return;
  if (!confirm("确定删除该书籍项目及其全部产物？此操作不可恢复。")) return;
  try {
    await api.deleteBook(state.currentBookId);
    stopPolling();
    hideProcessingUI();
    state.lastBookStatus = null;
    state.currentBookId = null;
    els.emptyState.hidden = false;
    els.detailCard.hidden = true;
    await refreshBooks();
  } catch (err) {
    alert(sanitizeDisplayText(err.message));
  }
});

(async function init() {
  hideProcessingUI();
  bindTopNav();
  bindTabs();
  bindSettingsForm();
  bindUploadPicker();
  await refreshHealth();
  await initVoices();
  await refreshBooks();
})();
