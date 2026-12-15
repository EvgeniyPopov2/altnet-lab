import {defineConfig} from "vitest/config";
export default defineConfig({test:{include:["tests/account-native-vault-vectors.test.mjs"],environment:"node"}});
