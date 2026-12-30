import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  // Docker: emit .next/standalone, a self-contained server with only the node_modules it
  // actually imports, so the image carries ~200 MB instead of the full ~500 MB tree.
  // `next dev` and `next start` are unaffected; this only adds build output.
  output: "standalone",
  devIndicators: false,
  // `next dev` writes no instruction file into the project.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
