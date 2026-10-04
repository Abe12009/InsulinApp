/**
 * The design system, such as it is: four token groups and nothing else.
 *
 * Deliberately small. Every value here was already hard-coded somewhere in
 * `src/components/index.tsx`; this gives them names so a screen cannot invent a seventh font size or
 * a fifth shade of grey. Adding a token should feel like a decision.
 *
 * Nothing in this file affects a dose. Colour and spacing are not safety features - but two things
 * here are, and are marked as such: `tabularNums` (so digits do not shift width and a 4 cannot be
 * misread mid-render) and `minTouchTarget` (so a confirm button cannot be mis-tapped).
 */

import type { TextStyle } from 'react-native';

export const colors = {
  /** The prototype banner. Unchanged: it must stay the loudest thing on the screen. */
  banner: '#7f1d1d',
  bannerText: '#fff5f5',

  ink: '#111827',
  muted: '#6b7280',
  line: '#e5e7eb',

  /** Page behind cards, and the card face itself. */
  bg: '#f9fafb',
  surface: '#ffffff',

  action: '#1d4ed8',
  actionText: '#ffffff',
  disabled: '#9ca3af',

  warn: '#92400e',
  warnBg: '#fffbeb',
  danger: '#991b1b',
  dangerBg: '#fef2f2',
  ok: '#065f46',
  okBg: '#ecfdf5',

  /**
   * Reserved for the meal-scan affordance ONLY, so a path that does not exist yet reads as visually
   * distinct from every path that does. If scanning ever ships, this stops being special.
   */
  accent: '#5b21b6',
  accentBg: '#f5f3ff',
} as const;

/** Six steps. If a screen wants a seventh, the screen is wrong. */
export const type = {
  display: { fontSize: 56, fontWeight: '800' },
  title: { fontSize: 28, fontWeight: '700' },
  heading: { fontSize: 20, fontWeight: '700' },
  body: { fontSize: 16, fontWeight: '400' },
  label: { fontSize: 14, fontWeight: '600' },
  caption: { fontSize: 12, fontWeight: '400' },
} as const;

/** 4-point scale. */
export const space = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;

export const radius = { sm: 8, md: 12, pill: 999 } as const;

/**
 * SAFETY-RELEVANT, not decoration. Proportional digits change width between renders, so a number
 * can appear to move or shift alignment while a user reads it. Every numeric readout uses this.
 */
export const tabularNums: Pick<TextStyle, 'fontVariant'> = { fontVariant: ['tabular-nums'] };

/**
 * SAFETY-RELEVANT. The minimum height for anything pressable. A mis-tap on a confirm button is a
 * dosing error, and the previous `Button` set no minimum at all.
 */
export const minTouchTarget = 44;
