# U-R-E design system

The research question is the main action. Keep the search box, research depth and start button together. The surrounding star field and violet waves belong on the home page. Give long reports and sources a quieter reading surface.

## Colour

Dark is the default. The header switch saves the reader's choice locally. Both themes keep the same layout and status shapes. Keep text contrast at 4.5 to 1 or higher against the main surfaces. Pair each source status with its name and mark.

| Token | Light | Dark |
|---|---|---|
| --ground | #F8F8FF | #080912 |
| --surface | #FFFFFF | #121320 |
| --ink | #18172B | #F6F6FF |
| --ink2 | #55576F | #ACADC2 |
| --rule | #DCDDEB | #282937 |
| --line | #B6B5CE | #424358 |
| --accent | #5940B5 | #B5A5FF |
| --on | #FFFFFF | #FFFFFF |
| --ver | #17703F | #67D5A2 |
| --par | #8A5A00 | #EDC079 |
| --con | #A3341F | #FF998F |
| --neu | #64667F | #9295AF |
| --panel | #FFFFFF | #131420 |
| --tint | #ECE8FF | #29263F |
| --quiet | #686983 | #9092AC |
| --sky | #E6E4FF | #14132D |

## Typography and layout

Use locally hosted Inter for controls, Inter Display for headings and Literata for report titles, passages and italic emphasis. Use tabular figures for counts and a monospace face for source IDs, DOIs and URLs. Report text is 18px with 1.65 line height and a 68ch measure. Put citations in the margin on wide screens and below each passage on phones.

Keep the question panel within 828px. On narrow screens, stack the mode selector and submit button and show the selected mode's description inline. Keep keyboard focus visible. Use 10 to 14px corners for controls, up to 24px for larger surfaces, and circles for stage markers and the theme button.

## Motion and lighting

Use the shared tokens for 80ms hover, 120ms state changes, 240ms entrances and 1400ms checking pulses. The sky is drawn at load and on resize. Its layers drift on a 12s cycle using CSS. Never track the pointer or scroll position. Disable all motion for readers who prefer reduced motion. Keep decorative layers out of the accessibility tree and pointer hit testing.

Use gradients for the sky, heading emphasis, question panel border and primary actions. Avoid blur and text shadows. All fonts, scripts, icons and artwork are local. Use plain language, avoid em dashes, and show only real run data in reports and history.
