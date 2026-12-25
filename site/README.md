# Documentation site

Builds `docs/` into a static site in `site/dist`.

```sh
cd site
npm ci
npm run build
python3 -m http.server --directory dist 8931
```

The cookbook showcase is `cookbook.html` with `showcase.js` and the recordings in `media/` (made in the cloud from the twins with Playwright). Pages come from the `sections` list in `build.mjs`. Links between published pages stay on the site, and links to anything
else in the repository go to GitHub. The home page is `index.html` (EDMORE, styled by `show.css` and `edmore.css`). The hackathon home page is `hackathon.html`; it and the documentation pages use `style.css`.

`.github/workflows/pages.yml` builds the site and pushes it to the `gh-pages` branch, which GitHub Pages serves. It runs
only when started by hand: **Actions → Documentation site → Run workflow**, choosing the branch to publish.
