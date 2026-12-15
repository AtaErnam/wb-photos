# Winterbach product photos

Public product images used for Trendyol listings. Files are named `<barkod>_<n>.jpg`.

## Instagram (@prestigekitchenco)

`posts/` holds the Instagram schedule. GitHub Actions (`.github/workflows/instagram.yml`) checks it every 15 minutes and publishes posts whose time has come, one per run.

**To schedule a post**, add a folder `posts/YYYY-MM-DD_HHMM_name` (Istanbul time) with:
- the media: one `.mp4` (Reel), one `.jpg` (photo) or several `.jpg` (carousel, in name order)
- `caption.txt`
- optional `post.json`: `{"trial": false}` posts a Reel normally instead of as a Trial Reel; `{"alt_text": "..."}` for photos.

Reels go out as **Trial Reels** by default (shown to non-followers first, shared to followers automatically if they do well). If Instagram refuses a Trial Reel, for example because the account is too small, it is posted as a normal Reel. Change the default in `instagram.json`.

After publishing, the bot commits `posted.json` into the folder, so nothing is posted twice. It also checks Instagram for a post with the same caption before publishing.

**Stories**: `stories/YYYY-MM-DD_HHMM_name` folders work the same way, with one `.jpg` (1080×1920) or `.mp4`. No caption is needed. Stickers such as links, polls and music can't be added through the API, so add them by hand in the app if you want them.

**Weekly report**: every Monday at 09:00 the bot writes `reports/YYYY-MM-DD.md` and opens it as a GitHub issue, which GitHub emails to you. It includes a competitor watch: the accounts listed under `competitors` in `instagram.json` (they must be Business or Creator accounts), with their follower counts and their best posts of the week.

**Daily stats**: every morning around 07:50 the bot saves `stats/YYYY-MM-DD.json` (followers, yesterday's reach and views, each post's and live story's numbers) for the Instagram dashboard. If GitHub skips that scheduled run, the next post run takes the snapshot instead.

**Run by hand**: Actions → Instagram → Run workflow → `check` (token works?), `post-dry-run`, `post`, `report`, or `stats`. Claude can start the same tasks by committing the task name to `.github/run-task`.

**Secret**: the Instagram access token is the repository secret `IG_TOKEN`. It is never stored in the repo.
