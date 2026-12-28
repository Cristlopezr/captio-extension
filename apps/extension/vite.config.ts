import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { defineConfig } from 'vite';

export default defineConfig({
    plugins: [react(), babel({ presets: [reactCompilerPreset()] })],
    build: {
        rollupOptions: {
            input: {
                content: 'src/content.tsx',
                background: 'src/background.ts',
            },
            output: {
                entryFileNames: '[name].js',
            },
        },
    },
});
