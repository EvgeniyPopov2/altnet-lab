import {defineConfig} from 'vitest/config';
export default defineConfig({test:{include:['tests/tor-secret-full-runtime.test.mjs','tests/tor-gate-full-merge.test.mjs','tests/tor-gate-stored-intro.test.mjs','tests/tor-gate-duplex.test.mjs','tests/native-password-rotation.test.mjs'],environment:'node'}});
