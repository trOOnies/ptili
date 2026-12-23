// The theme button in the header. It switches to the opposite of what is shown now; when
// that is what the system uses anyway, it goes back to following the system. The server
// stores the choice and writes it into <meta name="color-scheme">, which app.css follows.
const meta = document.querySelector('meta[name="color-scheme"]');
const form = document.querySelector(".theme-toggle");
const systemDark = matchMedia("(prefers-color-scheme: dark)");
// Tells other open tabs, and pages restored by the back button, about the change.
const STORAGE_KEY = "ptili-theme";

function apply(theme) {
  if (["system", "light", "dark"].includes(theme)) {
    meta.content = theme === "system" ? "light dark" : theme;
  }
}

function sharedTheme() {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null; // storage is blocked
  }
}

let saving = Promise.resolve();

form?.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  event.preventDefault();
  const target = button.value;
  const theme = target === (systemDark.matches ? "dark" : "light") ? "system" : target;
  apply(theme);
  // The button just used is hidden now: keep the focus on the one that replaced it.
  form.querySelector(target === "dark" ? ".to-light" : ".to-dark").focus();
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // Other tabs will change on their next page load.
  }
  // One at a time, so quick clicks are saved in order.
  saving = saving
    .then(() =>
      fetch(form.action, {
        method: "POST",
        body: new URLSearchParams({ theme }),
        headers: { Accept: "application/json" },
        keepalive: true,
      }),
    )
    .catch(() => {});
});

window.addEventListener("storage", (event) => {
  if (event.key === STORAGE_KEY) apply(event.newValue);
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) apply(sharedTheme());
});
