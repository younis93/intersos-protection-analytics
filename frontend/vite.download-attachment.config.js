import {defineConfig} from 'vite';
import {fileURLToPath} from 'node:url';

export default defineConfig({
  root: fileURLToPath(new URL('./download-attachment', import.meta.url)),
  base: './',
  publicDir: false,
  build: {
    outDir: fileURLToPath(new URL('../packaging-temp/download-attachment/frontend', import.meta.url)),
    emptyOutDir: true,
  },
});
