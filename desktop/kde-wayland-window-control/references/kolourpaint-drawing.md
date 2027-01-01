# KolourPaint drawing recipe (KDE Wayland, uinput pointer)

Concrete numbers below are from a 1920×1080 Spectacle fullscreen capture / 1422×800 logical screen
(scale 1.35) with KolourPaint maximised (window geometry x=0,y=0, 1422×756). Re-derive them from a fresh
screenshot if the display layout changes — the method, not the coordinates, is the reusable part.

## Layout facts (this machine)
- Fullscreen screenshot: 1920×1080 px; logical: 1422×800; screenshot px = logical × 1.35 (`round(px/1.35)`).
- Canvas 400×300 at 100 % zoom: white bbox img (108..647, 140..544) → logical (80..480, 103.7..403).
  So canvas point (cx, cy) → logical (80 + cx, 103.7 + cy); 1 canvas px = 1 logical px.
- Status bar right side shows `X, Y` cursor, image size `400 × 300`, `32bpp`, `100 %`, and the active tool
text on the left («Кисть: …», «Перо: …», «Прямоугольное выделение: …») — use it to confirm tool switches.
- Toolbox: two columns, icon centres img x = 31 and 76, rows img y = 171, 215, 262, 307, 354, 400, 445,
  493, 538, 585. Highlighted cell = selected tool; its background is ≈(60,63,65) vs (32,35,38) normal.
  Mapping (row: col1 / col2): 1 freeform-select / rect-select; 2 ellipse-select / text; 3 line / pencil
  (Перо); 4 eraser / brush (Кисть); 5 bucket (Заливка) / colour picker; 6 colour-eraser / spray;
  7 rounded-rect / rect; 8 polygon / ellipse; 9 polyline / curve; 10 zoom / (empty).
- Logical coords of the buttons used: brush (56, 227), bucket (23, 262), pencil (56, 194).
- Palette grid img rows y = 920 (top, bright) and 953 (dark), columns x = 294, 329, 364, 399, 435, 470,
  505, 540, 575, 610, 645. Row 1: black, grey, red, orange, yellow, green, cyan, blue, magenta, pink,
  light-green (128,255,128). Row 2: white, light-grey, maroon, brown, olive, dark-green, teal, navy,
  purple, periwinkle, pale-yellow. Logical: yellow (322,681), cyan (374,681), light-green (478,681),
  black (218,681), white (218,706). A click on a swatch sets the foreground colour.
- Zoom controls: combo box img x≈1162..1304 y≈100..120 (≈logical (913,78)); zoom-out ≈logical (806,78);
  zoom-in ≈logical (1033,78). One zoom-in click 100 %→200 % (canvas 800×600 logical, bottom ~40 canvas px
  hidden behind the palette panel) — draw at 100 %.

## Workflow that worked
1. `mcp__kde__click` on palette swatch → `mcp__kde__click` on tool button (these are big targets, ±4 px MCP
tolerance is fine).
2. Black outlines via `Pen.stroke(pts, read_every=4..6)` — shape definitions:
   - circle: `n = int(2*pi*r/3)` points, `cx + r*cos(-pi/2 + 2*pi*i/n)`, plus 4–6 extra points to close.
   - quadratic bezier (mouth arc): sample t∈[0,1] with 25–30 points.
   - scalloped cloud: `r(t) = R0 + A*abs(sin(3*t))`, t∈[0,2π], 140 points + 6 overlap (e.g. R0=30, A=11).
   - vertical wavy line (stink/smell): `y = y0 - L*t`, `x = x0 + 4.5*sin(2*pi*1.25*t)`, 22 points.
   - small dot (eyes): tiny loop n=10, r=4.5 → solid blob; a single `p.click()` gives an ~8 px dot.
3. Bucket fills: `mcp__kde__click` palette colour → `mcp__kde__click` bucket button → then seed clicks with
`Painter.move_to(logical_x, logical_y, tol=1.0)` + `p.click()` (own closed loop, NOT MCP click).
   The same script can do several seeds in a row (no state change between them).
4. Back to brush (`mcp__kde__click` brush button) and fg black; draw eyes/brows/mouth; then palette cyan
for the tear — draw it as 2–3 overlapping vertical brush strokes (e.g. (128,143)→(128,161) plus a short tip
(128,136)→(128,144)); an outline loop + bucket fill at that size leaves a mostly black blob with a sliver of
colour. Open strokes (brow/mouth) end a few px short of the last point because the tail after the final cursor
read is not corrected: append 2–4 extra points past the intended end or use read_every ≤ 3.
5. After a phase: `mcp__kde__screenshot` (fullscreen), PIL-check the canvas crop. Move the pointer off the
canvas first — the brush draws a dark ~97 px cursor-preview dot that is NOT part of the image (Undo stays
disabled if only the preview exists).

## Clean-state pitfalls
- `Ctrl+A` switches the active tool to rectangular selection. Strokes afterwards produce blue (0,0,255) /
yellow (255,255,0) dashed marquee lines; `Esc` / `Ctrl+Shift+A` did not reliably remove them and `Ctrl+Z`
did not clear the earlier image. Avoid entirely.
- To reset: `Ctrl+N` opens a new document in a NEW window (same geometry, canvas clean, tool stays brush/
pencil, fg stays black). Get its uuid from `mcp__kde__list_windows` and pass THAT as `activate` afterwards;
the old dirty window remains behind it.
- A fresh document might start with Пенсил/Перо or another tool — check the highlighted toolbox cell (or the
status-bar text) before drawing.
- A stroke can occasionally drop a 5-px speck somewhere unrelated; erase it with white fg (palette row 2
col 1) + a brush click on the speck, then restore black.
- A click (MCP `click` or own `click.py`) or a `press_key` can be silently LOST — the tool/colour just does
  not change. Always verify after a palette/tool click: sample the fg square pixel in a fresh screenshot
  ((150,940) screen px: (0,0,0) black, (255,255,0) yellow, (128,255,128) light-green, (0,255,255) cyan) or
  the highlighted toolbox cell, and just repeat the click if it did not take (own `Painter.move_to(tol=1) +
  click()` on the swatch proved more reliable than the MCP click). Likewise check the canvas counts after
  `ctrl+z`; if undo did nothing, send `ctrl+z` again.
- Drawing the face details with the wrong fg (light-green on yellow) is easy to miss: the strokes ARE there
  and only the colour count shows it (light-green jumps, black unchanged). Undo those strokes and redraw.

## Verification snippets (PIL in a Hermes venv python; system python has no numpy/PIL)
```python
from PIL import Image
from collections import Counter
im = Image.open(shot).convert('RGB')
crop = im.crop((108,140,648,545))              # canvas in screenshot px
print(Counter(crop.getdata()).most_common(6))  # e.g. white / yellow / black / light-green
# component bboxes in canvas coords:
px = im.load()
pts = set((x,y) for y in range(140,545) for x in range(108,648) if px[x,y] != (255,255,255))
# BFS with 8-neighbours -> bbox; canvas = ((x-108)/1.35, (y-140)/1.35)
```
Expected palette of a finished drawing: white (255,255,255), black (0,0,0), yellow (255,255,0),
light-green (128,255,128), cyan (0,255,255). A fill leaked if yellow/light-green pixels appear outside the
corresponding outline bbox.

## vision_analyze on screenshots
Vision round-trips time out often. Wide-and-short crops (e.g. 1400×320, or a 2× tool-row strip
1500×560) went through; tall narrow strips (220×1240, 324×930) timed out repeatedly. Send the fullscreen PNG
or a wide crop; retry once on "Request timed out" before reshaping the crop.

