import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  devIndicators: false,
  // `next dev` writes no instruction file into the project.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
