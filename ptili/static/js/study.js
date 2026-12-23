// Progressive enhancement for study pages, exercises and the placement test. Without JS, the forms post normally and the
// server redirects to the next card or to a feedback page.
import { setupAccentKeys } from "./accent-keys.js";

const form = document.getElementById("answer-form");
const card = document.querySelector(".study-card");
const feedback = document.getElementById("feedback");
const status = document.getElementById("study-status");
const reveal = document.getElementById("reveal");
const mode = card?.dataset.mode;
const shownAt = performance.now();
let fallback = false;

setupAccentKeys(document);

function withTransition(update) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!document.startViewTransition || reduce) {
    update();
    return Promise.resolve();
  }
  return document.startViewTransition(update).finished;
}

function setField(name, value) {
  for (const el of feedback.querySelectorAll(`[data-field="${name}"]`)) {
    el.textContent = value;
  }
}

function showFeedback(data) {
  setField("verdict_label", data.verdict_label);
  setField("given", data.given);
  setField("expected", data.expected);
  feedback.dataset.verdict = data.verdict;
  feedback.querySelector('[data-field="given-row"]').hidden = !data.given;
  feedback.querySelector('[data-field="next_url"]').href = data.next_url;
  const next = feedback.querySelector('[data-field="next_url"]');
  withTransition(() => {
    form.hidden = true;
    feedback.hidden = false;
    // The focused input or button was just hidden: move focus to Next so Enter continues.
    next.focus();
  }).finally(() => {
    status.textContent = data.verdict_label;
  });
}

form?.addEventListener("submit", async (event) => {
  const duration = form.elements.duration_ms;
  if (duration) duration.value = String(Math.round(performance.now() - shownAt));
  // Flip mode and the placement test go straight to the next question.
  if (mode === "flip" || mode === "test" || fallback) return;
  event.preventDefault();
  const submitter = event.submitter;
  const body = new FormData(form, submitter);
  const buttons = form.querySelectorAll("button");
  for (const button of buttons) button.disabled = true;
  try {
    const response = await fetch(form.action, {
      method: "POST",
      body,
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    showFeedback(await response.json());
  } catch {
    // Something went wrong: submit the form the old-fashioned way.
    for (const button of buttons) button.disabled = false;
    fallback = true;
    form.requestSubmit(submitter);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  const target = event.target;
  if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) return;
  if (!form || form.hidden) return;

  if (mode === "flip" && reveal && !reveal.open && (event.key === " " || event.key === "Enter")) {
    if (target instanceof HTMLElement && target.closest("summary, a, button") && event.key === "Enter") return;
    event.preventDefault();
    reveal.open = true;
    reveal.querySelector('[data-key="3"]')?.focus();
    return;
  }
  if (/^[1-4]$/.test(event.key)) {
    if (mode === "flip" && !reveal?.open) return;
    const button = form.querySelector(`button[data-key="${event.key}"]`);
    if (button) {
      event.preventDefault();
      button.click();
    }
  }
});
