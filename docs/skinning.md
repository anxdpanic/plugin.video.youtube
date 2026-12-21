# Skinning

Version 8 has two screens of its own, drawn as Kodi windows rather than plugin listings:

- the **TV interface** (`youtube-tv.xml`): a sidebar ("the rail") and two rows of tiles under the focused
  item's description. It opens from the add-on's main menu, or from a skin with
  `RunPlugin(plugin://plugin.video.youtube/tv/)` (a home menu shortcut to
  `ActivateWindow(Videos,plugin://plugin.video.youtube/tv/,return)` works too).
- the **player overlay** (`youtube-overlay.xml`): the playing video in a box, with its comments, related
  videos or live chat beside it. It opens with `RunPlugin(plugin://plugin.video.youtube/overlay/comments/)`,
  `.../overlay/related/` or `.../overlay/chat/`, or with the remote button chosen in the add-on's settings
  (**Playback > Subtitles > Button that opens comments and related videos**).

A skin can change how they look in three ways: by naming fonts for them, by naming colours for them, or by
shipping its own layout of either screen. Any skin can also show a video's facts on their own, in the add-on's
listings and while it plays (see [Video facts](#video-facts)).

> Version 8 is in beta. The ids and properties below are what the add-on's code uses in 8.0.0 beta 21; they
> may still change before 8.0.0. A skin that ships its own layouts should check this page with each beta.

## Fonts

The bundled layouts don't name fonts. They name **roles**, and before a screen opens the add-on gives each
role a font from the current skin:

1. the skin's font named `youtube_<role>`, if its `Font.xml` defines one, used as it is; else
2. the skin's font closest to the role's size and weight, leaving out fonts made for one purpose (clocks,
   weather, symbols, monospace) and thin, light or italic styles; else
3. `font13`, which every skin has.

So a skin only needs `youtube_` fonts where its own pick would be wrong, for example a font that can show
Chinese, Japanese or Korean titles.

| Screen | Role | Size at 1080 lines | Bold |
|---|---|---|---|
| TV interface | `hero_title` | 50 | yes |
| | `hero_plot` | 27 | no |
| | `screen_title` | 27 | yes |
| | `row_title` | 33 | yes |
| | `tile_title` | 25 | no |
| | `tile_meta` | 23 | no |
| | `rail` | 30 | no |
| | `badge` | 20 | yes |
| Player overlay | `title` | 30 | yes |
| | `meta` | 30 | no |
| | `tab` | 30 | no |
| | `item_title` | 30 | yes |
| | `item_meta` | 27 | no |
| | `item_text` | 27 | no |

For example, in the skin's `Font.xml`:

```xml
<font>
    <name>youtube_hero_title</name>
    <filename>NotoSansCJK-Bold.ttc</filename>
    <size>50</size>
</font>
```

The fonts the add-on picked are written to Kodi's log when the TV interface opens ("TV interface fonts for
…").

## Colours

The bundled layouts' palette is made of roles too. Where the skin's `colors/defaults.xml` defines a colour
named `youtube_<role>`, both screens use it in place of their own; Kodi looks the name up itself, so the
skin's colour themes apply. A role the skin doesn't name keeps the add-on's colour.

| Role | What it colours | TV interface | Player overlay |
|---|---|---|---|
| `youtube_background` | the screen's background and the fades into it | `FF0B0F1A` | `FF0B0F1A` |
| `youtube_surface` | TV: the rail's panel and tiles without a picture; overlay: the panel, unfocused buttons and the focused row | `FF101626`, `FF1B2436` | `FF151B29`, `FF262E40` |
| `youtube_accent` | TV: progress bars, Now playing's moving bars and the mark by the rail's current screen; overlay: focused buttons, the tab's underline, the progress bar and the mark by the focused row | `FF3D8BFF` | `FFE62117` |
| `youtube_text` | titles and other main text | `FFFFFFFF` | `FFFFFFFF` |
| `youtube_text_dim` | details, dates and other secondary text | `FFB4BED2`, `FF8C97AD` | `FFA0A6B0` |

Where a role has two colours, the skin's one colour takes the place of both. For example, in the skin's
`colors/defaults.xml`:

```xml
<color name="youtube_accent">FFE5A00D</color>
<color name="youtube_background">FF101010</color>
```

The colours are read when a screen opens, so a change shows the next time it opens.

## Your own layouts

Kodi looks for a window's file in the current skin before the add-on, so a skin with its own
`youtube-tv.xml` or `youtube-overlay.xml` in its layout folder (for example `1080i/`) draws that screen its own
way. The add-on's code still fills the screen in: it finds the lists by their ids, fills their items, and
sets window properties as things load. A skin's layout has to keep those ids and can draw from those
properties, as listed below.

The bundled layouts, `resources/tv/youtube-tv.xml` and `resources/tv/youtube-overlay.xml` in the add-on, are
the best starting point. They are templates: before a screen opens the add-on fills in their placeholders
(`@font:role@`, `@color:role:AARRGGBB@`, `@g:name@` for measures, `@media@` for the add-on's
`resources/tv/media` folder, `@icon@`, and `@include:name@` for the `<include>` blocks at their top). A skin's
own file is used as it is, so it has to use its own fonts, colours, numbers and image paths in their place,
for example `special://home/addons/plugin.video.youtube/resources/tv/media/rounded.png`. Using the
`youtube_` font and colour names in it keeps one place to change them.

The ids and properties below are checked by the add-on's tests against its code, its bundled layouts and this
page, so none of them changes without this page changing with it.
A missing id stops the screen from working: the code looks the control up and fails, so the screen doesn't
fill in or respond.

### TV interface

**Controls**

| Id | Type | What it is |
|---|---|---|
| `100` | list | the rail: Home, Subscriptions, Library and the other screens |
| `200` | list (a `fixedlist` in the bundled layout) | the focused row of tiles, which has the focus when a screen opens (`<defaultcontrol>`); the description at the top reads from `Container(200).ListItem`. Up and Down in it move to the row above or below: the code fills `200` with that row's tiles, so the focus never leaves it for another row |
| `201` | list (a `fixedlist`) | the next row, shown below for a look ahead; it doesn't take the focus |

**Window properties** (`$INFO[Window.Property(name)]`)

| Property | Value |
|---|---|
| `screen.title` | the title of the screen showing |
| `row0.title`, `row1.title` | the titles of the two rows showing |
| `message` | a message when the screen has no rows (nothing found, signed out), else empty |
| `busy` | a "Loading…" text while a screen or more of a row loads, else empty |
| `plot.scroll` | `1` while the focused item's description may scroll; cleared on each move, so it starts at the top |

**Tile properties** (`$INFO[ListItem.Property(name)]`, in lists `200` and `201`). Tiles also have the
usual label, `label2` and `thumb` art.

| Property | Set on | Value |
|---|---|---|
| `plot` | every tile | the description shown at the top: a video's channel, views, age and text, or a playlist's or channel's details |
| `badge` | videos and playlists | the text on the picture: a video's length, `Live` or `Upcoming`, or `Playlist` or `Mix` (the words are in Kodi's language) |
| `badge_color` | with `badge` | its background as `AARRGGBB` (red for live) |
| `progress` | videos watched part way | how much was watched, `0`–`100` |
| `round` | channels | `1`: draw the picture round (an avatar) |
| `icon_tile` | things to do (New search, Clear search history) | `1`: an icon on a plain tile rather than a picture |
| `text_tile` | past searches | `1`: the search's words written on a plain tile |
| `comment_tile` | comments | `1`: a comment, with the author's picture and its text in `text` |
| `text` | comments | the comment's text on one line |
| `subscribers`, `views`, `likes`, `published`, `upload_date` | videos, when known | the video's facts, as in [Video facts](#video-facts) |

**Rail properties** (in list `100`). Rail items have their label and an `icon`.

| Property | Value |
|---|---|
| `current` | `1` on the item whose screen is showing |
| `round` | `1` for a pinned channel or playlist with its own picture: draw it round |
| `wave` | `1` on Now playing: draw moving bars instead of an icon |
| `tint` | the icon's colour as `AARRGGBB` |

### Player overlay

**Controls**

| Id | Type | What it is |
|---|---|---|
| `50` | list | the comments, replies or related videos; has the focus when it opens (`<defaultcontrol>`) |
| `51` | list | a live stream's chat |
| `101` | button | the Comments tab |
| `102` | button | the Related videos tab |
| `103` | button | the comments' order (top or newest first) |
| `104` | button | the Live chat tab |

The video itself is a `videowindow` control, which needs no id.

**Window properties**

| Property | Value |
|---|---|
| `tab` | the tab showing: `comments`, `related` or `chat` |
| `heading` | above the list: the comment whose replies are showing, else empty |
| `busy` | `1` while a list loads, else empty |
| `empty` | `1` when the list has nothing to show |
| `has_chat` | `1` for a live stream with a chat (show button `104`) |
| `can_order` | `1` when the comments can be ordered (show button `103`) |
| `order` | the order button's label: the order it switches to |

**Item properties**

| Property | Value |
|---|---|
| `kind` | what the item is: `comment`, `video` (a related video), `chat` (a chat message), `notice` (a line of YouTube's own in the chat list, such as why a live stream has no chat) or `more` (Show more) |
| `text` | a comment's, chat message's or notice's text |
| `author` | a comment's author (also its label) |
| `video_id` | a related video's id |

A related video has its title as label, its channel, views and age as `label2`, and its picture as `thumb`; a
comment has its author as label and its likes, age and replies as `label2`; a chat message has its author
(and any Super Chat amount) as label. A comment and a chat message have their author's picture as `thumb`
(`ListItem.Art(thumb)`, empty when YouTube gives none) and as `icon`, which is `DefaultUser.png` then.

## While a video plays

While the add-on's video plays, the service sets these properties of the Home window, for a skin's own
buttons or info in full screen video (`$INFO[Window(Home).Property(name)]`):

| Property | Value |
|---|---|
| `plugin.video.youtube.video_id` | the playing video's id |
| `plugin.video.youtube.live` | `1` for a live stream |
| `plugin.video.youtube.like_status` | the signed-in account's rating of it, once read: `LIKE`, `DISLIKE` or `INDIFFERENT` |
| `plugin.video.youtube.subscribers`, `.views`, `.likes`, `.published`, `.upload_date` | its facts, as in [Video facts](#video-facts), when known |

A skin's like and dislike buttons can rate the playing video for the signed-in account in one press:
`RunPlugin(plugin://plugin.video.youtube/rate/?v=<id>&status=LIKE)` (or `status=DISLIKE`) gives the video that
rating, or takes it away when the video already has it. `plugin.video.youtube.like_status` follows, so the buttons
can show it:

```xml
<control type="radiobutton">
    <label>Like</label>
    <onclick>RunPlugin(plugin://plugin.video.youtube/rate/?v=$INFO[Window(Home).Property(plugin.video.youtube.video_id)]&amp;status=LIKE)</onclick>
    <selected>String.IsEqual(Window(Home).Property(plugin.video.youtube.like_status),LIKE)</selected>
    <visible>!String.IsEmpty(Window(Home).Property(plugin.video.youtube.video_id))</visible>
</control>
```

For example, a button in the skin's video OSD can open the overlay on the comments:

```xml
<control type="button">
    <label>Comments</label>
    <onclick>RunPlugin(plugin://plugin.video.youtube/overlay/comments/)</onclick>
    <visible>!String.IsEmpty(Window(Home).Property(plugin.video.youtube.video_id))</visible>
</control>
```

## Video facts

The add-on writes a video's channel, subscribers, age, views and likes into its plot. They are also set on
their own, so a skin can lay them out as separate labels or icons, leave one out, or style them differently:

- on each video in the add-on's listings (`$INFO[ListItem.Property(views)]`), and on the TV interface's video
  tiles (lists `200` and `201`);
- for the playing video, as properties of the Home window
  (`$INFO[Window(Home).Property(plugin.video.youtube.views)]`), set while it plays as the ones in
  [While a video plays](#while-a-video-plays) are. Kodi has no infolabel for the playing item's own
  properties, so `VideoPlayer.Property(...)` doesn't reach them.

| Property | Value |
|---|---|
| `subscribers` | its channel's subscribers, as YouTube words them (`1.2M subscribers`) |
| `views` | its views, as a number with separators (`23,710,451`) |
| `likes` | its likes, as a number with separators or as YouTube shortens them (`1.2K`) |
| `published` | when it was published, as YouTube words it (`3 days ago`, `Streamed 2 hours ago`), else its upload date |
| `upload_date` | its upload date, in the short date format of Kodi's regional settings (`17/12/2026`, `12/17/2026`) |

Each is set only when it is known, and empty otherwise: a listing's video has its views and age from YouTube's
tile, and its subscribers, likes and upload date once its watch page has been read (with **Fetch video
descriptions** on, as the listing's plot gets them). Words are in the add-on's YouTube language. The channel is
already `ListItem.Studio` and `ListItem.Director`, and the views are also `ListItem.Votes`.

```xml
<control type="label">
    <label>$INFO[ListItem.Property(views),, views]$INFO[ListItem.Property(likes), • , likes]</label>
    <visible>String.StartsWith(ListItem.FolderPath,plugin://plugin.video.youtube/)</visible>
</control>
```

## Seek previews

While a video plays and the viewer seeks, the service names the frame at the time sought, from the video's
storyboard, in these Home window properties, for a skin to draw over its seek bar (in `DialogSeekBar.xml`). They
are cleared when the seek ends or the video stops. Live streams and videos without a storyboard have none.

| Property | Value |
|---|---|
| `plugin.video.youtube.seek_preview` | the address of the storyboard sheet holding the frame; set last, so a skin shows the preview by it |
| `plugin.video.youtube.seek_preview.grid` | the sheet's grid: `3` (3 × 3 frames) or `5` (5 × 5) |
| `plugin.video.youtube.seek_preview.col` | the frame's column in the sheet, from `0` |
| `plugin.video.youtube.seek_preview.row` | the frame's row in the sheet, from `0` |
| `plugin.video.youtube.seek_preview.at` | where the time sought is along the video, from `0` to `40`, for placing the preview over the bar |

Each frame is 16:9. Kodi can't crop a texture, and a grouplist clips a picture before its animations move it, so a
skin shows one frame as one image per place in the grid: a grouplist the frame's size, holding the sheet at the
negative offset of that place, each visible on its `.grid`, `.col` and `.row`.
