// The matching exercise as two columns of tiles: press a word, then its translation. The form
// underneath keeps the first try at each word, and the server grades it as without JS.
const form = document.getElementById("match-form");
const rows = [...document.querySelectorAll(".match-row")];
const tiles = document.getElementById("match-tiles");
const status = document.getElementById("match-status");
const submit = document.getElementById("match-submit");

function makeTile(key, content) {
  const tile = document.createElement("button");
  tile.type = "button";
  tile.className = "match-tile";
  tile.dataset.key = key;
  tile.setAttribute("aria-pressed", "false");
  tile.append(...content);
  return tile;
}

if (form && rows.length) {
  const columns = {
    meaning: tiles.querySelector('[data-side="meaning"]'),
    term: tiles.querySelector('[data-side="term"]'),
  };
  const selects = new Map(rows.map((row) => [row.dataset.key, row.querySelector("select")]));
  const picked = { meaning: null, term: null };
  let left = rows.length;

  for (const row of rows) {
    const label = row.querySelector("label");
    const content = [...label.childNodes].map((node) => node.cloneNode(true));
    columns.meaning.append(makeTile(row.dataset.key, content));
  }
  for (const option of rows[0].querySelectorAll("option:not([value=''])")) {
    const text = document.createElement("span");
    text.lang = rows[0].querySelector("select").lang;
    text.textContent = option.textContent;
    columns.term.append(makeTile(option.value, [text]));
  }

  const say = (text) => {
    // Setting the text again makes screen readers announce it again.
    status.textContent = "";
    requestAnimationFrame(() => {
      status.textContent = text;
    });
  };
  const pick = (side, tile) => {
    picked[side]?.setAttribute("aria-pressed", "false");
    picked[side] = tile;
    tile?.setAttribute("aria-pressed", "true");
  };

  const check = () => {
    const { meaning, term } = picked;
    const right = meaning.dataset.key === term.dataset.key;
    const select = selects.get(meaning.dataset.key);
    if (!select.value) select.value = term.dataset.key;
    pick("meaning", null);
    pick("term", null);
    if (!right) {
      for (const tile of [meaning, term]) {
        tile.classList.remove("wrong");
        void tile.offsetWidth; // restart the animation
        tile.classList.add("wrong");
      }
      say(form.dataset.wrong);
      return;
    }
    left -= 1;
    for (const tile of [meaning, term]) {
      tile.classList.remove("wrong");
      tile.classList.add("matched");
      // Not "disabled": that would lose the keyboard focus.
      tile.setAttribute("aria-disabled", "true");
    }
    say(left ? form.dataset.right : form.dataset.finished);
    if (!left) {
      submit.hidden = false;
      submit.focus();
    }
  };

  tiles.addEventListener("click", (event) => {
    const tile = event.target.closest(".match-tile");
    if (!tile || tile.classList.contains("matched")) return;
    const { side } = tile.parentElement.dataset;
    pick(side, picked[side] === tile ? null : tile);
    if (picked.meaning && picked.term) check();
  });

  // Leftovers from the back/forward cache or the browser's form restoration.
  for (const select of selects.values()) select.value = "";
  document.getElementById("match-rows").hidden = true;
  tiles.hidden = false;
  submit.hidden = true;
}
