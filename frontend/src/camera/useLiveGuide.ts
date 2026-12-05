import {useEffect, useRef, useState, type RefObject} from 'react';
import {LIVE} from './config';
import type {FaceTracker} from './faceTracker';
import {firstProblem, guideFor, runChecks, type Check, type FaceSample, type Guide} from './liveChecks';
import type {GuideRules} from './rules';

export type LiveUi = {
  /** The ONE instruction shown (null = all green). */
  instruction: string | null;
  ready: boolean; // every check passes (oval turns green)
  countdown: number | null; // 3, 2, 1 while counting down
  checks: Check[]; // latest results, for the ?debug=1 panel
};

const IDLE: LiveUi = {instruction: 'Move your face into the oval', ready: false, countdown: null, checks: []};

/**
 * Runs the face tracker on the video while `active`, turns each detection into checks, and
 * decides what to show. Calls `onAutoCapture` at the end of the countdown.
 *
 * Stability rules (numbers in config.ts):
 * - the shown instruction changes only after the new top problem was seen `confirmFrames` times
 *   in a row (no flicker between two problems);
 * - all green for `greenHoldMs` -> countdown 3-2-1 (`countdownStepMs` each);
 * - during the countdown a problem must persist `countdownCancelFrames` detections to cancel it
 *   (one blink does not), and the capture happens on a detection that is all green.
 */
export function useLiveGuide(opts: {
  active: boolean;
  tracker: FaceTracker | null;
  rules: GuideRules | null;
  videoRef: RefObject<HTMLVideoElement | null>;
  frame: {w: number; h: number} | null;
  onAutoCapture: () => void;
}): {ui: LiveUi; guide: Guide | null} {
  const {active, tracker, rules, videoRef, frame, onAutoCapture} = opts;
  const [ui, setUi] = useState<LiveUi>(IDLE);
  const guide = rules && frame ? guideFor(frame.w, frame.h, rules) : null;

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
    let shown = IDLE;
    let debugTick = 0;
    const debug = new URLSearchParams(location.search).has('debug');

    const show = (next: LiveUi) => {
      // Set React state only when something visible changed (not 15 times a second).
      if (next.instruction !== shown.instruction || next.ready !== shown.ready || next.countdown !== shown.countdown || (debug && next.checks !== shown.checks)) {
        shown = next;
        setUi(next);
      }
    };

    tracker.start(video, (s) => {
      if (s.faces === 1) {
        history.push(s);
        if (history.length > LIVE.movementFrames) history.shift();
      } else history.length = 0;

      const checks = runChecks(s, history, guide, rules);
      const problem = firstProblem(checks);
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
        checks: debugChecks,
      });
    });

    return () => {
      tracker.stop();
      setUi(IDLE);
    };
    // guide is derived from rules + frame size, which are in the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, tracker, rules, frame?.w, frame?.h, videoRef]);

  return {ui, guide};
}
