# Phone usability checklist

Run the API, open the map in a browser, and set the window to **375 px wide** (in Chrome: F12,
then the device toolbar, then "iPhone SE" or a custom width of 375). Tick each line.

The automated tests in `tests/web/` check that the stylesheet and script are set up for this.
They cannot tell whether it is usable, which is what this list is for.

| # | Check | Result |
|---|---|---|
| 1 | The **Map** and **List** tabs appear and switch between the two views | |
| 2 | The **Filters** button opens and closes the filter panel | |
| 3 | Every control in the filter panel can be hit with a thumb (44 px or taller) | |
| 4 | A village can be tapped on the map and its details open | |
| 5 | The detail panel opens as a bottom sheet and its text is readable without zooming | |
| 6 | The bottom sheet closes with its × button | |
| 7 | Tapping a band in the summary strip filters the list to it | |
| 8 | **Export CSV** downloads a file, and its rows match what is on screen | |
| 9 | There is no sideways scrolling anywhere on the page | |
| 10 | The synthetic-data banner is visible without scrolling | |

## Notes from the last run

Date: _not yet done_
Device or browser: _ _
Problems found: _ _
