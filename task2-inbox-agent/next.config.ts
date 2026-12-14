import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  serverExternalPackages: ["node:sqlite"],
  transpilePackages: ["lucide-react"],
};

export default nextConfig;
