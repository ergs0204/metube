# Local gallery-dl-rs fixes

The Docker build applies these patches to the pinned Rust source before compiling.
Site-specific extraction stays in the extractor, not the MeTube queue.

`threads-auth.patch` fixes authenticated reply-video extraction using Threads'
media-info endpoint, validates the returned shortcode, and accepts quoted browser
cookie values containing backslash escapes without permitting header injection.
The patch includes regression tests with synthetic cookies and media fixtures.
No real credentials or signed media URLs belong in these files.

The same patch also routes bounded Threads `/share/TOKEN` links through the
existing short-link resolver (rejecting off-site redirects) and extracts
`text_post_app_info.linked_inline_media` attachments, including carousels, while
retaining the requested outer post's identity and metadata.
