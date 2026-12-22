import { defineConfig } from "vitest/config";
import path from "path";

export default defineConfig({
  // Legacy components rely on Next's automatic JSX runtime (no `import React`).
  oxc: { jsx: { runtime: "automatic" } },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    globals: true,
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
});