export interface Limits {
  readonly steps: number;
  readonly activeMs: number;
  readonly refreshesPerStep: number;
  readonly modelTokens: number;
  readonly modelTimeoutMs: number;
  readonly invalidOutputRetries: number;
  readonly approvalTtlMs: number;
  readonly settleMs: number;
  readonly historyMs: number;
}

/** Starting values from the implementation plan. Change only with recorded evidence. */
export const DEFAULT_LIMITS: Limits = {
  steps: 60,
  activeMs: 15 * 60_000,
  refreshesPerStep: 3,
  modelTokens: 200_000,
  modelTimeoutMs: 60_000,
  // Each retry tells the model what was wrong, and a proposal has no effect, so a few more tries are cheap.
  invalidOutputRetries: 4,
  approvalTtlMs: 2 * 60_000,
  settleMs: 30_000,
  historyMs: 30 * 24 * 60 * 60_000,
};
