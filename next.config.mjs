/** @type {import('next').NextConfig} */
const nextConfig = {
  // The desktop app bundles a static export; Tauri sets TAURI_ENV_* during its build.
  output: process.env.TAURI_ENV_PLATFORM ? 'export' : undefined,
  typescript: {
    ignoreBuildErrors: true,
  },
  images: {
    unoptimized: true,
  },
}

export default nextConfig
