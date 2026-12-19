const views = ["setup", "login", "dashboard"];
const tabs = ["dashboard", "library", "rosters", "files", "history", "account"];
const MIN_OPTIONS = 2;
const MAX_OPTIONS = 6;
const POLL_INTERVAL_MS = 3000;
const ROSTER_STORAGE_KEY = "lanq.roster.last";
const ROSTER_HEADER_IDS = new Set(["id", "studentid"]);
const ROSTER_FILTERS = ["all", "joined", "in_progress", "submitted", "left"];
let libraryFilter = "all";
let historyFilter = "all";
const DEFAULT_ROSTER_NOTE =
  "One student ID per row. First row may be a header.";
const STATUS_LABELS = {
  joined: "Joined",
  in_progress: "In progress",
  submitted: "Submitted",
  left: "Left LAN",
};
const RESULT_LABELS = {
  correct: "Correct",
  wrong: "Wrong",
  unanswered: "Unanswered",
};

function dashboardUrl() {
  return reviewSession === null
    ? "/api/admin/sessions/live"
    : `/api/admin/sessions/${reviewSession.id}/dashboard`;
}

function drilldownUrl(participantId) {
  return reviewSession === null
    ? `/api/admin/sessions/participants/${participantId}`
    : `/api/admin/sessions/${reviewSession.id}/participants/${participantId}`;
}

let quizzes = [];
let rosters = [];
let draft = null;
let draftDirty = false;
let editorErrors = {};
let rosterDraftId = null;
let rosterPreviewText = null;
let liveTimer = null;
let reviewSession = null;
let sessionCountdownTimer = null;
let activeQuizId = null;
let sessionActive = false;
let rosterFilter = "all";
let pendingRosterText = null;
let lastRosterText = null;
let lastDashboard = null;
let noticeTimer = null;
let confirmResolve = null;

function show(name) {
  for (const view of views) {
    document.getElementById(view + "-view").hidden = view !== name;
  }
  document.getElementById("masthead-user").hidden = name !== "dashboard";
}

function showTab(name) {
  for (const tab of tabs) {
    document.getElementById(tab + "-tab").hidden = tab !== name;
  }
  for (const button of document.querySelectorAll("#tab-bar .tab")) {
    button.classList.toggle("tab-active", button.dataset.tab === name);
  }
}

function showNotice(message, tone) {
  const el = document.getElementById("error-message");
  const text = document.getElementById("error-message-text");
  if (noticeTimer !== null) {
    clearTimeout(noticeTimer);
    noticeTimer = null;
  }
  text.textContent = message;
  el.classList.toggle("notice-success", tone === "success");
  el.classList.toggle("notice-error", tone !== "success");
  el.hidden = !message;
  if (!message) return;
  if (tone === "success") {
    noticeTimer = setTimeout(() => {
      el.hidden = true;
      noticeTimer = null;
    }, 5000);
  }
}

function showError(message) {
  showNotice(message, "error");
}

function showSuccess(message) {
  showNotice(message, "success");
}

function clearNotice() {
  showNotice("", "error");
}

function formatTimestamp(value) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  const options = {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  };
  if (parsed.getFullYear() !== new Date().getFullYear()) {
    options.year = "numeric";
  }
  return new Intl.DateTimeFormat(undefined, options).format(parsed);
}

function copyText(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "-1000px";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch (err) {
    copied = false;
  }
  document.body.removeChild(area);
  return copied;
}

function parseRosterRows(text) {
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quoted) {
      if (char === '"') {
        if (text[index + 1] === '"') {
          field += '"';
          index += 1;
        } else {
          quoted = false;
        }
      } else {
        field += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[index + 1] === "\n") index += 1;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += char;
    }
  }
  row.push(field);
  rows.push(row);
  return rows;
}

function rosterIdCount(text) {
  const seen = new Set();
  let count = 0;
  parseRosterRows(text.replace(/^\uFEFF/, "")).forEach((row, index) => {
    if (!row.some((cell) => cell.trim())) return;
    const first = (row[0] || "").trim();
    const header = first.toLowerCase().replace(/[^a-z0-9]/g, "");
    if (index === 0 && ROSTER_HEADER_IDS.has(header)) return;
    const key = first.toLowerCase();
    if (!key || seen.has(key)) return;
    seen.add(key);
    count += 1;
  });
  return count;
}

function askConfirm({ title, message, acceptLabel = "Confirm", danger = true }) {
  const dialog = document.getElementById("confirm-dialog");
  const accept = document.getElementById("confirm-accept");
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-message").textContent = message;
  accept.textContent = acceptLabel;
  accept.className = danger ? "danger" : "primary";
  return new Promise((resolve) => {
    confirmResolve = resolve;
    dialog.showModal();
  });
}

function resolveConfirm(result) {
  if (confirmResolve === null) return;
  const dialog = document.getElementById("confirm-dialog");
  const resolve = confirmResolve;
  confirmResolve = null;
  if (dialog.open) dialog.close();
  resolve(result);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

async function requestJson(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = null;
    try {
      detail = (await response.json()).detail;
    } catch (err) {
      detail = null;
    }
    const error = new Error("Request failed");
    if (typeof detail === "string") {
      error.message = detail;
    } else if (detail && typeof detail.message === "string") {
      error.message = detail.message;
      error.errors = detail.errors || [];
    }
    throw error;
  }
  return response.json();
}

function postJson(url, body) {
  return requestJson("POST", url, body);
}

function formData(form) {
  const data = {};
  for (const field of form.elements) {
    if (field.name) data[field.name] = field.value;
  }
  return data;
}

function wireForm(formId, url, onSuccess) {
  document.getElementById(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    clearNotice();
    try {
      await postJson(url, formData(event.target));
      onSuccess();
    } catch (err) {
      showError(err.message);
    }
  });
}

function newQuestion(type) {
  const isPoll = type === "poll";
  return {
    id: null,
    text: "",
    options: [
      { text: "", correct: !isPoll },
      { text: "", correct: false },
    ],
  };
}

function draftType() {
  return draft && draft.type === "poll" ? "poll" : "quiz";
}

function isPollDraft() {
  return draftType() === "poll";
}

async function loadLibrary() {
  quizzes = await requestJson("GET", "/api/admin/quizzes");
  renderLibrary();
  renderSessionPicker();
}

async function loadRosters() {
  rosters = await requestJson("GET", "/api/admin/rosters");
  renderRosterErrors(document.getElementById("rosters-error"), "");
  renderRosterLibrary();
  renderSessionRosterSource();
}

function renderSessionRosterSource() {
  const select = document.getElementById("session-roster-source");
  const selected = select.value || "upload";
  select.innerHTML = "";
  const upload = document.createElement("option");
  upload.value = "upload";
  upload.textContent = "Upload CSV for this run";
  select.appendChild(upload);
  for (const roster of rosters) {
    const option = document.createElement("option");
    option.value = String(roster.id);
    option.textContent = `${roster.name} Â· ${roster.students.length} ${
      roster.students.length === 1 ? "student" : "students"
    }`;
    select.appendChild(option);
  }
  select.value = rosters.some((roster) => String(roster.id) === selected)
    ? selected
    : "upload";
  const uploadSelected = select.value === "upload";
  document.getElementById("session-roster-upload").hidden = !uploadSelected;
  const saveField = document.getElementById("session-roster-name-field");
  const save = document.getElementById("save-uploaded-roster").checked;
  saveField.hidden = !uploadSelected || !save;
  document.getElementById("session-roster-name").required =
    uploadSelected && save;
}

function rosterCsv(students) {
  const encode = (value) => {
    const text = String(value || "");
    return /[",\r\n]/.test(text)
      ? `"${text.replace(/"/g, '""')}"`
      : text;
  };
  return [
    "student_id,name",
    ...students.map(
      (student) =>
        `${encode(student.student_id)},${encode(student.name || "")}`
    ),
  ].join("\n");
}

function renderRosterErrors(element, message, errors = []) {
  element.textContent = "";
  if (errors.length) {
    const heading = document.createElement("p");
    heading.textContent = message;
    element.appendChild(heading);
    const list = document.createElement("ul");
    for (const error of errors) {
      const item = document.createElement("li");
      item.textContent = error.message || "Invalid value";
      list.appendChild(item);
    }
    element.appendChild(list);
  } else {
    element.textContent = message || "";
  }
  element.hidden = !message && errors.length === 0;
}

function setRosterEditorError(message, errors = []) {
  renderRosterErrors(
    document.getElementById("roster-editor-error"),
    message,
    errors
  );
}

function renderRosterPreview(students) {
  const body = document.getElementById("roster-preview-body");
  body.innerHTML = "";
  for (const student of students) {
    const row = document.createElement("tr");
    const id = document.createElement("td");
    id.textContent = student.student_id;
    const name = document.createElement("td");
    name.textContent = student.name || "";
    row.append(id, name);
    body.appendChild(row);
  }
  document.getElementById("roster-preview-count").textContent =
    `${students.length} ${students.length === 1 ? "student" : "students"}`;
  document.getElementById("roster-csv-preview").hidden = false;
}

function renderRosterLibrary() {
  const list = document.getElementById("roster-list");
  list.innerHTML = "";
  document.getElementById("rosters-empty").hidden = rosters.length > 0;
  for (const roster of rosters) {
    const item = document.createElement("li");
    item.className = "roster-library-item";
    const summary = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = roster.name;
    const count = document.createElement("small");
    count.textContent = `${roster.students.length} ${
      roster.students.length === 1 ? "student" : "students"
    }`;
    summary.append(name, count);
    const actions = document.createElement("div");
    actions.className = "roster-library-actions";
    const edit = document.createElement("button");
    edit.type = "button";
    edit.textContent = "Edit";
    edit.addEventListener("click", () => openRosterEditor(roster));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Delete";
    remove.addEventListener("click", () => deleteRoster(roster));
    actions.append(edit, remove);
    item.append(summary, actions);
    list.appendChild(item);
  }
}

function openRosterEditor(roster = null) {
  rosterDraftId = roster ? roster.id : null;
  const text = roster ? rosterCsv(roster.students) : "";
  document.getElementById("roster-editor-heading").textContent = roster
    ? `Edit ${roster.name}`
    : "New roster";
  document.getElementById("roster-name").value = roster ? roster.name : "";
  document.getElementById("roster-csv-text").value = text;
  document.getElementById("roster-csv-file").value = "";
  document.getElementById("roster-editor").hidden = false;
  setRosterEditorError("");
  if (roster) {
    rosterPreviewText = text;
    renderRosterPreview(roster.students);
  } else {
    rosterPreviewText = null;
    document.getElementById("roster-csv-preview").hidden = true;
  }
  document.getElementById("roster-name").focus();
}

function closeRosterEditor() {
  rosterDraftId = null;
  rosterPreviewText = null;
  document.getElementById("roster-editor-form").reset();
  document.getElementById("roster-csv-preview").hidden = true;
  document.getElementById("roster-editor").hidden = true;
  setRosterEditorError("");
}

async function previewRosterCsv() {
  const csvText = document.getElementById("roster-csv-text").value;
  setRosterEditorError("");
  try {
    const preview = await postJson("/api/admin/rosters/preview", {
      csv_text: csvText,
    });
    rosterPreviewText = csvText;
    renderRosterPreview(preview.students);
  } catch (error) {
    rosterPreviewText = null;
    document.getElementById("roster-csv-preview").hidden = true;
    setRosterEditorError(error.message, error.errors || []);
  }
}

async function deleteRoster(roster) {
  const confirmed = await askConfirm({
    title: `Delete "${roster.name}"?`,
    message: "This saved roster will be removed. This cannot be undone.",
    acceptLabel: "Delete roster",
  });
  if (!confirmed) return;
  try {
    await requestJson("DELETE", `/api/admin/rosters/${roster.id}`);
    await loadRosters();
    showSuccess("Roster deleted.");
  } catch (error) {
    renderRosterErrors(
      document.getElementById("rosters-error"),
      error.message,
      error.errors || []
    );
  }
}

function quizTimeLabel(quiz) {
  const seconds = quiz.time_limit_seconds;
  if (!seconds) return "No time limit";
  return `${Math.round(seconds / 60)} min limit`;
}

function templateTypeLabel(type) {
  return type === "poll" ? "Poll" : "Quiz";
}

function renderLibrary() {
  const list = document.getElementById("quiz-list");
  const items = libraryFilter === "all"
    ? quizzes
    : quizzes.filter((q) => q.type === libraryFilter);
  document.getElementById("quiz-list-empty").hidden = items.length > 0;
  list.innerHTML = "";
  for (const quiz of items) {
    const inUse = quiz.id === activeQuizId;
    const startLocked = sessionActive && !inUse;
    const lockTitle =
      "A session is already live. Stop it before using this item.";
    const item = document.createElement("li");
    item.className = "quiz-item";
    const count = quiz.question_count;
    item.innerHTML = `
      <span class="quiz-summary">
        <span class="quiz-title">${escapeHtml(quiz.title)}</span>
        <span class="quiz-meta">
          <span class="quiz-badge">${escapeHtml(templateTypeLabel(quiz.type))}</span>
          ${inUse ? '<span class="quiz-badge">Live now</span>' : ""}
          <span class="quiz-count">${count} ${count === 1 ? "question" : "questions"}</span>
          ${quiz.type === "quiz" ? `<span class="quiz-count">${escapeHtml(quizTimeLabel(quiz))}</span>` : ""}
        </span>
      </span>
      <span class="quiz-actions">
        <button type="button" data-action="start" ${
          startLocked ? `disabled title="${lockTitle}"` : ""
        }>${inUse ? "Open session" : "Start"}</button>
        <button type="button" data-action="edit" ${
          inUse ? `disabled title="${lockTitle}"` : ""
        }>Edit</button>
        <button type="button" data-action="delete" ${
          inUse ? `disabled title="${lockTitle}"` : ""
        }>Delete</button>
      </span>`;
    item
      .querySelector('[data-action="start"]')
      .addEventListener("click", () => selectQuizForSession(quiz));
    item
      .querySelector('[data-action="edit"]')
      .addEventListener("click", () => openEditor(quiz.id));
    item
      .querySelector('[data-action="delete"]')
      .addEventListener("click", () => deleteQuiz(quiz));
    list.appendChild(item);
  }
}

async function selectQuizForSession(quiz) {
  showTab("dashboard");
  await loadSession();
  if (quiz.type === "poll") {
    await startSavedPoll(quiz);
    return;
  }
  if (quiz.id !== activeQuizId) {
    document.getElementById("session-quiz-select").value = String(quiz.id);
    const btn = document.getElementById("start-session-button");
    if (btn) btn.focus();
  }
}

async function startSavedPoll(quiz) {
  clearNotice();
  try {
    await postJson(`/api/admin/polls/${quiz.id}/start`, {});
    await loadSession();
  } catch (err) {
    showError(err.message);
  }
}

async function deleteQuiz(quiz) {
  const kind = quiz.type === "poll" ? "poll" : "quiz";
  const confirmed = await askConfirm({
    title: `Delete "${quiz.title}"?`,
    message: "All of its questions will be removed. This cannot be undone.",
    acceptLabel: `Delete ${kind}`,
  });
  if (!confirmed) return;
  clearNotice();
  try {
    await requestJson("DELETE", `/api/admin/quizzes/${quiz.id}`, {});
    await loadLibrary();
  } catch (err) {
    showError(err.message);
  }
}

async function openEditor(quizId, type = "quiz") {
  clearNotice();
  editorErrors = {};
  try {
    if (quizId === null || quizId === undefined) {
      draft = {
        id: null,
        type,
        title: "",
        time_limit_seconds: null,
        questions: [newQuestion(type)],
      };
    } else {
      draft = await requestJson("GET", `/api/admin/quizzes/${quizId}`);
      if (!draft.type) draft.type = "quiz";
    }
  } catch (err) {
    showError(err.message);
    return;
  }
  draftDirty = false;
  setQuizImportError("");
  const kind = draft.type === "poll" ? "poll" : "quiz";
  document.getElementById("quiz-editor-heading").textContent = draft.id
    ? `Edit ${kind}`
    : `New ${kind}`;
  renderEditor();
  document.getElementById("quiz-title").focus();
}

function closeEditor() {
  draft = null;
  draftDirty = false;
  editorErrors = {};
  document.getElementById("quiz-editor").hidden = true;
  document.getElementById("library-view").hidden = false;
}

async function requestCloseEditor() {
  if (draftDirty) {
    const kind = isPollDraft() ? "poll" : "quiz";
    const discard = await askConfirm({
      title: "Discard unsaved changes?",
      message: `Your edits to this ${kind} have not been saved.`,
      acceptLabel: "Discard changes",
    });
    if (!discard) return;
  }
  closeEditor();
}

function markDraftDirty() {
  draftDirty = true;
}

function draftHasAuthoredQuestionContent() {
  return draft.questions.some(
    (question) =>
      question.text.trim() ||
      question.options.some((option) => option.text.trim())
  );
}

function setQuizImportError(message) {
  const element = document.getElementById("quiz-import-error");
  if (!element) return;
  element.textContent = message;
  element.hidden = !message;
}

function showQuizImportErrors(errors) {
  const element = document.getElementById("quiz-import-error");
  if (!element) return;
  const problems = Array.isArray(errors) ? errors : [];
  if (!problems.length) {
    setQuizImportError("Quiz import failed");
    return;
  }
  element.textContent = "";
  const heading = document.createElement("p");
  heading.className = "import-errors-heading";
  heading.textContent =
    "Quiz import failed. Nothing was imported. Fix these problems and try again:";
  const list = document.createElement("ul");
  for (const error of problems) {
    const item = document.createElement("li");
    const row = Number.isInteger(error.row) ? error.row : null;
    const message = String(error.message || "Invalid value");
    item.textContent = row === null ? message : `Row ${row}: ${message}`;
    list.appendChild(item);
  }
  element.appendChild(heading);
  element.appendChild(list);
  element.hidden = false;
}

function renderImportControls() {
  const controls = document.getElementById("quiz-import-controls");
  if (!controls || !draft) return;
  controls.hidden = isPollDraft() || draft.id !== null;
}

async function importQuizCsv(file) {
  if (!draft || !file) return;
  clearNotice();
  setQuizImportError("");
  let csvText;
  try {
    csvText = await file.text();
  } catch (err) {
    setQuizImportError("Could not read that file. Choose a CSV file.");
    return;
  }
  let preview;
  try {
    preview = await postJson("/api/admin/quizzes/import/preview", {
      csv_text: csvText,
    });
  } catch (err) {
    if (err.errors && err.errors.length) {
      showQuizImportErrors(err.errors);
    } else {
      setQuizImportError(err.message || "Quiz import failed");
    }
    return;
  }
  if (draftHasAuthoredQuestionContent()) {
    const replace = await askConfirm({
      title: "Replace your questions?",
      message:
        "Importing this CSV will replace the questions already in the editor.",
      acceptLabel: "Replace questions",
    });
    if (!replace) return;
  }
  draft.questions = preview.questions.map((question) => ({
    id: null,
    text: question.text,
    options: question.options.map((option) => ({
      text: option.text,
      correct: !!option.correct,
    })),
  }));
  editorErrors = {};
  markDraftDirty();
  renderEditor("questions[0].text");
}

function downloadQuizCsvTemplate() {
  const link = document.createElement("a");
  link.href = "/api/admin/quizzes/import/template";
  link.download = "quiz-csv-template.csv";
  link.click();
}

function optionHtml(questionIndex, option, optionIndex, optionCount) {
  const field = `questions[${questionIndex}].options[${optionIndex}].text`;
  const poll = isPollDraft();
  return `
    <div class="option${poll ? " option-poll" : ""}">
      ${poll ? "" : `<label class="option-correct">
        <input type="radio" name="correct-option-${questionIndex}"
               data-action="mark-correct"
               data-question-index="${questionIndex}"
               data-option-index="${optionIndex}"
               ${option.correct ? "checked" : ""}>
        <span>Correct</span>
      </label>`}
      <input data-field="${field}" value="${escapeHtml(option.text)}"
             placeholder="Option ${optionIndex + 1}" autocomplete="off">
      <button type="button" data-action="remove-option"
              data-question-index="${questionIndex}"
              data-option-index="${optionIndex}"
              ${optionCount <= MIN_OPTIONS ? "disabled" : ""}>Remove</button>
      <p class="field-error" data-error-for="${field}" hidden></p>
    </div>`;
}

function questionHtml(question, questionIndex) {
  const optionCount = question.options.length;
  const options = question.options
    .map((option, optionIndex) =>
      optionHtml(questionIndex, option, optionIndex, optionCount)
    )
    .join("");
  const legend = isPollDraft()
    ? "Answer options"
    : "Answer options - mark the one correct answer";
  return `
    <li class="question">
      <div class="row-between">
        <h3 class="question-heading">Question ${questionIndex + 1}</h3>
        <span class="question-actions">
          <button type="button" data-action="move-up"
                  data-question-index="${questionIndex}"
                  ${questionIndex === 0 ? "disabled" : ""}>Up</button>
          <button type="button" data-action="move-down"
                  data-question-index="${questionIndex}"
                  ${questionIndex === draft.questions.length - 1 ? "disabled" : ""}>Down</button>
          <button type="button" data-action="remove-question"
                  data-question-index="${questionIndex}">Remove</button>
        </span>
      </div>
      <label>Question
        <input data-field="questions[${questionIndex}].text"
               value="${escapeHtml(question.text)}" autocomplete="off">
      </label>
      <p class="field-error" data-error-for="questions[${questionIndex}].text" hidden></p>
      <fieldset class="options">
        <legend>${legend}</legend>
        ${options}
        <button type="button" data-action="add-option"
                data-question-index="${questionIndex}"
                ${optionCount >= MAX_OPTIONS ? "disabled" : ""}>Add option</button>
      </fieldset>
      <p class="field-error" data-error-for="questions[${questionIndex}].options" hidden></p>
    </li>`;
}

function renderEditorErrors() {
  for (const element of document.querySelectorAll("[data-error-for]")) {
    const message = editorErrors[element.dataset.errorFor] || "";
    element.textContent = message;
    element.hidden = !message;
  }
  const summary = document.getElementById("editor-error-summary");
  const messages = Object.values(editorErrors);
  summary.hidden = messages.length === 0;
  summary.textContent = messages.length
    ? `${messages.length} ${messages.length === 1 ? "problem" : "problems"} to fix: ` +
      messages.join(" ")
    : "";
}

function renderEditor(focusField) {
  document.getElementById("library-view").hidden = true;
  document.getElementById("quiz-editor").hidden = false;
  document.getElementById("quiz-title").value = draft.title;
  const poll = isPollDraft();
  const timeField = document.getElementById("quiz-time-limit-field");
  const timeError = document.getElementById("quiz-time-limit-error");
  if (timeField) timeField.hidden = poll;
  if (timeError) timeError.hidden = poll || !editorErrors["time_limit_seconds"];
  document.getElementById("quiz-time-limit").value =
    draft.time_limit_seconds === null || draft.time_limit_seconds === undefined
      ? ""
      : String(Math.round(draft.time_limit_seconds / 60));
  const previewBtn = document.getElementById("preview-quiz-button");
  if (previewBtn) previewBtn.hidden = poll;
  renderImportControls();
  const startPollBtn = document.getElementById("start-draft-poll-button");
  if (startPollBtn) startPollBtn.hidden = !poll || draft.id !== null;
  const saveBtn = document.getElementById("save-quiz-button");
  if (saveBtn) saveBtn.textContent = poll ? "Save poll" : "Save quiz";
  document.getElementById("question-list").innerHTML = draft.questions
    .map(questionHtml)
    .join("");
  renderEditorErrors();
  if (focusField) {
    const target = document.querySelector(`[data-field="${focusField}"]`);
    if (target) {
      target.focus();
      target.scrollIntoView({ block: "nearest" });
    }
  }
}

function setDraftValue(field, value) {
  if (field === "title") {
    draft.title = value;
    return;
  }
  if (field === "time_limit_seconds") {
    const minutes = parseInt(value, 10);
    draft.time_limit_seconds =
      Number.isFinite(minutes) && minutes > 0 ? minutes * 60 : null;
    return;
  }
  let match = field.match(/^questions\[(\d+)\]\.text$/);
  if (match) {
    draft.questions[Number(match[1])].text = value;
    return;
  }
  match = field.match(/^questions\[(\d+)\]\.options\[(\d+)\]\.text$/);
  if (match) {
    draft.questions[Number(match[1])].options[Number(match[2])].text = value;
  }
}

function quizPayload() {
  const poll = isPollDraft();
  return {
    title: draft.title,
    type: draftType(),
    time_limit_seconds: poll ? null : draft.time_limit_seconds,
    questions: draft.questions.map((question) => ({
      ...(question.id === null ? {} : { id: question.id }),
      text: question.text,
      options: question.options.map((option) => (
        poll ? { text: option.text } : { text: option.text, correct: !!option.correct }
      )),
    })),
  };
}

async function saveQuiz({ close = true, preview = false } = {}) {
  clearNotice();
  try {
    const saved =
      draft.id === null || draft.id === undefined
        ? await postJson("/api/admin/quizzes", quizPayload())
        : await requestJson("PUT", `/api/admin/quizzes/${draft.id}`, quizPayload());
    draft.id = saved.id;
    draftDirty = false;
    editorErrors = {};
    renderEditorErrors();
    renderImportControls();
    await loadLibrary();
    if (preview) {
      window.open(`/?preview=${draft.id}`, "_blank", "noopener,noreferrer");
      return;
    }
    if (close) closeEditor();
  } catch (err) {
    editorErrors = {};
    if (err.errors && err.errors.length) {
      for (const error of err.errors) {
        editorErrors[error.field] = error.message;
      }
    } else {
      showError(err.message);
    }
    renderEditor();
  }
}

function previewDraft() {
  if (!draft) return;
  saveQuiz({ close: false, preview: true });
}

async function startDraftPoll() {
  if (!draft || !isPollDraft()) return;
  clearNotice();
  try {
    await postJson("/api/admin/polls/start", quizPayload());
    draftDirty = false;
    closeEditor();
    showTab("dashboard");
    await loadLibrary();
    await loadSession();
    await loadLiveResults();
  } catch (err) {
    editorErrors = {};
    if (err.errors && err.errors.length) {
      for (const error of err.errors) {
        editorErrors[error.field] = error.message;
      }
      renderEditor();
    } else {
      showError(err.message);
    }
  }
}

function handleEditorClick(event) {
  const button = event.target.closest("button[data-action]");
  if (!button || !draft) return;
  const action = button.dataset.action;
  const questionIndex = Number(button.dataset.questionIndex);
  const optionIndex = Number(button.dataset.optionIndex);
  const question = draft.questions[questionIndex];
  let focusField = null;
  if (action === "move-up" && questionIndex > 0) {
    draft.questions[questionIndex] = draft.questions[questionIndex - 1];
    draft.questions[questionIndex - 1] = question;
    focusField = `questions[${questionIndex - 1}].text`;
  } else if (action === "move-down" && questionIndex < draft.questions.length - 1) {
    draft.questions[questionIndex] = draft.questions[questionIndex + 1];
    draft.questions[questionIndex + 1] = question;
    focusField = `questions[${questionIndex + 1}].text`;
  } else if (action === "remove-question") {
    draft.questions.splice(questionIndex, 1);
    focusField = draft.questions.length
      ? `questions[${Math.min(questionIndex, draft.questions.length - 1)}].text`
      : "title";
  } else if (action === "add-option") {
    question.options.push({
      text: "",
      correct: isPollDraft()
        ? false
        : !question.options.some((option) => option.correct),
    });
    focusField = `questions[${questionIndex}].options[${
      question.options.length - 1
    }].text`;
  } else if (action === "remove-option") {
    const [removed] = question.options.splice(optionIndex, 1);
    if (removed.correct && question.options.length > 0) {
      question.options[0].correct = true;
    }
    focusField = `questions[${questionIndex}].options[${Math.max(
      0,
      optionIndex - 1
    )}].text`;
  } else {
    return;
  }
  markDraftDirty();
  renderEditor(focusField);
}

function renderSessionPicker() {
  const select = document.getElementById("session-quiz-select");
  const previous = select.value;
  select.innerHTML = "";
  const startable = quizzes.filter((quiz) => quiz.type !== "poll");
  for (const quiz of startable) {
    const option = document.createElement("option");
    option.value = String(quiz.id);
    option.textContent = quiz.title;
    select.appendChild(option);
  }
  if (previous && startable.some((quiz) => String(quiz.id) === previous)) {
    select.value = previous;
  }
  const empty = startable.length === 0;
  document.getElementById("session-no-quizzes").hidden = !empty;
  document.getElementById("start-session-button").disabled = empty;
}

function renderSession(data) {
  stopSessionCountdown();
  const active = data.session !== null;
  const nextQuizId = active ? data.session.quiz_id : null;
  const changed = nextQuizId !== activeQuizId;
  activeQuizId = nextQuizId;
  sessionActive = active;
  document.getElementById("session-idle").hidden = active;
  document.getElementById("session-live").hidden = !active;
  document.getElementById("session-live-controls").hidden = !active;
  if (active) {
    document.getElementById("session-live-title").textContent =
      data.session.title;
    document.getElementById("session-join-url").textContent = data.join_url;
    document.getElementById("session-qr").innerHTML = data.qr_svg;
    document.getElementById("session-qr-large").innerHTML = data.qr_svg;
    document.getElementById("session-qr-dialog-url").textContent = data.join_url;
    const rosterTotal = data.session.roster_count || 0;
    document.getElementById("session-count-total").textContent = rosterTotal
      ? `of ${rosterTotal} on the roster`
      : "";
    startSessionCountdown(
      data.session.started_at,
      data.session.time_limit_seconds
    );
  }
  renderSessionPicker();
  if (changed) renderLibrary();
}

function stopSessionCountdown() {
  if (sessionCountdownTimer !== null) {
    clearInterval(sessionCountdownTimer);
    sessionCountdownTimer = null;
  }
  const timer = document.getElementById("session-timer");
  if (timer) timer.hidden = true;
}

function formatRemaining(ms) {
  const totalSeconds = Math.ceil(ms / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const mm = String(minutes).padStart(hours ? 2 : 1, "0");
  const ss = String(seconds).padStart(2, "0");
  return hours ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`;
}

function startSessionCountdown(startedAt, timeLimitSeconds) {
  stopSessionCountdown();
  if (!timeLimitSeconds) return;
  const deadline = Date.parse(startedAt) + timeLimitSeconds * 1000;
  if (Number.isNaN(deadline)) return;
  const timer = document.getElementById("session-timer");
  const value = document.getElementById("session-timer-value");

  function render() {
    const remaining = deadline - Date.now();
    timer.classList.toggle("urgent", remaining > 0 && remaining <= 60000);
    if (remaining <= 0) {
      value.textContent = "0:00";
      clearInterval(sessionCountdownTimer);
      sessionCountdownTimer = null;
      return;
    }
    value.textContent = formatRemaining(remaining);
  }

  timer.hidden = false;
  render();
  sessionCountdownTimer = setInterval(render, 1000);
}

async function loadSession() {
  try {
    const data = await requestJson("GET", "/api/admin/sessions/current");
    renderSession(data);
  } catch (err) {
    showError(err.message);
  }
}

const lastAccuracyScale = {};

function renderAccuracyChart(stats) {
  const chart = document.getElementById("accuracy-chart");
  chart.innerHTML = "";
  document.getElementById("accuracy-empty").hidden = stats.length > 0;
  chart.hidden = stats.length === 0;
  stats.forEach((entry, index) => {
    const answered = entry.answered_count;
    const percent =
      answered === 0 ? null : Math.round((entry.correct_count / answered) * 100);
    const summary =
      percent === null
        ? `No answers yet (0/${entry.participant_count})`
        : `${percent}% correct (${entry.correct_count}/${answered})`;
    const item = document.createElement("li");
    item.className =
      percent === null ? "accuracy-item accuracy-unanswered" : "accuracy-item";
    item.title = entry.text;
    item.innerHTML = `
      <span class="accuracy-top">
        <span class="accuracy-label">Q${index + 1}</span>
        <span class="accuracy-question">${escapeHtml(entry.text)}</span>
        <span class="accuracy-value">${escapeHtml(summary)}</span>
      </span>
      <span class="accuracy-bar" aria-hidden="true">
        <span class="accuracy-fill"></span>
      </span>`;
    const fill = item.querySelector(".accuracy-fill");
    const target = (percent || 0) / 100;
    const previous = lastAccuracyScale[index];
    if (previous !== undefined && previous === target) {
      fill.style.transform = `scaleX(${target})`;
    } else {
      requestAnimationFrame(() => {
        fill.style.transform = `scaleX(${target})`;
      });
    }
    lastAccuracyScale[index] = target;
    chart.appendChild(item);
  });
}

function wireParticipantRow(row, participantId) {
  row.className = "participant-row";
  row.tabIndex = 0;
  const open = () => openDrilldown(participantId);
  row.addEventListener("click", open);
  row.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });
}

function drilldownOptionHtml(question, option, optionIndex) {
  const classes = ["drilldown-option"];
  const markers = [];
  if (optionIndex === question.correct_index) {
    classes.push("drilldown-option-correct");
    markers.push("Correct answer");
  }
  if (optionIndex === question.chosen_index) {
    if (question.result === "wrong") classes.push("drilldown-option-wrong");
    markers.push("Student's answer");
  }
  return `
    <li class="${classes.join(" ")}">
      <span>${escapeHtml(option)}</span>
      <span class="drilldown-marker">${escapeHtml(markers.join(" · "))}</span>
    </li>`;
}

function renderDrilldown(data) {
  const participant = data.participant;
  const status = STATUS_LABELS[participant.status] || participant.status;
  const questionCount = data.questions.length;
  const score =
    participant.score === null
      ? ""
      : ` · Score ${participant.score}/${questionCount}`;
  document.getElementById("drilldown-title").textContent = participant.name;
  document.getElementById("drilldown-meta").textContent =
    `${participant.student_id} · ${status}${score}`;

  const list = document.getElementById("drilldown-questions");
  list.innerHTML = "";
  data.questions.forEach((question, index) => {
    const item = document.createElement("li");
    item.className = `drilldown-question drilldown-${question.result}`;
    const options = question.options
      .map((option, optionIndex) => drilldownOptionHtml(question, option, optionIndex))
      .join("");
    item.innerHTML = `
      <div class="row-between">
        <h4 class="drilldown-question-heading">Question ${index + 1}</h4>
        <span class="result-badge result-badge-${question.result}">${escapeHtml(
          RESULT_LABELS[question.result] || question.result
        )}</span>
      </div>
      <p class="drilldown-question-text">${escapeHtml(question.text)}</p>
      <ul class="drilldown-options">${options}</ul>`;
    list.appendChild(item);
  });
  const dialog = document.getElementById("drilldown");
  if (!dialog.open) dialog.showModal();
}

async function openDrilldown(participantId) {
  clearNotice();
  try {
    const data = await requestJson("GET", drilldownUrl(participantId));
    renderDrilldown(data);
  } catch (err) {
    showError(err.message);
  }
}

function closeDrilldown() {
  const dialog = document.getElementById("drilldown");
  if (dialog.open) dialog.close();
}

function filteredRoster(roster) {
  return rosterFilter === "all"
    ? roster
    : roster.filter((entry) => entry.status === rosterFilter);
}

function renderFilterCounts(roster) {
  const counts = { all: roster.length };
  for (const filter of ROSTER_FILTERS) {
    if (filter !== "all") counts[filter] = 0;
  }
  for (const entry of roster) {
    if (counts[entry.status] !== undefined) counts[entry.status] += 1;
  }
  for (const filter of ROSTER_FILTERS) {
    document.getElementById(`filter-count-${filter}`).textContent = String(
      counts[filter]
    );
  }
  for (const button of document.querySelectorAll("#roster-filters .filter-chip")) {
    const active = button.dataset.filter === rosterFilter;
    button.classList.toggle("filter-chip-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function renderPollResults(data) {
  const tally = data.tally || [];
  const container = document.getElementById("poll-live-tally");
  container.innerHTML = "";
  if (tally.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No poll questions to show.";
    container.appendChild(empty);
  }
  for (const [index, question] of tally.entries()) {
    const block = document.createElement("section");
    block.className = "poll-live-question";
    const rows = question.options
      .map((option) => {
        const share = question.total
          ? Math.round((option.count / question.total) * 100)
          : 0;
        return `
          <li class="poll-result-row">
            <span class="poll-result-label">${escapeHtml(option.text)}</span>
            <span class="poll-result-bar" aria-hidden="true">
              <span class="poll-result-fill" style="width:${share}%"></span>
            </span>
            <strong class="poll-result-count">${escapeHtml(option.count)}</strong>
          </li>`;
      })
      .join("");
    block.innerHTML = `
      <h4 class="question-heading">Question ${index + 1}</h4>
      <p>${escapeHtml(question.text)}</p>
      <ul class="poll-result-list">${rows}</ul>
      <p class="muted">${question.total} ${question.total === 1 ? "vote" : "votes"}</p>`;
    container.appendChild(block);
  }
  const totalVotes = tally.reduce((sum, question) => sum + question.total, 0);
  document.getElementById("poll-results-status").textContent =
    `${data.vote_count} ${data.vote_count === 1 ? "voter" : "voters"} · ` +
    `${totalVotes} ${totalVotes === 1 ? "vote" : "votes"} · ` +
    `results ${data.results_visible ? "visible to students" : "hidden from students"}`;
  const toggle = document.getElementById("toggle-poll-results");
  toggle.textContent = data.results_visible ? "Hide results" : "Reveal results";
  toggle.hidden = data.session.status !== "active" || reviewSession !== null;
}

function renderQnaResults(data) {
  const submissions = data.submissions || [];
  const controlsActive =
    data.session.status === "active" && reviewSession === null;
  const open = data.submissions_open !== false;
  document.getElementById("qna-results-status").textContent =
    `${submissions.length} ${submissions.length === 1 ? "question" : "questions"} received` +
    (controlsActive ? ` · submissions ${open ? "open" : "closed"}` : "");
  const toggle = document.getElementById("toggle-qna-submissions");
  toggle.textContent = open ? "Close submissions" : "Reopen submissions";
  toggle.hidden = !controlsActive;
  document.getElementById("qna-empty").hidden = submissions.length > 0;
  const list = document.getElementById("qna-submission-list");
  list.innerHTML = "";
  for (const submission of submissions) {
    const item = document.createElement("li");
    item.className = "qna-live-item";
    if (submission.answered) item.classList.add("is-answered");
    const name = submission.name
      ? `<p class="qna-live-name">${escapeHtml(submission.name)}</p>`
      : '<p class="qna-live-name muted">Anonymous</p>';
    const badges =
      (submission.answered
        ? '<span class="result-badge result-badge-correct">Answered</span>'
        : "") +
      (submission.blocked
        ? '<span class="result-badge result-badge-wrong">Device blocked</span>'
        : "");
    const likeCount = Number(submission.like_count || 0);
    const actions = controlsActive
      ? `<div class="qna-live-actions">
          <button type="button" data-qna-action="answered">
            ${submission.answered ? "Unmark answered" : "Mark answered"}
          </button>
          <button type="button" data-qna-action="block" ${submission.blocked ? "disabled" : ""}>
            Block device
          </button>
          <button type="button" class="danger" data-qna-action="delete">Delete</button>
        </div>`
      : "";
    item.innerHTML = `
      <div class="qna-live-meta">
        <span>Device ${escapeHtml(submission.device_reference)} ${badges}</span>
        <span>${escapeHtml(formatTimestamp(submission.submitted_at))}</span>
      </div>
      <p class="qna-live-text">${escapeHtml(submission.text)}</p>
      ${name}
      <p class="muted qna-like-count">${likeCount} ${likeCount === 1 ? "like" : "likes"}</p>
      ${actions}`;
    if (controlsActive) wireQnaSubmissionActions(item, submission);
    list.appendChild(item);
  }
}

async function qnaControl(method, url, body) {
  clearNotice();
  try {
    const data = await requestJson(method, url, body);
    lastDashboard = data;
    renderLiveResults(data);
  } catch (err) {
    showError(err.message);
  }
}

function wireQnaSubmissionActions(item, submission) {
  for (const button of item.querySelectorAll("[data-qna-action]")) {
    button.addEventListener("click", async () => {
      const action = button.dataset.qnaAction;
      const base = `/api/admin/qna/submissions/${submission.id}`;
      if (action === "answered") {
        await qnaControl("POST", `${base}/answered`, {
          answered: !submission.answered,
        });
        return;
      }
      if (action === "block") {
        const confirmed = await askConfirm({
          title: `Block device ${submission.device_reference}?`,
          message:
            "That device cannot send more questions in this Q&A. The block " +
            "ends with this run: a device reference is a browser cookie, not " +
            "an identity.",
          acceptLabel: "Block device",
        });
        if (!confirmed) return;
        await qnaControl("POST", `${base}/block`);
        return;
      }
      if (action === "delete") {
        const confirmed = await askConfirm({
          title: "Delete this question?",
          message:
            "It will be removed from the board and from this run's transcript.",
          acceptLabel: "Delete question",
        });
        if (!confirmed) return;
        await qnaControl("DELETE", base);
      }
    });
  }
}

function renderLiveResults(data) {
  const active = data.session !== null;
  document.getElementById("live-results").hidden = !active;
  const dashboardEmpty = document.getElementById("dashboard-empty");
  if (dashboardEmpty) dashboardEmpty.hidden = active;
  document.getElementById("dashboard-live-status").hidden =
    !active || reviewSession !== null;
  const idle = document.getElementById("session-idle");
  const liveView = document.getElementById("session-live");
  if (reviewSession !== null) {
    if (idle) idle.hidden = true;
    if (liveView) liveView.hidden = true;
  }
  if (!active) {
    document.getElementById("dashboard-title").textContent = "Classroom dashboard";
    document.getElementById("dashboard-meta").hidden = true;
    document.getElementById("poll-results").hidden = true;
    document.getElementById("qna-results").hidden = true;
    document.getElementById("quiz-results").hidden = false;
    document.getElementById("session-participation").hidden = false;
    rosterFilter = "all";
    closeDrilldown();
    if (reviewSession === null) loadSession();
    return;
  }

  document.getElementById("dashboard-title").textContent = data.session.title;
  const meta = document.getElementById("dashboard-meta");
  meta.hidden = reviewSession === null;
  if (reviewSession !== null) {
    meta.textContent =
      `Started ${formatTimestamp(reviewSession.started_at)} · Ended ` +
      `${formatTimestamp(reviewSession.ended_at)} · ` +
      `${reviewSession.participant_count} ${reviewSession.participant_count === 1 ? "student" : "students"}`;
  }

  const isPoll = data.session.type === "poll";
  const isQna = data.session.type === "qna";
  document.getElementById("poll-results").hidden = !isPoll;
  document.getElementById("qna-results").hidden = !isQna;
  document.getElementById("quiz-results").hidden = isPoll || isQna;
  document.getElementById("session-participation").hidden = isPoll || isQna;
  if (isPoll) {
    renderPollResults(data);
    return;
  }
  if (isQna) {
    renderQnaResults(data);
    return;
  }

  const questionCount = data.accuracy.length;
  const participantCount = data.roster.length;
  const submittedCount = data.leaderboard.length;
  const notStartedCount = data.roster.filter(
    (entry) => entry.status === "joined"
  const allowedStudents = Array.isArray(data.allowed_students)
    ? data.allowed_students
    : [];
  const membership = document.getElementById("live-roster-membership");
  const membershipKey = JSON.stringify(allowedStudents);
  if (membership.dataset.membership !== membershipKey) {
    membership.dataset.membership = membershipKey;
    const membershipList = document.getElementById(
      "live-roster-membership-list"
    );
    membershipList.innerHTML = "";
    for (const student of allowedStudents) {
      const item = document.createElement("li");
      item.textContent = student.name
        ? `${student.student_id} â€” ${student.name}`
        : student.student_id;
      membershipList.appendChild(item);
    }
  }
  document.getElementById("live-roster-membership-summary").textContent =
    `Current roster membership Â· ${allowedStudents.length} ${
      allowedStudents.length === 1 ? "student" : "students"
    }`;

  ).length;
  const inProgressCount = data.roster.filter(
    (entry) => entry.status === "in_progress"
  ).length;
  const correctCount = data.accuracy.reduce(
    (total, entry) => total + entry.correct_count,
    0
  );
  const answeredCount = data.accuracy.reduce(
    (total, entry) => total + entry.answered_count,
    0
  );
  const responseSlots = participantCount * questionCount;
  const incorrectCount = Math.max(0, answeredCount - correctCount);
  const unansweredCount = Math.max(0, responseSlots - answeredCount);
  const responseTotal = correctCount + incorrectCount + unansweredCount;
  const averageScore = submittedCount
    ? data.leaderboard.reduce((total, entry) => total + entry.score, 0) /
      submittedCount
    : null;
  const rosterTotal = data.session.roster_count || participantCount;

  document.getElementById("metric-participants").textContent = String(participantCount);
  document.getElementById("metric-roster-total").textContent = `of ${rosterTotal}`;
  document.getElementById("metric-not-started").textContent = String(notStartedCount);
  document.getElementById("metric-submitted").textContent = String(submittedCount);
  document.getElementById("metric-in-progress").textContent = String(inProgressCount);
  document.getElementById("metric-average-score").textContent =
    averageScore === null
      ? "—"
      : `${averageScore.toFixed(1)} / ${questionCount}`;

  document.getElementById("session-count-joined").textContent = String(participantCount);
  document.getElementById("session-count-in-progress").textContent =
    String(inProgressCount);
  document.getElementById("session-count-submitted").textContent =
    String(submittedCount);
  document.getElementById("session-count-total").textContent = rosterTotal
    ? `of ${rosterTotal} on the roster`
    : "";
  const submittedShare = participantCount
    ? (submittedCount / participantCount) * 100
    : 0;
  const progressFill = document.getElementById("session-progress-fill");
  progressFill.style.transform = `scaleX(${submittedShare / 100})`;
  progressFill.parentElement.setAttribute(
    "aria-label",
    `${submittedCount} of ${participantCount} joined students have submitted`
  );

  document.getElementById("outcomes-correct").textContent = String(correctCount);
  document.getElementById("outcomes-incorrect").textContent = String(incorrectCount);
  document.getElementById("outcomes-unanswered").textContent = String(unansweredCount);
  document.getElementById("outcomes-chart-total").textContent = String(responseTotal);
  document.getElementById("outcomes-total").textContent =
    `${responseTotal} ${responseTotal === 1 ? "response" : "responses"}`;
  const correctEnd = responseTotal ? (correctCount / responseTotal) * 100 : 0;
  const incorrectEnd = responseTotal
    ? correctEnd + (incorrectCount / responseTotal) * 100
    : 0;
  const outcomesChart = document.getElementById("outcomes-chart");
  outcomesChart.style.background = responseTotal
    ? `conic-gradient(#17795e 0 ${correctEnd}%, #b42318 ${correctEnd}% ${incorrectEnd}%, #c3d3e5 ${incorrectEnd}% 100%)`
    : "conic-gradient(#c3d3e5 0 100%)";
  outcomesChart.setAttribute(
    "aria-label",
    `Answer outcomes: ${correctCount} correct, ${incorrectCount} incorrect, ${unansweredCount} unanswered`
  );

  renderAccuracyChart(data.accuracy);
  renderFilterCounts(data.roster);

  const shown = filteredRoster(data.roster);
  const rosterBody = document.getElementById("roster-body");
  rosterBody.innerHTML = "";
  document.getElementById("roster-empty").hidden = shown.length > 0;
  document.getElementById("roster-table").hidden = shown.length === 0;
  document.getElementById("roster-empty").textContent = data.roster.length
    ? "No students match this filter."
    : "No participants yet.";
  const questionCount = data.accuracy.length;
  for (const entry of shown) {
    const row = document.createElement("tr");
    const label = STATUS_LABELS[entry.status] || entry.status;
    const score =
      entry.score === null ? "-" : `${entry.score}/${questionCount}`;
    row.innerHTML = `
      <td>${escapeHtml(entry.student_id)}</td>
      <td>${escapeHtml(entry.name)}</td>
      <td>${escapeHtml(formatTimestamp(entry.joined_at))}</td>
      <td>${escapeHtml(label)}</td>
      <td>${escapeHtml(score)}</td>`;
    wireParticipantRow(row, entry.id);
    rosterBody.appendChild(row);
  }

  const boardBody = document.getElementById("leaderboard-body");
  boardBody.innerHTML = "";
  document.getElementById("leaderboard-empty").hidden =
    data.leaderboard.length > 0;
  document.getElementById("leaderboard-table").hidden =
    data.leaderboard.length === 0;
  for (const entry of data.leaderboard) {
    const row = document.createElement("tr");
    const score = `${entry.score}/${questionCount}`;
    row.innerHTML = `
      <td>${escapeHtml(entry.rank)}</td>
      <td>${escapeHtml(entry.student_id)}</td>
      <td>${escapeHtml(entry.name)}</td>
      <td>${escapeHtml(score)}</td>
      <td>${escapeHtml(formatTimestamp(entry.submitted_at))}</td>`;
    wireParticipantRow(row, entry.id);
    boardBody.appendChild(row);
  }
}

async function loadLiveResults() {
  try {
    const data = await requestJson("GET", dashboardUrl());
    lastDashboard = data;
    renderLiveResults(data);
  } catch (err) {
    // Polling keeps the last good snapshot on a transient failure.
  }
}

function startLivePolling() {
  if (liveTimer !== null) return;
  loadLiveResults();
  liveTimer = setInterval(loadLiveResults, POLL_INTERVAL_MS);
}

function stopLivePolling() {
  if (liveTimer === null) return;
  clearInterval(liveTimer);
  liveTimer = null;
}

function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let value = n / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = value >= 10 ? 1 : 2;
  return `${value.toFixed(digits)} ${units[unit]}`;
}

async function loadFileLimit() {
  const el = document.getElementById("file-upload-limit");
  if (!el) return;
  try {
    const data = await requestJson("GET", "/api/admin/files/limit");
    el.textContent = `Maximum ${data.max_mb} MB per file.`;
  } catch (err) {
    el.textContent = "Upload limit unavailable.";
  }
}

async function loadFiles() {
  try {
    await loadFileLimit();
    const data = await requestJson("GET", "/api/admin/files");
    renderFiles(data);
  } catch (err) {
    showError(err.message);
  }
}

function renderFiles(files) {
  const body = document.getElementById("files-body");
  const empty = document.getElementById("files-empty");
  const table = document.getElementById("files-table");
  if (!body) return;
  body.innerHTML = "";
  const has = Array.isArray(files) && files.length > 0;
  if (empty) empty.hidden = has;
  if (table) table.hidden = !has;
  for (const file of files) {
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>${escapeHtml(file.title || "")}</td>
      <td>${escapeHtml(file.description || "")}</td>
      <td>${escapeHtml(formatBytes(file.size_bytes))}</td>
      <td>${escapeHtml(formatTimestamp(file.uploaded_at))}</td>
      <td class="file-actions">
        <a href="${escapeHtml(file.download_url)}" download>Download</a>
        <button type="button" class="danger" data-file-delete="${file.id}">Delete</button>
      </td>`;
    const del = row.querySelector("[data-file-delete]");
    del.addEventListener("click", () => deleteFile(file));
    body.appendChild(row);
  }
}

async function deleteFile(file) {
  const confirmed = await askConfirm({
    title: `Delete "${file.title || file.original_name || "this file"}"?`,
    message: "Students will no longer be able to download it. This cannot be undone.",
    acceptLabel: "Delete file",
  });
  if (!confirmed) return;
  clearNotice();
  try {
    await requestJson("DELETE", `/api/admin/files/${file.id}`, {});
    await loadFiles();
  } catch (err) {
    showError(err.message);
  }
}

async function uploadFile(event) {
  event.preventDefault();
  clearNotice();
  const errorEl = document.getElementById("file-upload-error");
  const button = document.getElementById("file-upload-button");
  const input = document.getElementById("file-input");
  const title = document.getElementById("file-title");
  const description = document.getElementById("file-description");
  if (errorEl) { errorEl.hidden = true; errorEl.textContent = ""; }
  if (!input || !input.files || !input.files[0]) {
    if (errorEl) { errorEl.textContent = "Choose a file to upload."; errorEl.hidden = false; }
    return;
  }
  const formData = new FormData();
  formData.append("file", input.files[0]);
  if (title && title.value.trim()) formData.append("title", title.value.trim());
  if (description && description.value.trim()) formData.append("description", description.value.trim());
  if (button) button.disabled = true;
  try {
    const response = await fetch("/api/admin/files", { method: "POST", body: formData });
    if (!response.ok) {
      let detail = "Upload failed.";
      try {
        const body = await response.json();
        detail = typeof body.detail === "string" ? body.detail : (body.detail?.message || detail);
      } catch (_e) {}
      throw new Error(detail);
    }
    input.value = "";
    if (title) title.value = "";
    if (description) description.value = "";
    await loadFiles();
    showSuccess("File uploaded.");
  } catch (err) {
    if (errorEl) { errorEl.textContent = err.message; errorEl.hidden = false; }
    else showError(err.message);
  } finally {
    if (button) button.disabled = false;
  }
}

async function loadHistory() {
  try {
    const suffix = historyFilter === "all" ? "" : `?type=${encodeURIComponent(historyFilter)}`;
    const data = await requestJson("GET", `/api/admin/sessions/history${suffix}`);
    renderHistory(data);
  } catch (err) {
    showError(err.message);
  }
}

function renderHistory(sessions) {
  const list = document.getElementById("history-body");
  document.getElementById("history-empty").hidden = sessions.length > 0;
  document.getElementById("history-table").hidden = sessions.length === 0;
  list.innerHTML = "";
  for (const session of sessions) {
    const row = document.createElement("tr");
    const status = session.status === "active" ? "Active" : "Ended";
    const typeLabel = session.type === "qna" ? "Q&A" : session.type === "poll" ? "Poll" : "Quiz";
    const download = document.createElement("a");
    download.href = `/api/admin/sessions/${session.id}/export.csv`;
    download.download = "";
    download.textContent = "Download";
    const openButton = document.createElement("button");
    openButton.type = "button";
    openButton.textContent = "Open";
    openButton.addEventListener("click", () => openHistorySession(session));
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.textContent = "Delete";
    deleteButton.disabled = session.status !== "ended";
    deleteButton.addEventListener("click", () => deleteHistorySession(session));
    row.innerHTML = `
      <td>${escapeHtml(session.title)}</td>
      <td><span class="activity-type-badge">${escapeHtml(typeLabel)}</span></td>
      <td>${escapeHtml(formatTimestamp(session.started_at))}</td>
      <td>${escapeHtml(formatTimestamp(session.ended_at))}</td>
      <td>${escapeHtml(session.participant_count)}</td>
      <td>${escapeHtml(status)}</td>`;
    const actions = document.createElement("td");
    actions.className = "history-actions";
    actions.append(openButton, download, deleteButton);
    row.appendChild(actions);
    list.appendChild(row);
  }
}

async function openHistorySession(session) {
  clearNotice();
  reviewSession = session;
  stopLivePolling();
  try {
    const data = await requestJson("GET", dashboardUrl());
    lastDashboard = data;
    renderLiveResults(data);
    showTab("dashboard");
  } catch (err) {
    reviewSession = null;
    showError(err.message);
  }
}

function closeReview() {
  reviewSession = null;
  document.getElementById("dashboard-meta").hidden = true;
  loadSession();
  startLivePolling();
}

async function deleteHistorySession(session) {
  const confirmed = await askConfirm({
    title: `Delete the "${session.title}" session?`,
    message: `Results from ${formatTimestamp(
      session.started_at
    )} will be removed. This cannot be undone.`,
    acceptLabel: "Delete session",
  });
  if (!confirmed) return;
  clearNotice();
  try {
    await requestJson("DELETE", `/api/admin/sessions/${session.id}`, {});
    if (reviewSession !== null && reviewSession.id === session.id) {
      closeReview();
    }
    await loadHistory();
  } catch (err) {
    showError(err.message);
  }
}

function setRosterNote(text, tone) {
  const note = document.getElementById("roster-file-note");
  note.textContent = text;
  note.classList.toggle("field-note-error", tone === "error");
}

function setSessionStartError(message) {
  const element = document.getElementById("session-start-error");
  element.textContent = message || "";
  element.hidden = !message;
}

function storeRoster(text) {
  lastRosterText = text;
  try {
    localStorage.setItem(ROSTER_STORAGE_KEY, text);
  } catch (err) {
    // The browser may refuse storage; the roster still works for this session.
  }
  showLastRosterOption();
}

function readStoredRoster() {
  try {
    return localStorage.getItem(ROSTER_STORAGE_KEY);
  } catch (err) {
    return null;
  }
}

function showLastRosterOption() {
  if (lastRosterText === null) lastRosterText = readStoredRoster();
  document.getElementById("use-last-roster-button").hidden = !lastRosterText;
}

async function startSession() {
  clearNotice();
  setSessionStartError("");
  const quizId = Number(document.getElementById("session-quiz-select").value);
  const source = document.getElementById("session-roster-source").value;
  const payload = { quiz_id: quizId };
  let uploadedCsv = null;
  if (source === "upload") {
    uploadedCsv = pendingRosterText;
    if (!uploadedCsv) {
      const file = document.getElementById("session-roster-file").files[0];
      if (!file) {
        setSessionStartError(
          "Choose a CSV of student IDs, or select the last roster."
        );
        return;
      }
      try {
        uploadedCsv = await file.text();
      } catch (err) {
        setSessionStartError(
          "Could not read that file. Choose a CSV of student IDs."
        );
        return;
      }
    }
    if (rosterIdCount(uploadedCsv) === 0) {
      setSessionStartError(
        "Choose a CSV of student IDs, or select the last roster."
      );
      return;
    }
    try {
      csvText = await file.text();
    } catch (err) {
      setSessionStartError("Could not read that file. Choose a CSV of student IDs.");
      return;
    }
  }
  if (rosterIdCount(csvText) === 0) {
    setSessionStartError(
      "That list has no student IDs. Use one ID per row, with an optional header."
    );
    return;
  }
  try {
    await postJson("/api/admin/sessions", { quiz_id: quizId, csv_text: csvText });
    storeRoster(csvText);
    pendingRosterText = null;
    document.getElementById("session-roster-file").value = "";
    setRosterNote(DEFAULT_ROSTER_NOTE);
    await loadSession();
    document.getElementById("session-qr-dialog").showModal();
    await loadLiveResults();
  } catch (err) {
    if (err.errors && err.errors.length) {
      setSessionStartError(err.errors.map((error) => error.message).join(" "));
    document.getElementById("save-uploaded-roster").checked = false;
    document.getElementById("session-roster-name").value = "";
    renderSessionRosterSource();
    if (payload.save_roster_name) await loadRosters();
    } else {
      setSessionStartError(err.message);
    }
  }
}

async function startQna() {
  const error = document.getElementById("qna-start-error");
  error.hidden = true;
  error.textContent = "";
  clearNotice();
  const title = document.getElementById("qna-title-input").value;
  try {
    await postJson("/api/admin/qna/start", { title });
    document.getElementById("qna-title-input").value = "";
    showTab("dashboard");
    await loadLibrary();
    await loadSession();
    await loadLiveResults();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function stopSession() {
  const isPoll = lastDashboard !== null && lastDashboard.type === "poll";
  const isQna = lastDashboard !== null && lastDashboard.type === "qna";
  const confirmed = await askConfirm({
    title: isPoll
      ? "Stop this poll?"
      : isQna
        ? "Stop this Q&A?"
        : "Stop this session?",
    message: isPoll
      ? "Voting will close. The final tally stays visible to students."
      : isQna
        ? "Submissions will close. The questions stay in history."
        : "Students who have not submitted will see that the session has ended.",
    acceptLabel: isPoll ? "Stop poll" : isQna ? "Stop Q&A" : "Stop session",
  });
  if (!confirmed) return;
  clearNotice();
  try {
    await postJson("/api/admin/sessions/stop", {});
    await loadSession();
    await loadLiveResults();
  } catch (err) {
    showError(err.message);
  }
}

async function showDashboardIfLoggedIn() {
  const response = await fetch("/api/admin/me");
  if (!response.ok) return false;
  const data = await response.json();
  document.getElementById("whoami").textContent = data.username;
  show("dashboard");
  showLastRosterOption();
  await loadLibrary();
  await loadSession();
  startLivePolling();
  await loadLiveResults();
  await loadHistory();
  showTab("dashboard");
  return true;
}

async function boot() {
  clearNotice();
  showLastRosterOption();
  const state = await (await fetch("/api/admin/setup-state")).json();
  if (!state.setup_complete) {
    show("setup");
    return;
  }
  if (!(await showDashboardIfLoggedIn())) show("login");
}

wireForm("setup-form", "/api/admin/setup", boot);

wireForm("login-form", "/api/admin/login", showDashboardIfLoggedIn);

wireForm("change-password-form", "/api/admin/change-password", () => {
  stopLivePolling();
  draftDirty = false;
  show("login");
  showSuccess("Password changed. Please log in again.");
});

document.getElementById("logout-button").addEventListener("click", async () => {
  clearNotice();
  await postJson("/api/admin/logout", {});
  stopLivePolling();
  draftDirty = false;
  show("login");
  showSuccess("Signed out.");
});

for (const button of document.querySelectorAll("#tab-bar .tab")) {
  button.addEventListener("click", async () => {
    if (draftDirty && button.dataset.tab !== "library") {
      const discard = await askConfirm({
        title: "Discard unsaved changes?",
        message: "Your edits to this quiz have not been saved.",
        acceptLabel: "Discard changes",
      });
      if (!discard) return;
      closeEditor();
    }
    showTab(button.dataset.tab);
    if (button.dataset.tab === "dashboard") {
      if (reviewSession !== null) openHistorySession(reviewSession);
      else { loadSession(); loadLiveResults(); }
    } else if (button.dataset.tab === "history") {
      loadHistory();
    } else if (button.dataset.tab === "files") {
      loadFiles();
    }
  });
}
    } else if (button.dataset.tab === "rosters") {
      loadRosters();

document
  .getElementById("file-upload-form")
  .addEventListener("submit", uploadFile);

document
  .getElementById("roster-template-button")
  .addEventListener("click", () => {
    const link = document.createElement("a");
    link.href = "/static/student-ids-template.csv";
    link.download = "student-ids-template.csv";
    link.click();
  });

document
  .getElementById("start-session-button")
  .addEventListener("click", startSession);

document
  .getElementById("start-qna-button")
  .addEventListener("click", startQna);

document
  .getElementById("stop-session-button")
  .addEventListener("click", stopSession);

document
  .getElementById("toggle-poll-results")
  .addEventListener("click", async () => {
    if (
      !lastDashboard ||
      lastDashboard.type !== "poll" ||
      lastDashboard.session.status !== "active" ||
      reviewSession !== null
    ) {
      return;
    }
    clearNotice();
    try {
      const data = await postJson("/api/admin/polls/results", {
        visible: !lastDashboard.results_visible,
      });
      lastDashboard = data;
      renderLiveResults(data);
    } catch (err) {
      showError(err.message);
    }
  });

document
  .getElementById("toggle-qna-submissions")
  .addEventListener("click", () => {
    if (
      !lastDashboard ||
      lastDashboard.type !== "qna" ||
      lastDashboard.session.status !== "active" ||
      reviewSession !== null
    ) {
      return;
    }
    qnaControl("POST", "/api/admin/qna/submissions", {
      open: lastDashboard.submissions_open === false,
    });
  });

document.getElementById("session-qr-open").addEventListener("click", () => {
  document.getElementById("session-qr-dialog").showModal();
});

document.getElementById("session-qr-close").addEventListener("click", () => {
  document.getElementById("session-qr-dialog").close();
});

document
  .getElementById("drilldown-close-button")
  .addEventListener("click", closeDrilldown);



document.getElementById("new-quiz-button").addEventListener("click", () => {
  openEditor(null, "quiz");
});

document.getElementById("empty-new-quiz-button").addEventListener("click", () => {
document
  .getElementById("roster-create-button")
  .addEventListener("click", () => openRosterEditor());

document
  .getElementById("roster-cancel-button")
  .addEventListener("click", closeRosterEditor);

document
  .getElementById("preview-roster-button")
  .addEventListener("click", previewRosterCsv);
  openEditor(null, "quiz");
document
  .getElementById("roster-csv-text")
  .addEventListener("input", () => {
    rosterPreviewText = null;
    document.getElementById("roster-csv-preview").hidden = true;
    setRosterEditorError("");
  });

document
  .getElementById("roster-csv-file")
  .addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      document.getElementById("roster-csv-text").value = await file.text();
      rosterPreviewText = null;
      await previewRosterCsv();
    } catch (error) {
      setRosterEditorError(
        "Could not read that file. Choose a CSV of student IDs and optional names."
      );
    }
  });

document
  .getElementById("roster-editor-form")
  .addEventListener("submit", async (event) => {
    event.preventDefault();
    const csvText = document.getElementById("roster-csv-text").value;
    if (rosterPreviewText !== csvText) {
      setRosterEditorError("Preview the current roster before saving.");
      return;
    }
    const payload = {
      name: document.getElementById("roster-name").value.trim(),
      csv_text: csvText,
    };
    try {
      await requestJson(
        rosterDraftId === null ? "POST" : "PUT",
        rosterDraftId === null
          ? "/api/admin/rosters"
          : `/api/admin/rosters/${rosterDraftId}`,
        payload
      );
      closeRosterEditor();
      await loadRosters();
      showSuccess("Roster saved.");
    } catch (error) {
      setRosterEditorError(error.message, error.errors || []);
    }
  });
});

const newPollBtn = document.getElementById("new-poll-button");
if (newPollBtn) newPollBtn.addEventListener("click", () => openEditor(null, "poll"));
const emptyNewPollBtn = document.getElementById("empty-new-poll-button");
if (emptyNewPollBtn) emptyNewPollBtn.addEventListener("click", () => openEditor(null, "poll"));

for (const button of document.querySelectorAll("[data-history-filter]")) {
  button.addEventListener("click", () => {
    historyFilter = button.dataset.historyFilter;
    for (const b of document.querySelectorAll("[data-history-filter]")) {
      const active = b.dataset.historyFilter === historyFilter;
      b.classList.toggle("filter-chip-active", active);
      b.setAttribute("aria-pressed", active ? "true" : "false");
    }
    loadHistory();
  });
}

for (const button of document.querySelectorAll("[data-library-filter]")) {
  button.addEventListener("click", () => {
    libraryFilter = button.dataset.libraryFilter;
    for (const b of document.querySelectorAll("[data-library-filter]")) {
      const active = b.dataset.libraryFilter === libraryFilter;
      b.classList.toggle("filter-chip-active", active);
      b.setAttribute("aria-pressed", active ? "true" : "false");
    }
    renderLibrary();
  });
}

document.getElementById("add-question-button").addEventListener("click", () => {
  draft.questions.push(newQuestion(draftType()));
  markDraftDirty();
  renderEditor(`questions[${draft.questions.length - 1}].text`);
});

document.getElementById("import-csv-button").addEventListener("click", () => {
  document.getElementById("quiz-csv-file").click();
});

document
  .getElementById("download-csv-template-button")
  .addEventListener("click", downloadQuizCsvTemplate);

document
  .getElementById("quiz-csv-file")
  .addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (file) await importQuizCsv(file);
    event.target.value = "";
  });

document.getElementById("cancel-quiz-button").addEventListener("click", () => {
  requestCloseEditor();
});

document
  .getElementById("preview-quiz-button")
  .addEventListener("click", previewDraft);

document
  .getElementById("start-draft-poll-button")
  .addEventListener("click", startDraftPoll);

document
  .getElementById("quiz-editor-form")
  .addEventListener("submit", (event) => {
    event.preventDefault();
    saveQuiz();
  });

document.getElementById("quiz-editor").addEventListener("input", (event) => {
  const field = event.target.dataset.field;
  if (!field || !draft) return;
  setDraftValue(field, event.target.value);
  markDraftDirty();
});

document.getElementById("quiz-editor").addEventListener("change", (event) => {
  if (event.target.dataset.action !== "mark-correct" || !draft) return;
  const questionIndex = Number(event.target.dataset.questionIndex);
  const optionIndex = Number(event.target.dataset.optionIndex);
  draft.questions[questionIndex].options.forEach((option, index) => {
    option.correct = index === optionIndex;
  });
  markDraftDirty();
});

document
  .getElementById("quiz-editor")
  .addEventListener("click", handleEditorClick);

document
  .getElementById("session-roster-file")
  .addEventListener("change", async (event) => {
    const file = event.target.files[0];
    setSessionStartError("");
    if (!file) {
      pendingRosterText = null;
      setRosterNote(DEFAULT_ROSTER_NOTE);
      return;
    }
    try {
      const text = await file.text();
      pendingRosterText = text;
      const count = rosterIdCount(text);
      setRosterNote(
        `${file.name} · ${count} student ${count === 1 ? "ID" : "IDs"}`
      );
    } catch (err) {
      pendingRosterText = null;
      setRosterNote(
        "Could not read that file. Choose a CSV of student IDs.",
        "error"
      );
    }
  });

document
  .getElementById("use-last-roster-button")
  .addEventListener("click", () => {
    if (lastRosterText === null) lastRosterText = readStoredRoster();
    if (!lastRosterText) {
      showLastRosterOption();
      return;
    }
    pendingRosterText = lastRosterText;
    document.getElementById("session-roster-file").value = "";
    const count = rosterIdCount(lastRosterText);
    setSessionStartError("");
    setRosterNote(
      `Using the last roster · ${count} student ${count === 1 ? "ID" : "IDs"}`
    );
  });

document.getElementById("session-copy-url").addEventListener("click", () => {
  const url = document.getElementById("session-join-url").textContent;
document
  .getElementById("session-roster-source")
  .addEventListener("change", () => {
    setSessionStartError("");
    renderSessionRosterSource();
  });

document
  .getElementById("save-uploaded-roster")
  .addEventListener("change", renderSessionRosterSource);

  if (!url) return;
  const button = document.getElementById("session-copy-url");
  if (copyText(url)) {
    button.textContent = "Copied";
    button.classList.add("is-copied");
    setTimeout(() => {
      button.textContent = "Copy link";
      button.classList.remove("is-copied");
    }, 2000);
  } else {
    showError("Could not copy the link. Select the address and copy it by hand.");
  }
});

for (const button of document.querySelectorAll("#roster-filters .filter-chip")) {
  button.addEventListener("click", () => {
    rosterFilter = button.dataset.filter;
    if (lastDashboard) renderLiveResults(lastDashboard);
    else loadLiveResults();
  });
}

document
  .getElementById("confirm-cancel")
  .addEventListener("click", () => resolveConfirm(false));

document
  .getElementById("confirm-accept")
  .addEventListener("click", () => resolveConfirm(true));

const confirmDialog = document.getElementById("confirm-dialog");
confirmDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  resolveConfirm(false);
});
confirmDialog.addEventListener("close", () => {
  if (confirmResolve !== null) resolveConfirm(false);
});

document
  .getElementById("error-message-close")
  .addEventListener("click", clearNotice);

window.addEventListener("beforeunload", (event) => {
  if (!draftDirty) return;
  event.preventDefault();
  event.returnValue = "";
});

boot();
