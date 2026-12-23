// Offer only the languages that can be learned from the chosen one: those that have a course.
// Without JS, the server picks a valid pair and says so.
const from = document.getElementById("pair-from");
const to = document.getElementById("pair-to");

if (from && to) {
  const options = [...to.options];
  const update = () => {
    const chosen = to.value;
    // Taken out rather than hidden: some browsers still list hidden options.
    const valid = options.filter((option) => option.dataset.from.split(" ").includes(from.value));
    to.replaceChildren(...valid);
    to.value = valid.some((option) => option.value === chosen) ? chosen : valid[0]?.value;
  };
  from.addEventListener("change", update);
  // The browser may restore another choice (back/forward cache).
  window.addEventListener("pageshow", update);
  update();
}
