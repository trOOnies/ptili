// Picking a language in the interface-language dropdown selects its radio button.
const select = document.getElementById("locale-other-select");
const radio = document.getElementById("locale-other");
select?.addEventListener("change", () => {
  if (select.value) radio.checked = true;
});

// Unsaved changes: while a form ([data-track-changes]) has changes, only its fields, Save
// and Undo work (and the theme button). Anything else (links, other forms, Exit...) is cancelled and a toast at
// the bottom asks to save or undo first; trying again while it shows makes it buzz and
// restarts its timer. Leaving the page another way (back button, reload) asks the browser.
const forms = [...document.querySelectorAll("form[data-track-changes]")];
const toast = document.getElementById("unsaved-toast");
const TOAST_MS = 5000;
const INTERACTIVE = "a[href], button, input, select, textarea, label, summary, [contenteditable]";
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

let dirtyForm = null;
let submitting = false;
let hideTimer = 0;
let lastNudge = -Infinity;

// Whether a control differs from the value it had when the page loaded (data-saved
// overrides that: after a rejected change the username field shows the rejected value).
function changed(control) {
  if (control instanceof HTMLInputElement) {
    if (control.type === "checkbox" || control.type === "radio") {
      return control.checked !== control.defaultChecked;
    }
    if (["submit", "reset", "button", "hidden", "file", "image"].includes(control.type)) {
      return false;
    }
    return control.value !== (control.dataset.saved ?? control.defaultValue);
  }
  if (control instanceof HTMLTextAreaElement) return control.value !== control.defaultValue;
  if (control instanceof HTMLSelectElement) {
    const options = [...control.options];
    if (!control.multiple && !options.some((o) => o.defaultSelected)) {
      return control.selectedIndex !== 0;
    }
    return options.some((o) => o.selected !== o.defaultSelected);
  }
  return false;
}

const isDirty = (form) => [...form.elements].some(changed);

function showState(form, dirty) {
  form.toggleAttribute("data-dirty", dirty);
  const undo = form.querySelector("[data-undo]");
  if (undo) undo.hidden = !dirty;
  const note = form.querySelector(".unsaved-note");
  if (note) note.textContent = dirty ? note.dataset.text : "";
}

function update() {
  // Only one form can have changes at a time: the others can't be edited meanwhile.
  const dirty = dirtyForm && isDirty(dirtyForm) ? dirtyForm : forms.find(isDirty) ?? null;
  if (dirty === dirtyForm) return;
  if (dirtyForm) showState(dirtyForm, false);
  dirtyForm = dirty;
  if (dirty) showState(dirty, true);
  else hideToast();
}

function undo(form) {
  form.reset();
  // reset() restores the HTML defaults; a data-saved value wins over them.
  for (const input of form.querySelectorAll("input[data-saved]")) {
    input.value = input.dataset.saved;
    input.removeAttribute("aria-invalid");
  }
  form.querySelector(".field-error")?.remove();
  update();
}

// ---- the toast

function hideToast() {
  clearTimeout(hideTimer);
  if (!toast || toast.hidden) return;
  toast.hidden = true;
  toast.textContent = "";
}

function buzz() {
  const keyframes = reducedMotion.matches
    ? [{ outlineColor: "transparent" }, { outlineColor: "var(--close)" }, { outlineColor: "transparent" }]
    : [0, -10, 10, -8, 8, -4, 4, 0].map((x) => ({ translate: `${x}px 0` }));
  toast.animate(keyframes, { duration: 450, easing: "ease-in-out" });
}

function nudge() {
  // One attempt can fire several events (mousedown and click): count it once.
  const now = performance.now();
  if (now - lastNudge < 300) return;
  lastNudge = now;
  if (!toast) return;
  if (toast.hidden) {
    toast.hidden = false;
  } else {
    buzz();
  }
  // Setting the text again makes screen readers announce it again.
  toast.textContent = "";
  requestAnimationFrame(() => {
    toast.textContent = toast.dataset.text;
  });
  clearTimeout(hideTimer);
  hideTimer = setTimeout(hideToast, TOAST_MS);
  dirtyForm.scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "auto" : "smooth" });
}

// ---- blocking everything but the form with changes

// Inside that form: its fields, Save, Undo and [data-in-form] buttons (not "Leave course"). Outside, only the theme
// button, which doesn't leave the page.
function allowed(element) {
  if (element.closest(".theme-toggle")) return true;
  if (!dirtyForm.contains(element)) return false;
  const action = element.closest("button, a[href]");
  return !action || action.matches("[type=submit], button:not([type]), [data-undo], [data-in-form]");
}

function blocked(event) {
  if (!dirtyForm || !(event.target instanceof Element)) return false;
  const element = event.target.closest(INTERACTIVE);
  return element !== null && !allowed(element);
}

function stop(event) {
  event.preventDefault();
  event.stopImmediatePropagation();
  nudge();
}

const PASSIVE_KEYS = ["Tab", "Shift", "Control", "Alt", "Meta", "Escape"];

document.addEventListener("click", (event) => blocked(event) && stop(event), true);
// Keeps blocked dropdowns from opening.
document.addEventListener(
  "mousedown",
  (event) => blocked(event) && event.target.closest("select") && stop(event),
  true,
);
document.addEventListener(
  "keydown",
  (event) => {
    if (!blocked(event) || PASSIVE_KEYS.includes(event.key)) return;
    const field = event.target.closest("input, select, textarea, [contenteditable]");
    if (field || event.key === "Enter" || event.key === " ") stop(event);
  },
  true,
);
document.addEventListener("beforeinput", (event) => blocked(event) && stop(event), true);
document.addEventListener(
  "submit",
  (event) => {
    if (dirtyForm && event.target !== dirtyForm) stop(event);
  },
  true,
);

for (const form of forms) {
  form.addEventListener("input", update);
  form.addEventListener("change", update);
  // The Undo button hides once there is nothing to undo: move focus to the first field.
  form.querySelector("[data-undo]")?.addEventListener("click", () => {
    undo(form);
    form.querySelector("input, select, textarea")?.focus();
  });
  form.addEventListener("submit", () => {
    submitting = true;
  });
}

window.addEventListener("beforeunload", (event) => {
  if (dirtyForm && !submitting) event.preventDefault();
});

// The browser may restore edited values (back/forward cache, form restoration).
window.addEventListener("pageshow", () => {
  submitting = false;
  update();
});
update();
