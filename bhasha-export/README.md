# Bhasha — Learn Marathi (source export)

`bhasha-marathi.html` is the whole app in one file: HTML, CSS and plain JavaScript, with no framework, no build step and no outside libraries. Only the Noto Sans Devanagari font loads from Google Fonts. It is a learning app for Hindi speakers learning spoken Marathi.

Exported from the live app on 25 Dec 2026, version `1797650583-b279`. The file is 2,220 lines (about 380 KB) and its SHA-256 is `01468b76d6cc985bf1dbec698cbfeaaf6705c47c1bdb0aa8b017129312b69a27`.

## How it runs

The app was built to run inside Claude's artifact viewer (claude.ai). It reaches four platform features through `window.claude.use(name)`:

| Capability | Used for | Without it (any other host) |
|---|---|---|
| `db` + `user` | Saving progress to the user's account (`data/users/<id>/progress`) | Falls back to `localStorage` in that browser only |
| `sample` | Asking Claude to check translations, explain mistakes, run role-plays, write stories, drills and extra questions | Shows the model answer and lets the learner mark themselves |
| `dictation` | Speaking answers | Hidden; typing still works |

Every call checks whether the feature exists first. Opened as a plain file or on another web host, the app still loads and the offline parts work: lessons, quizzes, grammar drills, repetition, audio drills and pictures. The Claude-powered parts turn off. Speech output uses the browser's own `speechSynthesis`.

## Structure (line numbers are approximate)

| Lines | Section |
|---|---|
| 1–170 | Page head and all CSS, using colour tokens with light and dark themes |
| 176 | `UNITS`: 13 vocabulary units (word lists with romanisation, English and Hindi) |
| 350–400 | `T`: interface text in English and Hindi; `BADGES` |
| 404–460 | State: `DEF` (shape of saved progress), load and save, `merge()` (joins local and cloud progress), sync to `db` |
| 461–493 | Voice (`speechSynthesis`), navigation and tab bar |
| 494–670 | Views: Today, Learn units, unit quiz, flashcard review, search, Me/settings, "Ask AI" sheet, badges |
| 671–755 | Weekly 50-question test |
| 756–1040 | Translate: grammar topics (`TXT`), sentence bank (`TXS`), strings, dictation hookup, the prompt to Claude (`txPrompt`), answer checking, free practice, `vTranslate()` |
| 1043–1622 | Grammar path content: `PATH` (14 steps), `PATH.push` (steps 15–26), `PATHX` (extra questions for every step). Each step has a lesson, examples, "choose the word", "build the sentence" and translation items |
| 1623–1792 | Grammar path engine: queue of questions, spaced repetition (`S.rep`, gaps of 1, 3, 7, 16 and 35 days), extra questions from Claude, pass marks, `vPathStep()` |
| 1793–2035 | Speak tab: listen-and-speak audio drill, 8 role-play scenarios and the speaking check (`SCN`, `CHECK`), daily story, mistake-pattern drills (`PAT`), "I can…" goals (`GOALS`) |
| 2036–2168 | Pictures (`PIC` emoji word map, `PICRULE` rule tables) and wrong-answer explanations (`FORM_USE`, `FORM_SUF`, `wxPrompt`, `wxHTML`) |
| 2169–end | Click and input event handlers, start-up |

## Notes for reviewers

- Rendering is done by building HTML strings and setting `innerHTML`. Text from the learner and from Claude goes through `esc()` first.
- Actions are delegated through `data-*` attributes: `data-a` (core), `data-t` (weekly test), `data-x` (translation), `data-p` (grammar path), `data-s` (Speak tab).
- All progress lives in one object, `S`, which is saved as JSON. Repetition items are keyed by ids such as `s3:c4` (step 3, choose question 4).
- Every answer Claude returns is parsed as JSON and cleaned (cut to length, checked for type) before it is shown.
- The Marathi teaching content was written by Claude. A native speaker's review of the lessons is worth doing.
