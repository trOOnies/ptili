// Turn every card over, and shuffle them. Turning one card is a checkbox: no JS needed.
const deck = document.getElementById("deck");
const flip = document.querySelector('[data-deck="flip"]');
const shuffle = document.querySelector('[data-deck="shuffle"]');
const status = document.getElementById("deck-status");

if (deck) {
  const boxes = [...deck.querySelectorAll("input[type=checkbox]")];
  const update = () => flip.setAttribute("aria-pressed", String(boxes.every((box) => box.checked)));
  const turnAll = (over) => {
    for (const box of boxes) box.checked = over;
    update();
  };

  flip.hidden = shuffle.hidden = false;
  flip.addEventListener("click", () => turnAll(!boxes.every((box) => box.checked)));
  deck.addEventListener("change", update);
  shuffle.addEventListener("click", () => {
    turnAll(false);
    const cards = [...deck.children];
    for (let last = cards.length - 1; last > 0; last--) {
      const other = Math.floor(Math.random() * (last + 1));
      [cards[last], cards[other]] = [cards[other], cards[last]];
    }
    deck.append(...cards);
    // Setting the text again makes screen readers announce it again.
    status.textContent = "";
    requestAnimationFrame(() => {
      status.textContent = shuffle.dataset.done;
    });
  });
  // The browser may restore turned cards (back/forward cache).
  window.addEventListener("pageshow", update);
}
