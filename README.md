<h1 align="center">
  Solace
  <a href="https://github.com/solaceinj/solaceinj/releases/latest"><img src="https://img.shields.io/github/v/release/solaceinj/solaceinj?label=Latest%20Release" alt="Latest Release"></a>
</h1>

<h3 align="center">The best FFlag/External Injector that exits!</h3>

<p align="center">
  <img src="https://img.shields.io/github/repo-size/solaceinj/solaceinj?label=Repository%20Size" alt="Repository Size">
  <img src="https://img.shields.io/github/languages/code-size/solaceinj/solaceinj?label=Code%20Size" alt="Code Size">
  <img src="https://img.shields.io/github/languages/top/solaceinj/solaceinj?label=Top%20Language" alt="Top Language">
  <img src="https://img.shields.io/github/commit-activity/m/solaceinj/solaceinj?label=Monthly%20Commits" alt="Monthly Commits">
  <img src="https://img.shields.io/github/issues/solaceinj/solaceinj?label=Issues" alt="Issues">
</p>

<p align="center">
  <a href="https://github.com/solaceinj/solaceinj/releases/latest">Download</a> ·
  <a href="https://discord.gg/qPFhhKGAAq">Discord</a> ·
  <a href="https://github.com/solaceinj/solaceinj/issues">Report an Issue</a>
</p>

<p align="center">
  <strong>Contact:</strong> <a href="mailto:solaceinj@proton.me">solaceinj@proton.me</a>
</p>

---

## Discord Community and Support

For support, announcements, and community presets, visit the [Solace Discord Server](https://discord.gg/qPFhhKGAAq).

## Table Of Contents

- [Features](#features)
  - [External](#external)
  - [FFlag Editor](#fflag-editor)
  - [FFlag Locking](#fflag-locking)
  - [FFlag Dumper](#fflag-dumper)
  - [Presets and Community Presets](#presets-and-community-presets)
  - [Stream Proof](#stream-proof)
- [Run from source](#run-from-source)
- [Build and verify](#build-and-verify)
- [Credits](#credits)
- [Contact Me](#contact-me)

## Features

### External

- Aimbot, ESP, Chams, Datamodel/UGC/Workspace viewer, World (ambiance, fov etc.) Edit and more!

### FFlag Editor

- Edit FFlags directly.

### FFlag Locking

- No more fflag loop!

### FFlag Dumper

- Lets you use fflag anytime.

### Presets and Community Presets

- Join the [Discord server](https://discord.gg/qPFhhKGAAq) to add FFlag presets!

### Stream Proof

- If you don't want to show Solace to your friends.

---

## Run from source

Use 64-bit Python 3.10 or newer on Windows:

```powershell
py -3 -m pip install -r requirements.txt
py -3 solace.py

```

On Linux, open the solace preview on firefox:

```bash
./pre-main.sh
BROWSER=firefox ./pre-main.sh

```

## Build and verify

```powershell
python solace.py --check
python solace.py --test
python -m unittest discover -s tests -p "test_*.py"
python solace.py --build

```

Linux builds use Wine and Windows Python:

```bash
./compile.sh

```

Browser and Lua worker tests:

```bash
npm ci
npx playwright-core install firefox
npm run test:browser
npm run test:worker
```

## Credits

* **offp001** — Main App

## Contact Me

Feel free to contact me by email or join the Discord server.

**Email:** [solaceinj@proton.me](https://www.google.com/search?q=mailto%3Asolaceinj%40proton.me)

**Discord:** [https://discord.gg/qPFhhKGAAq](https://www.google.com/url?sa=E&source=gmail&q=https://discord.gg/qPFhhKGAAq)
