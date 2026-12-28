# tty-tris

Classic NTSC NES-rules falling-block puzzle game for the terminal. Zero-dependency Python 3 + curses, with a `--crt` green phosphor mode.

## Quick start

```bash
curl -LO https://github.com/odgerz/tty-tris/releases/latest/download/tty-tris.py && chmod +x tty-tris.py
python3 tty-tris.py
python3 tty-tris.py --crt
```

Needs Python 3 and a terminal of at least 60x24. No pip packages.

## Controls

| Key | Action |
| --- | --- |
| `Left` / `Right` or `A` / `D` | Move left / right |
| `Down` / `S` | Soft drop |
| `Space` | Hard drop (disable with `--strict-nes`) |
| `Up` / `W` / `X` | Rotate clockwise |
| `Z` / `K` | Rotate counter-clockwise |
| `H` / `Tab` | Toggle the stats panel |
| `P` | Pause |
| `R` | Reset |
| `Q` / `Esc` | Quit |

On the title screen, `Left` / `Right` pick the starting level, `A` adds 10, `0`-`9` set it directly, and `Enter` starts.

## CLI flags

| Flag | Effect |
| --- | --- |
| `--crt` / `--phosphor` | Monochrome green phosphor CRT styling |
| `--strict-nes` | Pure 1989 rules: disable the Spacebar hard drop |
| `--level N` | Starting level 0-29 (preselected on the title screen) |
| `--ghost` | Show a ghost piece (not on the NES) |
| `--ascii` | ASCII-only blocks (`[]` `##` `==`) instead of Unicode |
| `--no-color` | Disable colors (also honors `NO_COLOR`) |
| `--self-test` | Verify rotations, gravity, levels, randomizer, and scoring; exit 0 |

## NTSC NES rules

- Nintendo Rotation System: exact NES orientation table, spawn pivot, no wall kicks
- NTSC gravity table at 60.0988 Hz, through the level 29 killscreen
- NES 2-roll randomizer
- ARE of 10-18 frames by lock height
- Center-out line-clear wipe
- Classic scoring: 40 / 100 / 300 / 1200 x (level + 1)
- 10-level cycling color palettes

The high score is saved to `~/.local/share/tty-tris/top_score.json`.
