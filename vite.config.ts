import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { viteSingleFile } from 'vite-plugin-singlefile';

const pkg = JSON.parse(readFileSync(resolve(__dirname, 'package.json'), 'utf8')) as {
  version: string;
};
const appVersion = pkg.version;

function injectSwVersionPlugin(version: string, outDirName: string, singleFile: boolean): Plugin {
  return {
    name: 'inject-sw-version',
    closeBundle() {
      const swPath = resolve(__dirname, outDirName, 'sw.js');
      if (!existsSync(swPath)) return;
      let content = readFileSync(swPath, 'utf8');
      content = content.replace(/__SW_CACHE_VERSION__/g, version);
      if (!singleFile) {
        const assetsDir = resolve(__dirname, outDirName, 'assets');
        if (existsSync(assetsDir)) {
          const assetUrls = readdirSync(assetsDir)
            .sort()
            .map((name) => `./assets/${name}`);
          content = content.replace(
            /const BUILD_ASSET_URLS = \[\];/,
            `const BUILD_ASSET_URLS = [${assetUrls.map((u) => JSON.stringify(u)).join(', ')}];`,
          );
        }
      }
      writeFileSync(swPath, content, 'utf8');
    },
  };
}

export default defineConfig(({ mode }) => {
  const isSingleFile = mode === 'singlefile';
  const outDir = isSingleFile ? 'dist-single' : 'dist';

  return {
    plugins: isSingleFile
      ? [react(), tailwindcss(), viteSingleFile(), injectSwVersionPlugin(appVersion, outDir, true)]
      : [react(), tailwindcss(), injectSwVersionPlugin(appVersion, outDir, false)],
    base: './',
    define: {
      __APP_VERSION__: JSON.stringify(appVersion),
    },
    build: isSingleFile
      ? {
          outDir,
          assetsInlineLimit: 100000000,
          cssCodeSplit: false,
        }
      : {
          outDir,
          rollupOptions: {
            output: {
              manualChunks(id) {
                const normalized = id.replace(/\\/g, '/');
                if (
                  normalized.includes('src/data/questions.json') ||
                  normalized.includes('src/data/knowledge_notes.json')
                ) {
                  return 'data-bank';
                }
                if (normalized.includes('src/data/vault.enc.json')) {
                  return 'data-vault';
                }
                if (normalized.includes('node_modules')) {
                  return 'vendor';
                }
                return undefined;
              },
            },
          },
        },
  };
});
