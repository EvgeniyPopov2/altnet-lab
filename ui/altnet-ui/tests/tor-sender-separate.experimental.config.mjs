import {defineConfig} from 'vitest/config';
export default defineConfig({test:{include:['tests/tor-sender-separate.experimental.test.mjs','tests/tor-external-receiver.experimental.test.mjs','tests/tor-external-sender-driver.experimental.test.mjs'],environment:'node'}});
