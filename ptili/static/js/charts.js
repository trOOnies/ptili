// Tooltips for the dashboard charts. The marks are drawn by the server; each one has its
// text in data-value and data-label. Pointer: the mark under it. Keyboard: the arrow keys
// move between marks (data-row is how many marks up/down there are per left/right step).
const tooltip = document.createElement("div");
tooltip.className = "chart-tooltip";
tooltip.setAttribute("role", "status");
tooltip.hidden = true;
const value = document.createElement("strong");
const label = document.createElement("span");
tooltip.append(value, label);
document.body.append(tooltip);

let active = null;

function hide() {
  active?.classList.remove("active");
  active = null;
  tooltip.hidden = true;
}

function show(mark) {
  if (mark === active) return;
  hide();
  active = mark;
  mark.classList.add("active");
  value.textContent = mark.dataset.value;
  label.textContent = mark.dataset.label;
  tooltip.hidden = false;
  // Above the mark (below it when there is no room), inside the window.
  const at = mark.getBoundingClientRect();
  const { width, height } = tooltip.getBoundingClientRect();
  const left = at.left + at.width / 2 - width / 2;
  const maxLeft = document.documentElement.clientWidth - width - 8;
  tooltip.style.left = `${Math.max(8, Math.min(left, maxLeft))}px`;
  tooltip.style.top = `${at.top - height - 8 > 0 ? at.top - height - 8 : at.bottom + 8}px`;
}

for (const chart of document.querySelectorAll("[data-chart]")) {
  const row = Number(chart.dataset.row ?? 1);
  // Older weeks are hidden on narrow screens.
  const marks = () =>
    [...chart.querySelectorAll("[data-value]")].filter((mark) => mark.offsetParent !== null);

  chart.tabIndex = 0;
  const onPointer = (event) => {
    const mark = event.target.closest("[data-value]");
    if (mark) show(mark);
    else hide();
  };
  chart.addEventListener("pointermove", onPointer);
  chart.addEventListener("pointerdown", onPointer);
  chart.addEventListener("pointerleave", hide);
  chart.addEventListener("focus", () => {
    if (chart.matches(":focus-visible")) show(marks().at(-1));
  });
  chart.addEventListener("blur", hide);
  chart.addEventListener("keydown", (event) => {
    if (event.key === "Escape") return hide();
    const all = marks();
    const index = active ? all.indexOf(active) : all.length - 1;
    const next = {
      ArrowLeft: index - row,
      ArrowRight: index + row,
      ArrowUp: row > 1 ? index - 1 : undefined,
      ArrowDown: row > 1 ? index + 1 : undefined,
      Home: 0,
      End: all.length - 1,
    }[event.key];
    if (next === undefined || event.ctrlKey || event.altKey || event.metaKey) return;
    event.preventDefault();
    if (all[next]) show(all[next]);
  });
}
window.addEventListener("scroll", hide, { passive: true, capture: true });
