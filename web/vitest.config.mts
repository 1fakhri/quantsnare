import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: {
      "@": fileURLToPath(new URL(".", import.meta.url)),
      // vitest does not run under the "react-server" condition; Next resolves the real guard
      "server-only": fileURLToPath(new URL("./node_modules/server-only/empty.js", import.meta.url)),
    },
  },
  test: {
    // node by default; component and page tests opt into jsdom with a docblock
    environment: "node",
    include: ["lib/**/*.test.ts", "app/**/*.test.{ts,tsx}", "components/**/*.test.tsx"],
    setupFiles: ["./vitest.setup.ts"],
    // whole-page renders in jsdom (the 20 x 11 reveal matrix, the scoreboard) take seconds under a
    // fully parallel run; 5 s timed out on a busy machine
    testTimeout: 20_000,
  },
});
