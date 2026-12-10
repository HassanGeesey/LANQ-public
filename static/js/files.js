function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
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

function formatTimestamp(value) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  const options = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
  if (parsed.getFullYear() !== new Date().getFullYear()) options.year = "numeric";
  return new Intl.DateTimeFormat(undefined, options).format(parsed);
}

async function loadFileLibrary() {
  const list = document.getElementById("file-library-list");
  const empty = document.getElementById("file-library-empty");
  if (!list) return;
  let files = [];
  try {
    const response = await fetch("/api/student/files");
    if (!response.ok) return;
    files = await response.json();
  } catch (_err) {
    return;
  }
  list.innerHTML = "";
  const has = Array.isArray(files) && files.length > 0;
  if (empty) empty.hidden = has;
  if (!has) return;
  for (const file of files) {
    const item = document.createElement("li");
    item.className = "file-item";
    const title = escapeHtml(file.title || file.original_name || "File");
    const desc = file.description ? `<p class="file-desc">${escapeHtml(file.description)}</p>` : "";
    const meta = [formatBytes(file.size_bytes), formatTimestamp(file.uploaded_at)].filter(Boolean).join(" · ");
    item.innerHTML = `
      <div class="file-main">
        <p class="file-title">${title}</p>
        ${desc}
        <p class="file-meta muted">${escapeHtml(meta)}</p>
      </div>
      <div class="file-actions">
        <a class="button-link" href="${escapeHtml(file.download_url)}" download>Download</a>
      </div>`;
    list.appendChild(item);
  }
}

window.loadFileLibrary = loadFileLibrary;
const librarySection = document.getElementById("file-library");
if (librarySection && !librarySection.hidden) loadFileLibrary();
