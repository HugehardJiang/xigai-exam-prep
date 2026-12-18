/**
 * Feature flags for build-time / runtime capability gating.
 *
 * To enable the private encrypted Vault module ("冲刺资料"):
 * 1. Generate a real Xigai vault bundle via `scripts/pack_vault.py` into `src/data/vault.enc.json`
 *    and `public/data/vault_telemetry_catalog.json`.
 * 2. Set `VAULT_ENABLED = true` below and rebuild.
 */
export const VAULT_ENABLED = false;
