/* Values from a document never reach a copyable command unchecked: validate first, then quote. */

/** SS58 account address: the base58 alphabet at the length real keys have. */
export const isSs58 = (s: string) => /^[1-9A-HJ-NP-Za-km-z]{46,48}$/.test(s);

/** POSIX single quoting: nothing expands inside. */
export const shQuote = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;
