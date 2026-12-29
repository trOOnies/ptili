// Small fallback for the Invoker Commands API (commandfor/command on buttons), covering the
// two commands ptili uses: show-modal and close. Browsers with native support skip it.
if (!("commandForElement" in HTMLButtonElement.prototype)) {
  document.addEventListener("click", (event) => {
    const button = event.target.closest("button[commandfor][command]");
    if (!button) return;
    const dialog = document.getElementById(button.getAttribute("commandfor"));
    if (!(dialog instanceof HTMLDialogElement)) return;
    const command = button.getAttribute("command");
    if (command === "show-modal" && !dialog.open) dialog.showModal();
    else if (command === "close" && dialog.open) dialog.close();
  });
}

// closedby="any" (a click outside closes the dialog) for browsers without it (Safari). The press
// has to start outside too, so selecting text past the edge doesn't close it.
if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (event) => {
    const dialog = event.target;
    if (!(dialog instanceof HTMLDialogElement) || dialog.getAttribute("closedby") !== "any") return false;
    const box = dialog.getBoundingClientRect(); // a click on the backdrop targets the dialog too
    return event.clientX < box.left || event.clientX > box.right
      || event.clientY < box.top || event.clientY > box.bottom;
  };
  let pressedOutside = false;
  document.addEventListener("pointerdown", (event) => { pressedOutside = outside(event); });
  document.addEventListener("click", (event) => {
    if (pressedOutside && outside(event)) event.target.close();
  });
}
