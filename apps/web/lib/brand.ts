/** One place for the product name, so a rename is a one-line change. */
export const BRAND = {
  name: 'AgentShop',
  network: 'AgentMesh',
  tagline: 'Let AI agents shop your store.',
  shopPath: (handle: string) => `/s/${handle}`,
} as const;
