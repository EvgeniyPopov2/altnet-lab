import {defineConfig} from 'vitest/config';
export default defineConfig({test:{include:['tests/native-account-transfer.experimental.test.mjs','tests/native-account-transfer-gecko-fixture.experimental.test.mjs'],environment:'node'}});
