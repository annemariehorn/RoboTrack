import { defineConfig } from "vite";

// Relative asset paths: Streamlit serves the built files from a component URL, not the site root.
export default defineConfig({ base: "./", build: { outDir: "dist", emptyOutDir: true } });
