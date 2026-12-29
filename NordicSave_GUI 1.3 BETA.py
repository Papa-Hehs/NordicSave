#!/usr/bin/env python3
"""
NordicSave GUI: the window version of NordicSave.

Keep this next to NordicSave.py and NordicSave_Ragnarok.py, which do all the
converting, then double-click it. Needs Python 3.8 or newer and nothing else.

It opens an app window using Microsoft Edge or Chrome, or a tab in your normal
browser if neither is found. Everything stays on this computer: the window only
talks to this program. Closing the window closes the program.
"""
import argparse
import datetime
import glob
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import NordicSave as engine
import NordicSave_Ragnarok as ragnarok

PLATFORMS = {"PS4": engine.PS4, "PC": engine.PC}
RAGNAROK_TARGETS = {"to_pc": ragnarok.PC, "to_ps4": ragnarok.PS4}
MODES = {"to_pc": (engine.PS4, engine.PC), "to_ps4": (engine.PC, engine.PS4)}
LARGEST_UPLOAD = 64 * 1024 * 1024
CLOSE_AFTER = 5           # seconds without a window before the program exits


def other(platform):
    return engine.PC if platform is engine.PS4 else engine.PS4


def live_pc_saves():
    """Saves of the PC game on this computer, newest first."""
    pattern = os.path.join(os.path.expanduser("~"), "Saved Games",
                           "God of War", "*", "game.sav")
    return sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)


def live_ragnarok_saves():
    """Every save in the PC game's most recently used save folder."""
    pattern = os.path.join(os.path.expanduser("~"), "Saved Games",
                           "God of War Ragnarök", "*", "GOWRSAVE*")
    paths = [path for path in glob.glob(pattern)
             if ragnarok.FILE_NAME.fullmatch(os.path.basename(path))]
    if not paths:
        return []
    folder = os.path.dirname(max(paths, key=os.path.getmtime))
    return [path for path in paths if os.path.dirname(path) == folder]


def output_root():
    documents = os.path.join(os.path.expanduser("~"), "Documents")
    home = documents if os.path.isdir(documents) else os.path.expanduser("~")
    return os.path.join(home, "NordicSave")


def summarize(name, data, platform):
    """What the window shows about a loaded file."""
    slots = []
    for index in engine.used_slots(data):
        start = engine.slot_start(index)
        title, _, played = engine.describe(data, start).rpartition(" [")
        slot = {"index": index, "title": title, "played": played.rstrip("]"),
                "problem": None, "amounts": {}, "editable": True}
        try:
            engine.convert_slot(data, start, platform, other(platform), 0,
                                False)
        except engine.SaveError as error:
            slot["problem"] = str(error)
        try:
            offsets = engine.find_amounts(data, index)
            for item, *_ in engine.CHEATS:
                at = offsets.get(engine.name_hash(item))
                if at is not None:
                    slot["amounts"][item] = engine.u32(data, at)
            level = engine.get_difficulty(data, index)
            if level is not None:
                slot["amounts"]["DIFFICULTY"] = level
        except engine.SaveError:
            slot["editable"] = False     # it can still be converted
        slots.append(slot)
    return {"name": name, "platform": platform.name, "slots": slots}


class App:
    """Loaded files are kept under "PS4", "PC" (to convert) and "edit"."""

    def __init__(self):
        self.lock = threading.Lock()
        self.files = {}
        # Ragnarök has one file per save: mode, then file name.
        self.ragnarok = {mode: {} for mode in RAGNAROK_TARGETS}
        self.last_folder = None

    def load(self, place, name, data):
        platform = engine.platform_of(data)
        if place == "edit":
            if platform is None:
                engine.check_file(data, engine.PC)
                raise engine.SaveError("There are no saves in this file.")
        elif place in PLATFORMS:
            # A file dropped in the wrong box goes in the right one.
            platform = platform or PLATFORMS[place]
            place = platform.name
        else:
            raise engine.SaveError("Unknown request.")
        engine.check_file(data, platform)
        info = summarize(name, data, platform)
        with self.lock:
            self.files[place] = (data, info)
        return {"place": place, "file": info}

    def load_live(self, place):
        saves = live_pc_saves()
        if not saves:
            raise engine.SaveError("No God of War save was found on this PC.")
        return self.load(place, "game.sav (live PC save)",
                         engine.read(saves[0]))

    def clear(self, place):
        with self.lock:
            self.files.pop(place, None)
        return {}

    def save(self, mode, changes):
        with self.lock:
            files = dict(self.files)
        messages = []
        if mode == "edit":
            if "edit" not in files:
                raise engine.SaveError("Choose a save to edit first.")
            data, info = files["edit"]
            target = PLATFORMS[info["platform"]]
            label, done, skipped = "Edited", len(info["slots"]), 0
            out = bytearray(data)
        elif mode in MODES:
            source, target = MODES[mode]
            if source.name not in files:
                raise engine.SaveError("Choose the %s save to convert first."
                                       % source.name)
            own = files.get(target.name, (None,))[0]
            label = "%s to %s" % (source.name, target.name)
            out, done, skipped = engine.convert_save(
                files[source.name][0], own, source, target,
                log=messages.append)
            out = bytearray(out)
        else:
            raise engine.SaveError("Unknown request.")

        known = {item for item, *_ in engine.CHEATS}
        present = set(engine.used_slots(out))
        edited = 0
        for slot, amounts in changes.items():
            if int(slot) not in present:
                continue    # this slot was skipped
            level = amounts.pop("DIFFICULTY", None)
            if level is not None:
                if (type(level) is not int
                        or not 0 <= level < len(engine.DIFFICULTIES)):
                    raise engine.SaveError("That isn't a difficulty.")
                edited += engine.set_difficulty(out, [int(slot)], level)
            for item, amount in amounts.items():
                if (item not in known or type(amount) is not int
                        or not 0 <= amount <= engine.HIGHEST_AMOUNT):
                    raise engine.SaveError("One of the amounts isn't valid.")
                edited += engine.set_amount(out, [int(slot)], item, amount)
        if mode == "edit" and not edited:
            raise engine.SaveError("Nothing was changed, so nothing was saved.")

        folder = self.new_folder(label)
        path = os.path.join(folder, target.filename)
        engine.write(path, out)
        self.last_folder = folder
        return {"path": path, "platform": target.name, "done": done,
                "skipped": skipped, "edited": edited, "log": messages}

    def new_folder(self, label):
        """A new one every time, so files never overwrite or get mixed up."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S")
        folder = os.path.join(output_root(), "%s %s" % (stamp, label))
        number = 2
        while os.path.exists(folder):
            folder = os.path.join(output_root(),
                                  "%s %s (%d)" % (stamp, label, number))
            number += 1
        return folder

    def ragnarok_list(self, mode):
        with self.lock:
            saves = [info for _, info in self.ragnarok[mode].values()]
        return {"saves": sorted(saves, key=lambda info: int(info["name"][8:]))}

    def ragnarok_load(self, mode, name, data):
        target = RAGNAROK_TARGETS[mode]
        if not ragnarok.FILE_NAME.fullmatch(name):
            raise engine.SaveError("%s isn't a Ragnarök save. Those are called "
                                   "GOWRSAVE and a number, like GOWRSAVE10."
                                   % (name or "This file"))
        name = name.upper()
        if not ragnarok.is_ragnarok(data):
            try:
                ragnarok.check(data)
            except engine.SaveError as error:
                raise engine.SaveError("%s: %s" % (name, error))
        if ragnarok.platform_of(data) is target:
            raise engine.SaveError(
                "%s is a %s save, so use the %s tab."
                % (name, target.name, "PC to PS4" if target is ragnarok.PC
                   else "PS4 to PC"))
        title, played = ragnarok.describe(data)
        info = {"name": name, "title": title, "played": played,
                "problem": None}
        try:
            ragnarok.convert(data, target)
        except engine.SaveError as error:
            info["problem"] = str(error)
        with self.lock:
            self.ragnarok[mode][name] = (data, info)
        return self.ragnarok_list(mode)

    def ragnarok_live(self):
        saves = live_ragnarok_saves()
        if not saves:
            raise engine.SaveError("No Ragnarök saves were found on this PC.")
        for path in saves:
            self.ragnarok_load("to_ps4", os.path.basename(path),
                               engine.read(path))
        return self.ragnarok_list("to_ps4")

    def ragnarok_clear(self, mode):
        with self.lock:
            self.ragnarok[mode].clear()
        return self.ragnarok_list(mode)

    def ragnarok_save(self, mode):
        target = RAGNAROK_TARGETS[mode]
        with self.lock:
            saves = dict(self.ragnarok[mode])
        usable = {name: data for name, (data, info) in saves.items()
                  if not info["problem"]}
        if not usable:
            raise engine.SaveError("Choose a save to convert first.")
        new = {name: ragnarok.convert(data, target)
               for name, data in usable.items()}
        folder = self.new_folder("Ragnarök %s" % (
            "PS4 to PC" if target is ragnarok.PC else "PC to PS4"))
        for name, data in new.items():
            engine.write(os.path.join(folder, name), data)
        self.last_folder = folder
        return {"path": folder, "platform": target.name, "done": len(new),
                "skipped": len(saves) - len(new)}

    def open_folder(self):
        folder = self.last_folder
        if folder and os.path.isdir(folder):
            if os.name == "nt":
                os.startfile(folder)
            else:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, folder])
        return {}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.app = App()
        self.token = secrets.token_urlsafe(24)
        self.host = "127.0.0.1:%d" % self.server_port
        self.url = "http://%s/" % self.host
        self.windows = 0
        self.last_seen = None      # None until the window first connects
        self.count_lock = threading.Lock()

    def handle_error(self, request, client_address):
        pass                       # a closed window is not an error

    def window(self, change):
        with self.count_lock:
            self.windows += change
            self.last_seen = time.monotonic()

    def close_when_unused(self):
        while True:
            time.sleep(1)
            with self.count_lock:
                idle = (self.last_seen is not None and self.windows == 0 and
                        time.monotonic() - self.last_seen > CLOSE_AFTER)
            if idle:
                self.shutdown()
                return


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass                       # there may be no console to write to

    def reply(self, body, kind="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def refuse(self):
        self.close_connection = True
        self.reply(b'{"error": "Not allowed."}', status=403)

    def do_GET(self):
        # The Host check stops other websites from reaching this program.
        if self.headers.get("Host") != self.server.host:
            return self.refuse()
        if self.path == "/":
            start = {"token": self.server.token, "version": engine.VERSION,
                     "live": bool(live_pc_saves()),
                     "ragnarokLive": bool(live_ragnarok_saves()),
                     "highest": engine.HIGHEST_AMOUNT,
                     "difficulties": list(engine.DIFFICULTIES),
                     "items": [list(item) for item in engine.CHEATS]}
            page = PAGE.replace("/*START*/null", json.dumps(start))
            return self.reply(page.encode("utf-8"), "text/html")
        if self.path == "/window?" + self.server.token:
            return self.watch_window()
        self.reply(b"", "text/plain", 404)

    def watch_window(self):
        """Stays open as long as the window does."""
        self.server.window(+1)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while True:
                self.wfile.write(b": open\n\n")
                self.wfile.flush()
                time.sleep(1)
        except OSError:
            self.close_connection = True
        finally:
            self.server.window(-1)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.host
                or self.headers.get("X-Token") != self.server.token):
            return self.refuse()
        size = int(self.headers.get("Content-Length") or 0)
        if size > LARGEST_UPLOAD:
            self.close_connection = True
            return self.reply(json.dumps(
                {"error": "That file is far too big to be a God of War save."}
            ).encode())
        body = self.rfile.read(size)
        try:
            result = self.action(body)
        except (engine.SaveError, OSError) as error:
            result = {"error": str(error)}
        except Exception as error:
            result = {"error": "Something unexpected went wrong (%s: %s)."
                               % (type(error).__name__, error)}
        self.reply(json.dumps(result).encode("utf-8"))

    def action(self, body):
        app, parts = self.server.app, self.path.strip("/").split("/")
        if parts[0] == "load" and len(parts) == 2:
            return app.load(parts[1], unquote(self.headers.get("X-Name", "")),
                            body)
        if parts[0] == "live" and len(parts) == 2:
            return app.load_live(parts[1])
        if parts[0] == "clear" and len(parts) == 2:
            return app.clear(parts[1])
        if parts[0] == "save":
            request = json.loads(body)
            return app.save(request["mode"], request["changes"])
        if (parts[0] == "ragnarok" and len(parts) == 3
                and parts[2] in RAGNAROK_TARGETS):
            if parts[1] == "load":
                return app.ragnarok_load(
                    parts[2], unquote(self.headers.get("X-Name", "")), body)
            if parts[1] == "live":
                return app.ragnarok_live()
            if parts[1] == "clear":
                return app.ragnarok_clear(parts[2])
            if parts[1] == "save":
                return app.ragnarok_save(parts[2])
        if parts[0] == "open":
            return app.open_folder()
        raise engine.SaveError("Unknown request.")


def open_window(url):
    """Edge and Chrome can show a page as a plain app window."""
    if os.name == "nt":
        for variable in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
            for browser in (r"Microsoft\Edge\Application\msedge.exe",
                            r"Google\Chrome\Application\chrome.exe"):
                path = os.path.join(os.environ.get(variable, ""), browser)
                if os.path.isfile(path):
                    subprocess.Popen([path, "--app=" + url,
                                      "--window-size=1040,860"])
                    return
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser(description="NordicSave with a window.")
    parser.add_argument("--no-window", action="store_true",
                        help="print the address instead of opening a window")
    args = parser.parse_args()
    server = Server()
    threading.Thread(target=server.close_when_unused, daemon=True).start()
    if args.no_window:
        print(server.url, flush=True)
    else:
        open_window(server.url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    return 0


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NordicSave</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='5' fill='%238b2f23'/%3E%3Cpath d='M9 25V7l14 18V7' fill='none' stroke='%23fff' stroke-width='4'/%3E%3C/svg%3E">
<style>
:root {
  --falu: #8b2f23; --falu-deep: #6f2319; --granite: #dde4e8; --snow: #f8fafb;
  --fjord: #17313d; --slate: #4c626d; --line: #aebcc4; --lichen: #f0d264;
  --display: Bahnschrift, "DIN Alternate", "Roboto Condensed", "Arial Narrow", sans-serif;
  --body: "Segoe UI", "Helvetica Neue", Arial, sans-serif;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--granite); color: var(--fjord);
  font: 15px/1.45 var(--body); }
button, input, select { font: inherit; color: inherit; }
:focus-visible { outline: 3px solid var(--fjord); outline-offset: 2px; }
[hidden] { display: none !important; }

/* Painted boards, like the red wooden houses of the north */
header { background: var(--falu) repeating-linear-gradient(90deg,
    transparent 0 43px, var(--falu-deep) 43px 45px);
  border-bottom: 7px solid var(--snow); color: #fff; padding: 22px 28px 0; }
header h1 { font: 600 34px/1 var(--display); margin: 0; }
header p { margin: 6px 0 20px; }
header .plain { float: right; color: var(--fjord); }
.games { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-top: 16px; }
.games button { background: var(--snow); border: 2px solid var(--fjord); padding: 30px 24px;
  text-align: left; cursor: pointer; display: flex; flex-direction: column; }
.games button:hover { background: #fff; border-color: var(--falu); }
.games strong { display: block; font: 600 25px/1.2 var(--display); margin-bottom: 6px; }
.tabs { display: flex; gap: 6px; }
.tabs button { background: var(--falu-deep); color: #fff; border: 0;
  padding: 10px 20px 11px; cursor: pointer; font: 600 17px/1.2 var(--display); }
.tabs button:hover { background: #5b1c14; }
.tabs button[aria-selected=true] { background: var(--snow); color: var(--fjord); }
.tabs :focus-visible { outline-color: var(--lichen); }

main { max-width: 1040px; margin: 0 auto; padding: 24px 28px 120px; }
h2 { font: 600 21px/1.2 var(--display); margin: 0 0 4px; }
.note { color: var(--slate); margin: 0; }

.wells { display: grid; grid-template-columns: 1fr 44px 1fr; align-items: center; }
.wells.one, .work.one { grid-template-columns: 1fr; }
.bridge { height: 6px; background: var(--fjord); position: relative; }
.bridge::after { content: ""; position: absolute; right: 0; top: -7px;
  border: 10px solid transparent; border-left-color: var(--fjord); border-right: 0; }
.well { background: var(--snow); border: 2px dashed var(--slate); padding: 18px 20px;
  min-height: 174px; align-self: stretch; display: flex; flex-direction: column; }
.well.full { border-style: solid; border-color: var(--fjord); }
.well.over { background: #fff; border-color: var(--falu); outline: 3px solid var(--falu); }
.well .file { font-weight: 600; margin: 12px 0 0; overflow-wrap: anywhere; }
.well .buttons { margin-top: auto; padding-top: 14px; display: flex; gap: 8px; flex-wrap: wrap; }
.plain { background: #fff; border: 1px solid var(--slate); padding: 7px 12px; cursor: pointer; }
.plain:hover { background: var(--granite); }
.problem { color: #8a1f12; font-weight: 600; margin: 10px 0 0; }

.work { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr); gap: 32px; margin-top: 30px; }
ul { list-style: none; margin: 12px 0 0; padding: 0; }
.saves li { border-top: 1px solid var(--line); padding: 8px 0; display: grid;
  grid-template-columns: 1fr auto; gap: 0 14px; }
.saves .played, .amount { font-family: var(--display); font-variant-numeric: tabular-nums; }
.saves .name { grid-column: 1 / -1; font-size: 13px; color: var(--slate); }
.saves .problem { grid-column: 1 / -1; margin: 2px 0 0; }
.scope { display: flex; gap: 10px; margin-top: 12px; align-items: center; }
.scope select { flex: 1; min-width: 0; padding: 7px 8px; background: #fff; border: 1px solid var(--slate); }
.scope select.changed { background: var(--lichen); }
.saves .level { grid-column: 1 / -1; font-size: 13px; color: var(--slate); }
.items li { border-top: 1px solid var(--line); padding: 7px 0; display: grid;
  grid-template-columns: 1fr 186px auto; gap: 8px; align-items: center; }
.items input { width: 100%; padding: 6px 9px; background: #fff; text-align: right;
  border: 1px solid var(--slate); font-family: var(--display); font-size: 16px; }
.items input::placeholder { color: var(--slate); opacity: 1; }
.items input.changed { background: var(--lichen); }
.items input[aria-invalid=true] { border: 2px solid #8a1f12; }
.items .plain { padding: 6px 11px; }

footer { position: fixed; inset: auto 0 0 0; background: var(--fjord); color: #fff; }
footer > div { max-width: 1040px; margin: 0 auto; padding: 14px 28px; display: flex;
  gap: 20px; align-items: center; justify-content: space-between; }
footer p { margin: 0; min-width: 0; overflow-wrap: anywhere; }
footer .where { font-size: 13px; }
footer .buttons { display: flex; gap: 10px; flex: none; }
.go { background: var(--falu); color: #fff; border: 0; padding: 12px 24px;
  font: 600 18px/1.2 var(--display); cursor: pointer; }
.go:hover { background: #a13a2c; }
.go:disabled { background: #3d5561; color: #c3cfd5; cursor: default; }
footer :focus-visible { outline-color: var(--lichen); }
footer .plain { color: var(--fjord); }

@media (max-width: 760px) {
  .wells, .work, .games { grid-template-columns: 1fr; }
  .bridge { width: 6px; height: 26px; justify-self: center; }
  .bridge::after { right: -7px; top: auto; bottom: -4px;
    border: 10px solid transparent; border-top-color: var(--fjord); border-bottom: 0; }
  main { padding-bottom: 180px; }
  .tabs button { padding: 10px 12px 11px; font-size: 16px; }
  footer > div { flex-direction: column; align-items: stretch; gap: 10px; }
  footer .go { flex: 1; }
}
</style>
</head>
<body>
<header>
  <button class="plain" id="change" hidden>Change game</button>
  <h1>NordicSave</h1>
  <p id="subtitle"></p>
  <div class="tabs" role="tablist" aria-label="What to do">
    <button role="tab" data-mode="to_pc">PS4 to PC</button>
    <button role="tab" data-mode="to_ps4">PC to PS4</button>
    <button role="tab" data-mode="edit">Edit a save</button>
  </div>
</header>
<main>
  <section id="games" hidden>
    <h2>Which game is your save from?</h2>
    <div class="games">
      <button data-game="2018"><strong>God of War (2018)</strong><span class="note">Convert between PS4 and PC, or edit a save</span></button>
      <button data-game="ragnarok"><strong>God of War Ragnarök</strong><span class="note">Convert between PS4 and PC. Experimental, so keep backups.</span></button>
    </div>
  </section>
  <div class="wells" id="wells"></div>
  <div class="work" id="work" hidden>
    <section><h2 id="savesheading">Saves in this file</h2><ul class="saves" id="saves"></ul></section>
    <section id="cheats">
      <h2>Changes</h2>
      <p class="note" id="cheatnote"></p>
      <div class="scope"><label for="scope">Change in</label><select id="scope"></select>
        <button class="plain" id="maxall">Max what I have</button></div>
      <div class="scope" id="level"><label for="difficulty">Difficulty</label><select id="difficulty"></select></div>
      <ul class="items" id="items"></ul>
    </section>
  </div>
</main>
<footer><div>
  <div><p id="status" role="status"></p><p class="where" id="where"></p></div>
  <div class="buttons"><button class="plain" id="open" hidden>Open folder</button>
    <button class="go" id="go"></button></div>
</div></footer>
<input type="file" id="picker" accept=".sav,.dat" hidden>
<input type="file" id="ragpicker" multiple hidden>
<input type="file" id="ragfolder" webkitdirectory hidden>
<script>
"use strict";
const START = /*START*/null;
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
};
const fmt = n => n.toLocaleString("en-US");
const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");

let game = null;       // null until chosen, then "2018" or "ragnarok"
let mode = "to_pc", scope = "all", busy = false, closed = false, result = null;
const files = {};      // PS4, PC, edit
const errors = {};     // the same places
const changes = { PS4: {}, PC: {}, edit: {} };   // place, slot, item: amount

const WELLS = {
  to_pc: [["PS4", "PS4 save to convert", "memory.dat, already decrypted"],
          ["PC", "Your own PC save", "Optional, but recommended. Your account details and settings are kept from it."]],
  to_ps4: [["PC", "PC save to convert", "game.sav"],
           ["PS4", "Your own PS4 save", "Required. A decrypted memory.dat from your console, to keep its details and settings."]],
  edit: [["edit", "Save to edit", "A PC game.sav, or a decrypted PS4 memory.dat"]]
};
const sourcePlace = () => WELLS[mode][0][0];

async function call(path, body, headers = {}) {
  try {
    const reply = await fetch(path, { method: "POST", body,
      headers: { "X-Token": START.token, ...headers } });
    return await reply.json();
  } catch (e) {
    return { error: "NordicSave has closed. Open it again to continue." };
  }
}

function accept(place, answer) {
  result = null;
  if (answer.error) { errors[place] = answer.error; return; }
  delete errors[place];
  delete errors[answer.place];
  files[answer.place] = answer.file;
  changes[answer.place] = {};
  if (answer.place === sourcePlace()) scope = "all";
}

async function work(task) {
  if (busy || closed) return;
  busy = true; render();
  await task();
  busy = false; render();
}
const loadFiles = (place, list) => work(async () => {
  for (const file of [...list].slice(0, mode === "edit" ? 1 : 2))
    accept(place, await call("/load/" + place, file, { "X-Name": encodeURIComponent(file.name) }));
});

function renderWells() {
  const list = WELLS[mode].map(([place, title, hint]) => {
    const file = files[place];
    const well = el("section", { className: "well" + (file ? " full" : "") },
      el("h2", { textContent: title }), el("p", { className: "note", textContent: hint }));
    if (file) well.append(el("p", { className: "file", textContent: file.name }),
      el("p", { className: "note", textContent: file.slots.length
        ? plural(file.slots.length, "save") + " inside" : "No saves inside, but its settings can be used" }));
    if (errors[place]) well.append(el("p", { className: "problem", role: "alert", textContent: errors[place] }));
    const buttons = el("div", { className: "buttons" });
    buttons.append(el("button", { className: "plain", textContent: file ? "Choose another" : "Choose file",
      onclick: () => { $("picker").dataset.place = place; $("picker").value = ""; $("picker").click(); } }));
    if (START.live && place !== "PS4") buttons.append(el("button", { className: "plain",
      textContent: "Use my live PC save",
      onclick: () => work(async () => accept(place, await call("/live/" + place))) }));
    if (file) buttons.append(el("button", { className: "plain", textContent: "Remove",
      onclick: () => work(async () => { await call("/clear/" + place); delete files[place];
        delete errors[place]; changes[place] = {}; result = null; }) }));
    else buttons.append(el("span", { className: "note", textContent: "or drop it here", style: "align-self:center" }));
    well.append(buttons);
    well.ondragover = e => { e.preventDefault(); well.classList.add("over"); };
    well.ondragleave = e => { if (!well.contains(e.relatedTarget)) well.classList.remove("over"); };
    well.ondrop = e => { e.preventDefault(); e.stopPropagation(); well.classList.remove("over");
      loadFiles(place, e.dataTransfer.files); };
    return well;
  });
  if (list.length === 2) list.splice(1, 0, el("div", { className: "bridge" }));
  $("wells").className = "wells" + (list.length === 1 ? " one" : "");
  $("wells").replaceChildren(...list);
}

const usable = () => files[sourcePlace()].slots.filter(s => mode === "edit" || !s.problem);
const inScope = () => usable().filter(s => scope === "all" || s.index === +scope);

function setAmount(item, amount) {       // amount null: back to the original
  const mine = changes[sourcePlace()];
  const addable = (START.items.find(i => i[0] === item) || [])[3];
  for (const slot of inScope()) {
    if (!(item in slot.amounts) && !(addable && slot.editable)) continue;
    mine[slot.index] = mine[slot.index] || {};
    if (amount === null || amount === (slot.amounts[item] ?? 0)) delete mine[slot.index][item];
    else mine[slot.index][item] = amount;
    if (!Object.keys(mine[slot.index]).length) delete mine[slot.index];
  }
  result = null;
}

function renderWork() {
  const file = files[sourcePlace()];
  $("work").hidden = !file || !file.slots.length;
  if ($("work").hidden) return;
  $("saves").replaceChildren(...file.slots.map(slot => {
    const row = el("li", {}, el("span", { textContent: slot.title }),
      el("span", { className: "played", textContent: slot.played }));
    if ("DIFFICULTY" in slot.amounts)
      row.append(el("span", { className: "level", textContent: START.difficulties[slot.amounts.DIFFICULTY] }));
    if (slot.problem && mode !== "edit")
      row.append(el("p", { className: "problem", textContent: "Can't be converted: " + slot.problem }));
    return row;
  }));

  const editable = usable();
  if (scope !== "all" && !editable.some(s => s.index === +scope)) scope = "all";
  $("scope").replaceChildren(el("option", { value: "all", textContent: "All saves" }),
    ...editable.map(s => el("option", { value: s.index, textContent: s.title + ", " + s.played + " (slot " + s.index + ")" })));
  $("scope").value = scope;

  const mine = changes[sourcePlace()], slots = inScope(), rows = [];
  const leveled = slots.filter(s => "DIFFICULTY" in s.amounts);
  const levels = new Set(leveled.map(s => (mine[s.index] || {}).DIFFICULTY ?? s.amounts.DIFFICULTY));
  $("level").hidden = !leveled.length;
  $("difficulty").replaceChildren(
    ...(levels.size > 1 ? [el("option", { value: "", textContent: "Mixed, leave as they are" })] : []),
    ...START.difficulties.map((name, i) => el("option", { value: i, textContent: name })));
  $("difficulty").value = levels.size === 1 ? [...levels][0] : "";
  $("difficulty").className = leveled.some(s => (mine[s.index] || {}).DIFFICULTY !== undefined) ? "changed" : "";
  for (const [item, label, most, addable] of START.items) {
    const having = slots.filter(s => item in s.amounts || (addable && s.editable));
    if (!having.length) continue;
    const missing = !having.some(s => item in s.amounts);
    const range = values => { const lo = Math.min(...values), hi = Math.max(...values);
      return lo === hi ? fmt(lo) : fmt(lo) + " to " + fmt(hi); };
    const now = having.map(s => (mine[s.index] || {})[item] ?? s.amounts[item] ?? 0);
    const isChanged = having.some(s => (mine[s.index] || {})[item] !== undefined);
    const input = el("input", { type: "text", inputMode: "numeric", id: "item-" + item,
      value: isChanged && Math.min(...now) === Math.max(...now) ? fmt(now[0]) : "",
      placeholder: missing && !isChanged ? "Not found yet" : range(now), className: isChanged ? "changed" : "",
      title: missing ? "Not in this save yet. Enter an amount to add it."
        : "Was " + range(having.map(s => s.amounts[item] ?? 0)) });
    input.onchange = () => {
      const text = input.value.replace(/[,\s]/g, "");
      if (text && (!/^\d+$/.test(text) || +text > START.highest)) {
        input.setAttribute("aria-invalid", "true");
        say("Use a whole number from 0 to " + fmt(START.highest) + ".");
        return;
      }
      setAmount(item, text ? +text : null); renderLater();
    };
    rows.push(el("li", {}, el("label", { htmlFor: input.id, textContent: label }), input,
      el("button", { className: "plain", textContent: "Max", ariaLabel: "Max " + label,
        onclick: () => { setAmount(item, most); renderLater(); } })));
  }
  $("items").replaceChildren(...rows);
  $("maxall").disabled = !rows.length;
  $("cheatnote").textContent = rows.length
    ? (mode === "edit" ? "" : "Leave these alone for a plain conversion. ") +
      "You can also add resources marked Not found yet."
    : "The amounts in this save can't be read, so they can't be changed.";
}

function say(text, where = "") { $("status").textContent = text; $("where").textContent = where; }

function renderFooter() {
  const file = files[sourcePlace()], go = $("go");
  const need = mode === "to_ps4" && !files.PS4, count = file ? usable().length : 0;
  const changed = Object.keys(changes[sourcePlace()]).length;
  go.textContent = busy ? "Working..." : mode === "edit" ? "Save changes"
    : count ? "Convert " + plural(count, "save") : "Convert";
  go.disabled = busy || closed || !count || need || (mode === "edit" && !changed);
  $("open").hidden = !(result && result.path);
  if (closed) return say("NordicSave has closed. Open it again to continue.");
  if (busy) return say("Working...");
  if (result && result.error) return say(result.error);
  if (result) {
    const text = mode === "edit" ? "Changes saved in a new file."
      : "Converted " + plural(result.done, "save") + (result.skipped ? ", skipped " + result.skipped : "") + ".";
    return say(text + (result.platform === "PC"
      ? " Back up your PC save, turn off Steam Cloud, then copy this file over it."
      : " Back up your console save, then import this file with the program you used to decrypt it."), result.path);
  }
  if (!file) return say(mode === "edit" ? "Choose a save to edit." : "Choose the save to convert.");
  if (!count) return say("There's nothing in this file that can be used.");
  if (need) return say("Now add a decrypted memory.dat from your own console.");
  if (mode === "edit" && !changed) return say("Change something to continue.");
  say(changed ? "Ready, with changes in " + plural(changed, "save") + "."
    : "Ready. Your original files won't be changed.");
}

// ---- Ragnarök: one file per save, and any number of them
const RAG_SAVE = /^GOWRSAVE\d+$/i;
const rag = { to_pc: { saves: [], errors: [] }, to_ps4: { saves: [], errors: [] } };

const loadRag = list => work(async () => {
  let picked = [...list];
  const mine = rag[mode], few = picked.length === 1;
  mine.errors = []; result = null;
  if (!few) picked = picked.filter(f => RAG_SAVE.test(f.name));   // folders hold other files too
  if (!picked.length) mine.errors.push("There are no GOWRSAVE files in there.");
  const names = picked.map(f => f.name.toUpperCase());
  if (new Set(names).size < names.length) {
    mine.errors.push("Two of these saves have the same name. Convert them separately.");
    return;
  }
  for (const file of picked) {
    const answer = await call("/ragnarok/load/" + mode, file, { "X-Name": encodeURIComponent(file.name) });
    if (answer.error) mine.errors.push(answer.error); else mine.saves = answer.saves;
  }
});
const askRag = (what) => work(async () => {
  const mine = rag[mode], answer = await call("/ragnarok/" + what + "/" + mode);
  result = null; mine.errors = answer.error ? [answer.error] : [];
  if (!answer.error) mine.saves = answer.saves;
});
async function dropped(transfer) {       // files, or folders with files in them
  const entries = [...transfer.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!entries.some(e => e.isDirectory)) return [...transfer.files];
  const found = [];
  const walk = async entry => {
    if (entry.isFile) return found.push(await new Promise((ok, no) => entry.file(ok, no)));
    const reader = entry.createReader();
    for (;;) {
      const some = await new Promise((ok, no) => reader.readEntries(ok, no));
      if (!some.length) return;
      for (const inside of some) await walk(inside);
    }
  };
  for (const entry of entries) await walk(entry);
  return found;
}

function renderRag() {
  const mine = rag[mode], count = mine.saves.length, good = mine.saves.filter(s => !s.problem).length;
  const well = el("section", { className: "well" + (count ? " full" : "") },
    el("h2", { textContent: mode === "to_pc" ? "PS4 saves to convert" : "PC saves to convert" }),
    el("p", { className: "note", textContent: (mode === "to_pc" ? "Already decrypted GOWRSAVE files, from a fully updated game."
      : "GOWRSAVE files.") + " Choose as many as you like, or a whole folder." }));
  if (count) well.append(el("p", { className: "file", textContent: plural(count, "save") + " chosen" }));
  for (const text of mine.errors.slice(0, 5)) well.append(el("p", { className: "problem", role: "alert", textContent: text }));
  if (mine.errors.length > 5) well.append(el("p", { className: "problem", textContent: "And " + (mine.errors.length - 5) + " more." }));
  const open = id => () => { $(id).value = ""; $(id).click(); };
  const buttons = el("div", { className: "buttons" },
    el("button", { className: "plain", textContent: "Choose saves", onclick: open("ragpicker") }),
    el("button", { className: "plain", textContent: "Choose a folder", onclick: open("ragfolder") }));
  if (START.ragnarokLive && mode === "to_ps4") buttons.append(el("button", { className: "plain",
    textContent: "Use my live PC saves", onclick: () => askRag("live") }));
  if (count) buttons.append(el("button", { className: "plain", textContent: "Remove all", onclick: () => askRag("clear") }));
  else buttons.append(el("span", { className: "note", textContent: "or drop them here", style: "align-self:center" }));
  well.append(buttons);
  well.ondragover = e => { e.preventDefault(); well.classList.add("over"); };
  well.ondragleave = e => { if (!well.contains(e.relatedTarget)) well.classList.remove("over"); };
  $("wells").className = "wells one";
  $("wells").replaceChildren(well);

  $("work").hidden = !count;
  $("work").className = "work one";
  $("savesheading").textContent = "Chosen saves";
  $("saves").replaceChildren(...mine.saves.map(save => {
    const row = el("li", {}, el("span", { textContent: save.title }),
      el("span", { className: "played", textContent: save.played }),
      el("span", { className: "name", textContent: save.name }));
    if (save.problem) row.append(el("p", { className: "problem", textContent: "Skipped: " + save.problem }));
    return row;
  }));

  $("go").textContent = busy ? "Working..." : good ? "Convert " + plural(good, "save") : "Convert";
  $("go").disabled = busy || closed || !good;
  $("open").hidden = !(result && result.path);
  if (closed) return say("NordicSave has closed. Open it again to continue.");
  if (busy) return say("Working...");
  if (result && result.error) return say(result.error);
  if (result) return say("Converted " + plural(result.done, "save") + (result.skipped ? ", skipped " + result.skipped : "") + "."
    + (result.platform === "PC" ? " Back up your PC saves, turn off Steam Cloud, then copy these into your save folder."
      : " Back up your console saves, then import each file into the save with the same number."), result.path);
  if (!count) return say("Choose the saves to convert.");
  if (!good) return say("None of these saves can be converted.");
  say("Ready. Your original files won't be changed.");
}

function render() {
  const ragnarok = game === "ragnarok";
  $("games").hidden = !!game;
  $("change").hidden = !game;
  $("change").disabled = busy;
  document.querySelector(".tabs").hidden = document.querySelector("footer").hidden = $("wells").hidden = !game;
  document.querySelector("[data-mode=edit]").hidden = $("cheats").hidden = ragnarok;
  $("subtitle").textContent = !game ? "God of War saves, moved between PS4 and PC"
    : ragnarok ? "God of War Ragnarök saves, moved between PS4 and PC (experimental)"
    : "God of War (2018) saves, moved between PS4 and PC";
  if (!game) $("work").hidden = true;
  for (const tab of document.querySelectorAll("[data-mode]")) {
    const on = tab.dataset.mode === mode;
    tab.setAttribute("aria-selected", on); tab.tabIndex = on ? 0 : -1;
  }
  if (ragnarok) return renderRag();
  $("work").className = "work";
  $("savesheading").textContent = "Saves in this file";
  if (game) { renderWells(); renderWork(); renderFooter(); }
}
// Redraw after the browser has moved focus, then put focus back.
function renderLater() {
  setTimeout(() => {
    const id = document.activeElement.id, label = document.activeElement.ariaLabel;
    render();
    const again = id ? $(id) : label && document.querySelector('[aria-label="' + label + '"]');
    if (again) again.focus();
  });
}

function setMode(next) { mode = next; scope = "all"; result = null; render(); }
const tabs = [...document.querySelectorAll("[data-mode]")];
tabs.forEach((tab, i) => {
  tab.onclick = () => { if (!busy) setMode(tab.dataset.mode); };
  tab.onkeydown = e => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const shown = tabs.filter(t => !t.hidden);
    if (step && !busy) { const next = shown[(i + step + shown.length) % shown.length]; setMode(next.dataset.mode); next.focus(); }
  };
});
for (const button of document.querySelectorAll("[data-game]"))
  button.onclick = () => { game = button.dataset.game; setMode("to_pc"); tabs[0].focus(); };
$("change").onclick = () => { if (!busy) { game = null; result = null; render(); document.querySelector("[data-game]").focus(); } };
$("ragpicker").onchange = $("ragfolder").onchange = e => loadRag(e.target.files);
$("picker").onchange = e => loadFiles(e.target.dataset.place, e.target.files);
$("scope").onchange = e => { scope = e.target.value; renderLater(); };
$("difficulty").onchange = e => { setAmount("DIFFICULTY", e.target.value === "" ? null : +e.target.value); renderLater(); };
$("maxall").onclick = () => {
  for (const [item, , most] of START.items) {
    const mine = changes[sourcePlace()], keep = scope;
    for (const slot of inScope()) {      // never lower what is already higher
      const now = (mine[slot.index] || {})[item] ?? slot.amounts[item];
      if (now === undefined || now >= most) continue;
      scope = String(slot.index); setAmount(item, most); scope = keep;
    }
  }
  renderLater();
};
$("open").onclick = () => call("/open");
$("go").onclick = () => work(async () => {
  result = game === "ragnarok" ? await call("/ragnarok/save/" + mode)
    : await call("/save", JSON.stringify({ mode, changes: changes[sourcePlace()] }));
});
// Dropping a file outside a box must not make the window navigate to it.
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", async e => { e.preventDefault();
  if (!game) return;
  if (game === "ragnarok") return loadRag(await dropped(e.dataTransfer));
  if (e.dataTransfer.files.length) loadFiles(sourcePlace(), e.dataTransfer.files); });

const link = new EventSource("/window?" + START.token);
link.onopen = () => { if (closed) { closed = false; render(); } };
link.onerror = () => { closed = true; render(); };
render();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
