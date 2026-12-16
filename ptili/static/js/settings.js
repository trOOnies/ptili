// Picking a language in the interface-language dropdown selects its radio button.
const select = document.getElementById("locale-other-select");
const radio = document.getElementById("locale-other");
select?.addEventListener("change", () => {
  if (select.value) radio.checked = true;
});
