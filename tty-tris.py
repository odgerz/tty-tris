#!/usr/bin/env python3
"""
tty-tris.py — classic NTSC NES Tetris (Nintendo, 1989) in the terminal.
Zero external dependencies (Python 3 stdlib + curses).

Authentic NTSC NES rules implemented:
  * 10x20 well (+2 hidden rows above, rows -2..-1) and the right-handed
    Nintendo Rotation System: exact NES orientation table, spawn pivot (5, 0),
    no wall kicks, no hard drop, no hold, no ghost (optional --ghost).
  * Locking: a piece locks on the gravity/soft-drop tick where it cannot move
    down. While it rests it can still slide/spin until that tick (NES has no
    separate lock delay; the effective delay is the remaining drop timer).
  * NES randomizer: roll 0..7; 7 (dummy) or a repeat of the last piece triggers
    one reroll 0..6. The first piece is rolled 0..6.
  * NTSC gravity table (frames per row at 60.0988 Hz), 1/2G soft drop
    (2 frames/row), soft-drop points, ARE 10..18 frames by lock height,
    ~20-frame line clear with the center-out column wipe, Tetris flash.
  * NES level transitions (incl. the start-level 10..15 quirk), scoring with
    the post-transition level, 10-level cycling palettes, piece statistics.
  * Pause hides the playfield, like the NES.
  * Cells locked above visible row 0 are discarded, like the NES.

Extras (not on the NES):
  * Space hard drop (default on): drops the piece to the bottom and locks it,
    scoring 2 points per row dropped. --strict-nes disables it for pure 1989
    rules. Space still starts/restarts on the title and game-over screens.
  * --ghost landing preview.
  * --crt / --phosphor monochrome green phosphor styling.
  * H / Tab hides or shows the STATISTICS panel.

Terminal caveat: curses/terminals only deliver key presses (plus OS key
auto-repeat), never key releases. So:
  * Left/Right move one cell per key event: taps are crisp (hypertap style) and
    OS key-repeat slides the piece. The NES DAS (16-frame delay, 6-frame
    repeat) is therefore driven by your terminal's repeat settings.
  * Soft drop: a single Down/S tap drops exactly one row. Continuous 1/2G soft
    drop (2 frames/row, or the level gravity if faster) only engages once a
    second Down/S event (OS auto-repeat) arrives, and ends shortly after the
    repeats stop. Because the OS waits before its first repeat, a held Down
    pauses briefly after the first row. Soft-drop state is cleared whenever a
    new piece spawns, so a held Down never carries over to the next piece.

Controls:
  Left/Right, A/D    Move            Down, S        Soft drop
  X / Up / W         Rotate CW       Z / K          Rotate CCW
  Space              Hard drop (unless --strict-nes)
  P                  Pause           R              Restart (level select)
  H / Tab            Hide/show STATISTICS panel
  Q / Esc            Quit
  Title screen: Left/Right or Up/Down pick level, A toggles +10 (levels 10-19),
  0-9 jump to a level, Enter/Space starts.
"""

import argparse
import curses
import json
import locale
import os
import random
import sys
import time

NTSC_FPS = 60.0988
FRAME_DT = 1.0 / NTSC_FPS

WIDTH = 10
HEIGHT = 20
HIDDEN = 2  # rows -2 and -1 above the visible well (NES allows squares there)

MIN_COLS = 60
MIN_ROWS = 24

# Layout (relative columns), total width 56, height 24
LAYOUT_W = 56
LEFT_X = 0          # STATISTICS panel, 16 wide
WELL_X = 18         # well border; interior starts at WELL_X + 1
RIGHT_X = 41        # right panel, 15 wide

PIECE_NAMES = ["T", "J", "Z", "O", "S", "L", "I"]

# NES orientation table ($8A9C): (x, y) offsets from the pivot, y grows downward.
ORIENTATIONS = {
    "T": [
        [(-1, 0), (0, 0), (1, 0), (0, -1)],   # up
        [(0, -1), (0, 0), (1, 0), (0, 1)],    # right
        [(-1, 0), (0, 0), (1, 0), (0, 1)],    # down (spawn)
        [(0, -1), (-1, 0), (0, 0), (0, 1)],   # left
    ],
    "J": [
        [(0, -1), (0, 0), (-1, 1), (0, 1)],   # left
        [(-1, -1), (-1, 0), (0, 0), (1, 0)],  # up
        [(0, -1), (1, -1), (0, 0), (0, 1)],   # right
        [(-1, 0), (0, 0), (1, 0), (1, 1)],    # down (spawn)
    ],
    "Z": [
        [(-1, 0), (0, 0), (0, 1), (1, 1)],    # horizontal (spawn)
        [(1, -1), (0, 0), (1, 0), (0, 1)],    # vertical
    ],
    "O": [
        [(-1, 0), (0, 0), (-1, 1), (0, 1)],
    ],
    "S": [
        [(0, 0), (1, 0), (-1, 1), (0, 1)],    # horizontal (spawn)
        [(0, -1), (0, 0), (1, 0), (1, 1)],    # vertical
    ],
    "L": [
        [(0, -1), (0, 0), (0, 1), (1, 1)],    # right
        [(-1, 0), (0, 0), (1, 0), (-1, 1)],   # down (spawn)
        [(-1, -1), (0, -1), (0, 0), (0, 1)],  # left
        [(1, -1), (-1, 0), (0, 0), (1, 0)],   # up
    ],
    "I": [
        [(0, -2), (0, -1), (0, 0), (0, 1)],   # vertical
        [(-2, 0), (-1, 0), (0, 0), (1, 0)],   # horizontal (spawn)
    ],
}
SPAWN_STATE = {"T": 2, "J": 3, "Z": 0, "O": 0, "S": 0, "L": 1, "I": 1}

# NES rotation table ($88EE): state -> (ccw, cw)
ROT_CCW = {
    "T": [3, 0, 1, 2],
    "J": [3, 0, 1, 2],
    "L": [3, 0, 1, 2],
    "Z": [1, 0],
    "S": [1, 0],
    "I": [1, 0],
    "O": [0],
}
ROT_CW = {
    "T": [1, 2, 3, 0],
    "J": [1, 2, 3, 0],
    "L": [1, 2, 3, 0],
    "Z": [1, 0],
    "S": [1, 0],
    "I": [1, 0],
    "O": [0],
}

# Tile style per piece: T/O/I use the white "highlight" tile, J/S the level's
# primary color (palette color 3), L/Z the secondary color (palette color 4).
PIECE_STYLE = {"T": "H", "O": "H", "I": "H", "J": "P", "S": "P", "L": "S", "Z": "S"}

# NES color table ($984C), levels mod 10: (primary $984E, secondary $984F)
LEVEL_PALETTE_NES = [
    (0x21, 0x12), (0x29, 0x1A), (0x24, 0x14), (0x2A, 0x12), (0x2B, 0x15),
    (0x22, 0x2B), (0x00, 0x16), (0x05, 0x13), (0x16, 0x12), (0x27, 0x16),
]

# 2C02 RGB approximations
NES_RGB = {
    0x00: (0x74, 0x74, 0x74), 0x05: (0x8E, 0x1C, 0x4B), 0x12: (0x22, 0x3C, 0xD0),
    0x13: (0x5B, 0x1C, 0xD0), 0x14: (0x84, 0x10, 0xB0), 0x15: (0x9E, 0x14, 0x74),
    0x16: (0xA0, 0x20, 0x20), 0x1A: (0x20, 0x80, 0x20), 0x21: (0x3C, 0x7C, 0xF0),
    0x22: (0x68, 0x58, 0xF0), 0x24: (0xC0, 0x40, 0xC0), 0x27: (0xE0, 0x70, 0x18),
    0x29: (0x40, 0xB0, 0x30), 0x2A: (0x30, 0xB0, 0x60), 0x2B: (0x28, 0xA8, 0x90),
    0x30: (0xFC, 0xFC, 0xFC),
}

LINE_POINTS = {1: 40, 2: 100, 3: 300, 4: 1200}
CLEAR_WIPE = [(4, 5), (3, 6), (2, 7), (1, 8), (0, 9)]
CLEAR_FRAMES = 20
ENTRY_FRAMES = 96  # first piece of a game hangs for 96 frames unless Down is pressed

TOP_SCORE_PATH = os.path.join(
    os.path.expanduser("~"), ".local", "share", "tty-tris", "top_score.json"
)


# --------------------------------------------------------------------------
# Pure rules
# --------------------------------------------------------------------------

def gravity_frames(level: int) -> int:
    """NTSC NES frames per gravity row."""
    if level < 9:
        return 48 - 5 * max(level, 0)
    if level == 9:
        return 6
    if level <= 12:
        return 5
    if level <= 15:
        return 4
    if level <= 18:
        return 3
    if level <= 28:
        return 2
    return 1


def first_transition_lines(start_level: int) -> int:
    """Lines at which the first level-up happens (NES formula incl. its quirk)."""
    return min(start_level * 10 + 10, max(100, start_level * 10 - 50))


def level_for_lines(start_level: int, lines: int) -> int:
    first = first_transition_lines(start_level)
    if lines < first:
        return start_level
    return start_level + 1 + (lines - first) // 10


def entry_delay_frames(pivot_y: int) -> int:
    """ARE: 10 frames for pivot on row 18/19, +2 per 4 rows higher, max 18."""
    if pivot_y >= 18:
        return 10
    return min(18, 12 + 2 * ((17 - pivot_y) // 4))


def line_clear_points(cleared: int, level: int) -> int:
    return LINE_POINTS.get(cleared, 0) * (level + 1)


def soft_drop_points(rows: int) -> int:
    """NES adds holdDownPoints - 1, and only when holdDownPoints >= 2."""
    return rows - 1 if rows >= 2 else 0


class Randomizer:
    """Classic NES 2-roll randomizer (piece ids 0..6 = T J Z O S L I)."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.last = None

    def next(self) -> int:
        if self.last is None:
            p = self.rng.randint(0, 6)
        else:
            r = self.rng.randint(0, 7)
            if r == 7 or r == self.last:
                p = self.rng.randint(0, 6)
            else:
                p = r
        self.last = p
        return p


def cells_for(piece: str, state: int, px: int, py: int):
    return [(px + dx, py + dy) for dx, dy in ORIENTATIONS[piece][state]]


# --------------------------------------------------------------------------
# Game model (no curses; driven one NES frame at a time)
# --------------------------------------------------------------------------

class Game:
    def __init__(self, start_level=0, rng=None, top_score=0):
        self.start_level = start_level
        self.randomizer = Randomizer(rng)
        self.top_score = top_score
        self.reset()

    def reset(self):
        self.board = [[None] * WIDTH for _ in range(HEIGHT + HIDDEN)]
        self.level = self.start_level
        self.lines = 0
        self.score = 0
        self.stats = [0] * 7
        self.frame = 0
        self.piece = None
        self.state = 0
        self.px = 5
        self.py = 0
        self.next_piece = self.randomizer.next()
        self.fall_timer = 0
        self.soft_rows = 0
        self.soft_tick = 0
        self.pending_are = 0
        self.phase = "entry"      # entry | fall | are | clear | over
        self.phase_timer = ENTRY_FRAMES
        self.clear_rows = []
        self.clear_snapshot = None
        self.over_timer = 0
        self.paused = False
        self.spawn_serial = 0
        self.spawn(opening=True)

    # --- board helpers -------------------------------------------------
    def valid(self, piece, state, px, py) -> bool:
        for x, y in cells_for(piece, state, px, py):
            if x < 0 or x >= WIDTH or y >= HEIGHT or y < -HIDDEN:
                return False
            if self.board[y + HIDDEN][x] is not None:
                return False
        return True

    def spawn(self, opening=False):
        idx = self.next_piece
        self.next_piece = self.randomizer.next()
        self.piece = PIECE_NAMES[idx]
        self.state = SPAWN_STATE[self.piece]
        self.px, self.py = 5, 0
        self.fall_timer = 0
        self.soft_rows = 0
        self.soft_tick = 0
        self.spawn_serial += 1
        if not self.valid(self.piece, self.state, self.px, self.py):
            # top-out: the failed piece is not counted in STATISTICS
            self.phase = "over"
            self.over_timer = 0
            self.update_top()
        else:
            self.stats[idx] += 1
            if opening:
                # authentic 96-frame hang of the first piece
                self.phase = "entry"
                self.phase_timer = ENTRY_FRAMES
            else:
                self.phase = "fall"

    def update_top(self):
        if self.score > self.top_score:
            self.top_score = self.score

    # --- controls ------------------------------------------------------
    def move(self, dx) -> bool:
        if self.phase != "fall" or self.paused:
            return False
        if self.valid(self.piece, self.state, self.px + dx, self.py):
            self.px += dx
            return True
        return False

    def rotate(self, cw=True) -> bool:
        if self.phase != "fall" or self.paused:
            return False
        table = ROT_CW if cw else ROT_CCW
        ns = table[self.piece][self.state]
        if ns == self.state:
            return False
        if self.valid(self.piece, ns, self.px, self.py):
            self.state = ns
            return True
        return False

    def grounded(self) -> bool:
        return not self.valid(self.piece, self.state, self.px, self.py + 1)

    def ghost_y(self) -> int:
        y = self.py
        while self.valid(self.piece, self.state, self.px, y + 1):
            y += 1
        return y

    def hard_drop(self) -> bool:
        """Drop to the lowest valid row and lock immediately (+2 per row)."""
        if self.paused:
            return False
        if self.phase == "entry":
            self.phase = "fall"
        if self.phase != "fall":
            return False
        target = self.ghost_y()
        rows = target - self.py
        self.py = target
        self.score += 2 * rows
        self.soft_rows = 0
        self.lock()
        return True

    # --- frame steps ---------------------------------------------------
    def step(self, soft=False):
        """Advance one NTSC frame. soft = soft drop engaged this frame."""
        if self.paused:
            return
        self.frame += 1
        if self.phase == "entry":
            self.phase_timer -= 1
            if soft or self.phase_timer <= 0:
                self.phase = "fall"
            return
        if self.phase == "fall":
            self.step_fall(soft)
        elif self.phase == "are":
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                self.spawn()
        elif self.phase == "clear":
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                self.finish_clear()
        elif self.phase == "over":
            self.over_timer += 1

    def step_fall(self, soft):
        if soft:
            # 1/2G: one row every 2 frames, but never slower than gravity
            interval = min(2, gravity_frames(self.level))
            self.soft_tick += 1
            if self.soft_tick >= interval:
                self.soft_tick = 0
                self.drop_one(True)
            return
        self.soft_tick = 0
        if self.soft_rows:
            self.soft_rows = 0  # soft drop interrupted before lock
        self.fall_timer += 1
        if self.fall_timer >= gravity_frames(self.level):
            self.fall_timer = 0
            self.drop_one(False)

    def drop_one(self, soft):
        if self.valid(self.piece, self.state, self.px, self.py + 1):
            self.py += 1
            self.fall_timer = 0
            if soft:
                self.soft_rows += 1
            return
        if not soft:
            self.soft_rows = 0
        self.lock()

    def lock(self):
        lock_y = self.py
        for x, y in cells_for(self.piece, self.state, self.px, self.py):
            if y >= 0:  # NES does not store squares locked above row 0
                self.board[y + HIDDEN][x] = self.piece
        self.score += soft_drop_points(self.soft_rows)
        self.soft_rows = 0
        rows = [y for y in range(HEIGHT + HIDDEN) if all(c is not None for c in self.board[y])]
        are = entry_delay_frames(lock_y)
        if rows:
            self.clear_rows = rows
            self.clear_snapshot = [r[:] for r in self.board]
            for y in rows:
                del self.board[y]
                self.board.insert(0, [None] * WIDTH)
            n = len(rows)
            self.lines += n
            self.level = level_for_lines(self.start_level, self.lines)
            self.score += line_clear_points(n, self.level)
            self.phase = "clear"
            self.phase_timer = CLEAR_FRAMES
            self.pending_are = are
        else:
            self.phase = "are"
            self.phase_timer = are
        self.update_top()

    def finish_clear(self):
        self.clear_rows = []
        self.clear_snapshot = None
        self.phase = "are"
        self.phase_timer = self.pending_are

    def clear_step(self) -> int:
        """Wipe step 0..4 during the line clear animation."""
        elapsed = CLEAR_FRAMES - self.phase_timer
        return max(0, min(4, elapsed // 4))


# --------------------------------------------------------------------------
# High score
# --------------------------------------------------------------------------

def load_top_score() -> int:
    try:
        with open(TOP_SCORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        val = data.get("top_score", 0)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return 0
        return max(0, int(val))
    except Exception:
        return 0


def save_top_score(score: int) -> None:
    tmp = TOP_SCORE_PATH + ".tmp"
    try:
        os.makedirs(os.path.dirname(TOP_SCORE_PATH), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"top_score": int(score)}, f)
        os.replace(tmp, TOP_SCORE_PATH)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def safe_addstr(win, y, x, text, attr=0):
    max_y, max_x = win.getmaxyx()
    if y < 0 or y >= max_y or x >= max_x:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    if x + len(text) >= max_x:
        text = text[: max_x - x - 1] if y == max_y - 1 else text[: max_x - x]
    if not text:
        return
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass


class Renderer:
    def __init__(self, ascii_only=False, no_color=False, crt=False):
        self.ascii = ascii_only
        self.crt = crt
        self.color = False
        self.colors256 = False
        self.pairs = {}
        self.level_loaded = None
        self.ui = {}
        if not no_color and curses.has_colors():
            try:
                curses.start_color()
                try:
                    curses.use_default_colors()
                    bg = -1
                except curses.error:
                    bg = curses.COLOR_BLACK
                self.bg = bg
                self.colors256 = curses.COLORS >= 256
                if self.crt and not self.colors256 and curses.COLORS < 8:
                    self.color = False
                else:
                    self.color = True
                    self.init_ui_pairs()
            except curses.error:
                self.color = False

    # color helpers
    @staticmethod
    def nearest_256(rgb):
        r, g, b = rgb
        if max(rgb) - min(rgb) < 12:
            gray = round((sum(rgb) / 3 - 8) / 10)
            return 232 + max(0, min(23, gray)) if sum(rgb) / 3 > 4 else 16
        q = [round(c / 255 * 5) for c in rgb]
        return 16 + 36 * q[0] + 6 * q[1] + q[2]

    @staticmethod
    def nearest_8(rgb):
        r, g, b = rgb
        if min(rgb) > 200:
            return curses.COLOR_WHITE, True
        idx = (1 if r > 96 else 0) | (2 if g > 96 else 0) | (4 if b > 96 else 0)
        bright = max(rgb) > 170
        return idx, bright

    def pair(self, n, fg, bg):
        try:
            curses.init_pair(n, fg, bg)
        except curses.error:
            pass
        return curses.color_pair(n)

    def fg_for(self, rgb):
        if self.colors256:
            return self.nearest_256(rgb), 0
        c, bright = self.nearest_8(rgb)
        return c, (curses.A_BOLD if bright else 0)

    def init_ui_pairs(self):
        bg = self.bg
        if self.crt:
            # monochrome phosphor: bright / normal / dim green
            if self.colors256:
                bright, normal, dim = 120, 41, 29
            else:
                bright, normal, dim = curses.COLOR_GREEN, curses.COLOR_GREEN, curses.COLOR_GREEN
            self.ui["text"] = self.pair(1, bright, bg) | curses.A_BOLD
            self.ui["label"] = self.pair(2, bright, bg) | curses.A_BOLD
            self.ui["border"] = self.pair(3, normal, bg) | (0 if self.colors256 else curses.A_BOLD)
            self.ui["dim"] = self.pair(4, dim, bg) | (curses.A_DIM if not self.colors256 else 0)
            self.ui["title"] = self.pair(5, bright, bg) | curses.A_BOLD
            self.ui["flash"] = self.pair(6, curses.COLOR_BLACK, bright)
            return
        white, wb = self.fg_for(NES_RGB[0x30])
        self.ui["text"] = self.pair(1, white, bg) | wb
        self.ui["label"] = self.pair(2, curses.COLOR_WHITE if not self.colors256 else 252, bg) | curses.A_BOLD
        cyan, cb = self.fg_for((0x3C, 0xBC, 0xFC))
        self.ui["border"] = self.pair(3, cyan, bg) | cb
        self.ui["dim"] = self.pair(4, curses.COLOR_WHITE if not self.colors256 else 245, bg) | curses.A_DIM
        red, rb = self.fg_for((0xF8, 0x38, 0x00))
        self.ui["title"] = self.pair(5, red, bg) | rb | curses.A_BOLD
        self.ui["flash"] = self.pair(6, curses.COLOR_BLACK, white)

    def load_level_palette(self, level):
        if not self.color or self.level_loaded == level % 10:
            return
        self.level_loaded = level % 10
        self.pairs.update(self.level_styles(level))
        self.pairs["ghost"] = self.ui["dim"]

    def level_colors(self, level):
        """(color, extra attr, pair number) per tile style H/P/S for a level."""
        if self.crt:
            if self.colors256:
                return {"H": (120, curses.A_BOLD, 10), "P": (41, curses.A_BOLD, 11), "S": (35, 0, 12)}
            g = curses.COLOR_GREEN
            return {"H": (g, curses.A_BOLD, 10), "P": (g, 0, 11), "S": (g, curses.A_DIM, 12)}
        prim, sec = LEVEL_PALETTE_NES[level % 10]
        mapped = {}
        for i, (style, code) in enumerate((("H", 0x30), ("P", prim), ("S", sec))):
            fg, extra = self.fg_for(NES_RGB[code])
            mapped[style] = [fg, extra, 10 + i]
        # Keep primary and secondary visually distinct (NES level 1 maps both
        # greens onto the same 256-color index).
        if mapped["P"][:2] == mapped["S"][:2]:
            fg, extra, n = mapped["S"]
            if self.colors256:
                mapped["S"] = [22 if fg != 22 else 28, 0, n]
            else:
                mapped["S"] = [fg, 0 if extra & curses.A_BOLD else curses.A_BOLD, n]
        return {k: tuple(v) for k, v in mapped.items()}

    def level_styles(self, level):
        """Curses attribute for each tile style (H/P/S) at a level."""
        bg = getattr(self, "bg", -1)
        out = {}
        for style, (fg, extra, n) in self.level_colors(level).items():
            out[style] = self.pair(n, fg, bg) | extra | (0 if extra & curses.A_DIM else curses.A_BOLD)
        return out
        prim, sec = LEVEL_PALETTE_NES[level % 10]
        out = {}
        mapped = {}
        for i, (style, code) in enumerate((("H", 0x30), ("P", prim), ("S", sec))):
            fg, extra = self.fg_for(NES_RGB[code])
            mapped[style] = (fg, extra)
        # Keep primary and secondary visually distinct (NES level 1 maps both
        # greens onto the same 256-color index).
        if mapped["P"] == mapped["S"]:
            fg, extra = mapped["S"]
            if self.colors256:
                mapped["S"] = (22, 0) if fg != 22 else (28, 0)
            else:
                mapped["S"] = (fg, 0 if extra & curses.A_BOLD else curses.A_BOLD)
        for i, style in enumerate(("H", "P", "S")):
            fg, extra = mapped[style]
            out[style] = self.pair(10 + i, fg, bg) | extra | curses.A_BOLD
        if not self.colors256 and mapped["S"][1] == 0 and mapped["P"][1] == 0:
            pass
        return out

    def attr(self, name):
        if not self.color:
            return curses.A_BOLD if name in ("label", "title") else 0
        return self.ui.get(name, 0)

    # block glyphs: (text, uses_fill_pair)
    def block(self, style):
        if self.ascii:
            return {"H": "[]", "P": "##", "S": "==", "ghost": ".."}[style], False
        if style == "ghost":
            return "░░", False
        if not self.color:
            # monochrome terminal: distinguish styles by shading
            return {"H": "██", "P": "▓▓", "S": "▒▒"}[style], False
        return "██", False

    def draw_cell(self, scr, y, x, piece, ghost=False):
        if ghost:
            text, fill = self.block("ghost")
            safe_addstr(scr, y, x, text, self.pairs.get("ghost", curses.A_DIM) if self.color else curses.A_DIM)
            return
        style = PIECE_STYLE[piece]
        text, fill = self.block(style)
        attr = self.pairs.get(style + "fill" if fill else style, 0) if self.color else 0
        if not self.color and style == "H":
            attr = curses.A_BOLD
        safe_addstr(scr, y, x, text, attr)

    def box(self, scr, top, left, h, w, attr):
        if self.ascii:
            tl, tr, bl, br, hz, vt = "+", "+", "+", "+", "-", "|"
        else:
            tl, tr, bl, br, hz, vt = "┌", "┐", "└", "┘", "─", "│"
        safe_addstr(scr, top, left, tl + hz * (w - 2) + tr, attr)
        for r in range(top + 1, top + h - 1):
            safe_addstr(scr, r, left, vt, attr)
            safe_addstr(scr, r, left + w - 1, vt, attr)
        safe_addstr(scr, top + h - 1, left, bl + hz * (w - 2) + br, attr)


def draw_mini(rend, scr, y, x, piece):
    """Draw a spawn-orientation preview; returns nothing. Preview is 4 cols x 2 rows."""
    cells = ORIENTATIONS[piece][SPAWN_STATE[piece]]
    minx = min(c[0] for c in cells)
    miny = min(c[1] for c in cells)
    for dx, dy in cells:
        rend.draw_cell(scr, y + dy - miny, x + 2 * (dx - minx), piece)


def render(scr, rend, game, ui, ghost=False):
    scr.erase()
    rows, cols = scr.getmaxyx()
    if rows < MIN_ROWS or cols < MIN_COLS:
        msg = f"Need {MIN_COLS}x{MIN_ROWS} (have {cols}x{rows})"
        safe_addstr(scr, max(0, rows // 2), max(0, (cols - len(msg)) // 2), msg, rend.attr("label"))
        scr.refresh()
        return
    oy = (rows - 24) // 2
    ox = (cols - LAYOUT_W) // 2
    level_for_color = game.level if game else ui["level"]
    rend.load_level_palette(level_for_color)
    border = rend.attr("border")
    label = rend.attr("label")
    text = rend.attr("text")
    dim = rend.attr("dim")

    # ---- left panel: STATISTICS (compact one-row-per-piece list)
    lx = ox + LEFT_X
    if ui.get("show_stats", True):
        rend.box(scr, oy + 1, lx, 22, 16, border)
        safe_addstr(scr, oy + 1, lx + 3, "STATISTICS", label)
        for i, name in enumerate(PIECE_NAMES):
            ry = oy + 4 + i * 2
            count = game.stats[i] if game else 0
            safe_addstr(scr, ry, lx + 3, name, label)
            rend.draw_cell(scr, ry, lx + 6, name)
            safe_addstr(scr, ry, lx + 10, f"{min(count, 999):03d}", text)

    # ---- center well
    wx = ox + WELL_X
    rend.box(scr, oy + 1, wx, 22, 22, border)
    if game is None:
        draw_title(scr, rend, ui, wx, oy)
    else:
        draw_playfield(scr, rend, game, wx, oy, ghost)
    safe_addstr(scr, oy + 0, wx + 6, "TTY-TRIS", rend.attr("title"))

    # ---- right panel
    rx = ox + RIGHT_X
    def stat(y, name, value):
        rend.box(scr, oy + y, rx, 3, 15, border)
        safe_addstr(scr, oy + y, rx + 2, name, label)
        safe_addstr(scr, oy + y + 1, rx + 15 - 2 - len(value), value, text)

    lines = game.lines if game else 0
    score = game.score if game else 0
    top = game.top_score if game else ui["top"]
    level = game.level if game else ui["level"]
    stat(1, "LINES", f"{min(lines, 999):03d}")
    stat(4, "TOP", f"{min(top, 999999):06d}")
    stat(7, "SCORE", f"{min(score, 999999):06d}")
    rend.box(scr, oy + 10, rx, 5, 15, border)
    safe_addstr(scr, oy + 10, rx + 2, "NEXT", label)
    if game is not None and game.phase != "over":
        nxt = PIECE_NAMES[game.next_piece]
        cells = ORIENTATIONS[nxt][SPAWN_STATE[nxt]]
        w = max(c[0] for c in cells) - min(c[0] for c in cells) + 1
        draw_mini(rend, scr, oy + 12, rx + (15 - 2 * w) // 2, nxt)
    stat(15, "LEVEL", f"{level:02d}")
    legend = [
        ("<>/AD", "MOVE"),
        ("v/S", "DROP"),
    ]
    legend += [
        ("X/Z", "ROT CW/CCW"),
        ("P", "PAUSE"),
        ("H/TAB", "STATS"),
        ("R/Q", "RESET/QUIT"),
    ]
    for i, (k, v) in enumerate(legend):
        safe_addstr(scr, oy + 18 + i, rx + 1, f"{k:<4} {v}", label)
    scr.refresh()


def draw_title(scr, rend, ui, wx, oy):
    t = rend.attr("title")
    label = rend.attr("label")
    text = rend.attr("text")
    dim = rend.attr("dim")
    logo = [
        " ___ ___ ___ ___ ",
        "  |  |-   |  |__)",
        "  |  |__  |  |  /",
    ] if rend.ascii else [
        "█▀▀ █▀▀ █▀▀ █▀▄ ▀█▀",
        " █  ██   █  █▀▄  █ ",
        " █  ███  █  █ █ ▀█▀",
    ]
    base = oy + 4
    for i, line in enumerate(logo):
        safe_addstr(scr, base + i, wx + 1 + (20 - len(line)) // 2, line, t)
    safe_addstr(scr, oy + 9, wx + 1 + (20 - 14) // 2, "A-TYPE  MARATHON"[:20], label)
    safe_addstr(scr, oy + 12, wx + 4, "LEVEL", label)
    lv = ui["level"]
    safe_addstr(scr, oy + 12, wx + 11, f"< {lv:02d} >", text | curses.A_BOLD)
    if 10 <= lv <= 19:
        safe_addstr(scr, oy + 13, wx + 6, "(+10 A-TYPE)", dim)
    safe_addstr(scr, oy + 16, wx + 2, "ARROWS: LEVEL", dim)
    safe_addstr(scr, oy + 17, wx + 2, "A: +10   0-9: SET", dim)
    safe_addstr(scr, oy + 19, wx + 2, "ENTER: START", label)
    safe_addstr(scr, oy + 20, wx + 2, "Q: QUIT", dim)
    safe_addstr(scr, oy + 22, wx + 3, f"TOP {min(ui['top'], 999999):06d}", text)


def draw_playfield(scr, rend, game, wx, oy, ghost):
    ix = wx + 1
    iy = oy + 2
    label = rend.attr("label")
    text = rend.attr("text")
    if game.paused:
        safe_addstr(scr, oy + 11, ix + 7, "PAUSE", label | curses.A_REVERSE)
        return

    board = game.board
    clearing = game.phase == "clear" and game.clear_snapshot is not None
    if clearing:
        board = game.clear_snapshot

    # ghost
    ghost_cells = set()
    if ghost and game.phase == "fall":
        gy = game.ghost_y()
        if gy != game.py:
            ghost_cells = set(cells_for(game.piece, game.state, game.px, gy))

    active = {}
    if game.phase in ("fall", "entry"):
        for c in cells_for(game.piece, game.state, game.px, game.py):
            active[c] = game.piece

    step = game.clear_step() if clearing else -1
    wiped = set()
    for s in range(step + 1):
        wiped.update(CLEAR_WIPE[s])
    tetris = clearing and len(game.clear_rows) == 4
    flash = tetris and (CLEAR_FRAMES - game.phase_timer) % 4 < 2

    for y in range(HEIGHT):
        for x in range(WIDTH):
            sy, sx = iy + y, ix + 2 * x
            if clearing and (y + HIDDEN) in game.clear_rows and x in wiped:
                if flash:
                    safe_addstr(scr, sy, sx, "  ", rend.ui.get("flash", curses.A_REVERSE) if rend.color else curses.A_REVERSE)
                continue
            if (x, y) in active:
                rend.draw_cell(scr, sy, sx, active[(x, y)])
            elif board[y + HIDDEN][x] is not None:
                if flash and (y + HIDDEN) in game.clear_rows:
                    safe_addstr(scr, sy, sx, "██" if not rend.ascii else "[]",
                                rend.ui.get("flash", curses.A_REVERSE) if rend.color else curses.A_REVERSE)
                else:
                    rend.draw_cell(scr, sy, sx, board[y + HIDDEN][x])
            elif (x, y) in ghost_cells:
                rend.draw_cell(scr, sy, sx, None, ghost=True)

    if game.phase == "over":
        # curtain: fill rows from top to bottom, 4 frames per row
        filled = min(HEIGHT, game.over_timer // 4)
        for y in range(filled):
            for x in range(WIDTH):
                safe_addstr(scr, iy + y, ix + 2 * x, "::" if rend.ascii else "▓▓", rend.attr("dim"))
        if filled >= HEIGHT:
            safe_addstr(scr, oy + 10, ix + 5, " GAME OVER ", label | curses.A_REVERSE)
            safe_addstr(scr, oy + 12, ix + 2, "R: LEVEL SELECT", text)
            safe_addstr(scr, oy + 13, ix + 2, "Q: QUIT", text)


# --------------------------------------------------------------------------
# Input handling
# --------------------------------------------------------------------------

class SoftDropTracker:
    """Infer Down-held from key presses/auto-repeat (terminals give no key-up).

    A single Down/S tap drops exactly one row and never engages continuous
    soft drop. Continuous soft drop engages only when a second Down/S event
    (OS auto-repeat) arrives within REPEAT_WINDOW, and ends RELEASE_GRACE
    after the last repeat. After a new piece spawns, further repeats of a
    Down that was already held are ignored until a release gap is seen.
    """

    REPEAT_WINDOW = 0.75   # first press -> first auto-repeat can take ~0.5-0.6 s
    RELEASE_GRACE = 0.15   # once repeats are flowing, a gap means released
    CARRY_GAP = 0.15       # gap that marks a release while ignoring held repeats

    def __init__(self):
        self.active = False
        self.pending = False     # one fresh press seen, waiting for a repeat
        self.ignore = False      # held Down carried across a spawn
        self.last = None

    def press(self, now) -> bool:
        """Register a Down/S event. Returns True if it is a fresh tap."""
        last = self.last
        self.last = now
        if self.ignore:
            return False
        if self.active:
            return False
        if self.pending and last is not None and now - last <= self.REPEAT_WINDOW:
            self.active = True
            self.pending = False
            return False
        self.pending = True
        return True

    def release_check(self, now):
        if self.last is None:
            return
        gap = now - self.last
        if self.active and gap > self.RELEASE_GRACE:
            self.active = False
        if self.pending and gap > self.REPEAT_WINDOW:
            self.pending = False
        if self.ignore and gap > self.CARRY_GAP:
            self.ignore = False

    def on_spawn(self, now):
        """New piece: drop continuous state; ignore repeats of a still-held Down."""
        held = (self.active or self.ignore) and self.last is not None and now - self.last <= self.REPEAT_WINDOW
        self.active = False
        self.pending = False
        self.ignore = held

    def cancel(self):
        self.active = False
        self.pending = False
        self.ignore = False


LEFT_KEYS = {curses.KEY_LEFT, ord("a"), ord("A")}
RIGHT_KEYS = {curses.KEY_RIGHT, ord("d"), ord("D")}
DOWN_KEYS = {curses.KEY_DOWN, ord("s"), ord("S")}
CW_KEYS = {ord("x"), ord("X"), curses.KEY_UP, ord("w"), ord("W")}
CCW_KEYS = {ord("z"), ord("Z"), ord("k"), ord("K")}
TAB_KEYS = {9, curses.KEY_BTAB} if hasattr(curses, "KEY_BTAB") else {9}


def read_escape(scr):
    """Called after ESC was read. Returns a key code, None (ignore), or "quit".

    CSI sequences (ESC [ ...) are consumed through their final byte
    (0x40..0x7E) so unknown sequences never leak trailing bytes as commands.
    """
    nxt = scr.getch()
    if nxt == -1:
        return "quit"
    arrows = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN,
              ord("C"): curses.KEY_RIGHT, ord("D"): curses.KEY_LEFT}
    if nxt == ord("["):
        params = b""
        for _ in range(32):
            c = scr.getch()
            if c == -1:
                return None
            if 0x40 <= c <= 0x7E:
                if not params and c in arrows:
                    return arrows[c]
                if params == b"Z":
                    return 9
                return None
            params += bytes([c])
        return None
    if nxt == ord("O"):
        c = scr.getch()
        return arrows.get(c)
    return None


def run(scr, args):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    scr.keypad(True)
    scr.nodelay(True)
    ascii_only = args.ascii or "utf" not in (locale.getpreferredencoding(False) or "").lower()
    no_color = args.no_color or bool(os.environ.get("NO_COLOR"))
    rend = Renderer(ascii_only, no_color, crt=args.crt)
    strict = bool(args.strict_nes)
    top = load_top_score()
    saved_top = top
    start_level = args.level if args.level is not None else 0
    ui = {
        "level": start_level,
        "top": top,
        "show_stats": True,
        "strict": strict,
        "level_max": 29 if start_level >= 20 else 19,
    }
    game = None
    soft = SoftDropTracker()
    seen_serial = 0

    def persist():
        nonlocal saved_top, top
        if game is not None:
            top = max(top, game.top_score)
        if top > saved_top:
            save_top_score(top)
            saved_top = top

    acc = 0.0
    last = time.monotonic()
    running = True
    try:
        while running:
            now = time.monotonic()
            acc += now - last
            last = now
            rows, cols = scr.getmaxyx()
            too_small = rows < MIN_ROWS or cols < MIN_COLS

            # input
            while True:
                try:
                    ch = scr.getch()
                except curses.error:
                    ch = -1
                if ch == -1:
                    break
                if ch == 27:
                    res = read_escape(scr)
                    if res == "quit":
                        running = False
                        break
                    if res is None:
                        continue
                    ch = res
                if ch == curses.KEY_RESIZE:
                    continue
                if ch in (ord("q"), ord("Q")):
                    running = False
                    break
                if ch in (ord("h"), ord("H")) or ch in TAB_KEYS:
                    ui["show_stats"] = not ui["show_stats"]
                    continue
                if too_small:
                    continue
                if game is None:
                    lmax = ui["level_max"]
                    span = lmax + 1
                    if ch in (curses.KEY_LEFT, curses.KEY_DOWN):
                        ui["level"] = (ui["level"] - 1) % span
                    elif ch in (curses.KEY_RIGHT, curses.KEY_UP):
                        ui["level"] = (ui["level"] + 1) % span
                    elif ch in (ord("a"), ord("A")):
                        lv = ui["level"]
                        if lv >= 20:
                            ui["level"] = lv - 20
                        elif lv >= 10:
                            ui["level"] = lv - 10
                        else:
                            ui["level"] = lv + 10
                    elif ord("0") <= ch <= ord("9"):
                        d = ch - ord("0")
                        lv = ui["level"]
                        ui["level"] = d + (lv // 10) * 10
                    elif ch in (10, 13, curses.KEY_ENTER, ord(" ")):
                        game = Game(ui["level"], top_score=top)
                        seen_serial = game.spawn_serial
                        soft.cancel()
                        acc = 0.0
                    continue
                if ch in (ord("r"), ord("R")):
                    persist()
                    ui["top"] = top
                    ui["level"] = game.start_level
                    game = None
                    soft.cancel()
                    continue
                if game.phase == "over":
                    if ch in (10, 13, curses.KEY_ENTER, ord(" ")):
                        persist()
                        ui["top"] = top
                        ui["level"] = game.start_level
                        game = None
                        soft.cancel()
                    continue
                if ch in (ord("p"), ord("P")):
                    game.paused = not game.paused
                    soft.cancel()
                    continue
                if game.paused:
                    continue
                if ch in LEFT_KEYS:
                    game.move(-1)
                elif ch in RIGHT_KEYS:
                    game.move(1)
                elif ch in DOWN_KEYS:
                    fresh = soft.press(time.monotonic())
                    if fresh and game.phase == "entry":
                        game.phase = "fall"
                    elif fresh and game.phase == "fall" and not game.grounded():
                        game.py += 1
                        game.soft_rows += 1
                        game.fall_timer = 0
                elif ch == ord(" "):
                    if not strict:
                        game.hard_drop()
                        soft.cancel()
                elif ch in CW_KEYS:
                    game.rotate(True)
                elif ch in CCW_KEYS:
                    game.rotate(False)

            soft.release_check(time.monotonic())

            # frames
            if too_small:
                acc = 0.0
            steps = 0
            while acc >= FRAME_DT and steps < 8:
                acc -= FRAME_DT
                steps += 1
                if game is not None:
                    game.step(soft.active)
                    if game.spawn_serial != seen_serial:
                        seen_serial = game.spawn_serial
                        soft.on_spawn(time.monotonic())
            if steps >= 8:
                acc = 0.0

            if game is not None:
                top = max(top, game.top_score)
            render(scr, rend, game, ui, ghost=args.ghost)
            time.sleep(0.002)
    finally:
        persist()


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------

def self_test() -> int:
    checks = 0

    def ok(cond, msg):
        nonlocal checks
        if not cond:
            raise AssertionError(msg)
        checks += 1

    # NRS shapes and spawn states
    ok(SPAWN_STATE == {"T": 2, "J": 3, "Z": 0, "O": 0, "S": 0, "L": 1, "I": 1}, "spawn states")
    for p, states in ORIENTATIONS.items():
        for s in states:
            ok(len(s) == 4 and len(set(s)) == 4, f"{p} has 4 distinct minos")
    ok(sorted(cells_for("T", 2, 5, 0)) == [(4, 0), (5, 0), (5, 1), (6, 0)], "T spawn flat side down")
    ok(sorted(cells_for("J", 3, 5, 0)) == [(4, 0), (5, 0), (6, 0), (6, 1)], "J spawn")
    ok(sorted(cells_for("L", 1, 5, 0)) == [(4, 0), (4, 1), (5, 0), (6, 0)], "L spawn")
    ok(sorted(cells_for("I", 1, 5, 0)) == [(3, 0), (4, 0), (5, 0), (6, 0)], "I spawn horizontal row 0")
    ok(sorted(cells_for("I", 0, 5, 0)) == [(5, -2), (5, -1), (5, 0), (5, 1)], "I vertical column 5")
    ok(sorted(cells_for("S", 0, 5, 0)) == [(4, 1), (5, 0), (5, 1), (6, 0)], "S spawn horizontal")
    ok(sorted(cells_for("S", 1, 5, 0)) == [(5, -1), (5, 0), (6, 0), (6, 1)], "S vertical right side")
    ok(sorted(cells_for("Z", 0, 5, 0)) == [(4, 0), (5, 0), (5, 1), (6, 1)], "Z spawn horizontal")
    ok(sorted(cells_for("Z", 1, 5, 0)) == [(5, 0), (5, 1), (6, -1), (6, 0)], "Z vertical right side")
    ok(sorted(cells_for("O", 0, 5, 0)) == [(4, 0), (4, 1), (5, 0), (5, 1)], "O spawn")
    ok([len(ORIENTATIONS[p]) for p in PIECE_NAMES] == [4, 4, 2, 1, 2, 4, 2], "state counts")

    def norm(cells):
        mx = min(c[0] for c in cells)
        my = min(c[1] for c in cells)
        return sorted((x - mx, y - my) for x, y in cells)

    for p in PIECE_NAMES:
        n = len(ORIENTATIONS[p])
        s = SPAWN_STATE[p]
        seq = []
        for _ in range(n):
            seq.append(s)
            s = ROT_CW[p][s]
        ok(s == SPAWN_STATE[p] and len(set(seq)) == n, f"{p} CW cycle")
        s = SPAWN_STATE[p]
        for _ in range(n):
            s = ROT_CCW[p][s]
        ok(s == SPAWN_STATE[p], f"{p} CCW cycle")
        for st in range(n):
            ok(ROT_CCW[p][ROT_CW[p][st]] == st, f"{p} CW/CCW inverse")
            # geometric check: CW rotation about pivot == (x, y) -> (-y, x)
            rot = [(-y, x) for x, y in ORIENTATIONS[p][st]]
            tgt = ORIENTATIONS[p][ROT_CW[p][st]]
            if p in ("S", "Z", "I") and ROT_CW[p][st] != st:
                # NES S/Z/I vertical states are the CCW rotation instead (right-handed quirk)
                rot_ccw = [(y, -x) for x, y in ORIENTATIONS[p][st]]
                ok(norm(rot) == norm(tgt) or norm(rot_ccw) == norm(tgt), f"{p} rotation geometry")
            else:
                ok(norm(rot) == norm(tgt), f"{p} CW geometry state {st}")
    # right-handed: CW from spawn
    ok(ROT_CW["T"][2] == 3 and sorted(ORIENTATIONS["T"][3]) == sorted([(0, -1), (-1, 0), (0, 0), (0, 1)]), "T CW from spawn -> left")
    ok(ROT_CW["J"][3] == 0, "J CW from spawn")
    ok(ROT_CW["L"][1] == 2, "L CW from spawn")

    # no wall kicks
    g = Game(0, rng=random.Random(1))
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "I", 1, 5, 10
    while g.move(-1):
        pass
    ok(g.px == 2, "I horizontal left wall at pivot 2")
    ok(g.rotate(True) and g.state == 0 and g.px == 2, "I rotates vertical in place at pivot 2")
    while g.move(-1):
        pass
    ok(g.px == 0, "vertical I reaches left wall at pivot 0")
    ok(not g.rotate(True) and g.state == 0 and g.px == 0, "vertical I cannot rotate horizontal at left wall (no kick)")
    g.px = 1
    ok(not g.rotate(False) and g.px == 1, "still blocked one column away (no kick)")
    g.px = 2
    ok(g.rotate(True) and g.state == 1, "rotates once there is room")
    # floor
    g.piece, g.state, g.px, g.py = "O", 0, 5, 18
    ok(g.grounded(), "O on floor")

    # gravity table
    expect = [48, 43, 38, 33, 28, 23, 18, 13, 8, 6]
    for lv, f in enumerate(expect):
        ok(gravity_frames(lv) == f, f"gravity level {lv}")
    for lv in range(10, 13):
        ok(gravity_frames(lv) == 5, "gravity 10-12")
    for lv in range(13, 16):
        ok(gravity_frames(lv) == 4, "gravity 13-15")
    for lv in range(16, 19):
        ok(gravity_frames(lv) == 3, "gravity 16-18")
    for lv in range(19, 29):
        ok(gravity_frames(lv) == 2, "gravity 19-28")
    for lv in (29, 30, 99):
        ok(gravity_frames(lv) == 1, "killscreen")

    # level transitions
    firsts = {0: 10, 5: 60, 9: 100, 10: 100, 12: 100, 15: 100, 16: 110, 19: 140}
    for s, f in firsts.items():
        ok(first_transition_lines(s) == f, f"first transition start {s}")
        ok(level_for_lines(s, f - 1) == s, f"no level up before {f}")
        ok(level_for_lines(s, f) == s + 1, f"level up at {f}")
        ok(level_for_lines(s, f + 9) == s + 1, "stays")
        ok(level_for_lines(s, f + 10) == s + 2, "every 10 thereafter")

    # ARE
    ok(entry_delay_frames(19) == 10 and entry_delay_frames(18) == 10, "ARE bottom")
    ok(entry_delay_frames(17) == 12 and entry_delay_frames(14) == 12, "ARE 14-17")
    ok(entry_delay_frames(13) == 14 and entry_delay_frames(10) == 14, "ARE 10-13")
    ok(entry_delay_frames(9) == 16 and entry_delay_frames(6) == 16, "ARE 6-9")
    ok(entry_delay_frames(5) == 18 and entry_delay_frames(0) == 18, "ARE top")

    # scoring
    ok([line_clear_points(n, 0) for n in (1, 2, 3, 4)] == [40, 100, 300, 1200], "score level 0")
    ok(line_clear_points(4, 9) == 12000 and line_clear_points(1, 18) == 760, "score scaling")
    ok(soft_drop_points(0) == 0 and soft_drop_points(1) == 0 and soft_drop_points(5) == 4, "soft drop points")

    # scoring uses post-transition level
    g = Game(0, rng=random.Random(3))
    g.lines = 9
    g.board[HEIGHT + HIDDEN - 1] = ["O"] * WIDTH
    g.board[HEIGHT + HIDDEN - 1][0] = None
    g.board[HEIGHT + HIDDEN - 1][1] = None
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "O", 0, 1, 18
    g.score = 0
    g.lock()
    ok(g.lines == 10 and g.level == 1, "level up on 10th line")
    ok(g.score == 40 * 2, "single scored at new level")
    ok(g.phase == "clear", "clear phase")

    # randomizer
    class Seq:
        def __init__(self, vals):
            self.vals = list(vals)

        def randint(self, a, b):
            v = self.vals.pop(0)
            assert a <= v <= b, (v, a, b)
            return v

    r = Randomizer(Seq([4, 7, 2, 2, 5, 4, 1]))
    ok(r.next() == 4, "first piece 0..6")
    ok(r.next() == 2, "dummy 7 rerolls 0..6")
    ok(r.next() == 5, "repeat rerolls 0..6")
    ok(r.next() == 4, "non-repeat accepted")
    rng = random.Random(42)
    r = Randomizer(rng)
    counts = [0] * 7
    prev = None
    doubles = 0
    N = 70000
    for _ in range(N):
        p = r.next()
        counts[p] += 1
        if p == prev:
            doubles += 1
        prev = p
    ok(all(abs(c / N - 1 / 7) < 0.01 for c in counts), f"randomizer distribution {counts}")
    ok(doubles / N < 1 / 7 * 0.8, "repeat suppression")

    # lock timing: piece locks on the gravity tick when it cannot move down
    g = Game(0, rng=random.Random(5))
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "O", 0, 5, 18
    g.fall_timer = 0
    g.step_fall(False)
    ok(g.phase == "fall", "resting piece not locked before gravity tick")
    for _ in range(gravity_frames(0)):
        g.step_fall(False)
    ok(g.phase == "are", "locks on gravity tick")
    ok(g.phase_timer == 10, "ARE after bottom lock")

    # top-out on spawn overlap
    g = Game(0, rng=random.Random(6))
    for y in range(HIDDEN, HEIGHT + HIDDEN):
        g.board[y] = ["T"] * WIDTH
        g.board[y][9] = None
    before = sum(g.stats)
    g.spawn()
    ok(g.phase == "over", "top out")
    ok(sum(g.stats) == before, "failed top-out spawn does not increment statistics")

    # 96-frame opening entry delay
    g = Game(0, rng=random.Random(7))
    ok(g.phase == "entry", "first piece starts in opening entry delay")
    y0 = g.py
    for _ in range(ENTRY_FRAMES - 1):
        g.step()
    ok(g.phase == "entry" and g.py == y0, "first piece hangs for 96 frames")
    g.step()
    ok(g.phase == "fall", "opening entry delay ends after 96 frames")
    g = Game(0, rng=random.Random(7))
    g.step(True)
    ok(g.phase == "fall", "Down ends the opening entry delay")
    # later pieces do not hang
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "O", 0, 5, 18
    g.lock()
    n = 0
    while g.phase == "are":
        g.step()
        n += 1
    ok(g.phase == "fall" and n == 10, "next piece spawns straight into fall after ARE")

    # killscreen soft drop is not slower than 1G
    for lv, want in ((0, 2), (19, 2), (28, 2), (29, 1), (35, 1)):
        g = Game(lv, rng=random.Random(8))
        g.phase = "fall"
        g.piece, g.state, g.px, g.py = "O", 0, 5, 0
        start = g.py
        frames = 12
        for _ in range(frames):
            g.step(True)
        moved = g.py - start
        ok(moved == frames // want, f"soft drop level {lv}: moved {moved}, expected {frames // want}")
    ok(min(2, gravity_frames(29)) == 1, "Lv 29 soft drop = 1 frame/row")

    # hidden-row lock discard
    g = Game(0, rng=random.Random(9))
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "I", 0, 5, 0   # vertical I: rows -2,-1,0,1
    g.lock()
    ok(g.board[0] == [None] * WIDTH and g.board[1] == [None] * WIDTH, "cells locked above row 0 discarded")
    ok(g.board[HIDDEN][5] == "I" and g.board[HIDDEN + 1][5] == "I", "visible cells of vertical I locked")
    # fill rows so a clear pulls rows down; hidden rows must stay empty
    for x in range(WIDTH):
        if x != 5:
            g.board[HIDDEN + 1][x] = "J"
    g.piece, g.state, g.px, g.py = "O", 0, 0, 18
    # clear row 1 by locking directly
    g.board[HIDDEN + 1][5] = "I"
    rows = [y for y in range(HEIGHT + HIDDEN) if all(c is not None for c in g.board[y])]
    ok(rows == [HIDDEN + 1], "row 1 complete")
    for y in rows:
        del g.board[y]
        g.board.insert(0, [None] * WIDTH)
    ok(all(c is None for row in g.board[:HIDDEN + 1] for c in row),
       "no hidden blocks pulled into visible rows after a clear")

    # hard drop
    g = Game(0, rng=random.Random(10))
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "O", 0, 5, 0
    g.score = 0
    ok(g.hard_drop(), "hard drop executes while falling")
    ok(g.score == 2 * 18, f"hard drop scores 2 per row (got {g.score})")
    ok(g.board[HEIGHT + HIDDEN - 1][4] == "O" and g.board[HEIGHT + HIDDEN - 2][5] == "O", "hard drop locks at bottom")
    ok(g.phase == "are", "hard drop enters ARE")
    ok(not g.hard_drop(), "hard drop ignored during ARE")
    args = build_parser().parse_args(["--strict-nes"])
    ok(args.strict_nes, "--strict-nes parsed")
    ok(build_parser().parse_args(["--crt"]).crt and build_parser().parse_args(["--phosphor"]).crt,
       "--crt/--phosphor aliases")

    # single Down tap = exactly one row
    t = SoftDropTracker()
    g = Game(0, rng=random.Random(11))
    g.phase = "fall"
    g.piece, g.state, g.px, g.py = "O", 0, 5, 0
    now = 100.0
    fresh = t.press(now)
    if fresh and not g.grounded():
        g.py += 1
    ok(fresh and g.py == 1 and not t.active, "single Down tap drops one row, no continuous soft drop")
    for i in range(1, 40):  # < 48-frame level-0 gravity, so only soft drop could move it
        t.release_check(now + i * FRAME_DT)
        g.step(t.active)
    ok(g.py == 1 and not t.active, "piece stays put after a single tap (no slam)")
    # repeat engages continuous soft drop
    t2 = SoftDropTracker()
    ok(t2.press(0.0) is True, "first press is a tap")
    ok(t2.press(0.5) is False and t2.active, "auto-repeat engages continuous soft drop")
    t2.release_check(0.5 + 0.2)
    ok(not t2.active, "continuous soft drop ends after repeats stop")
    # held Down does not carry across spawn
    t3 = SoftDropTracker()
    t3.press(0.0)
    t3.press(0.5)
    ok(t3.active, "held")
    t3.on_spawn(0.53)
    ok(not t3.active and t3.ignore, "spawn clears soft drop and ignores held repeats")
    t3.last = 0.56
    ok(t3.press(0.59) is False and not t3.active, "held repeats ignored after spawn")
    t3.release_check(1.0)
    ok(not t3.ignore, "release gap clears ignore")
    ok(t3.press(1.5) is True, "fresh tap after release works")
    # tap before lock does not block next piece
    t4 = SoftDropTracker()
    t4.press(0.0)
    t4.on_spawn(0.3)
    ok(not t4.ignore and t4.press(0.4) is True, "tap does not block the next piece")

    # top score bool rejected
    import tempfile
    global TOP_SCORE_PATH
    old_path = TOP_SCORE_PATH
    try:
        d = tempfile.mkdtemp()
        TOP_SCORE_PATH = os.path.join(d, "top_score.json")
        with open(TOP_SCORE_PATH, "w") as f:
            f.write('{"top_score": true}')
        ok(load_top_score() == 0, "bool top score rejected")
        with open(TOP_SCORE_PATH, "w") as f:
            f.write('{"top_score": 1234}')
        ok(load_top_score() == 1234, "int top score loaded")
        with open(TOP_SCORE_PATH, "w") as f:
            f.write('{"top_score": "77"}')
        ok(load_top_score() == 0, "string top score rejected")
    finally:
        TOP_SCORE_PATH = old_path

    # level 1 colours distinct
    for colors256 in (True, False):
        rend = Renderer.__new__(Renderer)
        rend.ascii = False
        rend.crt = False
        rend.color = True
        rend.colors256 = colors256
        rend.bg = -1
        styles = rend.level_colors(1)
        ok(styles["P"][:2] != styles["S"][:2], f"level 1 primary != secondary ({'256' if colors256 else '8'} colors)")
        for lv in range(10):
            st = rend.level_colors(lv)
            ok(st["P"][:2] != st["S"][:2], f"level {lv} primary != secondary ({'256' if colors256 else '8'} colors)")

    # escape sequence parsing drains CSI
    class FakeScr:
        def __init__(self, seq):
            self.seq = list(seq)

        def getch(self):
            return self.seq.pop(0) if self.seq else -1

    ok(read_escape(FakeScr(b"[99;99Q")) is None, "unknown CSI swallowed")
    ok(read_escape(FakeScr(b"[A")) == curses.KEY_UP, "CSI up")
    ok(read_escape(FakeScr(b"[1;5D")) is None, "modified CSI swallowed")
    ok(read_escape(FakeScr(b"")) == "quit", "lone Esc quits")

    print(f"self-test: {checks} checks passed")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Classic NTSC NES Tetris in the terminal (Python curses, zero dependencies).",
        epilog=(
            "Terminal caveat: terminals report key presses and OS auto-repeat but not key "
            "releases. Left/Right move one cell per key event (taps are crisp; OS key-repeat "
            "slides the piece), so DAS feel depends on your terminal's repeat settings. "
            "Soft drop: a single Down/S tap drops exactly one row; continuous 1/2G soft drop "
            "(2 frames/row) engages only after OS auto-repeat sends a second Down/S event, and "
            "ends shortly after the repeats stop. A held Down may pause briefly before the "
            "first repeat, and never carries over to the next piece.\n\n"
            "Space hard drop (on by default) scores 2 points per row dropped; disable it with "
            "--strict-nes. H or Tab toggles the STATISTICS panel."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--level", type=int, default=None, metavar="N", help="Starting level 0-29 (preselected on the title screen)")
    parser.add_argument("--ghost", action="store_true", help="Show a ghost piece (not on the NES)")
    parser.add_argument("--ascii", action="store_true", help="ASCII-only blocks ([] ## ==) instead of Unicode")
    parser.add_argument("--no-color", action="store_true", help="Disable colors (also honors NO_COLOR)")
    parser.add_argument("--strict-nes", action="store_true",
                        help="Pure 1989 rules: disable the Spacebar hard drop")
    parser.add_argument("--crt", "--phosphor", dest="crt", action="store_true",
                        help="Monochrome green phosphor CRT styling")
    parser.add_argument("--self-test", action="store_true", help="Verify NRS rotations, gravity, levels, randomizer, scoring; exit 0")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.level is not None and not 0 <= args.level <= 29:
        parser.error("--level must be between 0 and 29")

    if args.self_test:
        try:
            return self_test()
        except AssertionError as e:
            print(f"self-test FAILED: {e}", file=sys.stderr)
            return 1

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        try:
            locale.setlocale(locale.LC_ALL, "C")
        except locale.Error:
            pass

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("tty-tris: needs an interactive terminal (stdin/stdout is not a TTY)", file=sys.stderr)
        return 1

    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(run, args)
    except KeyboardInterrupt:
        pass
    except curses.error as e:
        print(f"tty-tris: terminal initialization failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
