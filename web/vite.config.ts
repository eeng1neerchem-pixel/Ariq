import { defineConfig } from "vite";

// Relative base so the built site works from any path on GitHub Pages.
// Everything is bundled or served from public/ -- the built site makes no
// third-party requests at all, because the demo has to survive the venue wifi
// failing. That is also why there is no basemap: a raster tile source would be
// a network call.
export default defineConfig({
  base: "./",
  build: { outDir: "dist", assetsInlineLimit: 0 },
});
