import {useEffect, useRef, useState, type RefObject} from 'react';
import {LIVE} from './config';
import type {FaceTracker} from './faceTracker';
import {firstHint, firstProblem, guideFor, idleMessage, runChecks, type Check, type FaceSample, type Guide, type View} from './liveChecks';
import type {GuideRules} from './rules';

export type LiveUi = {
  /** The ONE instruction shown (null = all green). */
  instruction: string | null;
  ready: boolean; // every check passes (oval turns green)
  countdown: number | null; // 3, 2, 1 while counting down
  /** A warning that does not stop the photo (e.g. uneven light), or null. */
  hint: string | null;
  /** Which check the hint comes from (picks its icon). */
  hintId: Check['id'] | null;
  checks: Check[]; // latest results, for the ?debug=1 panel
};

const idle = (view: View): LiveUi => ({instruction: idleMessage(view.mode), ready: false, countdown: null, hint: null, hintId: null, checks: []});

/**
 * Runs the face tracker on the video while `active`, turns each detection into checks, and
 * decides what to show. Calls `onAutoCapture` at the end of the countdown.
 *
 * Stability rules (numbers in config.ts):
 * - the shown instruction changes only after the new top problem was seen `confirmFrames` times
 *   in a row (no flicker between two problems);
 * - all green for `greenHoldMs` -> countdown 3-2-1 (`countdownStepMs` each);
 * - during the countdown a problem must persist `countdownCancelFrames` detections to cancel it
 *   (one blink does not), and the capture happens on a detection that is all green;
 * - a hint (warning-level check) shows after `hintShowFrames` detections in a row and hides
 *   after `hintHideFrames` without it, so light hints do not flicker.
 */
export function useLiveGuide(opts: {
  active: boolean;
  tracker: FaceTracker | null;
  rules: GuideRules | null;
  videoRef: RefObject<HTMLVideoElement | null>;
  frame: {w: number; h: number} | null;
  view: View;
  onAutoCapture: () => void;
}): {ui: LiveUi; guide: Guide | null} {
  const {active, tracker, rules, videoRef, frame, view, onAutoCapture} = opts;
  const [ui, setUi] = useState<LiveUi>(() => idle(view));
  const guide = rules && frame ? guideFor(frame.w, frame.h, rules, view.mode, view.phone) : null;

  // Latest callback without restarting the loop when the parent re-renders.
  const captureRef = useRef(onAutoCapture);
  captureRef.current = onAutoCapture;

  useEffect(() => {
    const video = videoRef.current;
    if (!active || !tracker || !rules || !guide || !video) return;

    const history: FaceSample[] = [];
    let pending = ''; // top problem id seen in the latest detections ('ok' = none)
    let pendingCount = 0;
    let stable: Check | 'ok' | null = null; // what is currently shown
    let greenSince: number | null = null;
    let countdownStart: number | null = null;
    let shown = idle(view);
    let hint: Check | null = null; // hint currently shown
    let hintSeen = 0; // detections in a row with the same hint
    let hintGone = 0; // detections in a row without the shown hint
    let pendingHint = ''; // id of the hint being counted
    let debugTick = 0;
    const debug = new URLSearchParams(location.search).has('debug');

    const show = (next: LiveUi) => {
      // Set React state only when something visible changed (not 15 times a second).
      if (
        next.instruction !== shown.instruction ||
        next.ready !== shown.ready ||
        next.countdown !== shown.countdown ||
        next.hint !== shown.hint ||
        (debug && next.checks !== shown.checks)
      ) {
        shown = next;
        setUi(next);
      }
    };

    tracker.start(video, (s) => {
      if (s.faces === 1) {
        history.push(s);
        if (history.length > LIVE.movementFrames) history.shift();
      } else history.length = 0;

      const checks = runChecks(s, history, guide, rules, view);
      const problem = firstProblem(checks);

      // Hint: slow to appear, slower to go.
      const h = firstHint(checks);
      if (h && h.id === hint?.id) {
        hint = h;
        hintGone = 0;
      } else if (h) {
        hintSeen = h.id === pendingHint ? hintSeen + 1 : 1;
        pendingHint = h.id;
        if (hintSeen >= LIVE.hintShowFrames) [hint, hintGone] = [h, 0];
        else if (hint && ++hintGone >= LIVE.hintHideFrames) hint = null;
      } else {
        hintSeen = 0;
        pendingHint = '';
        if (hint && ++hintGone >= LIVE.hintHideFrames) hint = null;
      }
      const raw = problem?.id ?? 'ok';
      pendingCount = raw === pending ? pendingCount + 1 : 1;
      pending = raw;
      const needed = countdownStart != null && raw !== 'ok' ? LIVE.countdownCancelFrames : LIVE.confirmFrames;
      if (pendingCount >= needed || stable === null) stable = problem ?? 'ok';
      // Same problem, new wording (e.g. "move left" -> "move up"): follow it.
      else if (stable !== 'ok' && problem && problem.id === stable.id) stable = problem;

      const now = performance.now();
      let countdown: number | null = null;
      if (stable === 'ok') {
        greenSince ??= now;
        if (countdownStart == null && now - greenSince >= LIVE.greenHoldMs) countdownStart = now;
      } else {
        greenSince = countdownStart = null;
      }
      if (countdownStart != null) {
        const elapsed = now - countdownStart;
        const left = 3 - Math.floor(elapsed / LIVE.countdownStepMs);
        if (left > 0) countdown = left;
        else if (raw === 'ok') {
          // Capture on a detection that is green right now (not one from 300 ms ago).
          tracker.stop();
          captureRef.current();
          return;
        } else if (elapsed - 3 * LIVE.countdownStepMs > LIVE.captureWaitMs) {
          greenSince = countdownStart = null; // never got a clean frame: start over
        } else countdown = 1;
      }

      // The debug panel updates ~3 times a second, enough to read the numbers.
      const debugChecks = debug && ++debugTick % 5 === 0 ? checks : shown.checks;
      show({
        instruction: stable === 'ok' ? null : stable.message_for_user,
        ready: stable === 'ok',
        countdown,
        hint: hint?.message_for_user ?? null,
        hintId: hint?.id ?? null,
        checks: debugChecks,
      });
    });

    return () => {
      tracker.stop();
      setUi(idle(view));
    };
    // guide is derived from rules + frame size + mode, which are in the list; view by its fields.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, tracker, rules, frame?.w, frame?.h, videoRef, view.mode, view.mirrored]);

  return {ui, guide};
}
