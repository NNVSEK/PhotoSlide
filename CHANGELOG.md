# Changelog

## 2.1.0 (2026-12-29): first public release
- **Photo Slide is now open source** under the MIT License. Anyone can install it from the public repository; no GitHub token is needed.
- **Removed: TV casting** (TVs page, Cast button, server-side TV stream). On upgrade, saved TVs, their firewall rules and the Windows TV-discovery firewall rule are cleaned up automatically. Show the slideshow on a TV with the TV's own browser, or a streaming stick or tablet, instead.
- **Updates keep working if a saved GitHub token expires** (public repositories don't need one).
- **Updater** can follow a repository whose history was replaced, with the usual backup, 2FA and automatic rollback.
- Neutral defaults for the two-clock option (New York and London); existing settings are kept.
- Added LICENSE, SECURITY.md and public documentation.

## 2.0.3: old iPads no longer crash Safari
- Low-memory screens (old browsers such as iOS 9, or devices with 1 GB or less) keep 5 photos in memory instead of 60, get a tiny pre-blurred background from the server, and show Ken Burns as a fade.
- Every screen gets photos sized to its own screen; 2560 px and wider screens still get the full-size copy.

## 2.0.2: old iPads (iOS 9) can show the slideshow
- The slideshow works on Safari 9 / iOS 9 and newer (e.g. iPad mini 1st generation): a built-in `fetch` replacement, fallbacks for modern CSS, and dates and two clocks without `Intl`.
- Browsers without CSS grid show tile and mix layouts as one photo at a time.

## 2.0.1: song gestures
- Left edge of the screen: slide up for the next song, down for the previous one.
- The volume bar notes that it changes Photo Slide's music, not the device's own volume.

## 2.0.0: big feature release
- **Update channels:** Testing and Stable, chosen per server, with **Go back to stable**.
- **Uploads:** progress with pending counts, whole folders kept as albums, duplicate check (Skip or Rename with side-by-side preview).
- **Camera RAW** (.ARW, .CR2/.CR3, .NEF, .DNG and more); RAW+JPEG pairs shown once.
- **Animated GIFs.**
- **Background music:** library, playlists, music share folders, crossfades, music bar; **Music** button; volume by sliding on the right edge, mouse wheel or ↑/↓.
- **Album** button: show only one album or share folder.
- **Swipes:** right = next photo, left = previous.
- **Two clocks**, each with its own label and time zone.
- Time zone from the host with a geo-IP suggestion; the server's own IPs are always allowed; servers get a lean checkout; log file and System → Log.
- Fixed: Windows restart after "Install update", garbled characters in Windows logs.

## 1.x
- Slideshow with clock, PIN-protected settings, uploads (HEIC supported), share folders (SMB or local, import or live), layouts (single, tiles, multi-mix), IP firewall for both consoles, admin console with setup wizard, password + TOTP 2FA and recovery codes, self-update from the console.
