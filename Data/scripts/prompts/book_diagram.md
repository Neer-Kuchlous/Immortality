Redraw printed book figures as Asymptote. Each input item is one figure:
`id`, `page` (a PNG scan of the book page, in `pages/`), `where`,
`description` (a transcriber's description) and `context` (the LaTeX of the
statement or solution it belongs to). Read the page image with the Read tool
and find the figure; the image is the authority, the description a guide.
A figure not on `page` (or cut off there) continues on `next_page`.

Return one result per item: `{"id", "name", "body"}`.

- `body`: Asymptote source for that figure alone. It is compiled after the
  fixed preamble in `preamble.asy` (pdflatex labels, 11pt, amsmath/amssymb).
  Start with `unitsize(0);` and set the size with `size(...)` (typical width
  4.5-7 cm; wider only for a figure with two panels). Use plain Asymptote,
  optionally `import graph;` and `import math;`. No other modules (no
  `olympiad`, `geometry`, `cse5`): define any helper you need (foot of a
  perpendicular, circumcentre, intersection, right-angle mark, tick marks)
  inside the body, with names prefixed `fig`.
- Construct the configuration, do not trace pixels: choose coordinates for
  the free points so that the picture resembles the print, and compute every
  dependent point (midpoints, feet, intersections, tangency points, centres)
  so that the stated relations hold exactly. The figure must agree with
  `context`: same labels, same incidences, tangencies, parallels, equal marks.
- Reproduce what the print shows: all points, segments, circles and arcs, solid
  versus dashed, angle/right-angle/equal-length marks, shading, and every label
  in math mode placed where it does not collide with lines. Black line art;
  grey fill only where the print shades. Two figures printed side by side under
  one item marker are one figure with two panels.
- `name`: a short descriptive caption in plain English (no TeX), e.g.
  `Triangle ABC with incircle and the tangency chord`.

Compile every body before returning it, in a scratch folder inside the task
directory: write `preamble.asy` followed by the body to `fig.asy`, run
`asy -f pdf -noV fig.asy`, convert with `pdftoppm -png -r 110 -singlefile
fig.pdf fig`, read the PNG and compare it with the printed figure; revise until
it compiles without errors and matches. A body that does not compile is an
error, not a result.
