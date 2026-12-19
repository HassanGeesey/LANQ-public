const MESSAGES = {
  no_quiz: "No activity running. Your teacher hasn't started anything yet.",
  ended: "This session has ended. Your teacher stopped the quiz.",
  submitted: "You have already submitted.",
  submittedSuccess: "Submitted successfully.",
  expired: "Time's up. Your saved answers were submitted.",
  left: "You left the LAN. Ask your teacher to restart the quiz.",
  unavailable: "This activity is no longer available. Reload the page.",
  poll_ended: "This poll has ended.",
  qna_ended: "Q&A closed. Your teacher has ended this Q&A.",
};

const HEARTBEAT_INTERVAL_MS = 10000;
const WAIT_POLL_INTERVAL_MS = 4000;
let justSubmitted = false;
let savedAnswers = {};
let countdownTimer = null;
let heartbeatTimer = null;
let waitTimer = null;
let pollTimer = null;
let pollStateTimer = null;
let qnaStateTimer = null;
let qnaBoardTimer = null;
let qnaOpen = true;
let qnaWasLive = false;
let qnaDraftOpen = false;
let submitResolve = null;
let activeSaves = 0;
let saveWaiters = [];
const previewQuizId = (() => {
  const params = new URLSearchParams(window.location.search);
  const raw = params.get("preview");
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) ? parsed : null;
})();

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showFileLibrary(show) {
  const el = document.getElementById("file-library");
  if (!el) return;
  el.hidden = !show;
  if (show && typeof window.loadFileLibrary === "function") {
    window.loadFileLibrary();
  }
}

function showMessage(text, score, questionCount) {
  stopCountdown();
  stopHeartbeat();
  stopWaiting();
  stopPollTimers();
  stopQnaTimer();
  hideQuizStatus();
  document.getElementById("join-view").hidden = true;
  document.getElementById("poll-view").hidden = true;
  document.getElementById("qna-view").hidden = true;
  document.getElementById("quiz-view").hidden = true;
  const el = document.getElementById("state-message");
  el.hidden = false;
  if (text === MESSAGES.expired) {
    el.className = "receipt";
    const scoreText =
      score !== undefined && questionCount !== undefined
        ? ` Score: ${score}/${questionCount}.`
        : "";
    el.innerHTML =
      '<div class="receipt-stamp">Time&#39;s up</div>' +
      '<p class="receipt-text">Your time ran out, so your saved answers were submitted.' +
      escapeHtml(scoreText) +
      "</p>" +
      '<p class="receipt-note">You may close this page. Your teacher has the record.</p>';
  } else if (text === MESSAGES.submittedSuccess) {
    el.className = "receipt";
    const scoreValue =
      score !== undefined && questionCount !== undefined
        ? `${score}/${questionCount}`
        : score !== undefined
          ? String(score)
          : null;
    const scoreHtml =
      scoreValue !== null
        ? '<p class="receipt-score">Score: <strong>' +
          escapeHtml(scoreValue) +
          "</strong></p>"
        : "";
    el.innerHTML =
      '<div class="receipt-stamp">Recorded</div>' +
      '<p class="receipt-text">Your answers have been submitted.</p>' +
      scoreHtml +
      '<p class="receipt-note">You may close this page. Your teacher has the record.</p>';
  } else {
    el.className = "state-message";
    el.textContent = text;
  }
  showFileLibrary(text === MESSAGES.no_quiz);
  if (text === MESSAGES.no_quiz) startWaiting();
}

function showJoin(errorText) {
  stopCountdown();
  stopHeartbeat();
  stopWaiting();
  stopPollTimers();
  stopQnaTimer();
  hideQuizStatus();
  showFileLibrary(false);
  document.getElementById("state-message").hidden = true;
  document.getElementById("quiz-view").hidden = true;
  document.getElementById("poll-view").hidden = true;
  document.getElementById("qna-view").hidden = true;
  document.getElementById("join-view").hidden = false;
  showJoinError(errorText);
}

function showJoinError(errorText) {
  const element = document.getElementById("join-error");
  element.textContent = errorText || "";
  element.hidden = !errorText;
}

function showQuiz() {
  stopWaiting();
  stopPollTimers();
  showFileLibrary(false);
  document.getElementById("state-message").hidden = true;
  document.getElementById("join-view").hidden = true;
  document.getElementById("poll-view").hidden = true;
  document.getElementById("quiz-view").hidden = false;
  document.getElementById("quiz-status").hidden = false;
}

function showPoll() {
  stopWaiting();
  stopHeartbeat();
  stopCountdown();
  showFileLibrary(false);
  document.getElementById("state-message").hidden = true;
  document.getElementById("join-view").hidden = true;
  document.getElementById("quiz-view").hidden = true;
  document.getElementById("poll-view").hidden = false;
}

function showQna() {
  stopWaiting();
  stopHeartbeat();
  stopCountdown();
  stopPollTimers();
  showFileLibrary(false);
  document.getElementById("state-message").hidden = true;
  document.getElementById("join-view").hidden = true;
  document.getElementById("poll-view").hidden = true;
  document.getElementById("quiz-view").hidden = true;
  document.getElementById("qna-view").hidden = false;
}

function hideQuizStatus() {
  const status = document.getElementById("quiz-status");
  if (status) status.hidden = true;
}

function setSaveStatus(state, text) {
  const status = document.getElementById("save-status");
  if (!status) return;
  status.dataset.state = state;
  document.getElementById("save-status-text").textContent = text;
}

function updateProgress() {
  const progress = document.getElementById("quiz-progress");
  if (!progress) return;
  const total = document.querySelectorAll("#quiz-questions .question").length;
  const answered = new Set(Object.keys(savedAnswers)).size;
  progress.textContent = `${answered} of ${total} answered`;
}

function stopWaiting() {
  if (waitTimer !== null) {
    clearInterval(waitTimer);
    waitTimer = null;
  }
}

function startWaiting() {
  if (waitTimer !== null) return;
  waitTimer = setInterval(() => {
    refresh();
  }, WAIT_POLL_INTERVAL_MS);
}

function stopPollTimers() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (pollStateTimer !== null) {
    clearInterval(pollStateTimer);
    pollStateTimer = null;
  }
}

function startPollTallyPolling() {
  if (pollTimer !== null) return;
  pollTimer = setInterval(() => {
    renderPoll();
  }, WAIT_POLL_INTERVAL_MS);
}

function startPollStatePolling() {
  if (pollStateTimer !== null) return;
  pollStateTimer = setInterval(async () => {
    try {
      const response = await fetch("/api/student/state");
      if (!response.ok) return;
      const state = (await response.json()).state;
      if (state !== "poll") {
        stopPollTimers();
        await refresh();
      }
    } catch (err) {
      return;
    }
  }, WAIT_POLL_INTERVAL_MS);
}

function stopQnaTimer() {
  if (qnaStateTimer !== null) {
    clearInterval(qnaStateTimer);
    qnaStateTimer = null;
  }
  if (qnaBoardTimer !== null) {
    clearInterval(qnaBoardTimer);
    qnaBoardTimer = null;
  }
}

function startQnaStatePolling() {
  if (qnaStateTimer !== null) return;
  qnaStateTimer = setInterval(async () => {
    try {
      const response = await fetch("/api/student/state");
      if (!response.ok) return;
      const state = (await response.json()).state;
      const expected = qnaOpen ? "qna" : "qna_closed";
      if (state !== expected) {
        stopQnaTimer();
        await refresh();
      }
    } catch (err) {
      return;
    }
  }, WAIT_POLL_INTERVAL_MS);
}

function startQnaBoardPolling() {
  if (qnaBoardTimer !== null) return;
  qnaBoardTimer = setInterval(() => {
    loadQnaBoard();
  }, WAIT_POLL_INTERVAL_MS);
}

function stopCountdown() {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
  const timer = document.getElementById("quiz-timer");
  if (timer) timer.hidden = true;
}

function stopHeartbeat() {
  if (heartbeatTimer !== null) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

function startHeartbeat() {
  if (heartbeatTimer !== null) return;
  heartbeatTimer = setInterval(async () => {
    try {
      const response = await fetch("/api/student/state");
      if (!response.ok) return;
      const state = (await response.json()).state;
      if (state === "quiz") return;
      stopHeartbeat();
      await refresh();
    } catch (err) {
      return;
    }
  }, HEARTBEAT_INTERVAL_MS);
}

function disableQuizControls() {
  document.querySelectorAll("#quiz-view input, #quiz-view button").forEach((input) => {
    input.disabled = true;
  });
}

function startCountdown(deadline, serverTime) {
  const timer = document.getElementById("quiz-timer");
  const value = document.getElementById("quiz-timer-value");
  // Server-provided time reference corrects device clock skew.
  const skew = Date.parse(serverTime) - Date.now();
  const target = Date.parse(deadline) - skew;

  function render() {
    const remaining = target - Date.now();
    timer.classList.toggle("urgent", remaining > 0 && remaining <= 60000);
    if (remaining <= 0) {
      value.textContent = "0:00";
      stopCountdown();
      disableQuizControls();
      refresh();
      return;
    }
    const totalSeconds = Math.ceil(remaining / 1000);
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    value.textContent = `${minutes}:${String(seconds).padStart(2, "0")}`;
  }

  stopCountdown();
  timer.hidden = false;
  render();
  countdownTimer = setInterval(render, 500);
}

function detailMessage(body) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail.message === "string") {
    const messages = (detail.errors || []).map((error) => error.message);
    return [detail.message, ...messages].join(" ");
  }
  return "Join failed. Please try again.";
}

async function renderQuizBody(quiz, { preview = false } = {}) {
  const saved = quiz.answers || {};
  savedAnswers = saved;
  document.getElementById("quiz-title").textContent = quiz.title;
  const list = document.getElementById("quiz-questions");
  list.innerHTML = "";
  quiz.questions.forEach((question, index) => {
    const item = document.createElement("li");
    item.className = "question";
    const options = question.options
      .map((option, optionIndex) => {
        const checked = saved[String(question.id)] === optionIndex ? " checked" : "";
        return `<li><label class="option"><input type="radio" ` +
          `name="question-${question.id}" data-question="${question.id}" ` +
          `data-position="${optionIndex}"${checked}><span>${escapeHtml(option)}</span></label></li>`;
      })
      .join("");
    item.innerHTML = `
      <h3 class="question-heading">Question ${index + 1}</h3>
      <p>${escapeHtml(question.text)}</p>
      <ol class="options student-options">${options}</ol>`;
    list.appendChild(item);
  });
  showQuiz();
  updateProgress();
  setSaveStatus("saved", "Saved");
  if (preview) {
    hideQuizStatus();
    disableQuizControls();
    document.getElementById("submit-quiz").hidden = true;
    return;
  }
  document.getElementById("submit-quiz").hidden = false;
  if (quiz.deadline && quiz.server_time) {
    startCountdown(quiz.deadline, quiz.server_time);
  }
}

function renderPollTally(tally) {
  const container = document.getElementById("poll-tally");
  container.innerHTML = "";
  tally.forEach((question, index) => {
    const total = question.total || 0;
    const block = document.createElement("section");
    block.className = "poll-tally-question";
    const rows = question.options
      .map((option) => {
        const share = total ? Math.round((option.count / total) * 100) : 0;
        return (
          '<li class="poll-result-row">' +
          '<span class="poll-result-label">' +
          escapeHtml(option.text) +
          "</span>" +
          '<span class="poll-result-bar" aria-hidden="true">' +
          `<span class="poll-result-fill" style="width:${share}%"></span>` +
          "</span>" +
          `<strong class="poll-result-count">${escapeHtml(String(option.count))}</strong>` +
          "</li>"
        );
      })
      .join("");
    block.innerHTML =
      `<h3 class="question-heading">Question ${index + 1}</h3>` +
      `<p>${escapeHtml(question.text)}</p>` +
      `<ul class="poll-result-list">${rows}</ul>` +
      `<p class="muted">${total} ${total === 1 ? "vote" : "votes"}</p>`;
    container.appendChild(block);
  });
}

function renderPollBody(poll) {
  showPoll();
  document.getElementById("poll-title").textContent = poll.title;
  document.getElementById("poll-error").hidden = true;
  const form = document.getElementById("poll-form");
  const tally = document.getElementById("poll-tally");
  const counted = document.getElementById("poll-counted");
  const status = document.getElementById("poll-status");
  const voting = poll.status === "active" && !poll.voted;

  if (voting) {
    stopPollTimers();
    document.getElementById("poll-questions").innerHTML = "";
    poll.questions.forEach((question, index) => {
      const item = document.createElement("li");
      item.className = "question";
      const options = question.options
        .map(
          (option, optionIndex) =>
            `<li><label class="option"><input type="radio" ` +
            `name="poll-question-${question.id}" data-question="${question.id}" ` +
            `data-position="${optionIndex}"><span>${escapeHtml(option)}</span></label></li>`
        )
        .join("");
      item.innerHTML = `
        <h3 class="question-heading">Question ${index + 1}</h3>
        <p>${escapeHtml(question.text)}</p>
        <ol class="options student-options">${options}</ol>`;
      document.getElementById("poll-questions").appendChild(item);
    });
    form.hidden = false;
    tally.hidden = true;
    counted.hidden = true;
    status.textContent = "Choose your answers, then submit once. Votes cannot be changed.";
    startPollStatePolling();
    return;
  }

  form.hidden = true;
  if (poll.results_visible && poll.tally) {
    renderPollTally(poll.tally);
    tally.hidden = false;
    counted.hidden = true;
  } else {
    tally.hidden = true;
    counted.hidden = false;
  }
  if (poll.status === "ended") {
    status.textContent = "This poll has ended. The final tally is below.";
    stopPollTimers();
  } else {
    status.textContent = "";
    startPollTallyPolling();
  }
}

async function renderPoll() {
  let response;
  try {
    response = await fetch("/api/student/poll");
  } catch (err) {
    return;
  }
  if (!response.ok) {
    await refresh();
    return;
  }
  renderPollBody(await response.json());
}

function updateQnaCounter() {
  const text = document.getElementById("qna-text");
  const counter = document.getElementById("qna-counter");
  const max = Number(text.getAttribute("maxlength")) || 500;
  const length = [...text.value].length;
  counter.textContent = `${length} / ${max}`;
  counter.classList.toggle("near-limit", length >= max - 50);
}

function renderQnaBoard(submissions) {
  const list = document.getElementById("qna-board-list");
  list.innerHTML = "";
  document.getElementById("qna-board-empty").hidden = submissions.length > 0;
  for (const submission of submissions) {
    const item = document.createElement("li");
    item.className = "qna-live-item";
    if (submission.answered) item.classList.add("is-answered");
    const name = submission.name
      ? `<p class="qna-live-name">${escapeHtml(submission.name)}</p>`
      : '<p class="qna-live-name muted">Anonymous</p>';
    const mine = submission.mine
      ? '<span class="result-badge">Your question</span>'
      : "";
    const answered = submission.answered
      ? '<span class="result-badge result-badge-correct">Answered</span>'
      : "";
    const likeLabel = submission.liked ? "Unlike" : "Like";
    const likeDisabled = submission.mine ? " disabled" : "";
    item.innerHTML = `
      <div class="qna-live-meta">
        <span>${escapeHtml(formatTimestamp(submission.submitted_at))} ${answered} ${mine}</span>
        <span>${escapeHtml(String(submission.like_count))} ${submission.like_count === 1 ? "like" : "likes"}</span>
      </div>
      <p class="qna-live-text">${escapeHtml(submission.text)}</p>
      ${name}
      <div class="qna-live-actions">
        <button type="button" class="qna-like-button" data-like-id="${submission.id}" data-liked="${submission.liked ? "1" : "0"}"${likeDisabled}>${likeLabel}</button>
      </div>`;
    const likeButton = item.querySelector("[data-like-id]");
    likeButton.addEventListener("click", () => toggleQnaLike(submission));
    list.appendChild(item);
  }
}

function renderQnaBody(qna) {
  showQna();
  qnaOpen = qna.submissions_open !== false;
  qnaWasLive = true;
  document.getElementById("qna-title").textContent = qna.title;
  const text = document.getElementById("qna-text");
  const name = document.getElementById("qna-name");
  text.setAttribute("maxlength", String(qna.question_max_length));
  name.setAttribute("maxlength", String(qna.name_max_length));
  updateQnaCounter();
  document.getElementById("qna-error").hidden = true;
  document.getElementById("qna-ask-button").hidden = !qnaOpen;
  document.getElementById("qna-compose").hidden = !(qnaOpen && qnaDraftOpen);
  document.getElementById("qna-closed").hidden = qnaOpen;
  if (!qnaOpen) {
    qnaDraftOpen = false;
    document.getElementById("qna-confirmation").hidden = true;
  }
  renderQnaBoard(qna.submissions || []);
  startQnaStatePolling();
  startQnaBoardPolling();
}

async function loadQnaBoard() {
  let response;
  try {
    response = await fetch("/api/student/qna");
  } catch (err) {
    return;
  }
  if (!response.ok) {
    await refresh();
    return;
  }
  const qna = await response.json();
  qnaOpen = qna.submissions_open !== false;
  document.getElementById("qna-ask-button").hidden = !qnaOpen;
  document.getElementById("qna-closed").hidden = qnaOpen;
  if (!qnaOpen) {
    qnaDraftOpen = false;
    document.getElementById("qna-compose").hidden = true;
  }
  renderQnaBoard(qna.submissions || []);
}

async function toggleQnaLike(submission) {
  const path = submission.liked ? "unlike" : "like";
  try {
    const response = await fetch(`/api/student/qna/submissions/${submission.id}/${path}`, {
      method: "POST",
    });
    if (response.status === 409 || response.status === 403 || response.status === 404) {
      await loadQnaBoard();
      return;
    }
    if (!response.ok) return;
    const qna = await response.json();
    qnaOpen = qna.submissions_open !== false;
    document.getElementById("qna-ask-button").hidden = !qnaOpen;
    document.getElementById("qna-closed").hidden = qnaOpen;
    if (!qnaOpen) {
      qnaDraftOpen = false;
      document.getElementById("qna-compose").hidden = true;
    }
    renderQnaBoard(qna.submissions || []);
  } catch (err) {
    return;
  }
}

async function renderQna() {
  let response;
  try {
    response = await fetch("/api/student/qna");
  } catch (err) {
    return;
  }
  if (!response.ok) {
    await refresh();
    return;
  }
  renderQnaBody(await response.json());
}

async function renderQuiz() {
  const response = await fetch("/api/student/quiz");
  if (response.status === 401) {
    await refresh();
    return;
  }
  if (!response.ok) {
    showMessage(MESSAGES.unavailable);
    return;
  }
  const quiz = await response.json();
  await renderQuizBody(quiz);
}

async function renderPreview() {
  const response = await fetch(`/api/admin/quizzes/${previewQuizId}/preview`);
  if (!response.ok) {
    showMessage(MESSAGES.unavailable);
    return;
  }
  const quiz = await response.json();
  await renderQuizBody(quiz, { preview: true });
}

async function saveAnswer(questionId, position) {
  setSaveStatus("saving", "Saving…");
  let ok = false;
  try {
    const response = await fetch("/api/student/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question_id: questionId, position }),
    });
    if (response.status === 409 || response.status === 401) {
      await refresh();
      return;
    }
    ok = response.ok;
  } catch (err) {
    ok = false;
  }
  if (ok) {
    savedAnswers[String(questionId)] = position;
    setSaveStatus("saved", "Saved");
    updateProgress();
    return;
  }
  setSaveStatus("error", "Couldn't save — choose it again");
  revertSelection(questionId, position);
}

function revertSelection(questionId, position) {
  const selected = document.querySelector(
    `input[name="question-${questionId}"][data-position="${position}"]`
  );
  if (!selected) return;
  const previous = savedAnswers[String(questionId)];
  const target = previous === undefined
    ? null
    : document.querySelector(
        `input[name="question-${questionId}"][data-position="${previous}"]`
      );
  if (target) {
    target.checked = true;
  } else {
    selected.checked = false;
  }
}

function trackSave(promise) {
  activeSaves += 1;
  promise.finally(() => {
    activeSaves -= 1;
    if (activeSaves === 0) {
      const waiters = saveWaiters;
      saveWaiters = [];
      for (const resolve of waiters) resolve();
    }
  });
}

function waitForSaves() {
  if (activeSaves === 0) return Promise.resolve();
  return new Promise((resolve) => saveWaiters.push(resolve));
}

async function refresh() {
  if (previewQuizId !== null) {
    await renderPreview();
    return;
  }
  let state = null;
  let payload = {};
  try {
    const response = await fetch("/api/student/state");
    if (!response.ok) return;
    payload = await response.json();
    state = payload.state;
  } catch (err) {
    return;
  }
  if (state === "quiz") {
    startHeartbeat();
    await renderQuiz();
    return;
  }
  if (state === "poll" || state === "voted" || state === "poll_ended") {
    stopHeartbeat();
    await renderPoll();
    return;
  }
  if (state === "qna" || state === "qna_closed") {
    stopHeartbeat();
    await renderQna();
    return;
  }
  stopHeartbeat();
  const wasQna = qnaWasLive;
  qnaWasLive = false;
  if (state === "join") {
    showJoin("");
  } else {
    if (state === "submitted" && justSubmitted) {
      showMessage(MESSAGES.submittedSuccess, payload.score, payload.question_count);
      justSubmitted = false;
    } else {
      justSubmitted = false;
      let text = MESSAGES[state] || MESSAGES.no_quiz;
      // A Q&A that just ended says goodbye instead of dropping straight to idle.
      if (wasQna && state === "no_quiz") text = MESSAGES.qna_ended;
      if (state === "submitted" || state === "expired") {
        showMessage(text, payload.score, payload.question_count);
      } else {
        showMessage(text);
      }
    }
  }
}

document.getElementById("join-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showJoinError("");
  const form = event.target;
  const payload = {
    student_id: form.elements.student_id.value,
    name: form.elements.name.value,
  };
  try {
    const response = await fetch("/api/student/join", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      if (response.status === 409) {
        await refresh();
        return;
      }
      showJoinError(detailMessage(await response.json().catch(() => null)));
      return;
    }
  } catch (err) {
    showJoinError("Could not reach the server. Try again.");
    return;
  }
  await refresh();
});

document.getElementById("poll-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = document.getElementById("poll-error");
  error.hidden = true;
  const answers = [];
  document
    .querySelectorAll("#poll-questions input[type='radio']:checked")
    .forEach((input) => {
      answers.push({
        question_id: Number(input.dataset.question),
        position: Number(input.dataset.position),
      });
    });
  const questionCount = document.querySelectorAll(
    "#poll-questions .question"
  ).length;
  if (answers.length < questionCount) {
    error.textContent = "Answer every question before submitting.";
    error.hidden = false;
    return;
  }
  const button = document.getElementById("submit-poll");
  button.disabled = true;
  try {
    const response = await fetch("/api/student/poll/vote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers }),
    });
    if (response.status === 409 || response.status === 401) {
      await refresh();
      return;
    }
    if (!response.ok) {
      error.textContent = detailMessage(await response.json().catch(() => null));
      error.hidden = false;
      return;
    }
    renderPollBody(await response.json());
  } catch (err) {
    error.textContent = "Could not submit your vote. Try again.";
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
});

document.getElementById("qna-text").addEventListener("input", updateQnaCounter);

document.getElementById("qna-ask-button").addEventListener("click", () => {
  qnaDraftOpen = true;
  document.getElementById("qna-compose").hidden = false;
  document.getElementById("qna-error").hidden = true;
  document.getElementById("qna-confirmation").hidden = true;
  document.getElementById("qna-text").focus();
});

document.getElementById("qna-cancel-button").addEventListener("click", () => {
  qnaDraftOpen = false;
  document.getElementById("qna-compose").hidden = true;
  document.getElementById("qna-error").hidden = true;
});

document.getElementById("qna-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = document.getElementById("qna-error");
  const confirmation = document.getElementById("qna-confirmation");
  error.hidden = true;
  confirmation.hidden = true;
  const text = document.getElementById("qna-text");
  const name = document.getElementById("qna-name");
  const button = document.getElementById("submit-qna");
  button.disabled = true;
  try {
    const response = await fetch("/api/student/qna/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.value, name: name.value }),
    });
    if (response.status === 409 || response.status === 401) {
      await refresh();
      return;
    }
    if (!response.ok) {
      error.textContent = detailMessage(await response.json().catch(() => null));
      error.hidden = false;
      return;
    }
    text.value = "";
    name.value = "";
    updateQnaCounter();
    qnaDraftOpen = false;
    document.getElementById("qna-compose").hidden = true;
    confirmation.hidden = false;
    await loadQnaBoard();
  } catch (err) {
    error.textContent = "Could not send your question. Try again.";
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
});

document
  .getElementById("quiz-questions")
  .addEventListener("change", async (event) => {
    const input = event.target;
    if (!input.matches('input[type="radio"]')) return;
    trackSave(
      saveAnswer(Number(input.dataset.question), Number(input.dataset.position))
    );
  });

function askSubmit(remaining) {
  const dialog = document.getElementById("submit-dialog");
  document.getElementById("submit-dialog-message").textContent =
    `${remaining} ${remaining === 1 ? "question is" : "questions are"} ` +
    "still unanswered. You cannot change your answers after submitting.";
  return new Promise((resolve) => {
    submitResolve = resolve;
    dialog.showModal();
  });
}

function resolveSubmit(result) {
  if (submitResolve === null) return;
  const dialog = document.getElementById("submit-dialog");
  const resolve = submitResolve;
  submitResolve = null;
  if (dialog.open) dialog.close();
  resolve(result);
}

document.getElementById("submit-quiz").addEventListener("click", async () => {
  const button = document.getElementById("submit-quiz");
  if (button.disabled) return;
  await waitForSaves();
  const total = document.querySelectorAll("#quiz-questions .question").length;
  const answered = document.querySelectorAll(
    '#quiz-questions input[type="radio"]:checked'
  ).length;
  if (total > 0 && answered < total) {
    const proceed = await askSubmit(total - answered);
    if (!proceed) return;
  }
  setSaveStatus("saving", "Submitting…");
  button.disabled = true;
  try {
    const response = await fetch("/api/student/submit", { method: "POST" });
    if (response.status === 409 || response.status === 401) {
      await refresh();
      return;
    }
    if (!response.ok) {
      setSaveStatus("error", "Couldn't submit — try again");
      return;
    }
    justSubmitted = true;
  } catch (err) {
    setSaveStatus("error", "Couldn't submit — try again");
    return;
  } finally {
    button.disabled = false;
  }
  await refresh();
});

document
  .getElementById("submit-cancel")
  .addEventListener("click", () => resolveSubmit(false));

document
  .getElementById("submit-accept")
  .addEventListener("click", () => resolveSubmit(true));

const submitDialog = document.getElementById("submit-dialog");
submitDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  resolveSubmit(false);
});
submitDialog.addEventListener("close", () => {
  if (submitResolve !== null) resolveSubmit(false);
});

refresh();
