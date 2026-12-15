/** Проверяет только JWE-тег, структуру аккаунта эта функция не проверяет. */
export function verifyNativeVault(vault: string, password: string): Promise<boolean>;
