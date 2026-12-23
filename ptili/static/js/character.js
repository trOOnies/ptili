// Live preview for the character editor. The server draws every option and hides the ones
// not chosen; here we only switch what is hidden and set the colors. Saving, undoing and
// the unsaved changes warning are in settings.js.
const form = document.querySelector("form[data-character]");
const scene = form.querySelector(".character-scene");
const body = scene.querySelector(".character-body");
const layers = [...scene.querySelectorAll("[data-part]")];
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
// How often "Surprise me" leaves these out, so not everyone gets a hat, a beard and glasses.
const NONE_CHANCE = { hat: 0.6, beard: 0.6, glasses: 0.6, hair: 0.05 };

function draw() {
  const choices = new FormData(form);
  for (const layer of layers) {
    const { part, option, hiddenBy } = layer.dataset;
    const chosen = part === "" || choices.get(part) === option;
    layer.toggleAttribute("hidden", !chosen || hiddenBy.split(" ").includes(choices.get("hat")));
  }
  for (const input of form.querySelectorAll("input[data-color]:checked")) {
    scene.style.setProperty(`--${input.name}`, input.dataset.color);
    scene.style.setProperty(`--${input.name}-shade`, input.dataset.shade);
  }
}

function hop() {
  if (reducedMotion.matches) return;
  for (const animation of body.getAnimations()) animation.cancel();
  body.animate(
    [0, -2, -3, -3, -2, 0].map((y) => ({ transform: `translateY(${y}px)`, easing: "step-end" })),
    { duration: 360 },
  );
}

const pick = (list) => list[Math.floor(Math.random() * list.length)];

const random = form.querySelector("[data-random]");
random.hidden = false;
random.addEventListener("click", () => {
  const parts = new Map();
  for (const input of form.querySelectorAll("input[type=radio]")) {
    parts.set(input.name, [...(parts.get(input.name) ?? []), input]);
  }
  for (const [name, inputs] of parts) {
    const none = inputs.find((input) => input.value === "none");
    const others = inputs.filter((input) => input !== none);
    (none && Math.random() < NONE_CHANCE[name] ? none : pick(others)).checked = true;
  }
  form.dispatchEvent(new Event("input"));
});

form.addEventListener("input", () => {
  draw();
  hop();
});
// The fields get their old values right after this event.
form.addEventListener("reset", () => setTimeout(draw));
// The browser may restore edited choices (back/forward cache).
window.addEventListener("pageshow", draw);
