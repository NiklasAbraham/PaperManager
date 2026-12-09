# Topic map

**Explore → Topic map** (`/topic-map`) shows your whole library as one map: every paper with an embedding is a dot, and
papers that are about similar things sit close together. The map fills the page; the settings are on the right (on a
phone, tap **Settings** for a bottom sheet). Every setting is kept in the address, so you can link a view or reload it.

## Reading the map

- Big dots are your library papers; small faint dots are references (cited papers without a PDF).
- **Hover** a dot for its title, topic and year; **click** to open the paper.
- **Drag** to pan, **Ctrl/⌘ + scroll** (or pinch) to zoom, or use **+ / −**; **Reset zoom** appears once you zoom in.
- The legend under the map matches the colour setting.

## Settings

| Setting | What it does |
|---|---|
| Colour by | **Cluster** (default), **Project**, **Year** (light to dark scale), **Reading status**, or **None** |
| References | Show or hide the cited papers (library papers only / both) |
| Cluster labels, label size | Turn the labels on or off and change their size |
| Dot size, dot opacity | Sliders |
| Number of clusters | 4 to 16 (default: automatic). The first time you pick a number the map is re-clustered in the background ("Re-clustering…"), and the result is remembered |
| Projects | Check one or more projects: each gets a soft bubble in its colour, the rest fades |
| Year from / to | Hide papers outside the range |
| Highlight titles containing | Dims every paper whose title does not contain all the words |
| Reset | Back to the defaults |

Labels never reveal papers you cannot see: for non-admin users they are derived from papers that are in no project.

## Feed layer

When your instance has the optional [paper feed](paper-feed.md) switched on, **Feed layer** appears in the settings. Turn on
**Show feed candidates** to draw the recent candidates of the feed on the map as hollow diamonds, next to your library's dots.

- **Published in the last** picks how far back to look (1 to 30 days, default 7). **Minimum score** hides candidates below a
  score of your ranked digest; it needs a ranking (rate a few papers in the feed first), otherwise it says so and is ignored.
  With a floor only candidates of your digest are shown.
- A diamond takes the colour of the library paper it is closest to when the map is coloured by cluster or project, and one
  colour otherwise. Candidates you dismissed are left out.
- **Hover** a diamond for its title, authors, date and source; the card has **Add to library** (the same as in the feed) and
  **Open**. **Click** a diamond to open its page. On a touch screen the first tap shows the card.
- The layer and its settings are part of the address (`feed`, `fd`, `fs`), so you can link the view. Without the feed the
  layer is not offered at all.

**Positions of overlay points are approximate.** The map is a layout fitted once to your library and it cannot be refitted
for a new point. A candidate is drawn at the average position of its closest library papers (weighted by similarity, the five
closest that are similar enough). So a diamond sits where its neighbours are, not where a refit would put it, and it can land
between two topics. A candidate with no sufficiently similar library paper is left off the map; the settings say how many
(**N candidates not placed**). While the map is being rebuilt, for instance after you changed the embedding model, the layer
waits instead of showing wrong places.

## Place an idea

**Place an idea on the map** takes a title and an abstract (20 to 20,000 characters), or a description of a paper you wish
existed, and shows where it would sit. It appears as a star with lines to its ten closest library papers, which are also
listed with their similarity: click one to open it. You can keep up to five ideas on the map and remove them one by one.

The text is turned into a vector for this request only. It is **not stored** on the server and **not kept in the address**
(neither are the ideas themselves: they are gone when you leave the page). The star is placed the same way as a feed
candidate, so its position is approximate; when no library paper is similar enough it is not drawn and the closest papers
are still listed.

"Similar enough" is measured against your own library: a library paper counts as a neighbour when it is more similar than 99 % of
random pairs of papers, so the threshold adapts to the embedding model in use. Set `MAP_OVERLAY_MIN_SIM` (a number between 0 and 1) to
fix it yourself; a lower value places more candidates, at the price of placing some far from any close paper.

## Select and act

**Select** (next to **Export PNG**) switches the drag from panning to drawing: **Lasso** follows your pointer, **Box** draws a
rectangle. Works with a mouse, a pen or a finger. **Shift** adds to the selection, a plain click picks one dot, **Esc** clears it.
Zoom with **+ / −** or Ctrl/⌘ + scroll while you select. References are not selected, and neither are dots dimmed by the title
highlight. The selection is highlighted on the map and is not part of the address.

The selection panel shows how many papers (and feed candidates) you picked, which clusters they come from, and the list
(200 at a time, **Show more**). Actions:

| Action | What it does |
|---|---|
| **Add to project** | Adds the papers to a project you choose, or to a new one |
| **Tag** | Puts one tag on every paper |
| **Copy BibTeX**, **Download .bib** | BibTeX of the papers (papers you cannot see are never included) |
| **Copy titles** | One title per line |
| **Ask the chat about this group** | Opens the [knowledge chat](chat.md) with the papers attached. The chat takes 20 papers at a time: the 20 closest to the middle of the group |

Every action asks once more ("Confirm") when it would touch more than 50 papers. Feed candidates in the selection are listed
apart; they are not in your library, so the actions do not apply to them (use **Add to library** on a candidate).

## Limits

- Overlay positions (feed candidates and ideas) are approximate, see above; the library's own dots are the fitted layout.
- Up to 5,000 candidates are drawn (the newest); the settings say how many were left out.
- Ideas need the embedding model to be loaded; right after a start the box says so and you can try again.

## Export

**Export PNG** downloads `topic-map-YYYY-MM-DD.png` at 2× (**PNG 4×** for print): the current view with your settings,
zoom, highlights, overlays and selection, the legend and a title, on a white background. **Copy image** puts the same picture on the
clipboard (browsers that allow it, on https or localhost).

The Library page's map card has an **Open full map ↗** link.
