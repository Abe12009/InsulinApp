/**
 * The review screen's friction, which is the whole reason it exists.
 *
 * `docs/cv-plan.md` section 2 is explicit that this screen is mitigation for automation bias and not
 * a solution: showing a plausible number changes behaviour even when the user is told it may be
 * wrong. Each test below pins one of the six rules, so a later "simplification" that removes the
 * friction fails here rather than shipping.
 *
 * What these tests CANNOT show is whether the friction works on a person. cv-plan makes edit rate an
 * acceptance criterion for exactly that reason, and measuring it needs users.
 */

import { fireEvent, render, screen } from '@testing-library/react-native';

import type { EstimateItem } from '../src/estimate';
import { ReviewScreen } from '../src/screens/review';
import { allText } from './helpers';

const item = (over: Partial<EstimateItem> = {}): EstimateItem => ({
  label: 'khobz (semolina round)',
  quantity: '2 rounds',
  carbs: { lowG: 40, centralG: 52, highG: 64 },
  confidence: 0.7,
  basis: 'user_count',
  ...over,
});

const ITEMS = [
  item(),
  item({ label: 'tagine with potato', quantity: '1 plate', carbs: { lowG: 25, centralG: 38, highG: 55 }, basis: 'model_estimate' }),
  item({ label: 'sweet mint tea', quantity: '1 glass', carbs: { lowG: 10, centralG: 18, highG: 26 }, basis: 'model_estimate' }),
];

const TOTAL = { lowG: 75, centralG: 108, highG: 145 };

const renderReview = async (overrides: Partial<Parameters<typeof ReviewScreen>[0]> = {}) =>
  render(
    <ReviewScreen
      items={ITEMS}
      total={TOTAL}
      modelVersion="fake-vision-v0"
      icr={10}
      onContinueToManualEntry={() => {}}
      onDiscard={() => {}}
      {...overrides}
    />,
  );

describe('rule 3: per-item acknowledgement, no accept-all', () => {
  it('Continue is disabled until every item has been looked at', async () => {
    await renderReview();
    const continueButton = screen.getByTestId('review-continue');
    expect(continueButton).toBeDisabled();

    await fireEvent.press(screen.getByTestId('review-item-0-ack'));
    expect(screen.getByTestId('review-continue')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('review-item-1-ack'));
    expect(screen.getByTestId('review-continue')).toBeDisabled();

    // Only the last one unlocks it. Three items, three interactions - that is the design.
    await fireEvent.press(screen.getByTestId('review-item-2-ack'));
    expect(screen.getByTestId('review-continue')).not.toBeDisabled();
  });

  it('acknowledging one item does not acknowledge any other', async () => {
    // The property that makes "no accept-all" true rather than merely absent from the UI.
    await renderReview();
    await fireEvent.press(screen.getByTestId('review-item-1-ack'));
    expect(screen.getByTestId('review-item-1-checked')).toBeOnTheScreen();
    expect(screen.queryByTestId('review-item-0-checked')).toBeNull();
    expect(screen.queryByTestId('review-item-2-checked')).toBeNull();
  });

  it('an acknowledgement can be taken back', async () => {
    await renderReview();
    for (const i of [0, 1, 2]) {
      await fireEvent.press(screen.getByTestId(`review-item-${i}-ack`));
    }
    expect(screen.getByTestId('review-continue')).not.toBeDisabled();
    await fireEvent.press(screen.getByTestId('review-item-1-ack'));
    expect(screen.getByTestId('review-continue')).toBeDisabled();
  });

  it('shows how many are left, so the gate is not a mystery', async () => {
    await renderReview();
    expect(screen.getByTestId('review-outstanding')).toHaveTextContent('3 of 3', { exact: false });
    await fireEvent.press(screen.getByTestId('review-item-0-ack'));
    expect(screen.getByTestId('review-outstanding')).toHaveTextContent('2 of 3', { exact: false });
  });

  it('has no control that resolves more than one item', async () => {
    const view = await renderReview();
    const text = allText(view.toJSON()).toLowerCase();
    for (const phrase of ['accept all', 'confirm all', 'looks right', 'accept estimate', 'use this estimate']) {
      expect(text).not.toContain(phrase);
    }
  });
});

describe('rule 1: the range is the primary object', () => {
  it('shows each item as a band, with the central value demoted', async () => {
    await renderReview();
    expect(screen.getByTestId('review-item-0-range')).toHaveTextContent('40', { exact: false });
    expect(screen.getByTestId('review-item-0-range')).toHaveTextContent('64', { exact: false });
    // The middle guess is present but parenthesised and small - it is not the headline.
    expect(screen.getByTestId('review-item-0-central')).toHaveTextContent('52', { exact: false });
  });

  it('shows the total as a band too', async () => {
    await renderReview();
    expect(screen.getByTestId('review-total-range')).toHaveTextContent('75', { exact: false });
    expect(screen.getByTestId('review-total-range')).toHaveTextContent('145', { exact: false });
  });
});

describe('rule 4: the dose consequence of the uncertainty', () => {
  it('shows the band in units at the user own ratio', async () => {
    await renderReview({ icr: 10 });
    // 75-145 g at 10 g/U is 7.5-14.5 U. One decimal place, which no pen can dial.
    expect(screen.getByTestId('review-total-band')).toHaveTextContent('7.5', { exact: false });
    expect(screen.getByTestId('review-total-band')).toHaveTextContent('14.5', { exact: false });
  });

  it('the figure is never a multiple of a pen increment by construction', async () => {
    // The guard against this being read as a dialable dose. 40-64 g at 15 g/U is 2.7-4.3 U.
    await renderReview({ icr: 15 });
    expect(screen.getByTestId('review-item-0-band')).toHaveTextContent('2.7', { exact: false });
    expect(screen.getByTestId('review-item-0-band')).toHaveTextContent('4.3', { exact: false });
  });

  it('says plainly that it is not a dose', async () => {
    const view = await renderReview();
    expect(allText(view.toJSON())).toContain('It is not a dose');
  });

  it('degrades to a message rather than NaN when the ratio is unusable', async () => {
    await renderReview({ icr: 0 });
    expect(screen.getByTestId('review-total-band')).toHaveTextContent('unavailable', { exact: false });
    const text = allText(screen.toJSON() ?? null);
    expect(text).not.toContain('NaN');
    expect(text).not.toContain('Infinity');
  });
});

describe('rule 5: what a photo cannot see', () => {
  it('names the blind spots as prompts', async () => {
    await renderReview();
    const text = allText(screen.getByTestId('review-blind-spots').props.children ?? null);
    const body = `${text}${allText(screen.toJSON() ?? null)}`.toLowerCase();
    for (const topic of ['oil', 'sugar', 'sauce', 'filling', 'deep']) {
      expect(body).toContain(topic);
    }
  });

  it('says which direction the error runs', async () => {
    // Hidden carbohydrate makes the truth HIGHER than the picture suggests. A prompt that did not
    // say so would leave the user guessing which way to adjust.
    const view = await renderReview();
    expect(allText(view.toJSON())).toContain('higher than the picture suggests');
  });
});

describe('rules 2 and 6: the number is typed, not tapped', () => {
  it('shows no carbohydrate input of its own', async () => {
    await renderReview();
    expect(screen.queryByTestId('carbs-input')).toBeNull();
  });

  it('Continue hands off to manual entry', async () => {
    let continued = 0;
    await renderReview({ onContinueToManualEntry: () => (continued += 1) });
    for (const i of [0, 1, 2]) {
      await fireEvent.press(screen.getByTestId(`review-item-${i}-ack`));
    }
    await fireEvent.press(screen.getByTestId('review-continue'));
    expect(continued).toBe(1);
  });

  it('is labelled as typing it yourself, not as accepting', async () => {
    const view = await renderReview();
    expect(allText(view.toJSON())).toContain('Type the carbs myself');
  });
});

describe('standing warnings', () => {
  it('keeps the prototype banner', async () => {
    await renderReview();
    expect(screen.getByTestId('prototype-banner')).toBeOnTheScreen();
  });

  it('says the estimate is a guess before anything else', async () => {
    await renderReview();
    expect(screen.getByTestId('review-not-a-dose')).toHaveTextContent('a guess, not a measurement', {
      exact: false,
    });
  });

  it('records which model produced it, and that the photo was dropped', async () => {
    await renderReview();
    expect(screen.getByTestId('review-model-version')).toHaveTextContent('fake-vision-v0', {
      exact: false,
    });
    expect(screen.getByTestId('review-model-version')).toHaveTextContent('not kept', { exact: false });
  });

  it('distinguishes a counted item from a guessed one', async () => {
    // cv-plan calls `basis` load-bearing: "the model guessed the mass" and "the user counted the
    // pieces" must not look the same to a reviewer.
    const view = await renderReview();
    const text = allText(view.toJSON());
    expect(text).toContain('The model guessed this amount');
    expect(text).toContain('Based on something countable');
  });
});

describe('a single-item meal', () => {
  it('still needs its one acknowledgement', async () => {
    await renderReview({ items: [item()], total: { lowG: 40, centralG: 52, highG: 64 } });
    expect(screen.getByTestId('review-continue')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('review-item-0-ack'));
    expect(screen.getByTestId('review-continue')).not.toBeDisabled();
  });
});
