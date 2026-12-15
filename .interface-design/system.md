# Virtual Osc — design system

## Direction
Bench instrument front panel, dark like a CRT bezel. The person has a probe in one hand and the mouse
in the other, and glances at the screen: the traces are the focal point, the controls are quiet, and the
numbers stay still.

## Palette (fixed, nothing else allowed)
| Token | Hex | Use |
|---|---|---|
| BLACK | #000000 | every surface (screen, panel, inputs, knob body) |
| RED | #CC0022 | CH1, errors, SAT badge, brand mark |
| ORANGE | #FF4500 | CH2, active/checked state, focus, default knob arc |
| CREAM | #F0E7D8 | MATH channel, primary text, knob pointer |
| GRAY | #333333 | borders, graticule, tracks, hover fill |
| DIM | CREAM @ 50 % | labels, section titles, secondary text |

`CH_COLORS = [RED, ORANGE, CREAM]`. Color carries meaning: channel identity or state, never decoration.

## Depth
Borders only: 1 px GRAY, no shadows, every surface BLACK. Focus and checked states switch the border or text to ORANGE.
Radius: 6 px for inputs, buttons and segmented controls (5 px inner); 11 px for chips (pill); circles for knobs.

## Type
- UI: "Segoe UI Variable Text" 12 px. Section titles: 11 px DIM uppercase. Knob titles: 11 px DIM.
- Numbers: MONO ("Cascadia Mono", Consolas) for every changing value, so readouts don't shift.
- Hierarchy comes from color (CREAM vs DIM) and weight (channel names 600), not from size.

## Spacing / layout
- Base unit 4 px; layout spacing 4. Panel margins 12/10/12/12. Readout margins 14/8/14/10.
- Panel fixed at 318 px, tabs as a Segmented: Vertical · Horizontal · Math · Análisis · Sistema.
- No scrollbars anywhere (QSS hides them); every tab must fit at a window height of 760.
- Top bar 46 px: brand, status in mono, then icon toggles (18 px icons, 1.5 px stroke SVG).

## Components
- **Knob** (`widgets.Knob`), which replaces every −/+ stepper:
  - Dial 42 px; detent every 9 px of drag (up/right is +); wheel at 120 units per detent; arrow keys when focused.
  - Ranged value: a 270° track in GRAY 2 px (gap at the bottom) and a value arc in the channel or accent color.
  - Endless value: 24 GRAY detent ticks, and the pointer turns 15° per step.
  - Body is a BLACK circle with a GRAY border, turning CREAM on hover, focus or drag.
  - Layout: title above, mono value below.
  - Rows use `knobs(..., cols=3)`, or 4 for spectrum scales; empty cells pad the grid so columns line up.
- **Segmented**: exclusive options; the checked item gets a GRAY fill and ORANGE text.
- **Switch**: 30×18 pill with a GRAY outline; ORANGE fill when on.
- **Chip** (`QPushButton#chip`): pill, 11 px. Hovering turns the border and text ORANGE. In the MATH tab each chip appends a pipeline step.
- **Row** (`row(title, *widgets)`): DIM key on the left, control on the right.
- **Readout table**:
  - Header row in DIM at 11 px, right-aligned columns of 86 px, channel name in its color at weight 600.
  - A red "SAT" badge marks clipping.
  - It refreshes at most 4 times per second, and the values are already smoothed by the capture thread.
- **Scope**: dotted GRAY graticule (10×8 div). Traces are 1 px pens (wider pens with antialiasing render about 30× slower).
  Draggable arrows: ground on the left, level on the right, trigger position on top.

## Rules
- New numeric control: a Knob, never ± buttons.
- New changing number: MONO, and either a fixed width or a table cell.
- Pass a channel's color to its knobs (`color=CH_COLORS[ch]`); other knobs use the ORANGE default.
