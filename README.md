# ptili

A free, local web app for learning languages. Everything runs on your own computer: no
account, no cloud, and your progress stays in a single SQLite file.

**Courses:**

| Course | You learn | Taught in |
|---|---|---|
| `zh-en` | Chinese (Mandarin, with pinyin) | English |
| `fr-en` | French | English |
| `de-en` | German | English |
| `it-en` | Italian | English |
| `ja-en` | Japanese (with kana and romaji) | English |
| `ko-en` | Korean (with romanization) | English |
| `pt-en` | Portuguese (Brazil) | English |
| `es-es-en` | Spanish (Spain) | English |
| `es-419-en` | Spanish (Latin America) | English |
| `en-es` | English | Spanish |

The courses taught in English cover CEFR levels A1 and A2, with 21 units each, except
`it-en`, which goes all the way to C2 with 52 units; `en-es` also has 21 units, with lessons
for A1. Enroll in as many as you like; each course keeps its own progress. The Courses tab
lists the courses taught in your interface language.

**What you can do:**

- **Flashcards** with spaced repetition ([FSRS](https://github.com/open-spaced-repetition/py-fsrs)):
  you see each word again right before you'd forget it.
- **Start where you are**: when you enroll, begin with the first words, take an optional
  placement test, or choose a unit yourself. What comes before counts as done: its lessons are
  completed, and its words become familiar (not mastered), with their reviews spread over the
  following days. You can change your starting point later, or restart the course from zero,
  from the course page.
- **Placement test** that adapts to your answers: about 25 to 45 questions, fewer if you're a
  beginner. You can stop and continue later, and adjust the result before accepting it.
- **Either direction**: any exercise can go from the language you're learning to yours, the
  other way round, or mixed. Each side of a card shows its language's flag.
- **Flashcards tab**: start a session in any of your languages, or browse a unit's cards and
  turn them over freely, without affecting your progress.
- **Your own flashcards**: add cards to any course you're enrolled in. They're studied like the
  rest, and are marked as yours.
- **Type the answer**, with forgiving checks: articles are optional, and a missing accent
  or a one-letter typo counts as "almost" and shows the correct spelling. For Chinese,
  Japanese and Korean you can type the romanization instead of the native script.
- **Multiple choice** quizzes.
- **Weak words**: practise only the words you keep forgetting.
- **Exercises tab**: short games by topic (colours, fruits, vegetables, clothes, moods,
  countries, sports, physical exercise, illnesses, animals, jobs and more), for any pair of
  languages that has a course: find the picture, matching pairs, odd one out, emoji riddles,
  mixing colours, sums and spelling. They don't affect your courses.
- **Grammar lessons** for each unit, written in the course's teaching language.
- **Dashboard** with your progress in each course and overall: activity calendar, words
  started, accuracy by week and how well you know your words.
- **Your character**: a pixel-art you for the dashboard, with your skin, hair, face and
  clothes.
- Interface in English or Spanish, works without JavaScript.
- Light and dark themes: your browser's by default, switched with the sun/moon button (top
  right).
- **Exit** (top right) stops the app after asking; your progress is saved.

## Getting started

### Windows

No WSL, Docker, `uv` or `make` needed.

1. **Install Git and Python**, once (skip this if you have them; Python 3.12 or newer). Open
   **PowerShell** and run:

   ```powershell
   winget install Git.Git Python.Python.3.13
   ```

2. **Get ptili.** Close PowerShell and open it again. It starts in your user folder, a good
   place for ptili (avoid *Documents* if OneDrive syncs it). Run:

   ```powershell
   git clone https://github.com/trOOnies/ptili.git
   ```

3. **Start it.** In the new `ptili` folder, double-click **`Start ptili.bat`**. The first time it
   installs ptili and loads the courses (a minute or so). Then ptili opens in your browser.

Leave the black window open while you use ptili: **Exit**, at the top right of the app, stops
ptili and closes the window.

- **Next time**, just double-click `Start ptili.bat`. For a shortcut on the desktop, right-click
  it and pick *Send to* > *Desktop (create shortcut)*.
- **To update**, close ptili and double-click **`Update ptili.bat`**. It also loads what's new in
  the courses; your progress is kept.
- **If another program uses its port**, `Start ptili.bat` says so: start it from PowerShell, in
  the `ptili` folder, with `& '.\Start ptili.bat' --port 8106`.
- **Your progress** is in the `data` folder inside `ptili`. Updates don't touch it, but **deleting
  the `ptili` folder deletes your progress**: with ptili closed, copy `data\ptili.db` somewhere
  safe now and then. ptili also keeps [daily copies](#daily-copies) in that folder.

### Linux (and WSL)

You need [uv](https://docs.astral.sh/uv/). It installs the right Python (3.12+) for you.

```sh
make install   # uv sync
make seed      # create data/ptili.db and load the courses
make dev       # http://127.0.0.1:8006 (restarts when the code changes)
```

Run `make seed` again whenever the content files change; your progress is kept. `make serve` runs
it without watching the code (`uv run ptili serve`, with `--open` to open it in the browser,
`--host` and `--port`).

### Both on the same computer

A copy on Windows and one in WSL each have **their own progress**. To move it from one to the
other, close both with *Exit*, then copy `data/ptili.db` across, replacing the one there. Don't
make both use the same database file: SQLite can't share it safely between Windows and WSL.

Windows also sees what runs in WSL: if the WSL copy is already running on the same port,
`Start ptili.bat` opens that one. Use another port to run both at once.

### Daily copies

Each day you use it, ptili copies its database to `data/backups/ptili-YYYY-MM-DD.db` when it first
starts (or is updated), and again when it closes, and keeps the last 14 days. Leave with *Exit* or
Ctrl+C: closing the window instead may leave that day's copy without what you did since the start.
They are on the same disk, so they don't replace a copy kept somewhere else. To go
back to one, close ptili, delete `ptili.db-wal` and `ptili.db-shm` if they are there, and put the
copy in place of `data/ptili.db`.

### Tests

`make test` runs them, and `make lint` runs ruff. GitHub Actions runs both on Linux and Windows,
with Python 3.12 and 3.13 (`.github/workflows/tests.yml`). The `.bat` files are checked out with
Windows line endings, which `cmd` needs, whatever the system (`.gitattributes`).

## How it's built

- **Backend:** [FastAPI](https://fastapi.tiangolo.com/) with server-rendered
  [Jinja2](https://jinja.palletsprojects.com/) templates.
- **Database:** SQLite through SQLAlchemy 2.0, with Alembic migrations.
- **Frontend:** plain HTML, one CSS file and a few small ES modules. No build step,
  no framework, no web fonts, no third-party requests. The one exception is the API tab
  (`/docs`), whose Swagger UI page loads its script and styles from the jsDelivr CDN.

```
ptili/            the app
  models.py       database tables
  services/       spaced repetition, grading, study queue, placement test, exercises, progress,
                  content loader
  routes/         pages and study sessions
  server.py       starting and stopping the app
  daily_backup.py the daily copies of the database
  templates/      Jinja2 templates
  static/         CSS and JS
  locales/        interface strings (en, es)
content/          the courses, shared cards and exercises, as YAML and Markdown files
migrations/       Alembic migrations
tests/
```

Settings can be changed with environment variables or a `.env` file:
`PTILI_DATABASE_URL`, `PTILI_SESSION_SIZE` (questions per session, default 20) and
`PTILI_ALLOWED_HOSTS`. ptili has no login, so it only answers to this computer's own names
(`localhost`, `127.0.0.1`, `::1`) and its `--host`. To open it from another device, with
`--host 0.0.0.0`, list the names or addresses you'll use in `PTILI_ALLOWED_HOSTS`
(comma-separated, or `*` for any).

## Writing content

Each course lives in `content/courses/<target>-<teaching language>/`:

```
course.yaml                     # target, base, title, description
units/a1-01-greetings.yaml      # one file per unit, ordered by file name, grouped by level
lessons/a1-01-essere-avere.md   # front matter + Markdown
```

A unit file:

```yaml
cefr: A1
title: 👋 Greetings and basics   # starts with an emoji, not repeated in the course
items:
  - term: ciao                  # in the language being learned
    translations: [hi, bye]     # in the teaching language; the first is the main one
    pos: interj                 # noun, verb, adj, adv, pron, prep, conj, interj, num, art, phrase
    example: Ciao, come stai?
    example_translation: Hi, how are you?
  - key: cloze-io-sono          # fill-in-the-gap sentence
    kind: cloze
    term: Io ___ inglese.
    answer: sono
    translations: [I am English.]
  - term: 你好                   # in a script learners can't sound out yet
    reading: nǐ hǎo             # shown with the term (pinyin, kana/romaji, romanization)
    alternatives: [nǐ hǎo]      # other accepted answers when typing it
    translations: [hello]
```

### Cards for both directions

When two courses teach the same pair of languages in opposite directions, their cards are
written once, in `content/shared/<name>/`, with a file per unit (named like the units).
A course uses them with `shared: <name>` in its `course.yaml`; its unit files keep the title
and description, and may have more `items`. English and Spanish work like this
(`content/shared/en-es/`):

```yaml
cards:
  - {es: el padre, en: [father, dad], pos: noun}      # the first text is the main one
  - es-ES: el coche                                   # regional words, in a single card
    es-419: [el carro, el auto]
    en: car
    notes: {es-419: "In Spain, el coche."}            # by the language being learned
  - {es: "alto (persona o edificio)", en: tall, learn: [en]}
  - {kind: cloze, es: Yo ___ estudiante., en: I am a student., answer: soy}
```

- `learn` limits a card to learning those languages, when it wouldn't make sense reversed.
- Text in parentheses is a clue for the speakers of that language; its learners don't see it.
- `key` is also by language: `key: {en: go}`.

`make check-content` rejects a card that is written twice. In the database, the text is in the
`words` table (`source` is `ptili`, or `custom` for the learner's own cards), and `items` places
words in courses.

### Keys and progress

Each item is identified by its `key` (by default, made from the term, or from the
`reading` when the term has no Latin letters). Progress is
attached to the key, so if you change the spelling of a term you already study, give it
an explicit `key` with the old value. Quote values that contain `?` or a comma inside `[...]`,
or that YAML might read as something else (`"yes"`, `"no"`, `"null"`).

A lesson file:

```markdown
---
title: 🌱 Essere and avere       # starts with an emoji too
unit: a1-01-greetings
summary: The two most important verbs.
---

Markdown here. Tables are supported; raw HTML is not.
```

### Exercises

Each topic is a file in `content/exercises/`, ordered by its number, with its words in every
language that has a course. All its exercises are made from them:

```yaml
icon: 🍓
title: {en: Fruits, es: Frutas}       # in each interface language
related: [vegetables, colors]         # not used as the "odd one out", as they could fit
words:
  # The picture is an emoji, a "#rrggbb" color, flag:<file> or drawing:<name>
  # (ptili/services/drawings.py). After " / " goes how to read the word. A list has other
  # accepted answers, and a regional code overrides its language.
  - {key: apple, pic: 🍎, en: apple, es: la manzana, zh: 苹果 / píngguǒ, ...}
  - {key: peach, pic: 🍑, en: peach, es: [el durazno, el melocotón], es-ES: el melocotón, ...}
riddles:                              # clues; or "mixes" of two colors, or "sums: true"
  apple: 📅 🚫 👩‍⚕️
```

The app reads these files when it starts: restart it to see your changes.

Check your changes with `make check-content`, then load them with `make seed`.

To add a language, add it to `content/languages.yaml`, add its interface name (`lang.<code>`)
to `ptili/locales/*.json`, add its flag as `ptili/static/flags/<code>.svg`, and add its words
to `content/exercises/`. A regional
variant takes a BCP 47 code such as `es-ES` or `es-419`, and shares its language's answer
checking.

## License

[GPL-3.0](LICENSE).
