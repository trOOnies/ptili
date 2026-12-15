// On-screen buttons that type accented letters (à, é, ñ, ¿...) into the answer field.
export function setupAccentKeys(root) {
  for (const group of root.querySelectorAll(".accent-keys[data-for]")) {
    const input = root.getElementById(group.dataset.for);
    if (!input) continue;
    group.hidden = false;
    group.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-insert]");
      if (!button) return;
      const start = input.selectionStart ?? input.value.length;
      const end = input.selectionEnd ?? input.value.length;
      input.setRangeText(button.dataset.insert, start, end, "end");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    });
    // Keep the caret in the input while clicking.
    group.addEventListener("pointerdown", (event) => event.preventDefault());
  }
}
