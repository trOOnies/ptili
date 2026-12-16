// Picking a language in the interface-language dropdown selects its radio button.
const select = document.getElementById("locale-other-select");
const radio = document.getElementById("locale-other");
select?.addEventListener("change", () => {
  if (select.value) radio.checked = true;
});

// Unsaved changes: while a form ([data-track-changes]) has changes, everything else on the
// page is inert until they are saved or undone. Clicking something blocked opens a dialog
// that offers both; leaving the page another way (back button, reload) asks the browser.
const forms = [...document.querySelectorAll("form[data-track-changes]")];
const dialog = document.getElementById("unsaved-dialog");
const INTERACTIVE = "a[href], button, input, select, textarea, label, summary, [tabindex]";

let dirtyForm = null;
let blocked = []; // elements made inert, to restore later
let attempted = null; // the blocked link or button the user clicked
let submitting = false;

// The value a control had when the page loaded (data-saved overrides it, see the
// username field: after a rejected change it shows the rejected value).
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

function block(form) {
  // Every sibling of the form and of its ancestors, except the dialog.
  for (let node = form; node.parentElement && node !== document.body; node = node.parentElement) {
    for (const sibling of node.parentElement.children) {
      if (sibling === node || sibling === dialog || sibling.inert) continue;
      if (sibling instanceof HTMLScriptElement) continue;
      sibling.inert = true;
      blocked.push(sibling);
    }
  }
  // Inside the form, only the fields, Save and Undo stay usable (not "Leave course").
  for (const button of form.querySelectorAll("button, a[href]")) {
    if (button.matches("[type=submit], button:not([type]), [data-undo]")) continue;
    button.inert = true;
    blocked.push(button);
  }
}

function unblock() {
  for (const element of blocked) element.inert = false;
  blocked = [];
}

function showState(form, dirty) {
  form.toggleAttribute("data-dirty", dirty);
  const undo = form.querySelector("[data-undo]");
  if (undo) undo.hidden = !dirty;
  const note = form.querySelector(".unsaved-note");
  if (note) note.textContent = dirty ? note.dataset.text : "";
}

function update() {
  // Only one form can have changes at a time: the others are inert while it does.
  const dirty = dirtyForm && isDirty(dirtyForm) ? dirtyForm : forms.find(isDirty) ?? null;
  if (dirty === dirtyForm) return;
  if (dirtyForm) showState(dirtyForm, false);
  unblock();
  dirtyForm = dirty;
  if (dirty) {
    showState(dirty, true);
    block(dirty);
  }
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

// Clicks on inert elements reach the nearest usable ancestor (often <body>), so look for
// a blocked control under the pointer.
function blockedControlAt(x, y) {
  for (const root of blocked) {
    for (const element of [root, ...root.querySelectorAll(INTERACTIVE)]) {
      if (!element.matches(INTERACTIVE)) continue;
      const box = element.getBoundingClientRect();
      if (x >= box.left && x <= box.right && y >= box.top && y <= box.bottom) return element;
    }
  }
  return null;
}

document.addEventListener("click", (event) => {
  if (!dirtyForm || dialog.open) return;
  const control = blockedControlAt(event.clientX, event.clientY);
  if (!control) return;
  event.preventDefault();
  attempted = control.closest("a[href], button");
  dialog.showModal();
});

// Handled on submit, which carries the button pressed, not on "close": that event comes
// later, possibly after the dialog was opened again.
dialog?.querySelector("form").addEventListener("submit", (event) => {
  const choice = event.submitter?.value;
  const form = dirtyForm;
  const target = attempted;
  attempted = null;
  if (!form || !choice) return; // "Keep editing": the dialog just closes
  event.preventDefault();
  dialog.close();
  if (choice === "save") {
    form.requestSubmit();
  } else {
    undo(form);
    target?.click(); // carry on with what the user tried to do
  }
});

window.addEventListener("beforeunload", (event) => {
  if (dirtyForm && !submitting) event.preventDefault();
});

// The browser may restore edited values (back/forward cache, form restoration).
window.addEventListener("pageshow", () => {
  submitting = false;
  update();
});
update();
