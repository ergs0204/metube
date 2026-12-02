# Gallery engine fork

This fork adds native `gallery-dl-rs` alongside yt-dlp. This deliberately extends
upstream MeTube's scope; do not submit it as an upstream feature PR.

## Direct downloads

Select **Automatic**, **yt-dlp**, or **gallery-dl-rs**. Automatic sends recognized
gallery platforms to Rust and other URLs to yt-dlp. Audio, captions and thumbnail
requests stay on yt-dlp. Images explicitly select the gallery engine.

Automatic tries the other engine after an extraction failure, but never switches
from an image-only request to yt-dlp or after a gallery has saved files. Download
transport failures in yt-dlp do not trigger fallback (to avoid duplicate output).
Gallery errors retain completed files and report failure, not partial success.

Gallery output uses original media. yt-dlp conversion, quality, clipping, chapter,
subtitle and SponsorBlock options are not applied. Each URL has its own stable
gallery subdirectory. The completed task lists individual files and their sizes;
trash deletion includes every listed gallery file.

Subscriptions and playlist browsing remain yt-dlp-only in this first version.
These options are deliberately for direct downloads, not subscription settings.
The pinned Rust build includes `patches/threads-auth.patch`: authenticated Threads
posts and reply videos use the media-info endpoint instead of the logged-out
GraphQL query. The returned shortcode must match the requested post. Quoted
browser-cookie escapes are preserved without permitting header controls or cookie
separators. Uploaded cookie files are not rewritten.
When both engines fail, history preserves the first engine's safe failure reason
alongside the fallback error. Rust diagnostics are drained into a bounded memory
buffer; only allowlisted constant reason labels are exposed, never raw stderr.

## Cookies

In Advanced options, choose a cookie platform before uploading/deleting a Netscape
cookies.txt file. Platform files override the shared file for that platform in
both engines. A request's **Use saved platform cookies** switch can disable both.
Cookies are stored with owner-only permissions in the instance's state directory;
the API reports availability, never contents. Back up this directory securely.

`upload-cookies`, `delete-cookies` and `cookie-status` accept an optional
`?platform=x` (or threads, xiaohongshu, instagram, facebook, bluesky, reddit,
pinterest, pixiv, imgur, tumblr). Omitting it retains shared-cookie behavior.

`POST /add` accepts `engine`, `media_type` (all/video/images) and `use_cookies`.
Old requests and saved records get backwards-compatible defaults.

## Security and limitations

Rust requests use a worker-local HTTP CONNECT proxy. Its upstream socket
connections pass through MeTube's existing connection guard, including redirects
and extracted media destinations. Rust does not load default configs or run
user-configured postprocessors. Gallery output is staged and path-checked before
being published. Raw extractor stderr is not exposed because it can contain secrets.
External yt-dlp proxy settings are not forwarded to Rust in this version.

The image builds a pinned gallery-dl-rs revision from source. Platform recognition
is a routing preference, **not a guarantee of extractor support**. In particular,
authenticated X/Threads/小紅書 need live verification with valid user cookies.
Do not upload credentials to GitHub or include them in test fixtures.

Run backend regression tests with `uv run pytest app/tests/`; build the image with
`docker build --build-arg TARGETARCH=arm64 -t metube-gallery:preview .` on ARM64
(use amd64 on x86-64).
